"""HTTP Server (ThreadingHTTPServer) for SR KING IG Comment-to-DM v11 (Multi-User + Mobile API)."""

import html as html_lib
import json
import os
import secrets
import signal
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import config
import db
import email_otp
import engine
import meta_api
import ui

# Per-IP sliding-window rate limiter for auth & webhook endpoints
RATE_LOCK = threading.Lock()
RATE_BUCKETS: dict[str, list[float]] = {}
STOP_EVENT = threading.Event()


def _rate_allow(key: str, limit: int, window_sec: int) -> bool:
    now = time.time()
    with RATE_LOCK:
        arr = [t for t in RATE_BUCKETS.get(key, []) if now - t < window_sec]
        if len(arr) >= limit:
            RATE_BUCKETS[key] = arr
            return False
        arr.append(now)
        RATE_BUCKETS[key] = arr
        if len(RATE_BUCKETS) > 1000:
            stale = [k for k, v in RATE_BUCKETS.items() if not v or now - v[-1] > 300]
            for k in stale:
                RATE_BUCKETS.pop(k, None)
        return True


def _activation_info() -> dict:
    admin_uname = (db.get_cfg("IG_OWN_USERNAME") or "srking5306").lstrip("@")
    dm_text = db.get_cfg("ACTIVATION_DM_TEXT") or config.DEFAULT_ACTIVATION_DM_TEXT
    dm_url = f"https://ig.me/m/{urllib.parse.quote(admin_uname)}?text={urllib.parse.quote(dm_text)}"
    return {
        "admin_ig_username": admin_uname,
        "activation_dm_text": dm_text,
        "activation_dm_url": dm_url,
        "admin_profile_url": f"https://instagram.com/{urllib.parse.quote(admin_uname)}",
    }


def _serialize_mobile_user(u: dict, include_profile: bool = False) -> dict:
    ig_uid = u.get("ig_user_id") or ""
    stats = db.get_user_stats(int(u["id"]), ig_uid)
    ig_profile = {}
    if include_profile and ig_uid and u.get("ig_access_token"):
        ig_profile = meta_api.fetch_instagram_profile(
            ig_uid, u["ig_access_token"], u.get("ig_graph_host") or "graph.facebook.com"
        )
    return {
        "id": int(u["id"]),
        "email": u["email"],
        "ig_connected": bool(ig_uid and u.get("ig_access_token")),
        "ig_user_id": ig_uid,
        "ig_username": u.get("ig_username") or "",
        "ig_profile": ig_profile,
        "follow_verified": bool(u.get("follow_verified")),
        "automation_paused": bool(u.get("automation_paused")),
        "stats": stats,
        **_activation_info(),
    }


def _mobile_oauth_landing_html(ok: bool, message: str, deep_link: str) -> str:
    safe_msg = html_lib.escape(message)
    safe_link = html_lib.escape(deep_link, quote=True)
    title = "Instagram Connected" if ok else "Connection Failed"
    status_color = "#16a34a" if ok else "#dc2626"
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{title}</title>"
        "<style>body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;"
        "background:#f9fafb;color:#111827;display:flex;align-items:center;justify-content:center;"
        "min-height:100vh;margin:0;padding:20px;}"
        ".card{background:#fff;border:1px solid #e5e7eb;border-radius:16px;padding:28px;max-width:380px;"
        "width:100%;text-align:center;box-shadow:0 10px 25px rgba(0,0,0,.06);}"
        f"h1{{font-size:20px;margin:0 0 10px;color:{status_color};}}"
        "p{font-size:14px;color:#4b5563;margin:0 0 22px;line-height:1.5;}"
        "a.btn{display:inline-block;background:#111827;color:#fff;text-decoration:none;"
        "padding:12px 22px;border-radius:10px;font-weight:600;font-size:14px;}</style></head><body>"
        f"<div class='card'><h1>{title}</h1><p>{safe_msg}</p>"
        f"<a class='btn' href='{safe_link}'>Return to App</a></div>"
        f"<script>setTimeout(function(){{window.location.href={json.dumps(deep_link)};}},300);</script>"
        "</body></html>"
    )


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stdout.write(f"[IGDM-v{config.VERSION}] {self.address_string()} - {fmt % args}\n")
        sys.stdout.flush()

    def _client_ip(self) -> str:
        xff = self.headers.get("X-Forwarded-For", "")
        if xff:
            return xff.split(",")[0].strip()
        return self.client_address[0] if self.client_address else "unknown"

    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8", extra_headers: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-Admin-Pin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: dict | list):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _html(self, code: int, html_str: str):
        self._send(code, html_str.encode("utf-8"), "text/html; charset=utf-8")

    def _redirect(self, location: str):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _read_raw(self) -> bytes | None:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            n = int(raw_len)
        except ValueError:
            self._json(400, {"error": "Invalid Content-Length"})
            return None
        if n < 0 or n > config.MAX_BODY_BYTES:
            self._json(413, {"error": f"Payload exceeds {config.MAX_BODY_BYTES} byte limit"})
            return None
        return self.rfile.read(n) if n > 0 else b""

    def _read_json(self) -> dict | None:
        raw = self._read_raw()
        if raw is None:
            return None
        if not raw:
            return {}
        try:
            obj = json.loads(raw.decode("utf-8"))
            if not isinstance(obj, dict):
                self._json(400, {"error": "JSON body must be an object"})
                return None
            return obj
        except Exception:
            self._json(400, {"error": "Malformed JSON body"})
            return None

    def _check_admin_pin(self) -> bool:
        expected = db.get_cfg("ADMIN_PIN", "5306")
        if not expected:
            return True
        provided = self.headers.get("X-Admin-Pin", "")
        if not provided:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            provided = (qs.get("pin") or [""])[0]
        if secrets.compare_digest(provided, expected):
            return True
        self._json(401, {"error": "Invalid or missing Admin PIN"})
        return False

    def _get_bearer_token(self) -> str:
        auth = self.headers.get("Authorization", "").strip()
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return ""

    def _require_mobile_user(self) -> dict | None:
        tok = self._get_bearer_token()
        if not tok:
            self._json(401, {"error": "Sign in required", "code": "UNAUTHORIZED"})
            return None
        u = db.get_user_by_session_token(tok)
        if not u:
            self._json(401, {"error": "Session expired. Please sign in again.", "code": "SESSION_EXPIRED"})
            return None
        return u

    def _require_verified_ig(self, u: dict) -> bool:
        if not u.get("ig_user_id") or not u.get("ig_access_token"):
            self._json(403, {"error": "Connect your Instagram account first.", "code": "IG_NOT_CONNECTED"})
            return False
        if not u.get("follow_verified"):
            self._json(403, {
                "error": "Follow admin on Instagram and send the verification DM to unlock setup.",
                "code": "FOLLOW_REQUIRED",
                **_activation_info(),
            })
            return False
        return True

    def do_OPTIONS(self):
        self._send(204, b"")

    # ------------------------------------------------------------------
    # GET ROUTES
    # ------------------------------------------------------------------
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/health":
            self._json(200, {
                "ok": True,
                "service": config.SERVICE_NAME,
                "version": config.VERSION,
                "uptime_sec": int(time.time() - config.START_TIME),
                "maintenance_mode": db.get_cfg("MAINTENANCE_MODE") == "1",
                "db": db.get_db_stats(),
            })
            return

        # ---- Public Mobile App Config (Force Update + Activation Info) ----
        if path == "/api/mobile/app-config":
            self._json(200, {
                "ok": True,
                "server_version": config.VERSION,
                "min_version_code": config.safe_int(db.get_cfg("APP_MIN_VERSION_CODE"), 1),
                "latest_version_name": db.get_cfg("APP_LATEST_VERSION_NAME") or "1.0.0",
                "github_repo": db.get_cfg("APP_GITHUB_REPO") or "",
                "deep_link_scheme": config.sanitize_scheme(db.get_cfg("APP_DEEP_LINK_SCHEME")),
                **_activation_info(),
            })
            return

        # ---- Authenticated Mobile App GET Routes ----
        if path == "/api/mobile/me":
            u = self._require_mobile_user()
            if u:
                self._json(200, {"ok": True, "user": _serialize_mobile_user(u, include_profile=True)})
            return

        if path == "/api/mobile/ig/connect-url":
            u = self._require_mobile_user()
            if not u:
                return
            redirect_uri = f"{db.get_cfg('PUBLIC_URL')}/auth/callback"
            ok, url_or_err = meta_api.build_oauth_url(redirect_uri, user_id=int(u["id"]), source="mobile")
            if ok:
                self._json(200, {"ok": True, "url": url_or_err})
            else:
                self._json(400, {"error": url_or_err})
            return

        if path == "/api/mobile/reels":
            u = self._require_mobile_user()
            if not u:
                return
            if not u.get("ig_access_token"):
                self._json(400, {"error": "Connect your Instagram account first.", "code": "IG_NOT_CONNECTED"})
                return
            limit = max(1, min(50, config.safe_int((qs.get("limit") or ["30"])[0], 30)))
            group = (qs.get("group") or ["1"])[0] != "0"
            ok, data = meta_api.fetch_instagram_reels(
                limit=limit,
                group_pairs=group,
                access_token=u["ig_access_token"],
                ig_user_id=u["ig_user_id"],
                graph_host=u.get("ig_graph_host") or "graph.facebook.com",
            )
            if not ok:
                self._json(400, {"error": data})
                return
            # Attach matching rule summary per reel for instant toggle/status display
            user_rules = db.list_rules(user_id=int(u["id"]))
            for item in data:
                item_ids = set(item.get("ids") or [item["id"]])
                matched = []
                for r in user_rules:
                    r_ids = {x.strip() for x in (r["media_id"] or "").split(",") if x.strip()}
                    if r_ids & item_ids:
                        matched.append({
                            "id": r["id"],
                            "keyword": r["keyword"],
                            "enabled": bool(r["enabled"]),
                            "hit_count": r["hit_count"],
                        })
                item["rules"] = matched
                item["has_active_rule"] = any(x["enabled"] for x in matched)
            self._json(200, {"ok": True, "reels": data})
            return

        if path == "/api/mobile/rules":
            u = self._require_mobile_user()
            if u:
                self._json(200, {"ok": True, "rules": db.list_rules(user_id=int(u["id"]))})
            return

        if path == "/api/mobile/logs":
            u = self._require_mobile_user()
            if u:
                lim = max(1, min(100, config.safe_int((qs.get("limit") or ["40"])[0], 40)))
                self._json(200, {"ok": True, "logs": db.list_logs(limit=lim, owner_ig_id=u.get("ig_user_id") or "")})
            return

        if path == "/api/mobile/chats":
            u = self._require_mobile_user()
            if u:
                chats = db.get_latest_chats(u.get("ig_user_id") or "", max_chats=5, max_messages_per_chat=25)
                self._json(200, {"ok": True, "chats": chats})
            return

        # ---- Legacy v10 Web / Compliance / OAuth / Webhook Routes ----
        if path == "/manifest.json":
            self._send(200, ui.MANIFEST.encode("utf-8"), "application/manifest+json; charset=utf-8")
            return

        if path == "/icon.svg":
            self._send(200, ui.ICON_SVG.encode("utf-8"), "image/svg+xml; charset=utf-8")
            return

        if path == "/privacy":
            page = ui.render_legal_page("Privacy Policy", "Effective Date: December 2026 | Domain: ig.srkings.in", ui.PRIVACY_BODY)
            self._html(200, page)
            return

        if path == "/terms":
            page = ui.render_legal_page("Terms of Service", "Effective Date: December 2026 | Domain: ig.srkings.in", ui.TERMS_BODY)
            self._html(200, page)
            return

        if path == "/data-deletion":
            code = (qs.get("code") or [""])[0].strip()
            rec = db.get_deletion_request(code) if code else None
            if code and rec:
                body = (
                    f"<p><strong>Confirmation Code:</strong> <code>{html_lib.escape(code)}</code></p>"
                    f"<p><strong>Status:</strong> {html_lib.escape(rec['status'])}</p>"
                    "<p>All Instagram automation records associated with your account have been permanently removed.</p>"
                )
            elif code:
                body = f"<p>No deletion request found for code <code>{html_lib.escape(code)}</code>.</p>"
            else:
                body = (
                    "<p>To delete your data, remove this app from Instagram Settings &gt; Apps and Websites, "
                    "or disconnect your account inside the app. Meta will automatically trigger our deletion endpoint.</p>"
                )
            page = ui.render_legal_page("User Data Deletion Instructions", "Meta Platform Data Deletion Compliance | ig.srkings.in", body)
            self._html(200, page)
            return

        if path == "/auth/deauthorize":
            self._json(200, {"ok": True, "endpoint": "deauthorize", "method": "POST signed_request"})
            return

        if path == "/auth/callback":
            err = (qs.get("error_description") or qs.get("error") or [""])[0]
            code = (qs.get("code") or [""])[0]
            state = (qs.get("state") or [""])[0]
            state_info = meta_api.consume_oauth_state(state) if state else None
            scheme = config.sanitize_scheme(db.get_cfg("APP_DEEP_LINK_SCHEME"))

            if err:
                if state_info and state_info.get("source") == "mobile":
                    dl = f"{scheme}://oauth?ok=0&error={urllib.parse.quote(err[:160])}"
                    self._html(200, _mobile_oauth_landing_html(False, err[:160], dl))
                else:
                    self._redirect("/?oauth_err=" + urllib.parse.quote(err[:160]))
                return

            if not code or not state_info:
                msg = "Login session expired. Go back to the app and try again."
                self._html(200, _mobile_oauth_landing_html(False, msg, f"{scheme}://oauth?ok=0&error=expired"))
                return

            redirect_uri = f"{db.get_cfg('PUBLIC_URL')}/auth/callback"
            uid = int(state_info.get("user_id") or 0)
            ok, msg = meta_api.complete_oauth(code, redirect_uri, user_id=uid)

            if state_info.get("source") == "mobile":
                if ok:
                    dl = f"{scheme}://oauth?ok=1&account={urllib.parse.quote(msg)}"
                    self._html(200, _mobile_oauth_landing_html(True, f"Connected {msg}. Returning to app...", dl))
                else:
                    dl = f"{scheme}://oauth?ok=0&error={urllib.parse.quote(msg[:180])}"
                    self._html(200, _mobile_oauth_landing_html(False, msg[:180], dl))
                return

            if ok:
                self._redirect("/?connected=" + urllib.parse.quote(msg))
            else:
                self._redirect("/?oauth_err=" + urllib.parse.quote(msg[:180]))
            return

        if path == "/webhook":
            mode = (qs.get("hub.mode") or [""])[0]
            token = (qs.get("hub.verify_token") or [""])[0]
            challenge = (qs.get("hub.challenge") or [""])[0]
            if mode == "subscribe" and secrets.compare_digest(token, db.get_cfg("WEBHOOK_VERIFY_TOKEN")):
                self._send(200, challenge.encode("utf-8"), "text/plain; charset=utf-8")
            else:
                self._send(403, b"Forbidden", "text/plain; charset=utf-8")
            return

        if path == "/api/connect/url":
            if not self._check_admin_pin():
                return
            redirect_uri = f"{db.get_cfg('PUBLIC_URL')}/auth/callback"
            ok, url_or_err = meta_api.build_oauth_url(redirect_uri, user_id=0, source="web")
            if ok:
                self._json(200, {"ok": True, "url": url_or_err})
            else:
                self._json(400, {"error": url_or_err})
            return

        if path == "/api/state":
            if not self._check_admin_pin():
                return
            cfg = db.get_all_cfg()
            masked = {
                k: ("••••••••" + v[-4:] if (k in config.SECRET_KEYS and len(v) > 4) else ("••••" if k in config.SECRET_KEYS and v else v))
                for k, v in cfg.items()
            }
            exp_ts = config.safe_int(cfg.get("IG_TOKEN_EXPIRES"), 0)
            days_left = max(0, int((exp_ts - time.time()) / 86400)) if exp_ts else None
            self._json(200, {
                "version": config.VERSION,
                "config": masked,
                "has_token": bool(cfg.get("IG_ACCESS_TOKEN")),
                "has_app_secret": bool(cfg.get("META_APP_SECRET") or cfg.get("IG_APP_SECRET")),
                "token_kind": cfg.get("IG_TOKEN_KIND", "system_user"),
                "token_days_left": days_left,
                "maintenance_mode": cfg.get("MAINTENANCE_MODE") == "1",
                "default_pin_warning": cfg.get("ADMIN_PIN") in ("", "5306", "CHANGE_THIS_TO_A_PRIVATE_PIN"),
                "db_stats": db.get_db_stats(),
                "rules": db.list_rules(),
                "logs": db.list_logs(80),
            })
            return

        if path == "/api/diagnostics":
            if not self._check_admin_pin():
                return
            self._json(200, meta_api.run_live_diagnostics())
            return

        if path == "/api/reels":
            if not self._check_admin_pin():
                return
            limit = max(1, min(50, config.safe_int((qs.get("limit") or ["30"])[0], 30)))
            group = (qs.get("group") or ["1"])[0] != "0"
            ok, data = meta_api.fetch_instagram_reels(limit=limit, group_pairs=group)
            if ok:
                self._json(200, {"ok": True, "reels": data})
            else:
                self._json(400, {"error": data})
            return

        if path == "/api/rules/export":
            if not self._check_admin_pin():
                return
            payload = {
                "exported_at": int(time.time()),
                "version": config.VERSION,
                "rules": db.list_rules(),
            }
            self._send(
                200,
                json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
                extra_headers={"Content-Disposition": 'attachment; filename="srking-igdm-rules.json"'},
            )
            return

        if path in ("/", "/index.html"):
            self._html(200, ui.render_dashboard_html())
            return

        self._json(404, {"error": "Not found"})

    # ------------------------------------------------------------------
    # POST ROUTES
    # ------------------------------------------------------------------
    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path

        # ---- Mobile Auth: Send OTP ----
        if path == "/api/mobile/auth/otp/send":
            ip = self._client_ip()
            if not _rate_allow(f"otp_send:{ip}", limit=10, window_sec=300):
                self._json(429, {"error": "Too many requests. Try again in a few minutes."})
                return
            data = self._read_json()
            if data is None:
                return
            email = config.sanitize_email(data.get("email", ""))
            if not email:
                self._json(400, {"error": "Enter a valid Gmail or email address."})
                return
            ok, code_or_err = db.create_email_otp(email)
            if not ok:
                self._json(429, {"error": code_or_err})
                return
            sent_ok, detail = email_otp.send_otp_email(email, code_or_err)
            if not sent_ok:
                self._json(500, {"error": "Could not send verification email.", "detail": detail[:180]})
                return
            resp = {"ok": True, "message": f"6-digit code sent to {email}"}
            if detail == "DEV_OTP_ECHO":
                resp["dev_code"] = code_or_err
            self._json(200, resp)
            return

        # ---- Mobile Auth: Verify OTP ----
        if path == "/api/mobile/auth/otp/verify":
            ip = self._client_ip()
            if not _rate_allow(f"otp_verify:{ip}", limit=20, window_sec=300):
                self._json(429, {"error": "Too many attempts. Try again later."})
                return
            data = self._read_json()
            if data is None:
                return
            email = config.sanitize_email(data.get("email", ""))
            code = str(data.get("code") or "").strip()
            device_name = str(data.get("device_name") or "").strip()[:80]
            ok, msg = db.verify_email_otp(email, code)
            if not ok:
                self._json(400, {"error": msg})
                return
            u = db.get_or_create_user_by_email(email)
            token = db.create_session(int(u["id"]), device_name=device_name)
            self._json(200, {"ok": True, "token": token, "user": _serialize_mobile_user(u)})
            return

        # ---- Mobile Auth: Logout ----
        if path == "/api/mobile/auth/logout":
            tok = self._get_bearer_token()
            if tok:
                db.revoke_session(tok)
            self._json(200, {"ok": True})
            return

        # ---- Mobile: Disconnect IG ----
        if path == "/api/mobile/ig/disconnect":
            u = self._require_mobile_user()
            if not u:
                return
            db.disconnect_user_instagram(int(u["id"]))
            u2 = db.get_user_by_id(int(u["id"])) or u
            self._json(200, {"ok": True, "user": _serialize_mobile_user(u2)})
            return

        # ---- Mobile: Master Pause Switch ----
        if path == "/api/mobile/pause":
            u = self._require_mobile_user()
            if not u:
                return
            data = self._read_json()
            if data is None:
                return
            paused = bool(data.get("paused"))
            db.set_user_paused(int(u["id"]), paused)
            self._json(200, {"ok": True, "automation_paused": paused})
            return

        # ---- Mobile: Create / Update Rule ----
        if path == "/api/mobile/rules":
            u = self._require_mobile_user()
            if not u or not self._require_verified_ig(u):
                return
            data = self._read_json()
            if data is None:
                return
            media_id = str(data.get("media_id") or "*").strip()
            keyword = str(data.get("keyword") or "").strip()
            dm_text = str(data.get("dm_text") or "").strip()
            public_reply = str(data.get("public_reply") or "").strip()
            follow_prompt = str(data.get("follow_prompt") or "").strip()
            require_follow = 1 if data.get("require_follow") else 0
            enabled = 1 if data.get("enabled", True) else 0
            media_caption = str(data.get("media_caption") or "").strip()
            media_thumb = str(data.get("media_thumb") or "").strip()
            if not keyword or not dm_text:
                self._json(400, {"error": "Keyword and DM message are required."})
                return
            try:
                rid = db.upsert_rule(
                    data.get("id"),
                    media_id,
                    keyword,
                    dm_text,
                    public_reply,
                    enabled,
                    require_follow,
                    follow_prompt,
                    owner_ig_id=u["ig_user_id"],
                    user_id=int(u["id"]),
                    media_caption=media_caption,
                    media_thumb=media_thumb,
                )
            except PermissionError:
                self._json(404, {"error": "Rule not found."})
                return
            self._json(200, {"ok": True, "id": rid, "rule": db.get_rule(rid, user_id=int(u["id"]))})
            return

        # ---- Mobile: 1-Tap Per-Reel/Rule Toggle ----
        if path.startswith("/api/mobile/rules/") and path.endswith("/toggle"):
            u = self._require_mobile_user()
            if not u or not self._require_verified_ig(u):
                return
            parts = path.strip("/").split("/")
            # api / mobile / rules / <id> / toggle
            if len(parts) != 5 or not parts[3].isdigit():
                self._json(400, {"error": "Invalid rule id"})
                return
            data = self._read_json()
            if data is None:
                return
            enabled_arg = data.get("enabled") if "enabled" in data else None
            updated = db.toggle_rule(int(parts[3]), enabled=enabled_arg, user_id=int(u["id"]))
            if not updated:
                self._json(404, {"error": "Rule not found"})
                return
            self._json(200, {"ok": True, "rule": updated})
            return

        # ---- Mobile: Quick Test / Simulate ----
        if path == "/api/mobile/simulate":
            u = self._require_mobile_user()
            if not u:
                return
            data = self._read_json()
            if data is None:
                return
            owner = {
                "user_id": int(u["id"]),
                "ig_user_id": u.get("ig_user_id") or "",
                "ig_username": u.get("ig_username") or "creator",
                "ig_access_token": u.get("ig_access_token") or "",
                "ig_graph_host": u.get("ig_graph_host") or "graph.facebook.com",
                "follow_verified": bool(u.get("follow_verified")),
                "automation_paused": bool(u.get("automation_paused")),
                "is_admin": False,
            }
            res = engine.handle_comment_event(
                f"sim_{int(time.time())}",
                str(data.get("username") or "test_follower"),
                str(data.get("comment_text") or "LINK"),
                str(data.get("media_id") or "*"),
                dry_run=True,
                owner=owner,
            )
            self._json(200, res)
            return

        # ---- Mobile: Clear Logs ----
        if path == "/api/mobile/logs/clear":
            u = self._require_mobile_user()
            if u:
                db.clear_logs(owner_ig_id=u.get("ig_user_id") or "")
                self._json(200, {"ok": True})
            return

        # ---- Meta Data Deletion / Deauthorize ----
        if path in ("/data-deletion", "/auth/deauthorize"):
            raw = self._read_raw()
            if raw is None:
                return
            sr = ""
            ctype = (self.headers.get("Content-Type") or "").lower()
            if "application/json" in ctype:
                try:
                    sr = str(json.loads(raw.decode("utf-8")).get("signed_request") or "")
                except Exception:
                    sr = ""
            else:
                form = urllib.parse.parse_qs(raw.decode("utf-8", errors="replace"))
                sr = (form.get("signed_request") or [""])[0]

            ok, parsed = meta_api.parse_signed_request(sr)
            if not ok:
                self._json(403, {"error": str(parsed)})
                return
            ig_uid = str(parsed.get("user_id") or "unknown")
            removed = db.purge_user_data(ig_uid)
            code = secrets.token_hex(8)
            action = "DEAUTHORIZED" if path == "/auth/deauthorize" else "DATA_DELETION"
            db.record_deletion_request(code, ig_uid, "completed")
            db.add_log("meta-compliance", "", "", "-", action, f"Purged {removed} records for user_id={ig_uid} (code={code})")
            if path == "/data-deletion":
                status_url = f"{db.get_cfg('PUBLIC_URL')}/data-deletion?code={code}"
                self._json(200, {"url": status_url, "confirmation_code": code})
            else:
                self._json(200, {"ok": True, "confirmation_code": code})
            return

        # ---- Meta Webhook ----
        if path == "/webhook":
            raw = self._read_raw()
            if raw is None:
                return
            sig = self.headers.get("X-Hub-Signature-256", "")
            if not meta_api.verify_meta_signature(raw, sig):
                db.add_log("meta-webhook", "", "", "-", "SIG_REJECTED", "Invalid or missing X-Hub-Signature-256")
                self._json(403, {"error": "Invalid signature"})
                return
            try:
                payload = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                self._json(400, {"error": "Invalid JSON"})
                return
            threading.Thread(target=engine.process_webhook, args=(payload,), daemon=True).start()
            self._json(200, {"ok": True})
            return

        # ---- Legacy v10 Admin Web Routes ----
        if not self._check_admin_pin():
            return

        data = self._read_json()
        if data is None:
            return

        if path == "/api/settings":
            updates = {}
            for k in config.ALLOWED_SETTING_KEYS:
                if k in data:
                    val = str(data[k]).strip()
                    if val.startswith("••••"):
                        continue
                    updates[k] = val
            db.set_cfg(updates)
            self._json(200, {"ok": True})
            return

        if path == "/api/rules":
            media_id = str(data.get("media_id") or "*").strip()
            keyword = str(data.get("keyword") or "").strip()
            dm_text = str(data.get("dm_text") or "").strip()
            public_reply = str(data.get("public_reply") or "").strip()
            follow_prompt = str(data.get("follow_prompt") or "").strip()
            require_follow = 1 if data.get("require_follow") else 0
            enabled = 1 if data.get("enabled", True) else 0
            if not keyword or not dm_text:
                self._json(400, {"error": "keyword and dm_text are required"})
                return
            rid = db.upsert_rule(
                data.get("id"), media_id, keyword, dm_text, public_reply, enabled, require_follow, follow_prompt
            )
            self._json(200, {"ok": True, "id": rid})
            return

        if path == "/api/rules/import":
            items = data.get("rules")
            if not isinstance(items, list):
                self._json(400, {"error": "Expected {'rules': [...]}"})
                return
            imported = 0
            for item in items[:200]:
                if not isinstance(item, dict):
                    continue
                kw = str(item.get("keyword") or "").strip()
                dm = str(item.get("dm_text") or "").strip()
                if not kw or not dm:
                    continue
                db.upsert_rule(
                    None,
                    str(item.get("media_id") or "*").strip(),
                    kw,
                    dm,
                    str(item.get("public_reply") or "").strip(),
                    1 if item.get("enabled", True) else 0,
                    1 if item.get("require_follow") else 0,
                    str(item.get("follow_prompt") or "").strip(),
                )
                imported += 1
            self._json(200, {"ok": True, "imported": imported})
            return

        if path == "/api/logs/clear":
            db.clear_logs()
            self._json(200, {"ok": True})
            return

        if path == "/api/simulate":
            res = engine.handle_comment_event(
                f"sim_{int(time.time())}",
                str(data.get("username") or "test_user"),
                str(data.get("comment_text") or "LINK"),
                str(data.get("media_id") or "*"),
                dry_run=True,
            )
            self._json(200, res)
            return

        if path == "/api/simulate/follow":
            rid = config.safe_int(data.get("rule_id"), 0) or None
            follows = bool(data.get("follows", True))
            res = engine.handle_follow_verify_event(
                "sim_igsid_001",
                rid,
                trigger_text="Simulated Button: I'm Following",
                dry_run_follows=follows,
            )
            self._json(200, res)
            return

        if path.startswith("/api/rules/") and path.count("/") == 3:
            rid_str = path.rsplit("/", 1)[-1]
            if rid_str.isdigit():
                db.delete_rule(int(rid_str))
                self._json(200, {"ok": True})
                return

        self._json(404, {"error": "Not found"})

    # ------------------------------------------------------------------
    # DELETE ROUTES
    # ------------------------------------------------------------------
    def do_DELETE(self):
        path = urllib.parse.urlparse(self.path).path

        if path.startswith("/api/mobile/rules/"):
            u = self._require_mobile_user()
            if not u:
                return
            rid_str = path.rsplit("/", 1)[-1]
            if not rid_str.isdigit():
                self._json(400, {"error": "Invalid rule id"})
                return
            deleted = db.delete_rule(int(rid_str), user_id=int(u["id"]))
            if not deleted:
                self._json(404, {"error": "Rule not found"})
                return
            self._json(200, {"ok": True})
            return

        if not self._check_admin_pin():
            return
        if path.startswith("/api/rules/"):
            rid_str = path.rsplit("/", 1)[-1]
            if rid_str.isdigit():
                db.delete_rule(int(rid_str))
                self._json(200, {"ok": True})
                return
        self._json(404, {"error": "Not found"})


def main():
    db.init_db()
    srv = ThreadingHTTPServer((config.HOST, config.PORT), Handler)
    srv.daemon_threads = True

    maint_thread = threading.Thread(target=meta_api.background_maintenance_loop, args=(STOP_EVENT,), daemon=True)
    maint_thread.start()

    def _shutdown(signum, _frame):
        sys.stdout.write(f"[IGDM-v{config.VERSION}] Received signal {signum}; shutting down gracefully...\n")
        sys.stdout.flush()
        STOP_EVENT.set()
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    sys.stdout.write(f"[IGDM-v{config.VERSION}] Listening on http://{config.HOST}:{config.PORT} (DB: {config.DB_PATH})\n")
    sys.stdout.flush()
    try:
        srv.serve_forever()
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
