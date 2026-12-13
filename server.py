#!/usr/bin/env python3
"""
SR KING Comment-to-DM Auto-Reply Engine v8 (Production Web App Edition)
- 100% Python 3.11 stdlib (Zero external pip dependencies; Hostless.cloud / Docker / Termux ready)
- Clean, fast, native-scrolling responsive Web App UI (no fixed bottom-bar / 3D scroll lag)
- Complete Meta / Facebook Login Compliance endpoints:
  - /auth/callback (OAuth Redirect URI with XSS-safe rendering)
  - /auth/deauthorize (Deauthorize Callback)
  - /webhook (Meta Webhook GET verify + HMAC-SHA256 POST handler)
  - /privacy (Privacy Policy)
  - /terms (Terms of Service)
  - /data-deletion (GET instructions/status + POST Meta signed_request callback)
- Per-Reel Visual Picker with automatic Trial + Public pair linking
- Built-in Follow-to-Unlock (Meta User Profile API `is_user_follow_business`)
- Backwards-compatible auto-migrating SQLite schema
"""

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

VERSION = 9
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8080"))

ENV_DEFAULTS = {
    "IG_ACCESS_TOKEN": os.environ.get("IG_ACCESS_TOKEN", "").strip(),
    "IG_USER_ID": os.environ.get("IG_USER_ID", "").strip(),
    "IG_OWN_USERNAME": os.environ.get("IG_OWN_USERNAME", "srking5306").strip().lower().lstrip("@"),
    "WEBHOOK_VERIFY_TOKEN": os.environ.get("WEBHOOK_VERIFY_TOKEN", "srking_dm_verify_2026").strip(),
    "META_APP_SECRET": os.environ.get("META_APP_SECRET", "").strip(),
    "IG_GRAPH_HOST": os.environ.get("IG_GRAPH_HOST", "graph.facebook.com").strip().rstrip("/"),
    "IG_GRAPH_VERSION": os.environ.get("IG_GRAPH_VERSION", "v27.0").strip(),
    "ADMIN_PIN": os.environ.get("ADMIN_PIN", "5306").strip(),
    "IG_APP_ID": os.environ.get("IG_APP_ID", "").strip(),
    "META_APP_ID": os.environ.get("META_APP_ID", "").strip(),
    "META_LOGIN_CONFIG_ID": os.environ.get("META_LOGIN_CONFIG_ID", "").strip(),
    "IG_APP_SECRET": os.environ.get("IG_APP_SECRET", "").strip(),
}


def resolve_db_path() -> str:
    candidates = [
        os.environ.get("DATA_DIR", "").strip(),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"),
        "/tmp/igdm_data",
    ]
    for d in candidates:
        if not d:
            continue
        try:
            os.makedirs(d, exist_ok=True)
            test_file = os.path.join(d, ".write_test")
            with open(test_file, "w", encoding="utf-8") as f:
                f.write("ok")
            os.remove(test_file)
            return os.path.join(d, "igdm.db")
        except OSError:
            continue
    return ":memory:"


DB_PATH = resolve_db_path()
DB_LOCK = threading.Lock()


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with DB_LOCK:
        conn = get_db()
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                keyword TEXT NOT NULL,
                media_id TEXT NOT NULL,
                media_label TEXT NOT NULL DEFAULT '',
                media_thumb TEXT NOT NULL DEFAULT '',
                media_permalink TEXT NOT NULL DEFAULT '',
                dm_text TEXT NOT NULL,
                public_reply TEXT NOT NULL DEFAULT '',
                require_follow INTEGER NOT NULL DEFAULT 1,
                follow_prompt TEXT NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS processed_comments (
                comment_id TEXT PRIMARY KEY,
                processed_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS pending_unlocks (
                igsid TEXT NOT NULL,
                rule_id INTEGER NOT NULL,
                username TEXT NOT NULL DEFAULT '',
                unlocked INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (igsid, rule_id)
            );
            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                username TEXT,
                comment_text TEXT,
                media_id TEXT DEFAULT '',
                matched_keyword TEXT,
                status TEXT NOT NULL,
                detail TEXT
            );
            CREATE TABLE IF NOT EXISTS deletion_requests (
                code TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'COMPLETED',
                created_at TEXT NOT NULL
            );
        """)
        rule_cols = {row["name"] for row in conn.execute("PRAGMA table_info(rules)").fetchall()}
        if "media_label" not in rule_cols:
            conn.execute("ALTER TABLE rules ADD COLUMN media_label TEXT NOT NULL DEFAULT ''")
        if "media_thumb" not in rule_cols:
            conn.execute("ALTER TABLE rules ADD COLUMN media_thumb TEXT NOT NULL DEFAULT ''")
        if "media_permalink" not in rule_cols:
            conn.execute("ALTER TABLE rules ADD COLUMN media_permalink TEXT NOT NULL DEFAULT ''")
        if "require_follow" not in rule_cols:
            conn.execute("ALTER TABLE rules ADD COLUMN require_follow INTEGER NOT NULL DEFAULT 1")
        if "follow_prompt" not in rule_cols:
            conn.execute("ALTER TABLE rules ADD COLUMN follow_prompt TEXT NOT NULL DEFAULT ''")

        log_cols = {row["name"] for row in conn.execute("PRAGMA table_info(logs)").fetchall()}
        if "media_id" not in log_cols:
            conn.execute("ALTER TABLE logs ADD COLUMN media_id TEXT DEFAULT ''")

        conn.commit()
        conn.close()


def get_cfg(key: str) -> str:
    with DB_LOCK:
        conn = get_db()
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        conn.close()
    if row and row["value"].strip():
        return row["value"].strip()
    return ENV_DEFAULTS.get(key, "")


def set_cfg(updates: dict):
    allowed = {
        "IG_ACCESS_TOKEN",
        "IG_USER_ID",
        "IG_OWN_USERNAME",
        "WEBHOOK_VERIFY_TOKEN",
        "META_APP_SECRET",
        "IG_GRAPH_HOST",
        "IG_GRAPH_VERSION",
        "ADMIN_PIN",
        "IG_APP_ID",
        "IG_APP_SECRET",
        "IG_TOKEN_EXPIRES",
        "META_APP_ID",
        "META_LOGIN_CONFIG_ID",
        "IG_TOKEN_KIND",
    }
    with DB_LOCK:
        conn = get_db()
        for k, v in updates.items():
            if k not in allowed or v is None:
                continue
            val = str(v).strip()
            if k == "IG_OWN_USERNAME":
                val = val.lower().lstrip("@")
            if k == "IG_GRAPH_HOST":
                val = val.rstrip("/")
            if val == "":
                conn.execute("DELETE FROM settings WHERE key = ?", (k,))
            else:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, val),
                )
        conn.commit()
        conn.close()


def add_log(username: str, comment_text: str, media_id: str, matched_keyword: str, status: str, detail: str = ""):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    with DB_LOCK:
        conn = get_db()
        conn.execute(
            "INSERT INTO logs (created_at, username, comment_text, media_id, matched_keyword, status, detail) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (now, username, comment_text[:200], media_id[:80], matched_keyword, status, detail[:400]),
        )
        conn.execute("DELETE FROM logs WHERE id NOT IN (SELECT id FROM logs ORDER BY id DESC LIMIT 120)")
        conn.commit()
        conn.close()


def mark_processed(comment_id: str) -> bool:
    if not comment_id:
        return True
    now = datetime.now(timezone.utc).isoformat()
    with DB_LOCK:
        conn = get_db()
        try:
            conn.execute("INSERT INTO processed_comments (comment_id, processed_at) VALUES (?, ?)", (comment_id, now))
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False
        finally:
            conn.close()


def keyword_matches(comment_text: str, keyword_spec: str) -> str | None:
    text_low = (comment_text or "").strip().lower()
    if not text_low:
        return None
    parts = [p.strip().lower() for p in (keyword_spec or "").split(",") if p.strip()]
    for kw in parts:
        if re.fullmatch(r"[a-z0-9_]+", kw):
            if re.search(rf"(?<![a-z0-9_]){re.escape(kw)}(?![a-z0-9_])", text_low):
                return kw.upper()
        else:
            if kw in text_low:
                return kw.upper()
    return None


def find_matching_rule(comment_text: str, media_id: str):
    incoming_media = (media_id or "").strip()
    with DB_LOCK:
        conn = get_db()
        rows = conn.execute("SELECT * FROM rules WHERE enabled = 1 ORDER BY id DESC").fetchall()
        conn.close()

    specific_rules = []
    wildcard_rules = []
    for r in rows:
        t = (r["media_id"] or "").strip()
        if t == "*":
            wildcard_rules.append(r)
        elif t:
            specific_rules.append(r)

    if incoming_media:
        for r in specific_rules:
            id_set = {x.strip() for x in r["media_id"].split(",") if x.strip()}
            if incoming_media in id_set:
                hit = keyword_matches(comment_text, r["keyword"])
                if hit:
                    d = dict(r)
                    d["_matched_kw"] = hit
                    return d

    for r in wildcard_rules:
        hit = keyword_matches(comment_text, r["keyword"])
        if hit:
            d = dict(r)
            d["_matched_kw"] = hit
            return d

    return None


def call_meta_api(endpoint: str, payload: dict | None = None, method: str = "POST", host: str | None = None) -> tuple[bool, str]:
    token = get_cfg("IG_ACCESS_TOKEN")
    graph_host = host or get_cfg("IG_GRAPH_HOST") or "graph.facebook.com"
    graph_ver = get_cfg("IG_GRAPH_VERSION") or "v21.0"
    if not token:
        return False, "IG_ACCESS_TOKEN not configured"

    url = f"https://{graph_host}/{graph_ver}/{endpoint.lstrip('/')}"
    headers = {"Authorization": f"Bearer {token}"}
    data = None
    if method == "POST":
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload or {}).encode("utf-8")

    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return True, body
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        tag = "TOKEN_EXPIRED_OR_INVALID " if '"code":190' in err_body.replace(" ", "") else ""
        return False, f"{tag}HTTP {e.code}: {err_body}"
    except Exception as e:
        return False, str(e)


def send_ig_message(payload: dict) -> tuple[bool, str]:
    user_id = get_cfg("IG_USER_ID")
    if not user_id:
        return False, "IG_USER_ID not configured"
    ok, resp = call_meta_api(f"{user_id}/messages", payload, method="POST")
    if not ok:
        fb_ok, fb_resp = call_meta_api("me/messages", payload, method="POST")
        if fb_ok:
            return fb_ok, fb_resp
    return ok, resp


def check_user_follows_business(igsid: str) -> tuple[bool | None, str]:
    if not igsid:
        return None, "Missing IGSID"
    ok, body = call_meta_api(f"{igsid}?fields=username,is_user_follow_business", method="GET")
    if not ok:
        return None, body
    try:
        data = json.loads(body)
        if "is_user_follow_business" in data:
            return bool(data["is_user_follow_business"]), body
        return None, f"Field absent: {body}"
    except Exception as e:
        return None, str(e)


def caption_fingerprint(caption: str) -> str:
    clean = re.sub(r"\s+", " ", (caption or "").strip().lower())
    clean = re.sub(r"[^a-z0-9\u0900-\u097f ]+", "", clean).strip()
    return clean[:64]


def group_trial_public_reels(items: list[dict]) -> list[dict]:
    grouped = []
    by_fp: dict[str, dict] = {}
    for m in items:
        fp = caption_fingerprint(m.get("caption", ""))
        eng_score = int(m.get("like_count") or 0) * 10 + int(m.get("comments_count") or 0) * 20
        if fp and fp in by_fp:
            grp = by_fp[fp]
            if m["id"] not in grp["ids"]:
                grp["ids"].append(m["id"])
            if (eng_score > grp["_eng"]) or (eng_score == grp["_eng"] and m.get("thumb") and m["id"] > grp["_best_id"]):
                grp["_eng"] = eng_score
                grp["_best_id"] = m["id"]
                if m.get("thumb"):
                    grp["thumb"] = m["thumb"]
                if m.get("permalink"):
                    grp["permalink"] = m["permalink"]
                if m.get("timestamp"):
                    grp["timestamp"] = m["timestamp"]
            grp["like_count"] = max(grp["like_count"], int(m.get("like_count") or 0))
            grp["comments_count"] = max(grp["comments_count"], int(m.get("comments_count") or 0))
        else:
            entry = {
                "id": m["id"],
                "ids": [m["id"]],
                "caption": m["caption"],
                "media_type": m["media_type"],
                "permalink": m["permalink"],
                "thumb": m["thumb"],
                "timestamp": m["timestamp"],
                "like_count": int(m.get("like_count") or 0),
                "comments_count": int(m.get("comments_count") or 0),
                "_eng": eng_score,
                "_best_id": m["id"],
            }
            grouped.append(entry)
            if fp:
                by_fp[fp] = entry
    for g in grouped:
        g["id"] = ",".join(g["ids"])
        g["pair_count"] = len(g["ids"])
        g.pop("_eng", None)
        g.pop("_best_id", None)
    return grouped


def fetch_instagram_reels(limit: int = 30, group_pairs: bool = True) -> tuple[bool, list | str]:
    token = get_cfg("IG_ACCESS_TOKEN")
    user_id = get_cfg("IG_USER_ID")
    if not token:
        return False, "Set IG_ACCESS_TOKEN first in API Settings (or use Connect Instagram)."
    fields = urllib.parse.quote("id,caption,media_type,permalink,thumbnail_url,media_url,timestamp,like_count,comments_count")
    cfg_host = get_cfg("IG_GRAPH_HOST") or "graph.facebook.com"
    other_host = "graph.instagram.com" if cfg_host == "graph.facebook.com" else "graph.facebook.com"
    attempts, ok, body = [], False, ""
    for host in (cfg_host, other_host):
        for target in (["me", user_id] if user_id else ["me"]):
            a_ok, a_body = call_meta_api(f"{target}/media?fields={fields}&limit={limit}", method="GET", host=host)
            if a_ok:
                ok, body = True, a_body
                if host != cfg_host:
                    set_cfg({"IG_GRAPH_HOST": host})
                break
            attempts.append(f"{host}/{'me' if target == 'me' else 'ID'}: {a_body[:150]}")
        if ok:
            break
    if not ok:
        return False, (
            "Meta rejected the token on both hosts. Click 'Connect Instagram' in the Setup section to re-authorize. Details: "
            + " || ".join(attempts)
        )
    try:
        parsed = json.loads(body)
        items = []
        for m in parsed.get("data", []):
            cap = (m.get("caption") or "").strip().replace("\n", " ")
            items.append({
                "id": str(m.get("id") or ""),
                "ids": [str(m.get("id") or "")],
                "pair_count": 1,
                "caption": cap[:95] + ("..." if len(cap) > 95 else ""),
                "media_type": m.get("media_type") or "MEDIA",
                "permalink": m.get("permalink") or "",
                "thumb": m.get("thumbnail_url") or m.get("media_url") or "",
                "timestamp": (m.get("timestamp") or "")[:10],
                "like_count": int(m.get("like_count") or 0),
                "comments_count": int(m.get("comments_count") or 0),
            })
        if group_pairs:
            items = group_trial_public_reels(items)
        return True, items
    except Exception as e:
        return False, f"Parse error: {e}"


def build_follow_gate_text(rule: dict, with_button: bool = True) -> str:
    custom = (rule.get("follow_prompt") or "").strip()
    if custom:
        return custom
    own = get_cfg("IG_OWN_USERNAME") or "srking5306"
    if with_button:
        return f"Hey! Link unlock karne ke liye pehle @{own} ko Follow karo, phir neeche 'I'm Following' button tap karo (ya DONE reply karo)."
    return f"Hey! Link unlock karne ke liye pehle @{own} ko Follow karo, phir is chat mein DONE likh ke bhejo."


def save_pending_unlock(igsid: str, rule_id: int, username: str = ""):
    if not igsid:
        return
    now = datetime.now(timezone.utc).isoformat()
    with DB_LOCK:
        conn = get_db()
        conn.execute(
            """INSERT INTO pending_unlocks (igsid, rule_id, username, unlocked, updated_at)
               VALUES (?, ?, ?, 0, ?)
               ON CONFLICT(igsid, rule_id) DO UPDATE SET unlocked = 0, username = excluded.username, updated_at = excluded.updated_at""",
            (igsid, rule_id, username, now),
        )
        conn.commit()
        conn.close()


def handle_comment_event(comment_id: str, username: str, comment_text: str, media_id: str, dry_run: bool = False, from_id: str = "") -> dict:
    own_user = get_cfg("IG_OWN_USERNAME")
    uname = (username or "").strip().lower().lstrip("@")
    if uname and own_user and uname == own_user and not dry_run:
        return {"status": "SKIPPED", "detail": "Ignored own account comment"}

    if not dry_run and not mark_processed(comment_id):
        return {"status": "SKIPPED", "detail": "Duplicate comment_id ignored"}

    rule = find_matching_rule(comment_text, media_id)
    if not rule:
        add_log(username or "unknown", comment_text, media_id, "-", "NO_MATCH", f"No rule matched for Reel {media_id or 'unknown'}")
        return {"status": "NO_MATCH", "detail": f"No active rule matched for Reel {media_id or 'unknown'}"}

    matched_kw = rule.get("_matched_kw") or rule["keyword"]
    req_follow = bool(rule.get("require_follow"))

    if dry_run:
        mode = "FOLLOW_GATE -> VERIFY -> DM" if req_follow else "DIRECT_DM"
        preview = build_follow_gate_text(rule) if req_follow else rule["dm_text"]
        add_log(username or "test_user", comment_text, media_id, matched_kw, "SIMULATED", f"[{mode}] Reel {media_id} -> {preview[:160]}")
        return {
            "status": "SIMULATED",
            "mode": mode,
            "rule_id": rule["id"],
            "matched_keyword": matched_kw,
            "rule_media_id": rule["media_id"],
            "step1_dm": preview,
            "final_dm": rule["dm_text"],
            "public_reply": rule["public_reply"],
        }

    if not get_cfg("IG_ACCESS_TOKEN") or not get_cfg("IG_USER_ID"):
        add_log(username or "unknown", comment_text, media_id, matched_kw, "CONFIG_MISSING", "Set IG_ACCESS_TOKEN and IG_USER_ID")
        return {"status": "CONFIG_MISSING", "detail": "Set IG_ACCESS_TOKEN and IG_USER_ID"}

    if req_follow:
        gate_text = build_follow_gate_text(rule)
        btn_payload = {
            "recipient": {"comment_id": comment_id},
            "message": {
                "attachment": {
                    "type": "template",
                    "payload": {
                        "template_type": "button",
                        "text": gate_text,
                        "buttons": [
                            {
                                "type": "postback",
                                "title": "I'm Following",
                                "payload": f"VERIFY_FOLLOW:{rule['id']}",
                            }
                        ],
                    },
                }
            },
        }
        dm_ok, dm_resp = send_ig_message(btn_payload)
        if not dm_ok:
            dm_ok, dm_resp = send_ig_message({
                "recipient": {"comment_id": comment_id},
                "message": {"text": build_follow_gate_text(rule, with_button=False)},
            })
        if dm_ok:
            try:
                parsed = json.loads(dm_resp)
                for sid in {str(parsed.get("recipient_id") or ""), str(from_id or "")}:
                    if sid:
                        save_pending_unlock(sid, int(rule["id"]), username or "")
            except Exception:
                pass
        status = "FOLLOW_GATE_SENT" if dm_ok else "DM_ERROR"
    else:
        dm_ok, dm_resp = send_ig_message({
            "recipient": {"comment_id": comment_id},
            "message": {"text": rule["dm_text"]},
        })
        status = "DM_SENT" if dm_ok else "DM_ERROR"

    pub_detail = ""
    if rule["public_reply"].strip():
        pub_ok, pub_resp = call_meta_api(
            f"{comment_id}/replies",
            {"message": rule["public_reply"].strip()},
            method="POST",
        )
        pub_detail = f" | PublicReply={'OK' if pub_ok else pub_resp[:120]}"

    add_log(username or "unknown", comment_text, media_id, matched_kw, status, dm_resp[:220] + pub_detail)
    return {"status": status, "matched_keyword": matched_kw, "detail": dm_resp + pub_detail}


def handle_follow_verify_event(igsid: str, rule_id: int | None = None, trigger_text: str = "", dry_run_follows: bool | None = None) -> dict:
    if not igsid:
        return {"status": "SKIPPED", "detail": "No sender IGSID"}

    with DB_LOCK:
        conn = get_db()
        if rule_id is None:
            row = conn.execute(
                "SELECT rule_id, username, unlocked FROM pending_unlocks WHERE igsid = ? AND unlocked = 0 ORDER BY updated_at DESC LIMIT 1",
                (igsid,),
            ).fetchone()
            if not row:
                conn.close()
                return {"status": "NO_PENDING", "detail": "No pending follow-unlock for this user"}
            rule_id = int(row["rule_id"])
            uname = row["username"] or igsid
        else:
            p = conn.execute("SELECT username, unlocked FROM pending_unlocks WHERE igsid = ? AND rule_id = ?", (igsid, rule_id)).fetchone()
            if p and p["unlocked"] == 1 and dry_run_follows is None:
                conn.close()
                return {"status": "ALREADY_UNLOCKED", "detail": "Already unlocked once"}
            uname = (p["username"] if p else "") or igsid

        rule_row = conn.execute("SELECT * FROM rules WHERE id = ?", (rule_id,)).fetchone()
        conn.close()

    if not rule_row:
        return {"status": "NO_RULE", "detail": f"Rule #{rule_id} not found"}
    rule = dict(rule_row)

    if dry_run_follows is not None:
        follows, check_detail = dry_run_follows, "Simulated follow check"
    else:
        follows, check_detail = check_user_follows_business(igsid)

    if follows is True:
        if dry_run_follows is not None:
            status = "SIMULATED_UNLOCKED"
            add_log(uname, trigger_text or "I'm Following", rule["media_id"], rule["keyword"], status, f"Follow verified -> {rule['dm_text'][:140]}")
            return {"status": status, "unlocked": True, "dm_text": rule["dm_text"]}

        ok, resp = send_ig_message({
            "recipient": {"id": igsid},
            "message": {"text": rule["dm_text"]},
        })
        if ok:
            with DB_LOCK:
                conn = get_db()
                conn.execute(
                    "INSERT INTO pending_unlocks (igsid, rule_id, username, unlocked, updated_at) VALUES (?, ?, ?, 1, ?) ON CONFLICT(igsid, rule_id) DO UPDATE SET unlocked = 1, updated_at = excluded.updated_at",
                    (igsid, rule_id, uname, datetime.now(timezone.utc).isoformat()),
                )
                conn.commit()
                conn.close()
        status = "DM_UNLOCKED" if ok else "DM_ERROR"
        add_log(uname, trigger_text or "I'm Following", rule["media_id"], rule["keyword"], status, f"Follow verified | {resp[:160]}")
        return {"status": status, "unlocked": ok, "detail": resp}

    own = get_cfg("IG_OWN_USERNAME") or "srking5306"
    if follows is None:
        nf_status = "VERIFY_ERROR"
        retry_text = f"Follow status abhi check nahi ho paya. Pehle @{own} ko follow karo, phir thodi der baad DONE likh ke bhejo."
    else:
        nf_status = "NOT_FOLLOWING"
        retry_text = f"Abhi @{own} follow nahi hua dikh raha hai! Pehle Follow button dabao, phir neeche dobara tap karo."
    if dry_run_follows is not None:
        add_log(uname, trigger_text or "I'm Following", rule["media_id"], rule["keyword"], "SIMULATED_NOT_FOLLOWING", retry_text)
        return {"status": "SIMULATED_NOT_FOLLOWING", "unlocked": False, "reply": retry_text}

    ok, resp = send_ig_message({
        "recipient": {"id": igsid},
        "message": {
            "attachment": {
                "type": "template",
                "payload": {
                    "template_type": "button",
                    "text": retry_text,
                    "buttons": [
                        {
                            "type": "postback",
                            "title": "I'm Following",
                            "payload": f"VERIFY_FOLLOW:{rule_id}",
                        }
                    ],
                },
            }
        },
    })
    if not ok:
        ok, resp = send_ig_message({"recipient": {"id": igsid}, "message": {"text": retry_text}})
    add_log(uname, trigger_text or "I'm Following", rule["media_id"], rule["keyword"], nf_status, f"{check_detail[:90]} | {resp[:150]}")
    return {"status": nf_status, "unlocked": False, "detail": resp}


def _safe_int(val, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def verify_meta_signature(raw_body: bytes, sig_header: str) -> bool:
    secrets_list = [x for x in (get_cfg("META_APP_SECRET"), get_cfg("IG_APP_SECRET")) if x]
    if not secrets_list:
        return os.environ.get("ALLOW_UNSIGNED_DEV", "").strip() == "1"
    if not sig_header or not sig_header.startswith("sha256="):
        return False
    for sec in secrets_list:
        expected = "sha256=" + hmac.new(sec.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected, sig_header.strip()):
            return True
    return False


def parse_signed_request(signed_request: str) -> tuple[bool, dict | str]:
    """Parses and verifies Meta's base64url signed_request (used for Data Deletion & Deauthorize callbacks)."""
    if not signed_request or "." not in signed_request:
        return False, "Missing or malformed signed_request"
    encoded_sig, payload_b64 = signed_request.split(".", 1)

    def _b64url_decode(s: str) -> bytes:
        s = s.replace("-", "+").replace("_", "/")
        pad = (-len(s)) % 4
        return base64.b64decode(s + ("=" * pad))

    try:
        sig = _b64url_decode(encoded_sig)
        data = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as e:
        return False, f"Decode error: {e}"

    if not isinstance(data, dict):
        return False, "signed_request payload must be a JSON object"
    alg = str(data.get("algorithm") or "HMAC-SHA256").upper()
    if alg != "HMAC-SHA256":
        return False, f"Unsupported signed_request algorithm: {alg}"

    secrets_list = [x for x in (get_cfg("META_APP_SECRET"), get_cfg("IG_APP_SECRET")) if x]
    if not secrets_list:
        if os.environ.get("ALLOW_UNSIGNED_DEV", "").strip() == "1":
            return True, data
        return False, "META_APP_SECRET not configured"

    for sec in secrets_list:
        expected = hmac.new(sec.encode("utf-8"), payload_b64.encode("utf-8"), hashlib.sha256).digest()
        if hmac.compare_digest(sig, expected):
            return True, data
    return False, "Invalid signed_request signature" 


# ================= Instagram / Facebook OAuth =================
OAUTH_STATES: dict[str, float] = {}
OAUTH_LOCK = threading.Lock()
AUTH_FAILS: dict[str, list[float]] = {}
AUTH_LOCK = threading.Lock()
FB_VER = os.environ.get("IG_GRAPH_VERSION", "v27.0").strip() or "v27.0"


def issue_oauth_state() -> str:
    now = time.time()
    st = secrets.token_urlsafe(16)
    with OAUTH_LOCK:
        cutoff = now - 600
        for k in [k for k, v in OAUTH_STATES.items() if v < cutoff]:
            OAUTH_STATES.pop(k, None)
        if len(OAUTH_STATES) >= 200:
            oldest = sorted(OAUTH_STATES.items(), key=lambda x: x[1])[:50]
            for k, _ in oldest:
                OAUTH_STATES.pop(k, None)
        OAUTH_STATES[st] = now
    return st


def consume_oauth_state(st: str) -> float:
    with OAUTH_LOCK:
        return OAUTH_STATES.pop(st, 0.0)


def public_base(handler) -> str:
    env = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
    if env and re.fullmatch(r"https?://[a-zA-Z0-9.-]+(?::\d{1,5})?", env):
        return env
    raw_host = (handler.headers.get("X-Forwarded-Host") or handler.headers.get("Host") or "localhost").split(",")[0].strip()
    host = raw_host if re.fullmatch(r"[a-zA-Z0-9.-]+(?::\d{1,5})?", raw_host) else "localhost"
    raw_proto = (handler.headers.get("X-Forwarded-Proto") or ("http" if host.startswith(("localhost", "127.")) else "https")).split(",")[0].strip().lower()
    proto = raw_proto if raw_proto in ("http", "https") else "https"
    return f"{proto}://{host}"


def http_json(url: str, data: bytes | None = None, method: str = "GET"):
    req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return True, json.loads(resp.read().decode("utf-8", errors="replace") or "{}")
    except urllib.error.HTTPError as e:
        return False, e.read().decode("utf-8", errors="replace")[:300]
    except Exception as e:
        return False, str(e)[:300]


def derive_app_id() -> str:
    tok = get_cfg("IG_ACCESS_TOKEN")
    if not tok:
        return ""
    ok, r = http_json(f"https://graph.facebook.com/{FB_VER}/app?" + urllib.parse.urlencode({"access_token": tok}))
    if ok and isinstance(r, dict) and r.get("id"):
        set_cfg({"META_APP_ID": str(r["id"])})
        return str(r["id"])
    return ""


def complete_oauth(code: str, redirect_uri: str) -> tuple[bool, str]:
    """Exchange Unified Login code and attach one shared Instagram professional account."""
    app_id = get_cfg("META_APP_ID")
    secret = get_cfg("META_APP_SECRET")
    config_id = get_cfg("META_LOGIN_CONFIG_ID")
    if not app_id or not secret or not config_id:
        return False, "Unified Login setup incomplete: META_APP_ID, META_APP_SECRET and META_LOGIN_CONFIG_ID are required."

    q = urllib.parse.urlencode({
        "client_id": app_id,
        "redirect_uri": redirect_uri,
        "client_secret": secret,
        "code": code,
    })
    ok, token_data = http_json(f"https://graph.facebook.com/{FB_VER}/oauth/access_token?" + q)
    if not ok or not isinstance(token_data, dict) or not token_data.get("access_token"):
        return False, f"Unified Login code exchange failed: {token_data}"

    system_user_token = str(token_data["access_token"])
    # Unified Login returns a Business Integration System User token. It is not
    # a Facebook user token and must not be exchanged through fb_exchange_token.
    ok, accounts = http_json(
        f"https://graph.facebook.com/{FB_VER}/me/assigned_instagram_accounts?"
        + urllib.parse.urlencode({"fields": "id,username", "limit": "100", "access_token": system_user_token})
    )
    if not ok or not isinstance(accounts, dict):
        return False, f"Could not list Instagram assets shared by Unified Login: {accounts}"

    assigned = list(accounts.get("data") or [])
    paging = accounts.get("paging") or {}
    next_url = paging.get("next")
    page_count = 0
    while next_url and page_count < 10:
        page_count += 1
        page_ok, page_data = http_json(str(next_url))
        if not page_ok or not isinstance(page_data, dict):
            break
        assigned.extend(page_data.get("data") or [])
        next_url = (page_data.get("paging") or {}).get("next")

    accounts_by_id = {
        str(item.get("id")): item for item in assigned
        if isinstance(item, dict) and item.get("id")
    }
    if not accounts_by_id:
        return False, (
            "Unified Login completed, but no Instagram account was shared with this configuration. "
            "Check that the configuration includes the correct Instagram professional account as an asset "
            "and grants instagram_basic, instagram_manage_comments and instagram_manage_messages."
        )

    current_id = get_cfg("IG_USER_ID")
    ig = accounts_by_id.get(current_id) or next(iter(accounts_by_id.values()))
    ig_id = str(ig.get("id") or "")
    if not ig_id:
        return False, "Meta returned an Instagram asset without an ID."

    # Save token/account only after account discovery succeeds.
    set_cfg({
        "IG_ACCESS_TOKEN": system_user_token,
        "IG_USER_ID": ig_id,
        "IG_GRAPH_HOST": "graph.facebook.com",
        "IG_TOKEN_KIND": "system_user",
        "IG_TOKEN_EXPIRES": "",
        "IG_OWN_USERNAME": str(ig.get("username") or get_cfg("IG_OWN_USERNAME")),
    })

    # Unified Login subscribes the Instagram account directly; there is no
    # Page access token or /me/accounts lookup in this flow.
    sub_ok, sub = call_meta_api(
        f"{ig_id}/subscribed_apps?subscribed_fields=comments,messages",
        {},
        method="POST",
    )
    if not sub_ok:
        add_log("system", "", "", "-", "CONNECTED_SUBSCRIBE_FAILED", str(sub)[:300])
        return True, "@" + str(ig.get("username") or ig_id) + " (account connected; webhook subscription needs attention)"

    others = ", ".join("@" + str(x.get("username") or x.get("id")) for x in accounts_by_id.values() if str(x.get("id")) != ig_id)
    add_log(
        "system", "", "", "-", "CONNECTED",
        f"@{ig.get('username') or ig_id} via Unified Login system-user token | IG webhook subscribe: ok"
        + (f" | other shared accounts: {others}" if others else ""),
    )
    return True, "@" + str(ig.get("username") or ig_id)


def token_refresher():
    while True:
        time.sleep(6 * 3600)
        try:
            exp = int(get_cfg("IG_TOKEN_EXPIRES") or 0)
            tok = get_cfg("IG_ACCESS_TOKEN")
            if tok and exp and exp - time.time() < 15 * 86400 and get_cfg("IG_GRAPH_HOST") == "graph.instagram.com":
                ok, r = http_json(
                    "https://graph.instagram.com/refresh_access_token?"
                    + urllib.parse.urlencode({"grant_type": "ig_refresh_token", "access_token": tok})
                )
                if ok and isinstance(r, dict) and r.get("access_token"):
                    set_cfg({
                        "IG_ACCESS_TOKEN": r["access_token"],
                        "IG_TOKEN_EXPIRES": str(int(time.time()) + int(r.get("expires_in") or 5184000)),
                    })
                    add_log("system", "", "", "-", "TOKEN_REFRESHED", "Auto-refreshed for 60 more days")
                else:
                    add_log("system", "", "", "-", "TOKEN_REFRESH_FAILED", str(r)[:200])
        except Exception as e:
            add_log("system", "", "", "-", "TOKEN_REFRESH_FAILED", repr(e)[:200])


# ================= Static Assets & Legal / Meta Compliance Pages =================
MANIFEST = json.dumps({
    "name": "SR KING IG DM",
    "short_name": "SR KING",
    "start_url": "/",
    "display": "browser",
    "background_color": "#09090b",
    "theme_color": "#09090b",
    "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"}],
})

ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">'
    '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
    '<stop offset="0" stop-color="#e1306c"/><stop offset="1" stop-color="#f97316"/>'
    '</linearGradient></defs>'
    '<rect width="512" height="512" rx="112" fill="#09090b"/>'
    '<rect x="44" y="44" width="424" height="424" rx="92" fill="url(#g)"/>'
    '<text x="256" y="324" font-size="196" font-family="system-ui,sans-serif" font-weight="800" text-anchor="middle" fill="#fff">SR</text>'
    '</svg>'
)


def render_legal_page(title: str, subtitle: str, body_html: str) -> str:
    safe_title = html.escape(title)
    safe_sub = html.escape(subtitle)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title} — SR KING IG Automation</title>
  <link rel="icon" href="/icon.svg" type="image/svg+xml" />
  <style>
    :root {{ --bg:#09090b; --card:#111115; --border:rgba(255,255,255,.1); --ink:#f4f4f5; --muted:#a1a1aa; --accent:#e1306c; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; background:var(--bg); color:var(--ink); font-family:Inter,-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif; line-height:1.65; }}
    .wrap {{ max-width:780px; margin:0 auto; padding:32px 20px 64px; }}
    .top {{ display:flex; align-items:center; justify-content:space-between; gap:12px; margin-bottom:24px; padding-bottom:16px; border-bottom:1px solid var(--border); }}
    .brand {{ font-weight:800; letter-spacing:.02em; color:var(--ink); text-decoration:none; display:inline-flex; align-items:center; gap:10px; }}
    .badge {{ width:30px; height:30px; border-radius:8px; background:linear-gradient(135deg,#e1306c,#f97316); display:inline-flex; align-items:center; justify-content:center; font-size:.82rem; font-weight:800; color:#fff; }}
    .card {{ background:var(--card); border:1px solid var(--border); border-radius:16px; padding:28px; }}
    h1 {{ margin:0 0 6px; font-size:1.6rem; letter-spacing:-.02em; }}
    h2 {{ margin:24px 0 8px; font-size:1.08rem; color:#fff; }}
    p, li {{ color:var(--muted); font-size:.95rem; }}
    ul {{ padding-left:20px; }}
    a {{ color:#fb7185; }}
    .sub {{ color:var(--muted); font-size:.86rem; margin-bottom:20px; }}
    code {{ background:rgba(255,255,255,.07); padding:2px 6px; border-radius:6px; color:#f4f4f5; font-size:.85rem; }}
    .foot {{ margin-top:24px; display:flex; flex-wrap:wrap; gap:16px; font-size:.84rem; color:var(--muted); }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="top">
      <a class="brand" href="/"><span class="badge">SR</span> SR KING IG Automation</a>
      <a href="/" style="font-size:.86rem;text-decoration:none;">Back to Dashboard &rarr;</a>
    </div>
    <main class="card">
      <h1>{safe_title}</h1>
      <div class="sub">{safe_sub}</div>
      {body_html}
    </main>
    <footer class="foot">
      <a href="/privacy">Privacy Policy</a>
      <a href="/terms">Terms of Service</a>
      <a href="/data-deletion">Data Deletion</a>
      <a href="/">Dashboard</a>
    </footer>
  </div>
</body>
</html>"""


def render_callback_page(delay: int, icon: str, title: str, msg: str, ok: bool) -> str:
    accent = "#10b981" if ok else "#f43f5e"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta http-equiv="refresh" content="{int(delay)};url=/" />
  <title>{html.escape(title)} — SR KING IG DM</title>
  <style>
    body {{ margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center; background:#09090b; color:#f4f4f5; font-family:Inter,-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif; padding:24px; }}
    .box {{ max-width:440px; width:100%; background:#111115; border:1px solid rgba(255,255,255,.1); border-radius:16px; padding:28px; text-align:center; }}
    .ic {{ font-size:2.5rem; line-height:1; margin-bottom:12px; }}
    h2 {{ margin:0 0 8px; font-size:1.25rem; color:{accent}; }}
    p {{ margin:0 0 18px; color:#a1a1aa; font-size:.92rem; word-break:break-word; }}
    a {{ display:inline-block; padding:10px 18px; border-radius:10px; background:linear-gradient(135deg,#e1306c,#f97316); color:#fff; text-decoration:none; font-weight:600; font-size:.9rem; }}
  </style>
</head>
<body>
  <div class="box">
    <div class="ic">{html.escape(icon)}</div>
    <h2>{html.escape(title)}</h2>
    <p>{html.escape(msg)}</p>
    <a href="/">Open Dashboard</a>
  </div>
</body>
</html>"""


PRIVACY_BODY = """
<p>SR KING IG Automation (<code>ig.srkings.in</code>) is a self-hosted creator tool that automates Instagram Reel comment replies and Direct Messages (DMs) using the official Meta Graph API.</p>
<h2>1. Information We Access</h2>
<ul>
  <li><strong>Connected Creator Account:</strong> Your Instagram Business/Creator Account ID, username, Unified Login system-user token, and Reel metadata (ID, caption, thumbnail, permalink) so you can attach auto-DM rules to specific Reels.</li>
  <li><strong>Webhook Interaction Events:</strong> Public Reel comments matching your configured keywords and follow-verification postbacks/DM replies sent by viewers who interact with your Reels.</li>
</ul>
<h2>2. How We Use Information</h2>
<ul>
  <li>To deliver the automated DM or public comment reply you configured for a specific Reel.</li>
  <li>To verify follower status (<code>is_user_follow_business</code>) when Follow-to-Unlock is enabled on a rule.</li>
  <li>To display recent automation activity logs (last 120 events) inside your PIN-protected dashboard.</li>
</ul>
<h2>3. Data Storage &amp; Sharing</h2>
<p>All rules, tokens, and recent logs are stored strictly in your own self-hosted SQLite database. We never sell, rent, or share user data with third-party advertisers or data brokers.</p>
<h2>4. Data Retention &amp; Deletion</h2>
<p>Logs automatically rotate to keep only the most recent 120 events. You can disconnect your account at any time from your Facebook Business Integrations settings or request immediate deletion on our <a href="/data-deletion">Data Deletion page</a>.</p>
<h2>5. Contact</h2>
<p>For privacy inquiries, contact the site administrator via <code>srkings.in</code>.</p>
"""

TERMS_BODY = """
<p>By using SR KING IG Automation (<code>ig.srkings.in</code>), you agree to the following terms:</p>
<h2>1. Authorized Use</h2>
<p>This service is intended solely for Instagram Business and Creator accounts that you own or are explicitly authorized to manage. All messaging and comment actions must comply with Meta Platform Terms and Instagram Community Guidelines.</p>
<h2>2. User Responsibility</h2>
<p>You are responsible for keeping your Admin PIN, Meta App Secret, and access tokens confidential, and for ensuring that automated replies do not constitute spam or unauthorized solicitation.</p>
<h2>3. Service Availability</h2>
<p>Automation delivery depends on Meta Graph API uptime, webhook delivery, and valid account permissions. The tool is provided "as is" without warranty of uninterrupted availability.</p>
<h2>4. Account Revocation</h2>
<p>You may revoke access at any time through Facebook Settings &rarr; Business Integrations, which triggers our deauthorization endpoint and stops further API calls.</p>
"""


# ================= Responsive Web App Dashboard (v8) =================
DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="theme-color" content="#09090b" />
  <link rel="manifest" href="/manifest.json" />
  <link rel="icon" href="/icon.svg" type="image/svg+xml" />
  <title>SR KING | IG Comment-to-DM v8</title>
  <style>
    :root {
      --bg: #09090b;
      --surface: #111115;
      --surface-2: #18181f;
      --border: rgba(255, 255, 255, 0.09);
      --border-strong: rgba(255, 255, 255, 0.16);
      --ink: #f4f4f5;
      --muted: #a1a1aa;
      --accent: #e1306c;
      --accent-2: #f97316;
      --grad: linear-gradient(135deg, #e1306c 0%, #f97316 100%);
      --green: #10b981;
      --amber: #f59e0b;
      --red: #f43f5e;
      --radius: 14px;
    }

    *, *::before, *::after { box-sizing: border-box; }
    html { scroll-behavior: smooth; background: var(--bg); color: var(--ink); }
    body {
      margin: 0;
      min-height: 100vh;
      background: var(--bg);
      color: var(--ink);
      font-family: Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      line-height: 1.5;
      -webkit-font-smoothing: antialiased;
    }

    /* Clean Sticky Top Bar (Website Style - Never Jumps With Keyboard) */
    .topbar {
      position: sticky;
      top: 0;
      z-index: 40;
      background: rgba(9, 9, 11, 0.94);
      border-bottom: 1px solid var(--border);
    }
    .topbar-inner {
      max-width: 1120px;
      margin: 0 auto;
      padding: 12px 18px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 10px;
      text-decoration: none;
      color: var(--ink);
    }
    .brand-mark {
      width: 34px;
      height: 34px;
      border-radius: 10px;
      background: var(--grad);
      display: grid;
      place-items: center;
      font-weight: 800;
      font-size: 0.9rem;
      color: #fff;
      flex-shrink: 0;
    }
    .brand-text strong { display: block; font-size: 0.96rem; letter-spacing: -0.01em; line-height: 1.2; }
    .brand-text span { font-size: 0.72rem; color: var(--muted); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }

    .topnav {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
    }
    .topnav a {
      color: var(--muted);
      text-decoration: none;
      font-size: 0.84rem;
      font-weight: 500;
      padding: 6px 11px;
      border-radius: 8px;
      transition: color 0.15s, background-color 0.15s;
    }
    .topnav a:hover { color: var(--ink); background: rgba(255, 255, 255, 0.06); }

    .topbar-right { display: flex; align-items: center; gap: 8px; }

    .live-pill {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 5px 10px;
      border-radius: 999px;
      font: 700 0.72rem ui-monospace, monospace;
      letter-spacing: 0.06em;
      border: 1px solid rgba(16, 185, 129, 0.4);
      background: rgba(16, 185, 129, 0.1);
      color: var(--green);
    }
    .live-pill i { width: 7px; height: 7px; border-radius: 50%; background: var(--green); }
    .live-pill.off {
      border-color: rgba(244, 63, 94, 0.4);
      background: rgba(244, 63, 94, 0.1);
      color: var(--red);
    }
    .live-pill.off i { background: var(--red); }

    /* Main Container */
    .container {
      max-width: 1120px;
      margin: 0 auto;
      padding: 24px 18px 64px;
    }

    /* Cards & Sections */
    .card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 22px;
      margin-bottom: 20px;
      scroll-margin-top: 76px;
    }
    .card-head {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
      margin-bottom: 16px;
    }
    .kicker {
      font: 700 0.72rem ui-monospace, SFMono-Regular, Menlo, monospace;
      letter-spacing: 0.09em;
      text-transform: uppercase;
      color: var(--amber);
      margin-bottom: 4px;
    }
    h1, h2, h3 { margin: 0; letter-spacing: -0.02em; }
    .card-title { font-size: 1.15rem; font-weight: 700; color: var(--ink); }
    .muted { color: var(--muted); font-size: 0.87rem; }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.81rem; word-break: break-all; }

    /* KPI Strip */
    .kpi-grid {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 12px;
      margin-bottom: 20px;
    }
    .kpi {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 16px 18px;
    }
    .kpi-label { font-size: 0.75rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.06em; font-family: ui-monospace, monospace; }
    .kpi-val { font-size: 1.45rem; font-weight: 800; margin-top: 4px; font-variant-numeric: tabular-nums; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .kpi-sub { font-size: 0.78rem; color: var(--muted); margin-top: 2px; }

    /* Forms & Buttons */
    .grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
    label {
      display: block;
      font-size: 0.74rem;
      font-family: ui-monospace, monospace;
      color: var(--muted);
      text-transform: uppercase;
      letter-spacing: 0.05em;
      margin-bottom: 6px;
    }
    input, textarea, select {
      width: 100%;
      color: var(--ink);
      background: #0b0b0f;
      border: 1px solid var(--border-strong);
      border-radius: 10px;
      padding: 10px 12px;
      font: inherit;
      font-size: 0.92rem;
      outline: none;
      transition: border-color 0.15s;
    }
    input:focus, textarea:focus, select:focus { border-color: var(--accent); }
    textarea { min-height: 88px; resize: vertical; }
    select option { background: #111115; color: var(--ink); }

    button {
      cursor: pointer;
      font: 600 0.86rem inherit;
      font-family: inherit;
      color: #fff;
      background: var(--grad);
      border: 0;
      border-radius: 10px;
      padding: 10px 16px;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      transition: opacity 0.15s, transform 0.12s;
    }
    button:hover { opacity: 0.92; }
    button:active { transform: translateY(1px); }
    button:disabled { opacity: 0.5; cursor: not-allowed; }
    button.outline {
      background: var(--surface-2);
      color: var(--ink);
      border: 1px solid var(--border-strong);
    }
    button.outline:hover { background: #22222c; opacity: 1; }
    button.sm { padding: 6px 12px; font-size: 0.78rem; border-radius: 8px; }
    button.danger {
      background: rgba(244, 63, 94, 0.12);
      color: var(--red);
      border: 1px solid rgba(244, 63, 94, 0.35);
    }
    button.danger:hover { background: rgba(244, 63, 94, 0.2); opacity: 1; }

    .row-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .check-row { display: flex; align-items: center; gap: 9px; margin-top: 12px; }
    .check-row input[type="checkbox"] { width: 16px; height: 16px; accent-color: var(--accent); margin: 0; flex-shrink: 0; }
    .check-row label { margin: 0; text-transform: none; font-family: inherit; font-size: 0.88rem; color: var(--ink); cursor: pointer; }

    /* Pills & Badges */
    .status-row { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }
    .pill {
      display: inline-flex;
      align-items: center;
      padding: 4px 10px;
      border-radius: 999px;
      font: 600 0.73rem ui-monospace, monospace;
      border: 1px solid var(--border-strong);
      background: var(--surface-2);
      color: var(--muted);
    }
    .pill.ok { border-color: rgba(16, 185, 129, 0.4); background: rgba(16, 185, 129, 0.1); color: var(--green); }
    .pill.warn { border-color: rgba(244, 63, 94, 0.4); background: rgba(244, 63, 94, 0.1); color: var(--red); }
    .pill.amber { border-color: rgba(245, 158, 11, 0.4); background: rgba(245, 158, 11, 0.1); color: var(--amber); }

    /* Connect Banner */
    .connect-banner {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
      flex-wrap: wrap;
      padding: 18px 20px;
      border-radius: 12px;
      border: 1px solid rgba(225, 48, 108, 0.35);
      background: linear-gradient(135deg, rgba(225, 48, 108, 0.12), rgba(249, 115, 22, 0.06));
      margin-bottom: 16px;
    }
    .connect-banner h3 { font-size: 1.08rem; margin-bottom: 3px; }

    /* Meta URLs Table */
    .url-list {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 10px;
      margin-top: 12px;
    }
    .url-row {
      display: flex;
      min-width: 0;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding: 10px 12px;
      border-radius: 10px;
      background: #0b0b0f;
      border: 1px solid var(--border);
    }
    .url-row-info { min-width: 0; }
    .url-row-label { font-size: 0.7rem; color: var(--amber); font-family: ui-monospace, monospace; text-transform: uppercase; letter-spacing: 0.05em; }
    .url-row-val { font-size: 0.8rem; font-family: ui-monospace, monospace; color: var(--ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

    /* Reel Picker Grid */
    .reel-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
      gap: 14px;
      margin-top: 14px;
    }
    .reel-card {
      cursor: pointer;
      padding: 10px;
      border-radius: 12px;
      border: 1px solid var(--border);
      background: #0c0c10;
      transition: border-color 0.15s, background-color 0.15s;
    }
    .reel-card:hover { border-color: var(--border-strong); background: var(--surface-2); }
    .reel-card.selected { border-color: var(--accent); background: rgba(225, 48, 108, 0.1); box-shadow: 0 0 0 1px var(--accent); }
    .reel-thumb {
      display: block;
      width: 100%;
      aspect-ratio: 9 / 14;
      object-fit: cover;
      border-radius: 8px;
      background: #18181f;
      margin-bottom: 8px;
    }
    .reel-cap { font-size: 0.8rem; line-height: 1.35; color: var(--ink); display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
    .reel-meta { font: 0.7rem ui-monospace, monospace; color: var(--muted); margin-top: 4px; word-break: break-all; }
    .reel-link { display: inline-block; margin-top: 4px; color: #fb7185; font-size: 0.75rem; text-decoration: none; }
    .reel-link:hover { text-decoration: underline; }

    .selected-banner {
      margin-top: 14px;
      padding: 12px 14px;
      border-radius: 10px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
      border: 1px solid rgba(225, 48, 108, 0.45);
      background: rgba(225, 48, 108, 0.08);
    }

    /* Rules & Logs */
    .rule-item, .log-item {
      padding: 14px 16px;
      margin-top: 10px;
      border-radius: 12px;
      border: 1px solid var(--border);
      background: #0c0c10;
    }
    .rule-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
    .kw { font: 800 0.98rem ui-monospace, monospace; color: #fb7185; }
    .filter-bar { display: flex; gap: 6px; flex-wrap: wrap; }
    .filter-btn { background: var(--surface-2); color: var(--muted); border: 1px solid var(--border); padding: 5px 11px; font-size: 0.76rem; border-radius: 8px; }
    .filter-btn.active { background: rgba(225, 48, 108, 0.16); color: #fff; border-color: rgba(225, 48, 108, 0.5); }

    /* Login Card */
    .login-wrap { max-width: 440px; margin: 48px auto; }
    .login-form { display: flex; gap: 10px; margin-top: 14px; }

    /* Footer */
    .site-footer {
      max-width: 1120px;
      margin: 0 auto;
      padding: 20px 18px 40px;
      border-top: 1px solid var(--border);
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
      font-size: 0.82rem;
      color: var(--muted);
    }
    .site-footer a { color: var(--muted); text-decoration: none; }
    .site-footer a:hover { color: var(--ink); text-decoration: underline; }

    /* Toast */
    #toast {
      position: fixed;
      top: 16px;
      right: 16px;
      z-index: 90;
      padding: 10px 16px;
      border-radius: 10px;
      background: #18181f;
      border: 1px solid var(--border-strong);
      color: var(--ink);
      font-size: 0.86rem;
      font-weight: 500;
      box-shadow: 0 12px 30px rgba(0, 0, 0, 0.55);
      opacity: 0;
      pointer-events: none;
      transform: translateY(-8px);
      transition: opacity 0.2s, transform 0.2s;
    }
    #toast.show { opacity: 1; transform: translateY(0); }

    .hidden { display: none !important; }
    .divider { margin: 18px 0; border: 0; border-top: 1px solid var(--border); }

    @media (max-width: 820px) {
      .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .grid-2, .url-list { grid-template-columns: minmax(0, 1fr); }
    }
    @media (max-width: 520px) {
      .container { padding: 16px 12px 48px; }
      .card { padding: 16px; }
      .topbar-inner { padding: 10px 12px; }
      .topnav { width: 100%; order: 3; border-top: 1px solid var(--border); padding-top: 8px; justify-content: space-between; }
      .topnav a { padding: 5px 8px; font-size: 0.8rem; }
      .login-form { flex-direction: column; }
    }
  </style>
</head>
<body>
  <div id="toast" role="status" aria-live="polite"></div>

  <header class="topbar">
    <div class="topbar-inner">
      <a class="brand" href="#sec-setup">
        <span class="brand-mark">SR</span>
        <span class="brand-text">
          <strong>SR KING IG DM</strong>
          <span>Automation Engine v8</span>
        </span>
      </a>

      <nav class="topnav hidden" id="main-nav" aria-label="Dashboard sections">
        <a href="#sec-setup">Setup</a>
        <a href="#sec-create">Create Rule</a>
        <a href="#sec-rules">Rules</a>
        <a href="#sec-logs">Logs</a>
      </nav>

      <div class="topbar-right">
        <span class="live-pill off" id="live-badge"><i></i><span id="live-txt">OFFLINE</span></span>
        <div id="auth-controls"></div>
      </div>
    </div>
  </header>

  <main class="container">
    <section id="login-box" class="card login-wrap">
      <div class="kicker">Admin Access</div>
      <h1 class="card-title" style="font-size:1.35rem;">Unlock SR KING Dashboard</h1>
      <p class="muted" style="margin-top:6px;">Enter your <code>ADMIN_PIN</code> to manage Instagram connection, per-Reel rules, Follow Gate, and live logs.</p>
      <div class="login-form">
        <input type="password" id="pin-input" placeholder="Enter PIN" autocomplete="current-password" />
        <button id="login-btn">Unlock</button>
      </div>
      <p id="login-err" class="muted" style="color:var(--red); margin:10px 0 0;"></p>
    </section>

    <div id="app-panel" class="hidden">
      <!-- Live KPI Summary -->
      <div class="kpi-grid">
        <div class="kpi">
          <div class="kpi-label">Instagram Account</div>
          <div class="kpi-val" id="kpi-acct" style="font-size:1.15rem;">Not Linked</div>
          <div class="kpi-sub" id="kpi-acct-sub">Click Connect below</div>
        </div>
        <div class="kpi">
          <div class="kpi-label">Active Rules</div>
          <div class="kpi-val" id="kpi-rules">0</div>
          <div class="kpi-sub" id="kpi-rules-sub">0 total saved</div>
        </div>
        <div class="kpi">
          <div class="kpi-label">DMs &amp; Unlocks</div>
          <div class="kpi-val" id="kpi-sent">0</div>
          <div class="kpi-sub">In recent log window</div>
        </div>
        <div class="kpi">
          <div class="kpi-label">Webhook Security</div>
          <div class="kpi-val" id="kpi-sec" style="font-size:1.15rem;">OFF</div>
          <div class="kpi-sub" id="kpi-db">Checking DB...</div>
        </div>
      </div>

      <!-- Section 1: Setup & Meta URLs -->
      <section id="sec-setup" class="card">
        <div class="card-head">
          <div>
            <div class="kicker">Connection &amp; Meta Dashboard</div>
            <h2 class="card-title">Instagram Login &amp; Webhook Setup</h2>
          </div>
          <button id="toggle-settings-btn" class="outline sm">API &amp; PIN Settings</button>
        </div>

        <div class="connect-banner">
          <div>
            <h3 id="connect-title">Instagram connect nahi hai</h3>
            <div class="muted" id="connect-sub">Meta Unified Login se connect karo — assigned Instagram account aur system-user token automatically save honge.</div>
            <div class="mono muted" id="connect-msg" style="margin-top:6px;"></div>
          </div>
          <button id="connect-btn">Connect Instagram</button>
        </div>

        <div class="kicker" style="margin-top:14px;">Meta App Dashboard URLs (1-Click Copy)</div>
        <div class="muted" style="font-size:0.82rem;">Meta Step 3 Webhook fields required: <strong>comments</strong> + <strong>messages</strong> + <strong>messaging_postbacks</strong></div>
        <div class="url-list" id="meta-urls"></div>

        <div class="status-row" id="env-status"></div>

        <div id="settings-drawer" class="hidden">
          <hr class="divider" />
          <div class="kicker" style="margin-bottom:10px;">Save Meta Credentials (No Re-Deploy Needed)</div>
          <div class="grid-2">
            <div>
              <label for="s-appid">Meta App ID (App Settings &rarr; Basic)</label>
              <input id="s-appid" placeholder="Numeric Meta App ID" />
            </div>
            <div>
              <label for="s-secret">Meta App Secret (OAuth + Webhook Security)</label>
              <input id="s-secret" type="password" placeholder="Leave blank to keep current secret" />
            </div>
            <div>
              <label for="s-config">Unified Login Configuration ID</label>
              <input id="s-config" inputmode="numeric" placeholder="Numeric Configuration ID from Meta" />
            </div>
            <div>
              <label for="s-token">IG_ACCESS_TOKEN (Manual Override)</label>
              <input id="s-token" type="password" placeholder="Leave blank to keep current token" />
            </div>
            <div>
              <label for="s-uid">IG_USER_ID</label>
              <input id="s-uid" placeholder="Numeric Instagram Business Account ID" />
            </div>
            <div>
              <label for="s-verify">WEBHOOK_VERIFY_TOKEN</label>
              <input id="s-verify" placeholder="srking_dm_verify_2026" />
            </div>
            <div>
              <label for="s-host">Instagram API Host</label>
              <select id="s-host">
                <option value="graph.facebook.com">graph.facebook.com (Facebook Login for Business)</option>
                <option value="graph.instagram.com">graph.instagram.com (Instagram Direct Login)</option>
              </select>
            </div>
            <div>
              <label for="s-own">Own Username (Anti-Loop)</label>
              <input id="s-own" placeholder="srking5306" />
            </div>
            <div>
              <label for="s-pin">New Admin PIN (Optional)</label>
              <input id="s-pin" type="password" placeholder="Leave blank to keep current PIN" />
            </div>
          </div>
          <div class="row-actions" style="margin-top:14px;">
            <button id="save-settings-btn">Save Settings</button>
            <span id="settings-msg" class="mono muted"></span>
          </div>
        </div>
      </section>

      <!-- Section 2: Create / Edit Rule -->
      <section id="sec-create" class="card">
        <div class="card-head">
          <div>
            <div class="kicker">Step 1 &amp; Step 2</div>
            <h2 class="card-title" id="form-title">Create Per-Reel Auto-DM Rule</h2>
          </div>
          <button id="load-reels-btn" class="sm">Load My Instagram Reels</button>
        </div>

        <div class="check-row" style="margin-top:0;">
          <input type="checkbox" id="group-pairs-chk" checked />
          <label for="group-pairs-chk" style="color:var(--muted); font-size:0.84rem;">
            Auto-link Trial + Public Reel pairs (prefers public Reel thumbnail automatically)
          </label>
        </div>

        <div id="reels-status" class="mono muted" style="margin-top:8px;"></div>
        <div id="reels-grid" class="reel-grid hidden"></div>

        <div id="selected-reel-box" class="selected-banner hidden">
          <div>
            <div class="kicker" id="sel-reel-badge" style="margin-bottom:2px;">SELECTED REEL</div>
            <div id="sel-reel-label" style="font-size:0.9rem; font-weight:600;"></div>
            <div id="sel-reel-id" class="mono muted"></div>
          </div>
          <button id="clear-reel-btn" class="outline sm">Change Reel</button>
        </div>

        <hr class="divider" />
        <input type="hidden" id="edit-rule-id" value="" />
        <div class="grid-2">
          <div>
            <label for="r-media">Specific Reel Media ID(s)</label>
            <input id="r-media" placeholder="Click a Reel above or paste Media ID" />
          </div>
          <div>
            <label for="r-kw">Trigger Keyword(s) — comma separated</label>
            <input id="r-kw" placeholder="APK, LINK, CODE" />
          </div>
        </div>

        <div class="check-row">
          <input type="checkbox" id="r-req-follow" checked />
          <label for="r-req-follow"><strong>Require Follow to Unlock DM</strong> (Verifies live follow status before sending link)</label>
        </div>

        <div id="follow-prompt-box" style="margin-top:12px;">
          <label for="r-follow-prompt">Follow-Gate Message (Optional — blank uses default Hinglish prompt)</label>
          <input id="r-follow-prompt" placeholder="Hey! Link unlock karne ke liye pehle @srking5306 ko Follow karo, phir neeche button dabao." />
        </div>

        <div style="margin-top:12px;">
          <label for="r-dm">Final Unlocked Auto-DM Message</label>
          <textarea id="r-dm" placeholder="Here is your direct link: https://srkings.in"></textarea>
        </div>

        <div style="margin-top:12px;">
          <label for="r-pub">Public Comment Reply (Optional)</label>
          <input id="r-pub" placeholder="Check your DM!" />
        </div>

        <div class="check-row">
          <input type="checkbox" id="r-all-reels" />
          <label for="r-all-reels" style="color:var(--muted); font-size:0.84rem;">
            Fallback mode: apply to ALL Reels (*) — keep unchecked for strict per-Reel isolation
          </label>
        </div>

        <div class="row-actions" style="margin-top:16px;">
          <button id="add-rule-btn">Save Per-Reel Rule</button>
          <button id="cancel-edit-btn" class="outline hidden">Cancel Edit</button>
          <button id="sim-btn" class="outline">Test Comment</button>
          <button id="sim-follow-ok-btn" class="outline sm">Test Follow: YES</button>
          <button id="sim-follow-no-btn" class="outline sm">Test Follow: NO</button>
        </div>
        <div id="sim-out" class="mono muted" style="margin-top:10px;"></div>
      </section>

      <!-- Section 3: Saved Rules -->
      <section id="sec-rules" class="card">
        <div class="card-head">
          <div>
            <div class="kicker">Automation Rules</div>
            <h2 class="card-title">Saved Per-Reel Rules</h2>
          </div>
          <span class="pill" id="rules-count-pill">0 rules</span>
        </div>
        <div id="rules-list"></div>
      </section>

      <!-- Section 4: Live Logs -->
      <section id="sec-logs" class="card">
        <div class="card-head">
          <div>
            <div class="kicker">Real-Time Monitor</div>
            <h2 class="card-title">Webhook Activity Log</h2>
          </div>
          <div class="row-actions">
            <div class="filter-bar" id="log-filters">
              <button class="filter-btn active" data-f="all">All</button>
              <button class="filter-btn" data-f="good">DMs &amp; Unlocks</button>
              <button class="filter-btn" data-f="err">Errors</button>
              <button class="filter-btn" data-f="sim">Simulated</button>
            </div>
            <button id="refresh-btn" class="outline sm">Refresh</button>
          </div>
        </div>
        <div id="logs-list"></div>
      </section>
    </div>
  </main>

  <footer class="site-footer">
    <span>SR KING IG Comment-to-DM Engine v8</span>
    <div class="row-actions">
      <a href="/privacy">Privacy Policy</a>
      <a href="/terms">Terms of Service</a>
      <a href="/data-deletion">Data Deletion</a>
      <a href="/health" target="_blank" rel="noopener">Health JSON</a>
    </div>
  </footer>

  <script>
    let PIN = sessionStorage.getItem('srk_igdm_pin') || '';
    let selectedReel = { id: '', label: '', thumb: '', permalink: '', pair_count: 1 };
    let cachedRules = [];
    let cachedLogs = [];
    let logFilter = 'all';
    let lastSimRuleId = null;

    const loginBox = document.getElementById('login-box');
    const appPanel = document.getElementById('app-panel');
    const mainNav = document.getElementById('main-nav');

    function esc(s) {
      return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    }
    function safeUrl(u) {
      return /^https?:\/\//i.test(String(u || '').trim()) ? String(u).trim() : '';
    }

    let toastTimer = null;
    function showToast(msg) {
      const el = document.getElementById('toast');
      el.textContent = msg;
      el.classList.add('show');
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => el.classList.remove('show'), 2600);
    }

    async function copyText(txt, label) {
      try {
        await navigator.clipboard.writeText(txt);
        showToast('Copied ' + label);
      } catch (e) {
        const ta = document.createElement('textarea');
        ta.value = txt;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
        showToast('Copied ' + label);
      }
    }
    window.copyText = copyText;

    async function api(path, opts = {}) {
      const headers = Object.assign({ 'Content-Type': 'application/json', 'X-Admin-Pin': PIN }, opts.headers || {});
      const res = await fetch(path, Object.assign({}, opts, { headers }));
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || 'Request failed');
      return data;
    }

    function renderMetaUrls(base) {
      const origin = (base || window.location.origin).replace(/\/$/, '');
      const items = [
        ['Valid OAuth Redirect URI', origin + '/auth/callback'],
        ['Webhook Callback URL', origin + '/webhook'],
        ['Privacy Policy URL', origin + '/privacy'],
        ['Terms of Service URL', origin + '/terms'],
        ['Data Deletion URL', origin + '/data-deletion'],
        ['Deauthorize Callback URL', origin + '/auth/deauthorize'],
      ];
      document.getElementById('meta-urls').innerHTML = items.map(([label, url]) => `
        <div class="url-row">
          <div class="url-row-info">
            <div class="url-row-label">${esc(label)}</div>
            <div class="url-row-val" title="${esc(url)}">${esc(url)}</div>
          </div>
          <button class="outline sm" type="button" data-copy-url="${esc(url)}" data-copy-label="${esc(label)}">Copy</button>
        </div>
      `).join('');
    }

    function setSelectedReel(id, label, thumb = '', permalink = '', pairCount = 1) {
      selectedReel = { id, label, thumb, permalink, pair_count: pairCount };
      document.getElementById('r-media').value = id;
      document.getElementById('r-all-reels').checked = (id === '*');
      document.getElementById('r-media').disabled = (id === '*');
      const box = document.getElementById('selected-reel-box');
      if (id && id !== '*') {
        const count = id.split(',').filter(Boolean).length;
        document.getElementById('sel-reel-badge').textContent = count > 1 ? `SELECTED PAIR (${count} REELS LINKED: TRIAL + PUBLIC)` : 'SELECTED REEL';
        document.getElementById('sel-reel-label').textContent = label || 'Specific Instagram Reel';
        document.getElementById('sel-reel-id').textContent = 'Media ID(s): ' + id;
        box.classList.remove('hidden');
      } else {
        box.classList.add('hidden');
      }
      document.querySelectorAll('.reel-card').forEach(el => {
        el.classList.toggle('selected', el.dataset.id === id);
      });
    }

    function renderLogs() {
      const logsEl = document.getElementById('logs-list');
      const goodSet = new Set(['DM_SENT', 'DM_UNLOCKED', 'FOLLOW_GATE_SENT', 'CONNECTED', 'TOKEN_REFRESHED']);
      const simSet = new Set(['SIMULATED', 'SIMULATED_UNLOCKED', 'SIMULATED_NOT_FOLLOWING']);
      const errSet = new Set(['DM_ERROR', 'WEBHOOK_ERROR', 'VERIFY_ERROR', 'CONFIG_MISSING', 'TOKEN_REFRESH_FAILED']);
      const filtered = cachedLogs.filter(l => {
        if (logFilter === 'good') return goodSet.has(l.status);
        if (logFilter === 'sim') return simSet.has(l.status);
        if (logFilter === 'err') return errSet.has(l.status);
        return true;
      });
      logsEl.innerHTML = filtered.length ? filtered.map(l => {
        const cls = (goodSet.has(l.status) || simSet.has(l.status) || l.status === 'WEBHOOK_RAW') ? 'ok' : (l.status === 'NOT_FOLLOWING' ? 'amber' : 'warn');
        return `
        <div class="log-item">
          <div class="rule-head">
            <span class="mono"><strong>@${esc(l.username)}</strong>${l.comment_text ? ': "' + esc(l.comment_text) + '"' : ''}</span>
            <span class="pill ${cls}">${esc(l.status)}</span>
          </div>
          <div class="mono muted" style="margin-top:6px;">${esc(l.created_at)} | Reel: ${esc(l.media_id || '-')} | KW: ${esc(l.matched_keyword)} | ${esc(l.detail)}</div>
        </div>
      `;
      }).join('') : '<p class="muted" style="margin:10px 0 0;">No matching webhook events yet.</p>';
    }

    function renderConnect(env) {
      const ok = env.token_set && env.user_id_set;
      document.getElementById('connect-title').textContent = ok ? ('Connected: @' + (env.own_username || env.user_id)) : 'Instagram connect nahi hai';
      document.getElementById('connect-sub').textContent = ok
        ? (env.token_kind === 'system_user' ? 'Unified Login system-user token active — automation ready hai.' : (env.token_kind === 'page' ? 'Legacy Page token active.' : 'Manual token active.'))
        : 'Meta Unified Login se connect karo — token copy-paste ki zarurat nahi.';
      document.getElementById('connect-btn').textContent = ok ? 'Reconnect Instagram' : 'Connect Instagram';
      window._redirectUri = env.redirect_uri || '';

      document.getElementById('kpi-acct').textContent = ok ? '@' + (env.own_username || env.user_id) : 'Not Linked';
      document.getElementById('kpi-acct').style.color = ok ? 'var(--green)' : 'var(--amber)';
      document.getElementById('kpi-acct-sub').textContent = ok ? (env.token_kind === 'system_user' ? 'Unified Login Token' : (env.token_kind === 'page' ? 'Legacy Page Token' : env.graph_host)) : 'Connect in Setup below';
      document.getElementById('kpi-sec').textContent = env.signature_check ? 'HMAC ON' : 'OFF';
      document.getElementById('kpi-sec').style.color = env.signature_check ? 'var(--green)' : 'var(--amber)';
      document.getElementById('kpi-db').textContent = env.persistent_db ? 'Persistent SQLite' : 'Temporary DB';
    }

    async function loadState(live = false) {
      const data = await api('/api/state');
      cachedRules = data.rules || [];
      cachedLogs = data.logs || [];
      loginBox.classList.add('hidden');
      appPanel.classList.remove('hidden');
      mainNav.classList.remove('hidden');
      setLive(true);

      if (!document.getElementById('logout-btn')) {
        document.getElementById('auth-controls').innerHTML = '<button class="outline sm" id="logout-btn">Lock</button>';
        document.getElementById('logout-btn').onclick = () => {
          sessionStorage.removeItem('srk_igdm_pin');
          PIN = '';
          location.reload();
        };
      }

      const env = data.env;
      renderConnect(env);
      if (!live) {
        const baseFromRedirect = (env.redirect_uri || '').replace(/\/auth\/callback$/, '');
        renderMetaUrls(baseFromRedirect || window.location.origin);
        document.getElementById('s-appid').value = env.app_id || '';
        document.getElementById('s-config').value = env.login_config_id || '';
        document.getElementById('s-uid').value = env.user_id || '';
        document.getElementById('s-verify').value = env.verify_token || '';
        document.getElementById('s-host').value = env.graph_host || 'graph.facebook.com';
        document.getElementById('s-own').value = env.own_username || 'srking5306';
      }

      document.getElementById('env-status').innerHTML = `
        <span class="pill ${env.token_set ? 'ok' : 'warn'}">TOKEN: ${env.token_set ? 'SET' : 'MISSING'}</span>
        <span class="pill ${env.user_id_set ? 'ok' : 'warn'}">IG_USER_ID: ${env.user_id_set ? esc(env.user_id) : 'MISSING'}</span>
        <span class="pill ok">VERIFY: ${esc(env.verify_token)}</span>
        <span class="pill ok">HOST: ${esc(env.graph_host)}</span>
        <span class="pill ${env.signature_check ? 'ok' : 'amber'}">HMAC SIG: ${env.signature_check ? 'ON' : 'OFF'}</span>
        <span class="pill ${env.persistent_db ? 'ok' : 'warn'}">DB: ${env.persistent_db ? 'PERSISTENT' : 'TEMP'}</span>
      `;

      const activeRules = cachedRules.filter(r => r.enabled).length;
      document.getElementById('kpi-rules').textContent = String(activeRules);
      document.getElementById('kpi-rules-sub').textContent = `${cachedRules.length} total saved`;
      document.getElementById('rules-count-pill').textContent = `${cachedRules.length} rule${cachedRules.length === 1 ? '' : 's'}`;
      const sentCount = cachedLogs.filter(l => ['DM_SENT', 'DM_UNLOCKED', 'FOLLOW_GATE_SENT'].includes(l.status)).length;
      document.getElementById('kpi-sent').textContent = String(sentCount);

      if (!live) {
        const rulesEl = document.getElementById('rules-list');
        rulesEl.innerHTML = cachedRules.length ? cachedRules.map(r => {
          const idCount = r.media_id === '*' ? 0 : r.media_id.split(',').filter(Boolean).length;
          const badgeText = r.media_id === '*' ? 'ALL REELS (*)' : (idCount > 1 ? `${idCount} REELS LINKED` : 'REEL: ' + esc(r.media_id));
          return `
          <div class="rule-item" style="opacity:${r.enabled ? '1' : '0.55'};">
            <div class="rule-head">
              <div class="row-actions">
                <span class="kw">${esc(r.keyword)}</span>
                <span class="pill ${r.media_id === '*' ? 'warn' : 'ok'}">${badgeText}</span>
                <span class="pill ${r.require_follow ? 'amber' : ''}">${r.require_follow ? 'FOLLOW GATE ON' : 'DIRECT DM'}</span>
              </div>
              <div class="row-actions">
                <button class="outline sm" onclick="toggleRule(${r.id}, ${r.enabled ? 0 : 1})">${r.enabled ? 'Pause' : 'Enable'}</button>
                <button class="outline sm" onclick="editRule(${r.id})">Edit</button>
                <button class="danger sm" onclick="delRule(${r.id})">Delete</button>
              </div>
            </div>
            ${r.media_label ? `<div class="muted" style="margin-top:8px;"><strong>Reel:</strong> ${esc(r.media_label)}</div>` : ''}
            <div style="margin-top:6px; font-size:0.9rem;"><strong>Unlocked DM:</strong> ${esc(r.dm_text)}</div>
            ${r.public_reply ? `<div class="muted" style="margin-top:4px;"><strong>Public Reply:</strong> ${esc(r.public_reply)}</div>` : ''}
          </div>
        `;
        }).join('') : '<p class="muted" style="margin:10px 0 0;">No rules yet. Click "Load My Instagram Reels" above to attach a rule to a specific Reel.</p>';
      }

      const sig = JSON.stringify(cachedLogs.map(l => l.id));
      if (sig !== window._logSig) {
        window._logSig = sig;
        renderLogs();
      }
    }

    window.delRule = async (id) => {
      if (!confirm('Delete Rule #' + id + '?')) return;
      await api('/api/rules/' + id, { method: 'DELETE' });
      showToast('Rule deleted');
      loadState();
    };

    window.toggleRule = async (id, enabled) => {
      await api('/api/rules/' + id, { method: 'PATCH', body: JSON.stringify({ enabled }) });
      showToast(enabled ? 'Rule enabled' : 'Rule paused');
      loadState();
    };

    window.editRule = (id) => {
      const r = cachedRules.find(x => x.id === id);
      if (!r) return;
      document.getElementById('edit-rule-id').value = String(r.id);
      document.getElementById('form-title').textContent = 'Editing Rule #' + r.id;
      document.getElementById('add-rule-btn').textContent = 'Update Rule';
      document.getElementById('cancel-edit-btn').classList.remove('hidden');
      document.getElementById('r-kw').value = r.keyword;
      document.getElementById('r-dm').value = r.dm_text;
      document.getElementById('r-pub').value = r.public_reply || '';
      document.getElementById('r-req-follow').checked = Boolean(r.require_follow);
      document.getElementById('r-follow-prompt').value = r.follow_prompt || '';
      document.getElementById('follow-prompt-box').classList.toggle('hidden', !r.require_follow);
      setSelectedReel(r.media_id, r.media_label || '', r.media_thumb || '', r.media_permalink || '');
      document.getElementById('sec-create').scrollIntoView({ behavior: 'smooth', block: 'start' });
    };

    function resetRuleForm() {
      document.getElementById('edit-rule-id').value = '';
      document.getElementById('form-title').textContent = 'Create Per-Reel Auto-DM Rule';
      document.getElementById('add-rule-btn').textContent = 'Save Per-Reel Rule';
      document.getElementById('cancel-edit-btn').classList.add('hidden');
      document.getElementById('r-kw').value = '';
      document.getElementById('r-dm').value = '';
      document.getElementById('r-pub').value = '';
      document.getElementById('r-follow-prompt').value = '';
      document.getElementById('r-req-follow').checked = true;
      document.getElementById('follow-prompt-box').classList.remove('hidden');
    }

    document.getElementById('cancel-edit-btn').onclick = resetRuleForm;
    document.getElementById('clear-reel-btn').onclick = () => setSelectedReel('', '');
    document.getElementById('r-req-follow').onchange = (e) => {
      document.getElementById('follow-prompt-box').classList.toggle('hidden', !e.target.checked);
    };
    document.getElementById('r-all-reels').onchange = (e) => {
      if (e.target.checked) setSelectedReel('*', 'All Reels Fallback');
      else setSelectedReel('', '');
    };
    document.getElementById('toggle-settings-btn').onclick = () => {
      document.getElementById('settings-drawer').classList.toggle('hidden');
    };

    document.getElementById('meta-urls').addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-copy-url]');
      if (btn) copyText(btn.dataset.copyUrl, btn.dataset.copyLabel || 'URL');
    });

    document.getElementById('log-filters').addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-f]');
      if (!btn) return;
      logFilter = btn.dataset.f;
      document.querySelectorAll('#log-filters .filter-btn').forEach(b => b.classList.toggle('active', b === btn));
      renderLogs();
    });

    document.getElementById('save-settings-btn').onclick = async () => {
      const msg = document.getElementById('settings-msg');
      msg.textContent = 'Saving...';
      const payload = {
        IG_USER_ID: document.getElementById('s-uid').value.trim(),
        WEBHOOK_VERIFY_TOKEN: document.getElementById('s-verify').value.trim(),
        IG_GRAPH_HOST: document.getElementById('s-host').value.trim(),
        IG_OWN_USERNAME: document.getElementById('s-own').value.trim(),
      };
      const tok = document.getElementById('s-token').value.trim();
      if (tok) payload.IG_ACCESS_TOKEN = tok;
      const sec = document.getElementById('s-secret').value.trim();
      if (sec) payload.META_APP_SECRET = sec;
      const aid = document.getElementById('s-appid').value.trim();
      if (aid) payload.META_APP_ID = aid;
      const configId = document.getElementById('s-config').value.trim();
      if (configId) payload.META_LOGIN_CONFIG_ID = configId;
      const newPin = document.getElementById('s-pin').value.trim();
      if (newPin) payload.ADMIN_PIN = newPin;
      try {
        await api('/api/settings', { method: 'POST', body: JSON.stringify(payload) });
        if (newPin) {
          PIN = newPin;
          sessionStorage.setItem('srk_igdm_pin', PIN);
          document.getElementById('s-pin').value = '';
        }
        document.getElementById('s-token').value = '';
        document.getElementById('s-secret').value = '';
        msg.textContent = 'Saved!';
        showToast('Settings saved');
        await loadState();
      } catch (e) {
        msg.textContent = 'Error: ' + e.message;
      }
    };

    async function loadReels() {
      const st = document.getElementById('reels-status');
      const grid = document.getElementById('reels-grid');
      const group = document.getElementById('group-pairs-chk').checked ? '1' : '0';
      st.textContent = 'Fetching your Instagram Reels...';
      try {
        const res = await api('/api/reels?group=' + group);
        if (!res.items || !res.items.length) {
          st.textContent = 'No Reels/Posts returned by Meta API.';
          grid.classList.add('hidden');
          return;
        }
        st.textContent = `Loaded ${res.items.length} Reel(s). Click one to select:`;
        grid.classList.remove('hidden');
        window._reelItems = res.items;
        grid.innerHTML = res.items.map((m, idx) => {
          const pl = safeUrl(m.permalink);
          const th = safeUrl(m.thumb);
          return `
          <div class="reel-card ${selectedReel.id === m.id ? 'selected' : ''}" data-id="${esc(m.id)}" data-idx="${idx}">
            ${m.pair_count > 1 ? `<div class="pill amber" style="margin-bottom:6px;font-size:0.66rem;">${m.pair_count} LINKED (TRIAL + PUBLIC)</div>` : ''}
            ${th ? `<img class="reel-thumb" src="${esc(th)}" loading="lazy" alt="" />` : '<div class="reel-thumb"></div>'}
            <div class="reel-meta">${esc(m.timestamp)} &bull; ${m.like_count || 0} likes</div>
            <div class="reel-cap">${esc(m.caption || '(No caption)')}</div>
            ${pl ? `<a class="reel-link" href="${esc(pl)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">Open Reel &nearr;</a>` : ''}
            <div class="reel-meta">ID: ${esc(m.id)}</div>
          </div>`;
        }).join('');
        grid.querySelectorAll('.reel-card').forEach(el => {
          el.addEventListener('click', () => {
            const m = window._reelItems[Number(el.dataset.idx)];
            setSelectedReel(m.id, m.caption || m.media_type || '', m.thumb || '', m.permalink || '', m.pair_count || 1);
            showToast('Reel selected');
          });
        });
      } catch (e) {
        st.textContent = 'Could not load Reels: ' + e.message;
        grid.classList.add('hidden');
      }
    }

    document.getElementById('load-reels-btn').onclick = loadReels;
    document.getElementById('group-pairs-chk').onchange = () => {
      if (!document.getElementById('reels-grid').classList.contains('hidden')) loadReels();
    };

    async function doLogin() {
      PIN = document.getElementById('pin-input').value.trim();
      try {
        await loadState();
        sessionStorage.setItem('srk_igdm_pin', PIN);
        document.getElementById('login-err').textContent = '';
        showToast('Dashboard unlocked');
      } catch (e) {
        document.getElementById('login-err').textContent = 'Invalid PIN. Try again.';
      }
    }
    document.getElementById('login-btn').onclick = doLogin;
    document.getElementById('pin-input').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') doLogin();
    });

    document.getElementById('add-rule-btn').onclick = async () => {
      const editId = document.getElementById('edit-rule-id').value.trim();
      const keyword = document.getElementById('r-kw').value.trim();
      const media_id = document.getElementById('r-all-reels').checked ? '*' : document.getElementById('r-media').value.trim();
      const dm_text = document.getElementById('r-dm').value.trim();
      const public_reply = document.getElementById('r-pub').value.trim();
      const require_follow = document.getElementById('r-req-follow').checked ? 1 : 0;
      const follow_prompt = document.getElementById('r-follow-prompt').value.trim();
      if (!media_id) { showToast('Select a Reel or enter a Media ID first'); return; }
      if (!keyword || !dm_text) { showToast('Keyword and DM message are required'); return; }

      const body = {
        keyword,
        media_id,
        media_label: selectedReel.id === media_id ? selectedReel.label : '',
        media_thumb: selectedReel.id === media_id ? selectedReel.thumb : '',
        media_permalink: selectedReel.id === media_id ? selectedReel.permalink : '',
        dm_text,
        public_reply,
        require_follow,
        follow_prompt,
      };
      try {
        if (editId) {
          await api('/api/rules/' + editId, { method: 'PATCH', body: JSON.stringify(body) });
          showToast('Rule updated');
        } else {
          await api('/api/rules', { method: 'POST', body: JSON.stringify(body) });
          showToast('Rule saved');
        }
        resetRuleForm();
        loadState();
      } catch (e) {
        showToast('Error: ' + e.message);
      }
    };

    document.getElementById('sim-btn').onclick = async () => {
      const kw = document.getElementById('r-kw').value.trim().split(',')[0].trim() || 'APK';
      const firstMediaId = (document.getElementById('r-media').value.trim().split(',')[0] || '').trim() || 'test_reel_1';
      try {
        const res = await api('/api/simulate', { method: 'POST', body: JSON.stringify({ username: 'viewer_demo', text: kw, media_id: firstMediaId }) });
        if (res.rule_id) lastSimRuleId = res.rule_id;
        document.getElementById('sim-out').textContent = 'Comment Simulation: ' + JSON.stringify(res);
        loadState();
      } catch (e) {
        document.getElementById('sim-out').textContent = 'Error: ' + e.message;
      }
    };

    async function runFollowSim(follows) {
      const rid = lastSimRuleId || (cachedRules[0] && cachedRules[0].id);
      if (!rid) { showToast('Save a rule first to simulate Follow Check'); return; }
      try {
        const res = await api('/api/simulate/follow', { method: 'POST', body: JSON.stringify({ rule_id: rid, follows }) });
        document.getElementById('sim-out').textContent = 'Follow Verify Simulation: ' + JSON.stringify(res);
        loadState();
      } catch (e) {
        document.getElementById('sim-out').textContent = 'Error: ' + e.message;
      }
    }
    document.getElementById('sim-follow-ok-btn').onclick = () => runFollowSim(true);
    document.getElementById('sim-follow-no-btn').onclick = () => runFollowSim(false);

    document.getElementById('refresh-btn').onclick = () => {
      window._logSig = '';
      loadState();
      showToast('Refreshed');
    };

    document.getElementById('connect-btn').onclick = async () => {
      const msg = document.getElementById('connect-msg');
      msg.textContent = 'Opening Facebook / Instagram Login...';
      try {
        const r = await api('/api/connect/url');
        window.location.href = r.url;
      } catch (e) {
        msg.textContent = e.message + (window._redirectUri ? ' | Valid OAuth Redirect URI: ' + window._redirectUri : '');
        if (/App ID|SECRET/i.test(String(e.message))) {
          document.getElementById('settings-drawer').classList.remove('hidden');
          const f = document.getElementById(/SECRET/i.test(String(e.message)) ? 's-secret' : 's-appid');
          f.scrollIntoView({ behavior: 'smooth', block: 'center' });
          setTimeout(() => f.focus(), 350);
        }
      }
    };

    function setLive(on) {
      document.getElementById('live-badge').classList.toggle('off', !on);
      document.getElementById('live-txt').textContent = on ? 'LIVE' : 'OFFLINE';
    }

    setInterval(async () => {
      if (!PIN || document.hidden || appPanel.classList.contains('hidden')) return;
      try { await loadState(true); setLive(true); } catch (e) { setLive(false); }
    }, 6000);

    if (PIN) loadState().then(() => setLive(true)).catch(() => {});
  </script>
</body>
</html>
"""


def process_webhook(payload: dict):
    results = []
    try:
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                if change.get("field") == "comments":
                    val = change.get("value") or {}
                    comment_id = str(val.get("id") or "")
                    text = str(val.get("text") or "")
                    frm = val.get("from") or {}
                    username = str(frm.get("username") or "")
                    media_id = str((val.get("media") or {}).get("id") or "")
                    if comment_id and text:
                        results.append(handle_comment_event(comment_id, username, text, media_id, dry_run=False, from_id=str(frm.get("id") or "")))

            for msg_ev in entry.get("messaging", []):
                sender_id = str((msg_ev.get("sender") or {}).get("id") or "")
                if not sender_id or sender_id == get_cfg("IG_USER_ID"):
                    continue
                pb = msg_ev.get("postback")
                if pb:
                    pb_payload = str(pb.get("payload") or "")
                    if pb_payload.startswith("VERIFY_FOLLOW:"):
                        try:
                            rid = int(pb_payload.split(":", 1)[1])
                        except ValueError:
                            rid = None
                        results.append(handle_follow_verify_event(sender_id, rid, trigger_text="Button: I'm Following"))
                    continue
                msg = msg_ev.get("message")
                if msg and not msg.get("is_echo"):
                    txt = str(msg.get("text") or "").strip()
                    if txt and re.search(r"\b(done|followed|following|ok|yes|haan|kar diya|ho gaya)\b", txt.lower()):
                        results.append(handle_follow_verify_event(sender_id, None, trigger_text=txt))
        for r in results:
            if r.get("status") in ("NO_PENDING", "NO_RULE"):
                add_log("system", "", "", "-", r["status"], str(r.get("detail", ""))[:200])
    except Exception as e:
        add_log("system", "", "", "-", "WEBHOOK_ERROR", repr(e)[:300])


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stdout.write(f"[SRKingIGDM] {self.address_string()} - {fmt % args}\n")
        sys.stdout.flush()

    def _send(self, status: int, ctype: str, body: bytes):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, obj: dict):
        self._send(status, "application/json; charset=utf-8", json.dumps(obj).encode("utf-8"))

    def _check_auth(self) -> bool:
        ip = self.client_address[0] if self.client_address else "unknown"
        now = time.time()
        with AUTH_LOCK:
            recent = [t for t in AUTH_FAILS.get(ip, []) if now - t < 60]
            if len(recent) >= 12:
                AUTH_FAILS[ip] = recent
                return False
        pin = (self.headers.get("X-Admin-Pin") or "").strip()
        ok = hmac.compare_digest(pin, get_cfg("ADMIN_PIN") or "5306")
        with AUTH_LOCK:
            if ok:
                AUTH_FAILS.pop(ip, None)
            else:
                recent = [t for t in AUTH_FAILS.get(ip, []) if now - t < 60]
                recent.append(now)
                AUTH_FAILS[ip] = recent
        return ok

    def _parse(self, raw: bytes):
        try:
            d = json.loads(raw.decode("utf-8") or "{}")
            if isinstance(d, dict):
                return d
        except Exception:
            pass
        self._json(400, {"error": "Invalid JSON body"})
        return None

    def _read_body(self) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        return self.rfile.read(min(max(length, 0), 1024 * 1024)) if length > 0 else b""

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
            self._json(200, {"ok": True, "service": "srking-ig-comment-dm", "version": VERSION, "persistent_db": DB_PATH != ":memory:" and not DB_PATH.startswith("/tmp")})
            return

        if path == "/manifest.json":
            self._send(200, "application/manifest+json", MANIFEST.encode("utf-8"))
            return

        if path == "/icon.svg":
            self._send(200, "image/svg+xml", ICON_SVG.encode("utf-8"))
            return

        if path == "/privacy":
            page = render_legal_page("Privacy Policy", "Effective Date: December 2026 | Domain: ig.srkings.in", PRIVACY_BODY)
            self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
            return

        if path == "/terms":
            page = render_legal_page("Terms of Service", "Effective Date: December 2026 | Domain: ig.srkings.in", TERMS_BODY)
            self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
            return

        if path == "/data-deletion":
            code = (qs.get("code") or [""])[0].strip()
            status_block = ""
            if code:
                with DB_LOCK:
                    conn = get_db()
                    row = conn.execute("SELECT code, status, created_at FROM deletion_requests WHERE code = ?", (code,)).fetchone()
                    conn.close()
                if row:
                    status_block = (
                        f'<div style="padding:14px 16px;border-radius:10px;border:1px solid rgba(16,185,129,.4);background:rgba(16,185,129,.1);margin-bottom:18px;">'
                        f'<strong>Deletion Request Status:</strong> {html.escape(row["status"])}<br/>'
                        f'<code>Code: {html.escape(row["code"])}</code> &bull; {html.escape(row["created_at"])}</div>'
                    )
                else:
                    status_block = (
                        f'<div style="padding:14px 16px;border-radius:10px;border:1px solid rgba(245,158,11,.4);background:rgba(245,158,11,.1);margin-bottom:18px;">'
                        f'Confirmation code <code>{html.escape(code)}</code> was not found or has already been purged.</div>'
                    )
            body = status_block + """
<p>SR KING IG Automation (<code>ig.srkings.in</code>) respects your right to remove your Facebook and Instagram data at any time.</p>
<h2>How to Delete Your Data</h2>
<ol style="color:#a1a1aa;padding-left:20px;">
  <li>Open your <strong>Facebook Account Settings &rarr; Security and Login &rarr; Business Integrations</strong>.</li>
  <li>Select <strong>SR KING IG Automation</strong> and click <strong>Remove</strong>.</li>
  <li>Meta will automatically call our <code>POST /data-deletion</code> callback, which deletes all pending unlock records for your user ID and returns a confirmation code you can verify on this page.</li>
</ol>
<h2>Manual Deletion</h2>
<p>Site administrators can also remove all stored tokens, rules, and logs directly from the self-hosted dashboard or by clearing the SQLite database volume.</p>
"""
            page = render_legal_page("User Data Deletion Instructions", "Meta Platform Data Deletion Compliance | ig.srkings.in", body)
            self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
            return

        if path == "/auth/deauthorize":
            self._json(200, {"ok": True, "endpoint": "deauthorize", "status": "ready"})
            return

        if path == "/auth/callback":
            code = ((qs.get("code") or [""])[0]).split("#")[0]
            st = (qs.get("state") or [""])[0]
            err = (qs.get("error_description") or qs.get("error") or [""])[0]
            born = consume_oauth_state(st)
            if err or not code:
                page = render_callback_page(6, "✕", "Connect Cancel / Failed", err or "Authorization code not received.", False)
            elif not born or time.time() - born > 600:
                page = render_callback_page(6, "⏳", "Link Expired", "Please return to the dashboard and click Connect Instagram again.", False)
            else:
                ok, msg = complete_oauth(code, public_base(self) + "/auth/callback")
                if ok:
                    page = render_callback_page(2, "✓", f"Connected {msg}", "Webhook subscribed. Redirecting to dashboard...", True)
                else:
                    page = render_callback_page(30, "✕", "Connect Failed", msg, False)
            self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
            return

        if path == "/api/connect/url":
            if not self._check_auth():
                self._json(401, {"error": "Unauthorized"})
                return
            redirect_uri = public_base(self) + "/auth/callback"
            if not get_cfg("META_APP_SECRET"):
                self._json(400, {"error": "META_APP_SECRET missing hai — API & PIN Settings mein Meta App Secret save karo."})
                return
            app_id = get_cfg("META_APP_ID") or derive_app_id()
            if not app_id:
                self._json(400, {"error": "Meta App ID missing hai — App Settings > Basic se App ID save karo."})
                return
            config_id = get_cfg("META_LOGIN_CONFIG_ID")
            if not config_id or not config_id.isdigit():
                self._json(400, {"error": "META_LOGIN_CONFIG_ID missing/invalid hai — Meta API setup with Unified Login se numeric Configuration ID save karo."})
                return
            st = issue_oauth_state()
            url = f"https://www.facebook.com/{FB_VER}/dialog/oauth?" + urllib.parse.urlencode({
                "client_id": app_id,
                "config_id": config_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "state": st,
            })
            self._json(200, {"url": url, "redirect_uri": redirect_uri})
            return

        if path == "/webhook":
            mode = (qs.get("hub.mode") or [""])[0]
            token = (qs.get("hub.verify_token") or [""])[0]
            challenge = (qs.get("hub.challenge") or [""])[0]
            if mode == "subscribe" and hmac.compare_digest(token, get_cfg("WEBHOOK_VERIFY_TOKEN")):
                self._send(200, "text/plain; charset=utf-8", challenge.encode("utf-8"))
            else:
                self._send(403, "text/plain; charset=utf-8", b"Forbidden")
            return

        if path == "/api/state":
            if not self._check_auth():
                self._json(401, {"error": "Unauthorized"})
                return
            with DB_LOCK:
                conn = get_db()
                rules = [dict(r) for r in conn.execute("SELECT * FROM rules ORDER BY id DESC").fetchall()]
                logs = [dict(r) for r in conn.execute("SELECT * FROM logs ORDER BY id DESC LIMIT 60").fetchall()]
                conn.close()
            self._json(200, {
                "env": {
                    "token_set": bool(get_cfg("IG_ACCESS_TOKEN")),
                    "user_id_set": bool(get_cfg("IG_USER_ID")),
                    "user_id": get_cfg("IG_USER_ID"),
                    "verify_token": get_cfg("WEBHOOK_VERIFY_TOKEN"),
                    "graph_host": get_cfg("IG_GRAPH_HOST"),
                    "own_username": get_cfg("IG_OWN_USERNAME"),
                    "signature_check": bool(get_cfg("META_APP_SECRET") or get_cfg("IG_APP_SECRET")),
                    "app_id": get_cfg("META_APP_ID"),
                    "login_config_id": get_cfg("META_LOGIN_CONFIG_ID"),
                    "token_kind": get_cfg("IG_TOKEN_KIND"),
                    "app_secret_set": bool(get_cfg("IG_APP_SECRET") or get_cfg("META_APP_SECRET")),
                    "redirect_uri": public_base(self) + "/auth/callback",
                    "token_days_left": (int((_safe_int(get_cfg("IG_TOKEN_EXPIRES"), 0) - time.time()) / 86400) if _safe_int(get_cfg("IG_TOKEN_EXPIRES"), 0) > 0 else None),
                    "persistent_db": DB_PATH != ":memory:" and not DB_PATH.startswith("/tmp"),
                },
                "rules": rules,
                "logs": logs,
            })
            return

        if path == "/api/reels":
            if not self._check_auth():
                self._json(401, {"error": "Unauthorized"})
                return
            group = (qs.get("group") or ["1"])[0] != "0"
            ok, data = fetch_instagram_reels(limit=30, group_pairs=group)
            if not ok:
                self._json(400, {"error": str(data)})
                return
            self._json(200, {"ok": True, "items": data})
            return

        if path == "/":
            self._send(200, "text/html; charset=utf-8", DASHBOARD_HTML.encode("utf-8"))
            return

        self._send(404, "text/plain; charset=utf-8", b"Not Found")

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        raw = self._read_body()

        if path == "/data-deletion":
            sr = self._extract_signed_request(raw)
            ok, info = parse_signed_request(sr)
            if not ok:
                self._json(400, {"error": str(info)})
                return
            uid = str(info.get("user_id") or "")
            code = "del_" + secrets.token_hex(8)
            now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            with DB_LOCK:
                conn = get_db()
                if uid:
                    conn.execute("DELETE FROM pending_unlocks WHERE igsid = ?", (uid,))
                conn.execute("INSERT INTO deletion_requests (code, user_id, status, created_at) VALUES (?, ?, 'COMPLETED', ?)", (code, uid, now))
                conn.commit()
                conn.close()
            add_log("meta-privacy", "", "", "-", "DATA_DELETED", f"code={code} user_id={uid or 'unknown'}")
            self._json(200, {"url": f"{public_base(self)}/data-deletion?code={code}", "confirmation_code": code})
            return

        if path == "/auth/deauthorize":
            sr = self._extract_signed_request(raw)
            ok, info = parse_signed_request(sr)
            if not ok:
                self._json(400, {"error": str(info)})
                return
            uid = str(info.get("user_id") or "")
            if uid and uid == get_cfg("IG_USER_ID"):
                set_cfg({"IG_ACCESS_TOKEN": "", "IG_TOKEN_KIND": ""})
            add_log("meta-auth", "", "", "-", "DEAUTHORIZED", f"user_id={uid or 'unknown'}")
            self._json(200, {"ok": True, "deauthorized": True})
            return

        if path == "/webhook":
            sig = self.headers.get("X-Hub-Signature-256", "")
            if not verify_meta_signature(raw, sig):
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

            try:
                summary = "object=%s entries=%d fields=%s" % (
                    payload.get("object"),
                    len(payload.get("entry", [])),
                    sorted(
                        {c.get("field") for e in payload.get("entry", []) for c in e.get("changes", [])}
                        | {"messaging" for e in payload.get("entry", []) if e.get("messaging")}
                    ),
                )
            except Exception:
                summary = "unparsable structure"
            add_log("meta-webhook", "", "", "-", "WEBHOOK_RAW", summary)
            self._json(200, {"ok": True, "queued": True})
            threading.Thread(target=process_webhook, args=(payload,), daemon=True).start()
            return

        if path == "/api/settings":
            if not self._check_auth():
                self._json(401, {"error": "Unauthorized"})
                return
            data = self._parse(raw)
            if data is None:
                return
            set_cfg(data)
            self._json(200, {"ok": True})
            return

        if path == "/api/rules":
            if not self._check_auth():
                self._json(401, {"error": "Unauthorized"})
                return
            data = self._parse(raw)
            if data is None:
                return
            kw = str(data.get("keyword") or "").strip()
            media_id = str(data.get("media_id") or "").strip()
            dm_text = str(data.get("dm_text") or "").strip()
            pub_reply = str(data.get("public_reply") or "").strip()
            media_label = str(data.get("media_label") or "").strip()
            media_thumb = str(data.get("media_thumb") or "").strip()
            media_permalink = str(data.get("media_permalink") or "").strip()
            try:
                require_follow = 1 if int(data.get("require_follow", 1)) else 0
            except (TypeError, ValueError):
                self._json(400, {"error": "require_follow must be 0 or 1"})
                return
            follow_prompt = str(data.get("follow_prompt") or "").strip()
            if not media_id:
                self._json(400, {"error": "Select a specific Reel (media_id required)"})
                return
            if not kw or not dm_text:
                self._json(400, {"error": "keyword and dm_text required"})
                return
            now = datetime.now(timezone.utc).isoformat()
            with DB_LOCK:
                conn = get_db()
                cur = conn.execute(
                    """INSERT INTO rules
                       (keyword, media_id, media_label, media_thumb, media_permalink, dm_text, public_reply, require_follow, follow_prompt, enabled, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                    (kw, media_id, media_label, media_thumb, media_permalink, dm_text, pub_reply, require_follow, follow_prompt, now),
                )
                conn.commit()
                rid = cur.lastrowid
                conn.close()
            self._json(200, {"ok": True, "id": rid})
            return

        if path == "/api/simulate":
            if not self._check_auth():
                self._json(401, {"error": "Unauthorized"})
                return
            data = self._parse(raw)
            if data is None:
                return
            res = handle_comment_event(
                comment_id=f"sim_{int(time.time())}",
                username=str(data.get("username") or "demo_viewer"),
                comment_text=str(data.get("text") or "APK"),
                media_id=str(data.get("media_id") or ""),
                dry_run=True,
            )
            self._json(200, res)
            return

        if path == "/api/simulate/follow":
            if not self._check_auth():
                self._json(401, {"error": "Unauthorized"})
                return
            data = self._parse(raw)
            if data is None:
                return
            try:
                rid = int(data.get("rule_id")) if data.get("rule_id") is not None else None
            except (TypeError, ValueError):
                self._json(400, {"error": "Invalid rule_id"})
                return
            follows = bool(data.get("follows", True))
            res = handle_follow_verify_event(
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
            if not self._check_auth():
                self._json(401, {"error": "Unauthorized"})
                return
            try:
                rid = int(path.split("/")[-1])
            except ValueError:
                self._json(400, {"error": "Invalid rule ID"})
                return
            data = self._parse(self._read_body())
            if data is None:
                return
            fields = []
            vals = []
            for col in ("keyword", "media_id", "media_label", "media_thumb", "media_permalink", "dm_text", "public_reply", "require_follow", "follow_prompt", "enabled"):
                if col in data:
                    fields.append(f"{col} = ?")
                    if col in ("enabled", "require_follow"):
                        try:
                            vals.append(1 if int(data[col]) else 0)
                        except (TypeError, ValueError):
                            self._json(400, {"error": f"Invalid integer for {col}"})
                            return
                    else:
                        vals.append(str(data[col]).strip())
            if not fields:
                self._json(400, {"error": "No fields to update"})
                return
            vals.append(rid)
            with DB_LOCK:
                conn = get_db()
                cur = conn.execute(f"UPDATE rules SET {', '.join(fields)} WHERE id = ?", vals)
                conn.commit()
                changed = cur.rowcount
                conn.close()
            if not changed:
                self._json(404, {"error": "Rule not found"})
                return
            self._json(200, {"ok": True})
            return
        self._json(404, {"error": "Not Found"})

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path.startswith("/api/rules/"):
            if not self._check_auth():
                self._json(401, {"error": "Unauthorized"})
                return
            try:
                rid = int(path.split("/")[-1])
            except ValueError:
                self._json(400, {"error": "Invalid rule ID"})
                return
            with DB_LOCK:
                conn = get_db()
                cur = conn.execute("DELETE FROM rules WHERE id = ?", (rid,))
                conn.commit()
                deleted = cur.rowcount
                conn.close()
            if not deleted:
                self._json(404, {"error": "Rule not found"})
                return
            self._json(200, {"ok": True})
            return
        self._json(404, {"error": "Not Found"})


def main():
    init_db()
    threading.Thread(target=token_refresher, daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"[SRKingIGDM] Running v{VERSION} on http://127.0.0.1:{PORT}/ (DB: {DB_PATH})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
