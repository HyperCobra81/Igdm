#!/usr/bin/env python3
"""
SR KING Comment-to-DM Auto-Reply Engine v10 (Production Web App Edition)
- 100% Python 3.11 stdlib (Zero external pip dependencies; Hostless.cloud / Docker / Termux ready)
- Modular architecture: config.py, db.py, meta_api.py, engine.py, ui.py, server.py
- Bounded ThreadPoolExecutor webhook processing + graceful SIGTERM/SIGINT shutdown
- Complete Meta / Facebook Unified Login Compliance endpoints:
  - /auth/callback, /auth/deauthorize, /webhook, /privacy, /terms, /data-deletion
"""

import hmac
import html
import json
import os
import re
import secrets
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import config
import db
import engine
import meta_api
import ui

AUTH_FAILS: dict[str, list[float]] = {}
AUTH_LOCK = threading.Lock()
WEBHOOK_POOL = ThreadPoolExecutor(max_workers=config.WEBHOOK_MAX_WORKERS, thread_name_prefix="igdm-hook")
STOP_EVENT = threading.Event()


def public_base(handler: BaseHTTPRequestHandler) -> str:
    env = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
    if env and re.fullmatch(r"https?://[a-zA-Z0-9.-]+(?::\d{1,5})?", env):
        return env
    raw_host = (handler.headers.get("X-Forwarded-Host") or handler.headers.get("Host") or "localhost").split(",")[0].strip()
    host = raw_host if re.fullmatch(r"[a-zA-Z0-9.-]+(?::\d{1,5})?", raw_host) else "localhost"
    raw_proto = (
        handler.headers.get("X-Forwarded-Proto")
        or ("http" if host.startswith(("localhost", "127.")) else "https")
    ).split(",")[0].strip().lower()
    proto = raw_proto if raw_proto in ("http", "https") else "https"
    return f"{proto}://{host}"


def client_ip(handler: BaseHTTPRequestHandler) -> str:
    cf_ip = (handler.headers.get("CF-Connecting-IP") or "").strip()
    if cf_ip:
        return cf_ip[:64]
    xff = (handler.headers.get("X-Forwarded-For") or "").strip()
    if xff:
        return xff.split(",")[0].strip()[:64]
    return (handler.client_address[0] if handler.client_address else "unknown")[:64]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stdout.write(f"[SRKingIGDM] {client_ip(self)} - {fmt % args}\n")
        sys.stdout.flush()

    def _send(self, status: int, ctype: str, body: bytes, extra_headers: dict[str, str] | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if ctype.startswith("text/html"):
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' https: data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'",
            )
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, obj: dict, extra_headers: dict[str, str] | None = None):
        self._send(status, "application/json; charset=utf-8", json.dumps(obj).encode("utf-8"), extra_headers=extra_headers)

    def _require_auth(self) -> bool:
        """Validate X-Admin-Pin with per-client IP rate limiting (12 fails / 60s -> 429)."""
        ip = client_ip(self)
        now = time.time()
        with AUTH_LOCK:
            if len(AUTH_FAILS) > 500:
                stale = [k for k, v in AUTH_FAILS.items() if not v or now - v[-1] >= 60]
                for k in stale:
                    AUTH_FAILS.pop(k, None)
            recent = [t for t in AUTH_FAILS.get(ip, []) if now - t < 60]
            if len(recent) >= 12:
                AUTH_FAILS[ip] = recent
                retry_after = max(1, int(60 - (now - recent[0])))
                self._json(429, {"error": f"Too many PIN attempts. Try again in {retry_after}s."}, {"Retry-After": str(retry_after)})
                return False

        pin = (self.headers.get("X-Admin-Pin") or "").strip()
        expected = db.get_cfg("ADMIN_PIN") or "5306"
        ok = hmac.compare_digest(pin, expected)
        with AUTH_LOCK:
            if ok:
                AUTH_FAILS.pop(ip, None)
            else:
                recent = [t for t in AUTH_FAILS.get(ip, []) if now - t < 60]
                recent.append(now)
                AUTH_FAILS[ip] = recent
        if not ok:
            self._json(401, {"error": "Invalid PIN"})
            return False
        return True

    def _read_body(self) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length <= 0:
            return b""
        return self.rfile.read(min(length, config.MAX_BODY_BYTES))

    def _parse_json_dict(self, raw: bytes) -> dict | None:
        try:
            d = json.loads(raw.decode("utf-8") or "{}")
            if isinstance(d, dict):
                return d
        except Exception:
            pass
        self._json(400, {"error": "Invalid JSON body"})
        return None

    def _extract_signed_request(self, raw: bytes) -> str:
        ctype = (self.headers.get("Content-Type") or "").lower()
        text = raw.decode("utf-8", errors="replace")
        if "application/json" in ctype:
            try:
                obj = json.loads(text or "{}")
                if isinstance(obj, dict):
                    return str(obj.get("signed_request") or "")
            except Exception:
                return ""
        form = parse_qs(text)
        return (form.get("signed_request") or [""])[0]

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = parse_qs(parsed.query)

        if path == "/health":
            self._json(200, {
                "ok": True,
                "service": config.SERVICE_NAME,
                "version": config.VERSION,
                "uptime_sec": int(time.time() - config.START_TIME),
                "maintenance_mode": db.get_cfg("MAINTENANCE_MODE") == "1",
                "persistent_db": db.is_persistent_db(),
            })
            return

        if path == "/manifest.json":
            self._send(200, "application/manifest+json", ui.MANIFEST.encode("utf-8"))
            return

        if path == "/icon.svg":
            self._send(200, "image/svg+xml", ui.ICON_SVG.encode("utf-8"))
            return

        if path == "/privacy":
            page = ui.render_legal_page("Privacy Policy", "Effective Date: December 2026 | Domain: ig.srkings.in", ui.PRIVACY_BODY)
            self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
            return

        if path == "/terms":
            page = ui.render_legal_page("Terms of Service", "Effective Date: December 2026 | Domain: ig.srkings.in", ui.TERMS_BODY)
            self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
            return

        if path == "/data-deletion":
            code = (qs.get("code") or [""])[0].strip()
            status_block = ""
            if code:
                row = db.get_deletion_request(code)
                if row:
                    status_block = (
                        f'<div style="padding:14px 16px;border-radius:4px;border:1px solid rgba(34,197,94,.4);background:rgba(34,197,94,.1);margin-bottom:18px;">'
                        f'<strong>Deletion Request Status:</strong> {html.escape(row["status"])}<br/>'
                        f'<code>Code: {html.escape(row["code"])}</code> &bull; {html.escape(row["created_at"])}</div>'
                    )
                else:
                    status_block = (
                        f'<div style="padding:14px 16px;border-radius:4px;border:1px solid rgba(245,158,11,.4);background:rgba(245,158,11,.1);margin-bottom:18px;">'
                        f'Confirmation code <code>{html.escape(code)}</code> was not found or has already been purged.</div>'
                    )
            body = status_block + """
<p>SR KING IG Automation (<code>ig.srkings.in</code>) respects your right to remove your Facebook and Instagram data at any time.</p>
<h2>How to Delete Your Data</h2>
<ol>
  <li>Open your <strong>Facebook Account Settings &rarr; Security and Login &rarr; Business Integrations</strong>.</li>
  <li>Select <strong>SR KING IG Automation</strong> and click <strong>Remove</strong>.</li>
  <li>Meta will automatically call our <code>POST /data-deletion</code> callback, which deletes all pending unlock records for your user ID and returns a confirmation code you can verify on this page.</li>
</ol>
<h2>Manual Deletion</h2>
<p>Site administrators can also remove all stored tokens, rules, and logs directly from the self-hosted dashboard or by clearing the SQLite database volume.</p>
"""
            page = ui.render_legal_page("User Data Deletion Instructions", "Meta Platform Data Deletion Compliance | ig.srkings.in", body)
            self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
            return

        if path == "/auth/deauthorize":
            self._json(200, {"ok": True, "endpoint": "deauthorize", "status": "ready"})
            return

        if path == "/auth/callback":
            code = ((qs.get("code") or [""])[0]).split("#")[0]
            st = (qs.get("state") or [""])[0]
            err = (qs.get("error_description") or qs.get("error") or [""])[0]
            born = meta_api.consume_oauth_state(st)
            if err or not code:
                page = ui.render_callback_page(6, "error", "Connect Cancelled or Failed", err or "Authorization code not received.", False)
            elif not born or time.time() - born > 600:
                page = ui.render_callback_page(6, "expired", "Authorization Link Expired", "Please return to the dashboard and click Connect Instagram again.", False)
            else:
                ok, msg = meta_api.complete_oauth(code, public_base(self) + "/auth/callback")
                if ok:
                    page = ui.render_callback_page(2, "ok", f"Connected {msg}", "Webhook subscribed. Redirecting to dashboard...", True)
                else:
                    page = ui.render_callback_page(30, "error", "Connect Failed", msg, False)
            self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
            return

        if path == "/webhook":
            mode = (qs.get("hub.mode") or [""])[0]
            token = (qs.get("hub.verify_token") or [""])[0]
            challenge = (qs.get("hub.challenge") or [""])[0]
            if mode == "subscribe" and hmac.compare_digest(token, db.get_cfg("WEBHOOK_VERIFY_TOKEN")):
                self._send(200, "text/plain; charset=utf-8", challenge.encode("utf-8"))
            else:
                self._send(403, "text/plain; charset=utf-8", b"Forbidden")
            return

        if path == "/api/connect/url":
            if not self._require_auth():
                return
            redirect_uri = public_base(self) + "/auth/callback"
            ok, url_or_err = meta_api.build_oauth_url(redirect_uri)
            if not ok:
                self._json(400, {"error": url_or_err})
                return
            self._json(200, {"url": url_or_err, "redirect_uri": redirect_uri})
            return

        if path == "/api/state":
            if not self._require_auth():
                return
            cfg = db.get_all_cfg()
            rules = db.list_rules()
            logs = db.list_logs(limit=100)
            exp = config.safe_int(cfg.get("IG_TOKEN_EXPIRES"), 0)
            self._json(200, {
                "env": {
                    "version": config.VERSION,
                    "token_set": bool(cfg.get("IG_ACCESS_TOKEN")),
                    "user_id_set": bool(cfg.get("IG_USER_ID")),
                    "user_id": cfg.get("IG_USER_ID", ""),
                    "verify_token": cfg.get("WEBHOOK_VERIFY_TOKEN", ""),
                    "graph_host": meta_api.get_graph_host(),
                    "graph_version": meta_api.get_graph_version(),
                    "own_username": cfg.get("IG_OWN_USERNAME", ""),
                    "signature_check": bool(cfg.get("META_APP_SECRET") or cfg.get("IG_APP_SECRET")),
                    "app_id": cfg.get("META_APP_ID", ""),
                    "login_config_id": cfg.get("META_LOGIN_CONFIG_ID", ""),
                    "token_kind": cfg.get("IG_TOKEN_KIND", ""),
                    "app_secret_set": bool(cfg.get("IG_APP_SECRET") or cfg.get("META_APP_SECRET")),
                    "redirect_uri": public_base(self) + "/auth/callback",
                    "token_days_left": int((exp - time.time()) / 86400) if exp > 0 else None,
                    "persistent_db": db.is_persistent_db(),
                    "maintenance_mode": cfg.get("MAINTENANCE_MODE") == "1",
                    "default_pin_warning": cfg.get("ADMIN_PIN", "") in ("", "5306", "CHANGE_THIS_TO_A_PRIVATE_PIN"),
                },
                "rules": rules,
                "logs": logs,
            })
            return

        if path == "/api/diagnostics":
            if not self._require_auth():
                return
            self._json(200, meta_api.run_live_diagnostics())
            return

        if path == "/api/reels":
            if not self._require_auth():
                return
            group = (qs.get("group") or ["1"])[0] != "0"
            ok, data = meta_api.fetch_instagram_reels(limit=30, group_pairs=group)
            if not ok:
                self._json(400, {"error": str(data)})
                return
            self._json(200, {"ok": True, "items": data})
            return

        if path == "/api/rules/export":
            if not self._require_auth():
                return
            rules = db.list_rules()
            exportable = [
                {
                    "keyword": r["keyword"],
                    "media_id": r["media_id"],
                    "media_label": r["media_label"],
                    "media_thumb": r["media_thumb"],
                    "media_permalink": r["media_permalink"],
                    "dm_text": r["dm_text"],
                    "public_reply": r["public_reply"],
                    "require_follow": r["require_follow"],
                    "follow_prompt": r["follow_prompt"],
                    "enabled": r["enabled"],
                }
                for r in rules
            ]
            self._json(200, {"ok": True, "version": config.VERSION, "rules": exportable})
            return

        if path == "/":
            self._send(200, "text/html; charset=utf-8", ui.render_dashboard_html().encode("utf-8"))
            return

        self._send(404, "text/plain; charset=utf-8", b"Not Found")

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        raw = self._read_body()

        if path == "/data-deletion":
            sr = self._extract_signed_request(raw)
            ok, info = meta_api.parse_signed_request(sr)
            if not ok:
                self._json(400, {"error": str(info)})
                return
            uid = str(info.get("user_id") or "")
            code = "del_" + secrets.token_hex(8)
            db.record_deletion_request(code, uid)
            db.add_log("meta-privacy", "", "", "-", "DATA_DELETED", f"code={code} user_id={uid or 'unknown'}")
            self._json(200, {"url": f"{public_base(self)}/data-deletion?code={code}", "confirmation_code": code})
            return

        if path == "/auth/deauthorize":
            sr = self._extract_signed_request(raw)
            ok, info = meta_api.parse_signed_request(sr)
            if not ok:
                self._json(400, {"error": str(info)})
                return
            uid = str(info.get("user_id") or "")
            if uid and uid == db.get_cfg("IG_USER_ID"):
                db.set_cfg({"IG_ACCESS_TOKEN": "", "IG_TOKEN_KIND": ""})
            db.add_log("meta-auth", "", "", "-", "DEAUTHORIZED", f"user_id={uid or 'unknown'}")
            self._json(200, {"ok": True, "deauthorized": True})
            return

        if path == "/webhook":
            sig = self.headers.get("X-Hub-Signature-256", "")
            if not meta_api.verify_meta_signature(raw, sig):
                self._json(403, {"error": "Invalid signature"})
                return
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except json.JSONDecodeError:
                self._json(400, {"error": "Invalid JSON"})
                return
            if not isinstance(payload, dict):
                self._json(400, {"error": "Webhook payload must be a JSON object"})
                return
            self._json(200, {"ok": True, "queued": True})
            WEBHOOK_POOL.submit(engine.process_webhook, payload)
            return

        if path == "/api/settings":
            if not self._require_auth():
                return
            data = self._parse_json_dict(raw)
            if data is None:
                return
            if "IG_GRAPH_HOST" in data and str(data["IG_GRAPH_HOST"]).strip():
                host_val = str(data["IG_GRAPH_HOST"]).strip().lower().rstrip("/")
                if host_val not in config.ALLOWED_GRAPH_HOSTS:
                    self._json(400, {"error": "IG_GRAPH_HOST must be graph.facebook.com or graph.instagram.com"})
                    return
            if "IG_GRAPH_VERSION" in data and str(data["IG_GRAPH_VERSION"]).strip():
                ver_val = str(data["IG_GRAPH_VERSION"]).strip()
                if not config.GRAPH_VERSION_RE.fullmatch(ver_val):
                    self._json(400, {"error": "IG_GRAPH_VERSION must match format like v27.0"})
                    return
            db.set_cfg(data)
            self._json(200, {"ok": True})
            return

        if path == "/api/rules":
            if not self._require_auth():
                return
            data = self._parse_json_dict(raw)
            if data is None:
                return
            kw = str(data.get("keyword") or "").strip()
            media_id = str(data.get("media_id") or "").strip()
            dm_text = str(data.get("dm_text") or "").strip()
            try:
                require_follow = 1 if int(data.get("require_follow", 1)) else 0
            except (TypeError, ValueError):
                self._json(400, {"error": "require_follow must be 0 or 1"})
                return
            if not media_id:
                self._json(400, {"error": "Select a specific Reel (media_id required)"})
                return
            if not kw or not dm_text:
                self._json(400, {"error": "keyword and dm_text required"})
                return
            rid = db.create_rule({
                "keyword": kw,
                "media_id": media_id,
                "media_label": str(data.get("media_label") or "").strip(),
                "media_thumb": str(data.get("media_thumb") or "").strip(),
                "media_permalink": str(data.get("media_permalink") or "").strip(),
                "dm_text": dm_text,
                "public_reply": str(data.get("public_reply") or "").strip(),
                "require_follow": require_follow,
                "follow_prompt": str(data.get("follow_prompt") or "").strip(),
                "enabled": 1,
            })
            self._json(200, {"ok": True, "id": rid})
            return

        if path == "/api/rules/import":
            if not self._require_auth():
                return
            data = self._parse_json_dict(raw)
            if data is None:
                return
            items = data.get("rules")
            if not isinstance(items, list):
                self._json(400, {"error": "Expected a 'rules' array"})
                return
            imported = 0
            for item in items[:100]:
                if not isinstance(item, dict):
                    continue
                kw = str(item.get("keyword") or "").strip()
                mid = str(item.get("media_id") or "").strip()
                dm = str(item.get("dm_text") or "").strip()
                if not kw or not mid or not dm:
                    continue
                db.create_rule({
                    "keyword": kw,
                    "media_id": mid,
                    "media_label": str(item.get("media_label") or "").strip(),
                    "media_thumb": str(item.get("media_thumb") or "").strip(),
                    "media_permalink": str(item.get("media_permalink") or "").strip(),
                    "dm_text": dm,
                    "public_reply": str(item.get("public_reply") or "").strip(),
                    "require_follow": 1 if config.safe_int(item.get("require_follow"), 1) else 0,
                    "follow_prompt": str(item.get("follow_prompt") or "").strip(),
                    "enabled": 1 if config.safe_int(item.get("enabled"), 1) else 0,
                })
                imported += 1
            self._json(200, {"ok": True, "imported": imported})
            return

        if path == "/api/logs/clear":
            if not self._require_auth():
                return
            removed = db.clear_logs()
            self._json(200, {"ok": True, "cleared": removed})
            return

        if path == "/api/simulate":
            if not self._require_auth():
                return
            data = self._parse_json_dict(raw)
            if data is None:
                return
            res = engine.handle_comment_event(
                comment_id=f"sim_{int(time.time())}",
                username=str(data.get("username") or "demo_viewer"),
                comment_text=str(data.get("text") or "APK"),
                media_id=str(data.get("media_id") or ""),
                dry_run=True,
            )
            self._json(200, res)
            return

        if path == "/api/simulate/follow":
            if not self._require_auth():
                return
            data = self._parse_json_dict(raw)
            if data is None:
                return
            try:
                rid = int(data.get("rule_id")) if data.get("rule_id") is not None else None
            except (TypeError, ValueError):
                self._json(400, {"error": "Invalid rule_id"})
                return
            follows = bool(data.get("follows", True))
            res = engine.handle_follow_verify_event(
                igsid="sim_viewer_igsid",
                rule_id=rid,
                trigger_text="Simulated Button: I'm Following",
                dry_run_follows=follows,
            )
            self._json(200, res)
            return

        self._json(404, {"error": "Not Found"})

    def do_PATCH(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path.startswith("/api/rules/"):
            if not self._require_auth():
                return
            try:
                rid = int(path.split("/")[-1])
            except ValueError:
                self._json(400, {"error": "Invalid rule ID"})
                return
            data = self._parse_json_dict(self._read_body())
            if data is None:
                return
            updates = {}
            for col in ("keyword", "media_id", "media_label", "media_thumb", "media_permalink", "dm_text", "public_reply", "require_follow", "follow_prompt", "enabled"):
                if col not in data:
                    continue
                if col in ("enabled", "require_follow"):
                    try:
                        updates[col] = 1 if int(data[col]) else 0
                    except (TypeError, ValueError):
                        self._json(400, {"error": f"Invalid integer for {col}"})
                        return
                else:
                    val = str(data[col]).strip()
                    if col in ("keyword", "media_id", "dm_text") and not val:
                        self._json(400, {"error": f"{col} cannot be empty"})
                        return
                    updates[col] = val
            if not updates:
                self._json(400, {"error": "No fields to update"})
                return
            if not db.update_rule(rid, updates):
                self._json(404, {"error": "Rule not found"})
                return
            self._json(200, {"ok": True})
            return
        self._json(404, {"error": "Not Found"})

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path.startswith("/api/rules/"):
            if not self._require_auth():
                return
            try:
                rid = int(path.split("/")[-1])
            except ValueError:
                self._json(400, {"error": "Invalid rule ID"})
                return
            if not db.delete_rule(rid):
                self._json(404, {"error": "Rule not found"})
                return
            self._json(200, {"ok": True})
            return
        self._json(404, {"error": "Not Found"})


def main():
    db.init_db()
    maint_thread = threading.Thread(target=meta_api.background_maintenance_loop, args=(STOP_EVENT,), daemon=True)
    maint_thread.start()

    server = ThreadingHTTPServer((config.HOST, config.PORT), Handler)
    server.daemon_threads = True

    def _shutdown(signum, _frame):
        sys.stdout.write(f"[SRKingIGDM] Received signal {signum}, shutting down gracefully...\n")
        sys.stdout.flush()
        STOP_EVENT.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    print(f"[SRKingIGDM] Running v{config.VERSION} on http://{config.HOST}:{config.PORT}/ (DB: {db.DB_PATH})", flush=True)
    try:
        server.serve_forever()
    finally:
        STOP_EVENT.set()
        server.server_close()
        WEBHOOK_POOL.shutdown(wait=True, cancel_futures=False)
        db.reset_connection()


if __name__ == "__main__":
    main()
