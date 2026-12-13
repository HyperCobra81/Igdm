#!/usr/bin/env python3
"""
SR KING Comment-to-DM Auto-Reply Engine v4 (Complete Production Edition)
- 100% Python 3.11 stdlib (Zero external pip dependencies; Hostless.cloud / Docker / Termux ready)
- Per-Reel Visual Picker with automatic Trial + Public pair linking & smart public-thumbnail priority
- Built-in Follow-to-Unlock (Follow Check via Meta User Profile API `is_user_follow_business`)
  - Step 1 (Comment): Sends follow-gate DM with "I'm Following" postback button (with quick-reply fallback)
  - Step 2 (Button tap or "DONE" reply): Verifies live `is_user_follow_business` and unlocks the real DM
- Strict per-Reel isolation, word-boundary multi-keyword matching, anti-loop protection, comment_id dedupe
- In-Dashboard Settings (save token, IG User ID, verify token, PIN without re-deploying)
- Backwards-compatible auto-migrating SQLite schema
"""

import hashlib
import hmac
import json
import os
import re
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

HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8080"))

ENV_DEFAULTS = {
    "IG_ACCESS_TOKEN": os.environ.get("IG_ACCESS_TOKEN", "").strip(),
    "IG_USER_ID": os.environ.get("IG_USER_ID", "").strip(),
    "IG_OWN_USERNAME": os.environ.get("IG_OWN_USERNAME", "srking5306").strip().lower().lstrip("@"),
    "WEBHOOK_VERIFY_TOKEN": os.environ.get("WEBHOOK_VERIFY_TOKEN", "srking_dm_verify_2026").strip(),
    "META_APP_SECRET": os.environ.get("META_APP_SECRET", "").strip(),
    "IG_GRAPH_HOST": os.environ.get("IG_GRAPH_HOST", "graph.facebook.com").strip().rstrip("/"),
    "IG_GRAPH_VERSION": os.environ.get("IG_GRAPH_VERSION", "v21.0").strip(),
    "ADMIN_PIN": os.environ.get("ADMIN_PIN", "5306").strip(),
    "IG_APP_ID": os.environ.get("IG_APP_ID", "").strip(),
    "META_APP_ID": os.environ.get("META_APP_ID", "").strip(),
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
        conn.execute("DELETE FROM logs WHERE id NOT IN (SELECT id FROM logs ORDER BY id DESC LIMIT 100)")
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
    """
    Checks Meta Instagram User Profile API `is_user_follow_business`.
    Returns (True, detail) if following, (False, detail) if not following,
    or (None, error_detail) if Meta refuses/errors so we can fail open safely.
    """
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
    """
    Groups identical Trial + Public Reel pairs into 1 clean card while preferring the
    highest-engagement (public) Reel's thumbnail & permalink so stale/archived entries
    never override the real public Reel thumbnail.
    """
    grouped = []
    by_fp: dict[str, dict] = {}
    for m in items:
        fp = caption_fingerprint(m.get("caption", ""))
        eng_score = int(m.get("like_count") or 0) * 10 + int(m.get("comments_count") or 0) * 20
        if fp and fp in by_fp:
            grp = by_fp[fp]
            if m["id"] not in grp["ids"]:
                grp["ids"].append(m["id"])
            # Prefer public/higher-engagement Reel's thumbnail & permalink (or newest if tied)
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
        return False, "Set IG_ACCESS_TOKEN first in API Settings."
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
        return False, ("Meta ne har host/ID combination reject kiya - token is account ka nahi lag raha. "
                       "Settings tab mein 'Connect Instagram' button se dubara connect karo. Details: " + " || ".join(attempts))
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
        # Try interactive postback button first (ManyChat-style Follow Gate)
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
            # Clean fallback to text + quick_reply if button template is rejected
            dm_ok, dm_resp = send_ig_message({
                "recipient": {"comment_id": comment_id},
                "message": {"text": build_follow_gate_text(rule, with_button=False)},
            })
        # Extract recipient_id (IGSID) returned by Meta so we can track pending unlock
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
    """Handles Step 2 when user taps 'I'm Following' button or replies 'DONE' in DM."""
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

    # Fail-closed: unlock ONLY when Meta confirms the follow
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
        note = "Follow verified"
        status = "DM_UNLOCKED" if ok else "DM_ERROR"
        add_log(uname, trigger_text or "I'm Following", rule["media_id"], rule["keyword"], status, f"{note} | {resp[:160]}")
        return {"status": status, "unlocked": ok, "detail": resp}

    # Not following yet!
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


def verify_meta_signature(raw_body: bytes, sig_header: str) -> bool:
    secrets = [x for x in (get_cfg("META_APP_SECRET"), get_cfg("IG_APP_SECRET")) if x]
    if not secrets:
        return True
    if not sig_header or not sig_header.startswith("sha256="):
        return False
    for sec in secrets:
        expected = "sha256=" + hmac.new(sec.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected, sig_header.strip()):
            return True
    return False


# ================= Instagram OAuth ("Connect Instagram" like ManyChat) =================
OAUTH_STATES: dict = {}
FB_SCOPES = "pages_show_list,pages_read_engagement,pages_manage_metadata,pages_messaging,instagram_basic,instagram_manage_comments,instagram_manage_messages,business_management"


def public_base(handler) -> str:
    env = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
    if env:
        return env
    host = (handler.headers.get("X-Forwarded-Host") or handler.headers.get("Host") or "localhost").split(",")[0].strip()
    proto = (handler.headers.get("X-Forwarded-Proto") or ("http" if host.startswith(("localhost", "127.")) else "https")).split(",")[0].strip()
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


FB_VER = "v21.0"


def derive_app_id() -> str:
    """The saved token already knows which Meta app it belongs to - no need to type the App ID."""
    tok = get_cfg("IG_ACCESS_TOKEN")
    if not tok:
        return ""
    ok, r = http_json(f"https://graph.facebook.com/{FB_VER}/app?" + urllib.parse.urlencode({"access_token": tok}))
    if ok and isinstance(r, dict) and r.get("id"):
        set_cfg({"META_APP_ID": str(r["id"])})
        return str(r["id"])
    return ""


def complete_oauth(code: str, redirect_uri: str) -> tuple[bool, str]:
    app_id = get_cfg("META_APP_ID")
    secret = get_cfg("META_APP_SECRET")
    q = urllib.parse.urlencode({"client_id": app_id, "redirect_uri": redirect_uri, "client_secret": secret, "code": code})
    ok, r = http_json(f"https://graph.facebook.com/{FB_VER}/oauth/access_token?" + q)
    if not ok or not isinstance(r, dict) or not r.get("access_token"):
        return False, f"Code exchange failed: {r}"
    user_tok = r["access_token"]
    ok, ll = http_json(f"https://graph.facebook.com/{FB_VER}/oauth/access_token?" + urllib.parse.urlencode(
        {"grant_type": "fb_exchange_token", "client_id": app_id, "client_secret": secret, "fb_exchange_token": user_tok}))
    if ok and isinstance(ll, dict) and ll.get("access_token"):
        user_tok = ll["access_token"]   # long-lived user token -> page tokens below never expire
    ok, acc = http_json(f"https://graph.facebook.com/{FB_VER}/me/accounts?" + urllib.parse.urlencode(
        {"fields": "id,name,access_token,instagram_business_account{id,username}", "limit": "50", "access_token": user_tok}))
    pages = [x for x in (acc.get("data") if ok and isinstance(acc, dict) else []) or [] if x.get("instagram_business_account")]
    if not pages:
        return False, ("Koi Facebook Page nahi mila jisse Instagram Business/Creator account linked ho. "
                       "Instagram app > Settings > Account type and tools > Page connect karo, phir dubara try karo. "
                       f"(Meta reply: {str(acc)[:150]})")
    cur = get_cfg("IG_USER_ID")
    page = next((x for x in pages if x["instagram_business_account"].get("id") == cur), pages[0])
    ig = page["instagram_business_account"]
    set_cfg({"IG_ACCESS_TOKEN": page["access_token"], "IG_USER_ID": str(ig.get("id") or ""), "IG_GRAPH_HOST": "graph.facebook.com",
             "IG_TOKEN_KIND": "page", "IG_TOKEN_EXPIRES": "", "IG_OWN_USERNAME": str(ig.get("username") or get_cfg("IG_OWN_USERNAME"))})
    sub_ok, sub = http_json(f"https://graph.facebook.com/{FB_VER}/{page['id']}/subscribed_apps?" + urllib.parse.urlencode(
        {"subscribed_fields": "messages,messaging_postbacks", "access_token": page["access_token"]}), b"", "POST")
    others = ", ".join("@" + str(x["instagram_business_account"].get("username")) for x in pages if x is not page)
    add_log("system", "", "", "-", "CONNECTED",
            f"@{ig.get('username')} via Page '{page.get('name')}' | DM webhook subscribe: {'ok' if sub_ok else str(sub)[:140]}"
            + (f" | other accounts: {others}" if others else ""))
    return True, "@" + str(ig.get("username") or ig.get("id"))


def token_refresher():
    while True:
        time.sleep(6 * 3600)
        try:
            exp = int(get_cfg("IG_TOKEN_EXPIRES") or 0)
            tok = get_cfg("IG_ACCESS_TOKEN")
            if tok and exp and exp - time.time() < 15 * 86400 and get_cfg("IG_GRAPH_HOST") == "graph.instagram.com":
                ok, r = http_json("https://graph.instagram.com/refresh_access_token?" + urllib.parse.urlencode(
                    {"grant_type": "ig_refresh_token", "access_token": tok}))
                if ok and isinstance(r, dict) and r.get("access_token"):
                    set_cfg({"IG_ACCESS_TOKEN": r["access_token"], "IG_TOKEN_EXPIRES": str(int(time.time()) + int(r.get("expires_in") or 5184000))})
                    add_log("system", "", "", "-", "TOKEN_REFRESHED", "Auto-refreshed for 60 more days")
                else:
                    add_log("system", "", "", "-", "TOKEN_REFRESH_FAILED", str(r)[:200])
        except Exception as e:
            add_log("system", "", "", "-", "TOKEN_REFRESH_FAILED", repr(e)[:200])


MANIFEST = json.dumps({"name": "SR KING IG DM", "short_name": "SR KING", "start_url": "/", "display": "standalone",
                       "background_color": "#07060d", "theme_color": "#07060d",
                       "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"}]})
ICON_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
            '<stop offset="0" stop-color="#ff4fa3"/><stop offset=".55" stop-color="#a78bfa"/><stop offset="1" stop-color="#fb923c"/></linearGradient></defs>'
            '<rect width="512" height="512" fill="#07060d"/><rect x="64" y="64" width="384" height="384" rx="110" fill="url(#g)"/>'
            '<text x="256" y="320" font-size="190" font-family="Arial" font-weight="900" text-anchor="middle" fill="#fff">SR</text></svg>')

CALLBACK_PAGE = """<!DOCTYPE html><html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="%(delay)s;url=/"><title>Instagram connect</title></head>
<body style="margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#07060d;color:#f5f3ff;font-family:system-ui,sans-serif;text-align:center;padding:24px">
<div><div style="font-size:64px">%(icon)s</div><h2 style="margin:8px 0">%(title)s</h2><p style="opacity:.75;max-width:420px;word-break:break-word">%(msg)s</p>
<a href="/" style="color:#a78bfa">Dashboard kholo</a></div></body></html>"""


DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
  <meta name="theme-color" content="#07060d" />
  <meta name="mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
  <link rel="manifest" href="/manifest.json" />
  <link rel="icon" href="/icon.svg" type="image/svg+xml" />
  <title>SR KING | Comment-to-DM v5</title>
  <style>
    :root {
      --ink: #f5f3ff; --muted: rgba(245,243,255,.66); --border: rgba(255,255,255,.13);
      --pink: #ff4fa3; --violet: #a78bfa; --orange: #fb923c; --green: #34d399; --red: #fb7185;
      --brass: #fbbf6a; --grad: linear-gradient(120deg, #ff4fa3, #a78bfa 55%, #fb923c);
    }
    * { box-sizing: border-box; }
    html { background: radial-gradient(1200px 700px at 78% -10%, #2a1346 0%, transparent 60%),
                       radial-gradient(900px 600px at -10% 110%, #3a1230 0%, transparent 55%), #07060d; min-height: 100%; }
    body { margin: 0; color: var(--ink); line-height: 1.5; padding: 22px 14px 80px;
           font-family: Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }
    #bg3d { position: fixed; inset: 0; width: 100%; height: 100%; z-index: 0; pointer-events: none; }
    .wrap { position: relative; z-index: 1; max-width: 980px; margin: 0 auto; perspective: 1400px; }
    header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px;
             padding: 18px 22px; margin-bottom: 22px; border-radius: 22px; border: 1px solid var(--border);
             background: linear-gradient(145deg, rgba(255,255,255,.10), rgba(255,255,255,.03));
             backdrop-filter: blur(20px) saturate(150%); -webkit-backdrop-filter: blur(20px) saturate(150%);
             box-shadow: 0 30px 60px -28px rgba(0,0,0,.85), inset 0 1px 0 rgba(255,255,255,.22);
             transform: translateZ(30px); }
    h1 { margin: 2px 0 0; font-size: 1.55rem; font-weight: 800; letter-spacing: .01em;
         background: var(--grad); -webkit-background-clip: text; background-clip: text; color: transparent; }
    .tag { font-family: ui-monospace, monospace; font-size: .74rem; color: var(--brass); letter-spacing: .12em; text-transform: uppercase; }
    .live { display: inline-flex; align-items: center; gap: 7px; font: 700 .72rem ui-monospace, monospace; letter-spacing: .14em;
            padding: 6px 11px; border-radius: 99px; border: 1px solid rgba(52,211,153,.5); color: var(--green); background: rgba(52,211,153,.08); }
    .live i { width: 8px; height: 8px; border-radius: 50%; background: var(--green); box-shadow: 0 0 0 0 rgba(52,211,153,.7); animation: ping 1.6s infinite; }
    .live.off { color: var(--red); border-color: rgba(251,113,133,.5); background: rgba(251,113,133,.08); }
    .live.off i { background: var(--red); animation: none; }
    @keyframes ping { 70% { box-shadow: 0 0 0 9px rgba(52,211,153,0); } 100% { box-shadow: 0 0 0 0 rgba(52,211,153,0); } }
    .card { position: relative; padding: 22px; margin-bottom: 20px; border-radius: 22px; border: 1px solid var(--border);
            background: linear-gradient(150deg, rgba(255,255,255,.085), rgba(255,255,255,.025));
            backdrop-filter: blur(18px) saturate(140%); -webkit-backdrop-filter: blur(18px) saturate(140%);
            box-shadow: 0 26px 50px -26px rgba(0,0,0,.85), 0 2px 0 rgba(255,255,255,.04), inset 0 1px 0 rgba(255,255,255,.2);
            animation: rise .6s cubic-bezier(.2,.8,.2,1) both; }
    .card::before { content: ''; position: absolute; inset: 0; border-radius: inherit; padding: 1px; pointer-events: none;
            background: linear-gradient(140deg, rgba(255,79,163,.5), transparent 35%, transparent 65%, rgba(167,139,250,.45));
            -webkit-mask: linear-gradient(#000 0 0) content-box, linear-gradient(#000 0 0); -webkit-mask-composite: xor; mask-composite: exclude; }
    @keyframes rise { from { opacity: 0; transform: translateY(26px) rotateX(8deg); } to { opacity: 1; transform: none; } }
    .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 14px; }
    label { display: block; font-size: .72rem; font-family: ui-monospace, monospace; color: var(--brass); margin-bottom: 6px; text-transform: uppercase; letter-spacing: .06em; }
    input, textarea, select { width: 100%; color: var(--ink); font: inherit; font-size: .92rem; padding: 11px 13px; border-radius: 12px;
            background: rgba(6,5,14,.55); border: 1px solid var(--border); outline: none; transition: border-color .2s, box-shadow .2s;
            box-shadow: inset 0 2px 6px rgba(0,0,0,.45); }
    input:focus, textarea:focus, select:focus { border-color: var(--violet); box-shadow: inset 0 2px 6px rgba(0,0,0,.45), 0 0 0 3px rgba(167,139,250,.25); }
    select option { background: #120d1f; }
    textarea { min-height: 80px; resize: vertical; }
    button { cursor: pointer; font: 700 .86rem inherit; font-family: inherit; color: #fff; padding: 10px 18px; border-radius: 12px; border: 0;
            background: var(--grad); box-shadow: 0 10px 22px -8px rgba(255,79,163,.7), inset 0 1px 0 rgba(255,255,255,.4), inset 0 -3px 0 rgba(0,0,0,.18);
            transition: transform .15s, box-shadow .15s, filter .15s; }
    button:hover { transform: translateY(-2px); filter: brightness(1.08); }
    button:active { transform: translateY(1px); box-shadow: 0 3px 8px -4px rgba(255,79,163,.7), inset 0 2px 4px rgba(0,0,0,.25); }
    button.outline { background: rgba(255,255,255,.06); box-shadow: inset 0 1px 0 rgba(255,255,255,.18); border: 1px solid var(--border); color: var(--ink); }
    button.sm { padding: 6px 12px; font-size: .76rem; border-radius: 10px; }
    button.danger { background: rgba(251,113,133,.1); color: var(--red); border: 1px solid rgba(251,113,133,.45); box-shadow: none; }
    .status-row { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
    .pill { display: inline-block; padding: 5px 11px; border-radius: 99px; font: .74rem ui-monospace, monospace; border: 1px solid var(--border); background: rgba(255,255,255,.05); }
    .ok { border-color: rgba(52,211,153,.55); color: var(--green); background: rgba(52,211,153,.09); box-shadow: 0 0 14px -4px rgba(52,211,153,.6); }
    .warn { border-color: rgba(251,113,133,.55); color: var(--red); background: rgba(251,113,133,.09); box-shadow: 0 0 14px -4px rgba(251,113,133,.6); }
    .brass-pill { border-color: rgba(251,191,106,.55); color: var(--brass); background: rgba(251,191,106,.09); }
    .pair-badge { display: inline-block; font: .66rem ui-monospace, monospace; padding: 2px 8px; border-radius: 99px; color: var(--brass); border: 1px solid rgba(251,191,106,.5); margin-bottom: 6px; }
    .reel-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(168px, 1fr)); gap: 16px; margin-top: 14px; perspective: 1000px; }
    .reel-card { cursor: pointer; padding: 10px; border-radius: 16px; border: 1px solid var(--border); background: rgba(10,8,20,.55);
            transform-style: preserve-3d; transition: transform .25s ease-out, box-shadow .25s, border-color .25s; will-change: transform;
            box-shadow: 0 16px 30px -18px rgba(0,0,0,.9); }
    .reel-card:hover { border-color: rgba(167,139,250,.7); box-shadow: 0 28px 44px -18px rgba(167,139,250,.45); }
    .reel-card.selected { border-color: var(--pink); background: rgba(255,79,163,.1); box-shadow: 0 0 0 2px rgba(255,79,163,.45), 0 28px 44px -18px rgba(255,79,163,.55); }
    .reel-thumb { display: block; width: 100%; aspect-ratio: 9/14; object-fit: cover; border-radius: 11px; background: rgba(255,255,255,.06); margin-bottom: 8px; }
    .reel-cap { font-size: .78rem; line-height: 1.35; }
    .reel-meta { font: .68rem ui-monospace, monospace; color: var(--muted); margin-top: 4px; word-break: break-all; }
    .reel-link { color: var(--violet); font-size: .72rem; text-decoration: none; }
    .rule-item, .log-item { padding: 14px 16px; margin-top: 12px; border-radius: 16px; border: 1px solid var(--border); background: rgba(10,8,20,.5);
            transform-style: preserve-3d; transition: transform .25s ease-out, box-shadow .25s; box-shadow: 0 14px 26px -18px rgba(0,0,0,.9); }
    .log-item { animation: slidein .45s cubic-bezier(.2,.8,.2,1) both; }
    @keyframes slidein { from { opacity: 0; transform: translateX(-18px); } to { opacity: 1; transform: none; } }
    .rule-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
    .kw { font: 800 1rem ui-monospace, monospace; background: var(--grad); -webkit-background-clip: text; background-clip: text; color: transparent; }
    .muted { color: var(--muted); font-size: .84rem; }
    .hidden { display: none !important; }
    .mono { font: .8rem ui-monospace, monospace; word-break: break-word; }
    .row-actions { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
    .selected-banner { margin-top: 14px; padding: 12px 14px; border-radius: 14px; display: flex; justify-content: space-between; align-items: center; gap: 12px;
            border: 1px solid rgba(255,79,163,.5); background: rgba(255,79,163,.09); }
    .check-row { display: flex; align-items: center; gap: 9px; margin-top: 12px; font-size: .86rem; }
    .check-row input { width: auto; accent-color: var(--pink); }
    body { padding-top: calc(14px + env(safe-area-inset-top)); padding-bottom: calc(104px + env(safe-area-inset-bottom)); }
    .tab-hidden { display: none !important; }
    #tabbar { position: fixed; left: 12px; right: 12px; bottom: calc(10px + env(safe-area-inset-bottom)); z-index: 20; display: flex; gap: 4px;
            max-width: 520px; margin: 0 auto; padding: 8px; border-radius: 26px; border: 1px solid var(--border);
            background: rgba(18,13,31,.74); backdrop-filter: blur(24px) saturate(160%); -webkit-backdrop-filter: blur(24px) saturate(160%);
            box-shadow: 0 22px 44px -10px rgba(0,0,0,.85), inset 0 1px 0 rgba(255,255,255,.2); }
    #app-panel.hidden + #tabbar { display: none; }
    #tabbar button { flex: 1; display: flex; flex-direction: column; align-items: center; gap: 2px; padding: 8px 2px; font-size: .68rem;
            border-radius: 18px; background: transparent; box-shadow: none; color: var(--muted); }
    #tabbar button b { font-size: 1.3rem; line-height: 1; }
    #tabbar button.active { color: #fff; background: linear-gradient(145deg, rgba(255,79,163,.38), rgba(167,139,250,.3));
            box-shadow: inset 0 1px 0 rgba(255,255,255,.3), 0 8px 18px -8px rgba(255,79,163,.8); }
    .connect-box { padding: 16px; margin: 14px 0 6px; border-radius: 18px; border: 1px solid rgba(255,79,163,.4);
            background: linear-gradient(145deg, rgba(255,79,163,.14), rgba(167,139,250,.08)); }
    .connect-title { font-weight: 800; font-size: 1.3rem; margin-bottom: 4px; }
    .connect-box { text-align: center; padding: 28px 18px; margin-top: 4px; }
    .adv { margin-top: 18px; border-top: 1px solid var(--border); padding-top: 10px; }
    .adv > summary { cursor: pointer; color: var(--brass); font: .76rem ui-monospace, monospace; letter-spacing: .08em; text-transform: uppercase; padding: 8px 0; }
    button.big { width: 100%; margin-top: 12px; padding: 15px; font-size: 1rem; border-radius: 16px; }
    @media (max-width: 600px) { .card { padding: 16px; border-radius: 20px; } header { padding: 14px 16px; border-radius: 20px; } h1 { font-size: 1.25rem; } }
    @media (prefers-reduced-motion: reduce) { * { animation: none !important; transition: none !important; } }
  </style>
</head>
<body>
  <canvas id="bg3d"></canvas>
  <div class="wrap">
    <header>
      <div>
        <div class="tag">SR KING SELF-HOSTED ENGINE V5</div>
        <h1>Per-Reel Comment-to-DM + Follow Gate</h1>
      </div>
      <div class="row-actions"><span class="live off" id="live-badge"><i></i><b id="live-txt">OFFLINE</b></span><div id="auth-controls" class="row-actions"></div></div>
    </header>

    <section id="login-box" class="card">
      <div class="tag">ADMIN ACCESS</div>
      <p class="muted">Enter your ADMIN_PIN (default: 5306) to manage per-Reel auto-DM rules, Follow Gate, and API settings.</p>
      <div style="display:flex; gap:10px; max-width:360px;">
        <input type="password" id="pin-input" placeholder="Enter PIN" />
        <button id="login-btn">Unlock</button>
      </div>
      <p id="login-err" class="muted" style="color:var(--red); margin-top:8px;"></p>
    </section>

    <div id="app-panel" class="hidden">
      <section class="card">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
          <div class="tag">META WEBHOOK &amp; API STATUS</div>
          <button id="toggle-settings-btn" class="outline sm">Edit Token / Settings</button>
        </div>
        <div class="connect-box">
          <div class="connect-title" id="connect-title">Instagram connect nahi hai</div>
          <div class="muted" id="connect-sub">1 tap mein connect karo - token copy-paste ki zarurat nahi.</div>
          <button id="connect-btn" class="big">Connect Instagram</button>
          <div class="mono muted" id="connect-msg" style="margin-top:8px;"></div>
        </div>
        <div class="mono" style="margin-top:8px;">
          Callback URL: <strong id="cb-url"></strong>
        </div>
        <div class="muted" style="margin-top:4px; font-size:0.78rem;">
          Meta Step 3 Webhook fields needed: <strong>comments</strong> + <strong>messages</strong> + <strong>messaging_postbacks</strong>
        </div>
        <div class="status-row" id="env-status"></div>

        <div id="settings-drawer" class="hidden" style="margin-top:16px; padding-top:16px; border-top:1px solid var(--border);">
          <div class="tag" style="margin-bottom:10px;">SAVE META CREDENTIALS (NO RE-DEPLOY NEEDED)</div>
          <div class="grid-2">
            <div>
              <label>IG_ACCESS_TOKEN</label>
              <input id="s-token" type="password" placeholder="Paste Meta Access Token (leave blank to keep current)" />
            </div>
            <div>
              <label>IG_USER_ID</label>
              <input id="s-uid" placeholder="Numeric Instagram Account ID" />
            </div>
            <div>
              <label>WEBHOOK_VERIFY_TOKEN</label>
              <input id="s-verify" placeholder="srking_dm_verify_2026" />
            </div>
            <div>
              <label>INSTAGRAM API HOST</label>
              <select id="s-host">
                <option value="graph.facebook.com">graph.facebook.com (Instagram DM via Meta Unified Login)</option>
                <option value="graph.instagram.com">graph.instagram.com (Instagram Direct Login)</option>
              </select>
            </div>
            <div>
              <label>OWN USERNAME (ANTI-LOOP)</label>
              <input id="s-own" placeholder="srking5306" />
            </div>
            <div>
              <label>META_APP_SECRET (WEBHOOK SECURITY)</label>
              <input id="s-secret" type="password" placeholder="App Settings -> Basic -> App Secret (blank = keep)" />
            </div>
            <div>
              <label>META APP ID (AUTO-DETECT HOTA HAI, SIRF ZARURAT PE)</label>
              <input id="s-appid" placeholder="App settings -> Basic -> App ID" />
            </div>
            <div>
              <label>NEW ADMIN PIN (OPTIONAL)</label>
              <input id="s-pin" type="password" placeholder="Leave blank to keep current PIN" />
            </div>
          </div>
          <div style="margin-top:12px; display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
            <button id="save-settings-btn">Save Settings</button>
            <span id="settings-msg" class="mono muted"></span>
          </div>
        </div>
      </section>

      <section class="card">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
          <div class="tag">STEP 1: PICK A REEL (TRIAL + PUBLIC AUTO-LINKED)</div>
          <button id="load-reels-btn" class="sm">Load My Instagram Reels</button>
        </div>
        <div class="check-row">
          <input type="checkbox" id="group-pairs-chk" checked />
          <label for="group-pairs-chk" style="margin:0; color:var(--muted); text-transform:none; font-family:inherit; font-size:0.84rem;">
            Auto-link Trial + Public pairs (uses public Reel thumbnail automatically)
          </label>
        </div>
        <div id="reels-status" class="mono muted" style="margin-top:8px;"></div>
        <div id="reels-grid" class="reel-grid hidden"></div>

        <div id="selected-reel-box" class="selected-banner hidden">
          <div>
            <div class="tag" id="sel-reel-badge">SELECTED REEL</div>
            <div id="sel-reel-label" style="font-size:0.9rem; margin-top:2px;"></div>
            <div id="sel-reel-id" class="mono muted"></div>
          </div>
          <button id="clear-reel-btn" class="outline sm">Change</button>
        </div>

        <div style="margin-top:16px; padding-top:16px; border-top:1px solid var(--border);">
          <div class="tag" id="form-title">STEP 2: SET KEYWORD, FOLLOW CHECK &amp; AUTO-DM</div>
          <input type="hidden" id="edit-rule-id" value="" />
          <div class="grid-2" style="margin-top:12px;">
            <div>
              <label>Specific Reel Media ID(s)</label>
              <input id="r-media" placeholder="Click a Reel above (Trial+Public auto-linked)" />
            </div>
            <div>
              <label>Trigger Keyword(s) (comma separated)</label>
              <input id="r-kw" placeholder="APK, OPENCODE, LINK" />
            </div>
          </div>

          <div class="check-row">
            <input type="checkbox" id="r-req-follow" checked />
            <label for="r-req-follow" style="margin:0; color:var(--ink); text-transform:none; font-family:inherit; font-size:0.86rem;">
              <strong>Require Follow to Unlock DM</strong> (Checks real follow status before sending link)
            </label>
          </div>
          <div id="follow-prompt-box" style="margin-top:10px;">
            <label>Follow-Gate Message (Optional — leave blank for default Hinglish prompt)</label>
            <input id="r-follow-prompt" placeholder="Hey! Link unlock karne ke liye pehle @srking5306 ko Follow karo, phir neeche button dabao." />
          </div>

          <div style="margin-top:12px;">
            <label>Final Unlocked Auto-DM Message (Sent after Follow Check passes)</label>
            <textarea id="r-dm" placeholder="Here is the direct guide & commands: https://srkings.in"></textarea>
          </div>
          <div style="margin-top:12px;">
            <label>Public Comment Reply (Optional, e.g. Check your DM!)</label>
            <input id="r-pub" placeholder="Check your DM!" />
          </div>
          <div class="check-row">
            <input type="checkbox" id="r-all-reels" />
            <label for="r-all-reels" style="margin:0; color:var(--muted); text-transform:none; font-family:inherit; font-size:0.82rem;">
              Fallback mode: apply to ALL Reels (*) — keep unchecked for strict per-Reel isolation
            </label>
          </div>
          <div style="margin-top:14px; display:flex; gap:10px; flex-wrap:wrap;">
            <button id="add-rule-btn">Save Per-Reel Rule</button>
            <button id="cancel-edit-btn" class="outline hidden">Cancel Edit</button>
            <button id="sim-btn" class="outline">Test Simulate</button>
          </div>
          <div id="sim-out" class="mono muted" style="margin-top:10px;"></div>
        </div>
      </section>

      <section class="card">
        <div class="tag">SAVED PER-REEL RULES</div>
        <div id="rules-list"></div>
      </section>

      <section class="card">
        <div style="display:flex; justify-content:space-between; align-items:center;">
          <div class="tag">LIVE WEBHOOK ACTIVITY LOG</div>
          <button id="refresh-btn" class="outline sm">Refresh</button>
        </div>
        <div id="logs-list"></div>
      </section>
    </div>
  </div>

  <script src="https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"></script>
  <script>
    (function () {
      try {
        if (!window.THREE) return;
        var cv = document.getElementById('bg3d');
        var R = new THREE.WebGLRenderer({ canvas: cv, antialias: true, alpha: true });
        R.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
        var S = new THREE.Scene();
        S.fog = new THREE.FogExp2(0x07060d, 0.04);
        var C = new THREE.PerspectiveCamera(50, 1, 0.1, 100);
        C.position.z = 9;
        var knot = new THREE.Mesh(new THREE.TorusKnotGeometry(1.7, 0.5, 240, 36),
          new THREE.MeshPhysicalMaterial({ color: 0xb06cff, metalness: 0.55, roughness: 0.16, clearcoat: 1, clearcoatRoughness: 0.06 }));
        knot.position.set(4.2, 0.6, -3);
        S.add(knot);
        var ico = new THREE.Mesh(new THREE.IcosahedronGeometry(1, 1),
          new THREE.MeshPhysicalMaterial({ color: 0xff5a8f, metalness: 0.35, roughness: 0.14, clearcoat: 1, flatShading: true }));
        ico.position.set(-5, -2, -4);
        S.add(ico);
        var ring = new THREE.Mesh(new THREE.TorusGeometry(1.2, 0.14, 24, 120),
          new THREE.MeshPhysicalMaterial({ color: 0xfb923c, metalness: 0.7, roughness: 0.2, clearcoat: 1 }));
        ring.position.set(-3.5, 3, -5);
        S.add(ring);
        S.add(new THREE.AmbientLight(0x6a5a9a, 0.55));
        var l1 = new THREE.PointLight(0xff3d9a, 2.2, 40); l1.position.set(6, 4, 6); S.add(l1);
        var l2 = new THREE.PointLight(0x4f8bff, 2.0, 40); l2.position.set(-7, -3, 5); S.add(l2);
        var l3 = new THREE.PointLight(0xffb36b, 1.6, 40); l3.position.set(0, 6, 2); S.add(l3);
        var N = 380, pos = new Float32Array(N * 3), i;
        for (i = 0; i < N; i++) { pos[i*3] = (Math.random()-.5)*30; pos[i*3+1] = (Math.random()-.5)*20; pos[i*3+2] = (Math.random()-.5)*20 - 4; }
        var g = new THREE.BufferGeometry();
        g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
        var pts = new THREE.Points(g, new THREE.PointsMaterial({ color: 0xd8c8ff, size: 0.05, transparent: true, opacity: 0.8 }));
        S.add(pts);
        var mx = 0, my = 0, sy = 0;
        window.addEventListener('pointermove', function (e) { mx = e.clientX / innerWidth - .5; my = e.clientY / innerHeight - .5; });
        window.addEventListener('scroll', function () { sy = window.scrollY / Math.max(1, document.body.scrollHeight); });
        function size() { R.setSize(innerWidth, innerHeight, false); C.aspect = innerWidth / innerHeight; C.updateProjectionMatrix(); }
        window.addEventListener('resize', size); size();
        var reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
        function tick(t) {
          t *= 0.001;
          knot.rotation.x = t * 0.25; knot.rotation.y = t * 0.35;
          ico.rotation.x = t * 0.3; ico.rotation.y = -t * 0.22; ico.position.y = -2 + Math.sin(t) * 0.35;
          ring.rotation.x = t * 0.5; ring.rotation.y = t * 0.2;
          pts.rotation.y = t * 0.012;
          C.position.x += (mx * 1.6 - C.position.x) * 0.05;
          C.position.y += (-my * 1.1 - sy * 3 - C.position.y) * 0.05;
          C.lookAt(0, -sy * 2, 0);
          R.render(S, C);
          if (!reduce && !document.hidden) requestAnimationFrame(tick); else if (!reduce) setTimeout(function () { requestAnimationFrame(tick); }, 500);
        }
        requestAnimationFrame(tick);
      } catch (e) { /* background is optional */ }
    })();

    // 3D tilt on reel / rule cards
    (function () {
      if (!window.matchMedia || !matchMedia('(hover: hover)').matches) return;
      var cur = null;
      document.addEventListener('mousemove', function (e) {
        var el = e.target.closest ? e.target.closest('.reel-card, .rule-item') : null;
        if (cur && cur !== el) cur.style.transform = '';
        cur = el;
        if (!el) return;
        var r = el.getBoundingClientRect();
        var x = (e.clientX - r.left) / r.width - .5, y = (e.clientY - r.top) / r.height - .5;
        el.style.transform = 'perspective(700px) rotateX(' + (-y * 9).toFixed(2) + 'deg) rotateY(' + (x * 11).toFixed(2) + 'deg) translateZ(10px)';
      });
      document.addEventListener('mouseleave', function () { if (cur) cur.style.transform = ''; });
    })();
  </script>
  <script>
    let PIN = sessionStorage.getItem('srk_igdm_pin') || '';
    let selectedReel = { id: '', label: '', thumb: '', permalink: '', pair_count: 1 };
    let cachedRules = [];

    const loginBox = document.getElementById('login-box');
    const appPanel = document.getElementById('app-panel');
    document.getElementById('cb-url').textContent = 'https://' + window.location.host + '/webhook';

    function esc(s) {
      return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    }

    async function api(path, opts = {}) {
      const headers = Object.assign({ 'Content-Type': 'application/json', 'X-Admin-Pin': PIN }, opts.headers || {});
      const res = await fetch(path, Object.assign({}, opts, { headers }));
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || 'Request failed');
      return data;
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

    async function loadState(live = false) {
      const data = await api('/api/state');
      cachedRules = data.rules || [];
      loginBox.classList.add('hidden');
      appPanel.classList.remove('hidden');
      setLive(true);
      document.getElementById('auth-controls').innerHTML = '<button class="outline sm" id="logout-btn">Lock</button>';
      document.getElementById('logout-btn').onclick = () => {
        sessionStorage.removeItem('srk_igdm_pin');
        PIN = '';
        location.reload();
      };

      const env = data.env;
      document.getElementById('env-status').innerHTML = `
        <span class="pill ${env.token_set ? 'ok' : 'warn'}">IG_ACCESS_TOKEN: ${env.token_set ? 'SET' : 'MISSING'}</span>
        <span class="pill ${env.user_id_set ? 'ok' : 'warn'}">IG_USER_ID: ${env.user_id_set ? 'SET (' + esc(env.user_id) + ')' : 'MISSING'}</span>
        <span class="pill ok">VERIFY_TOKEN: ${esc(env.verify_token)}</span>
        <span class="pill ok">IG API: ${esc(env.graph_host)}</span>
        <span class="pill ${env.signature_check ? 'ok' : 'warn'}">SIGNATURE CHECK: ${env.signature_check ? 'ON' : 'OFF (set META_APP_SECRET)'}</span>
        <span class="pill ${env.persistent_db ? 'ok' : 'warn'}">DB: ${env.persistent_db ? 'PERSISTENT' : 'TEMPORARY - rules lost on restart'}</span>
      `;

      renderConnect(env);
      if (!live) {
        document.getElementById('s-appid').value = env.app_id || '';
        document.getElementById('s-uid').value = env.user_id || '';
        document.getElementById('s-verify').value = env.verify_token || '';
        document.getElementById('s-host').value = env.graph_host || 'graph.facebook.com';
        document.getElementById('s-own').value = env.own_username || 'srking5306';
      }

      const rulesEl = document.getElementById('rules-list');
      if (!live) rulesEl.innerHTML = cachedRules.length ? cachedRules.map(r => {
        const idCount = r.media_id === '*' ? 0 : r.media_id.split(',').filter(Boolean).length;
        const badgeText = r.media_id === '*' ? 'ALL REELS (*)' : (idCount > 1 ? `${idCount} REELS LINKED` : 'REEL: ' + esc(r.media_id));
        return `
        <div class="rule-item" style="opacity:${r.enabled ? '1' : '0.55'};">
          <div class="rule-head">
            <div class="row-actions">
              <span class="kw">${esc(r.keyword)}</span>
              <span class="pill ${r.media_id === '*' ? 'warn' : 'ok'}" style="font-size:0.72rem;">${badgeText}</span>
              <span class="pill ${r.require_follow ? 'brass-pill' : ''}" style="font-size:0.72rem;">${r.require_follow ? 'FOLLOW CHECK ON' : 'DIRECT DM'}</span>
            </div>
            <div class="row-actions">
              <button class="outline sm" onclick="toggleRule(${r.id}, ${r.enabled ? 0 : 1})">${r.enabled ? 'Pause' : 'Enable'}</button>
              <button class="outline sm" onclick="editRule(${r.id})">Edit</button>
              <button class="danger" onclick="delRule(${r.id})">Delete</button>
            </div>
          </div>
          ${r.media_label ? `<div class="muted" style="margin-top:6px;"><strong>Reel:</strong> ${esc(r.media_label)}</div>` : ''}
          <div style="margin-top:6px;"><strong>Unlocked DM:</strong> ${esc(r.dm_text)}</div>
          ${r.public_reply ? `<div class="muted" style="margin-top:4px;"><strong>Public Reply:</strong> ${esc(r.public_reply)}</div>` : ''}
        </div>
      `;
      }).join('') : '<p class="muted">No rules yet. Click "Load My Instagram Reels" above to attach a rule to a specific Reel.</p>';

      const logsEl = document.getElementById('logs-list');
      const sig = JSON.stringify(data.logs.map(l => l.id));
      const changed = sig !== window._logSig;
      window._logSig = sig;
      if (changed) logsEl.innerHTML = data.logs.length ? data.logs.map(l => {
        const good = ['DM_SENT', 'DM_UNLOCKED', 'FOLLOW_GATE_SENT', 'SIMULATED', 'SIMULATED_UNLOCKED', 'WEBHOOK_RAW'].includes(l.status);
        return `
        <div class="log-item">
          <div class="rule-head">
            <span class="mono"><strong>@${esc(l.username)}</strong>: "${esc(l.comment_text)}"</span>
            <span class="pill ${good ? 'ok' : 'warn'}">${esc(l.status)}</span>
          </div>
          <div class="mono muted" style="margin-top:4px;">${esc(l.created_at)} | Reel: ${esc(l.media_id || '-')} | KW: ${esc(l.matched_keyword)} | ${esc(l.detail)}</div>
        </div>
      `;
      }).join('') : '<p class="muted">No webhook events yet.</p>';
    }

    window.delRule = async (id) => {
      await api('/api/rules/' + id, { method: 'DELETE' });
      loadState();
    };

    window.toggleRule = async (id, enabled) => {
      await api('/api/rules/' + id, { method: 'PATCH', body: JSON.stringify({ enabled }) });
      loadState();
    };

    window.editRule = (id) => {
      const r = cachedRules.find(x => x.id === id);
      if (!r) return;
      document.getElementById('edit-rule-id').value = String(r.id);
      document.getElementById('form-title').textContent = 'EDITING RULE #' + r.id;
      document.getElementById('add-rule-btn').textContent = 'Update Rule';
      document.getElementById('cancel-edit-btn').classList.remove('hidden');
      document.getElementById('r-kw').value = r.keyword;
      document.getElementById('r-dm').value = r.dm_text;
      document.getElementById('r-pub').value = r.public_reply || '';
      document.getElementById('r-req-follow').checked = Boolean(r.require_follow);
      document.getElementById('r-follow-prompt').value = r.follow_prompt || '';
      document.getElementById('follow-prompt-box').classList.toggle('hidden', !r.require_follow);
      setSelectedReel(r.media_id, r.media_label || '', r.media_thumb || '', r.media_permalink || '');
      window.scrollTo({ top: 180, behavior: 'smooth' });
    };

    function resetRuleForm() {
      document.getElementById('edit-rule-id').value = '';
      document.getElementById('form-title').textContent = 'STEP 2: SET KEYWORD, FOLLOW CHECK & AUTO-DM';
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
        msg.textContent = 'Saved! Click "Load My Instagram Reels".';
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
        st.textContent = `Loaded ${res.items.length} Reel group(s). Tap one to select:`;
        grid.classList.remove('hidden');
        window._reelItems = res.items;
        grid.innerHTML = res.items.map((m, idx) => `
          <div class="reel-card ${selectedReel.id === m.id ? 'selected' : ''}" data-id="${esc(m.id)}" data-idx="${idx}">
            ${m.pair_count > 1 ? `<div class="pair-badge">${m.pair_count} LINKED (TRIAL + PUBLIC)</div>` : ''}
            ${m.thumb ? `<img class="reel-thumb" src="${esc(m.thumb)}" loading="lazy" alt="" />` : '<div class="reel-thumb"></div>'}
            <div class="reel-meta">${esc(m.timestamp)} | ${m.like_count || 0} likes</div>
            <div class="reel-cap">${esc(m.caption || '(No caption)')}</div>
            ${m.permalink ? `<a class="reel-link" href="${esc(m.permalink)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">Open Reel ↗</a>` : ''}
            <div class="reel-meta">ID: ${esc(m.id)}</div>
          </div>
        `).join('');
        grid.querySelectorAll('.reel-card').forEach(el => {
          el.addEventListener('click', () => {
            const m = window._reelItems[Number(el.dataset.idx)];
            setSelectedReel(m.id, m.caption || m.media_type || '', m.thumb || '', m.permalink || '', m.pair_count || 1);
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

    window.selectReelCard = (id, label, thumb, permalink, pairCount) => {
      setSelectedReel(id, label, thumb, permalink, pairCount);
    };

    document.getElementById('login-btn').onclick = async () => {
      PIN = document.getElementById('pin-input').value.trim();
      try {
        await loadState();
        sessionStorage.setItem('srk_igdm_pin', PIN);
        document.getElementById('login-err').textContent = '';
      } catch (e) {
        document.getElementById('login-err').textContent = 'Invalid PIN.';
      }
    };

    document.getElementById('add-rule-btn').onclick = async () => {
      const editId = document.getElementById('edit-rule-id').value.trim();
      const keyword = document.getElementById('r-kw').value.trim();
      const media_id = document.getElementById('r-all-reels').checked ? '*' : document.getElementById('r-media').value.trim();
      const dm_text = document.getElementById('r-dm').value.trim();
      const public_reply = document.getElementById('r-pub').value.trim();
      const require_follow = document.getElementById('r-req-follow').checked ? 1 : 0;
      const follow_prompt = document.getElementById('r-follow-prompt').value.trim();
      if (!media_id) return alert('Pick a specific Reel first (or paste its Media ID).');
      if (!keyword || !dm_text) return alert('Keyword and DM message are required.');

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
      if (editId) {
        await api('/api/rules/' + editId, { method: 'PATCH', body: JSON.stringify(body) });
      } else {
        await api('/api/rules', { method: 'POST', body: JSON.stringify(body) });
      }
      resetRuleForm();
      loadState();
    };

    document.getElementById('sim-btn').onclick = async () => {
      const kw = document.getElementById('r-kw').value.trim().split(',')[0].trim() || 'APK';
      const firstMediaId = (document.getElementById('r-media').value.trim().split(',')[0] || '').trim() || 'test_reel_1';
      const res = await api('/api/simulate', { method: 'POST', body: JSON.stringify({ username: 'viewer_demo', text: kw, media_id: firstMediaId }) });
      document.getElementById('sim-out').textContent = 'Simulation Result: ' + JSON.stringify(res);
      loadState();
    };

    document.getElementById('refresh-btn').onclick = () => loadState();

    function renderConnect(env) {
      const ok = env.token_set && env.user_id_set;
      document.getElementById('connect-title').textContent = ok ? ('Connected: @' + (env.own_username || env.user_id)) : 'Instagram connect nahi hai';
      document.getElementById('connect-sub').textContent = ok
        ? (env.token_kind === 'page' ? 'Permanent Page token - ab kuch karne ki zarurat nahi.'
           : 'Purana manual token hai - Reconnect dabao, sahi token apne aap ban jayega.')
        : 'Ek tap: Facebook login -> Allow -> done. Token copy-paste nahi.';
      document.getElementById('connect-btn').textContent = ok ? 'Reconnect Instagram' : 'Connect Instagram';
      window._redirectUri = env.redirect_uri || '';
    }
    document.getElementById('connect-btn').onclick = async () => {
      const msg = document.getElementById('connect-msg');
      msg.textContent = 'Instagram khul raha hai...';
      try { const r = await api('/api/connect/url'); window.location.href = r.url; }
      catch (e) {
        msg.textContent = e.message + (window._redirectUri ? ' | Meta app mein Valid OAuth Redirect URI: ' + window._redirectUri : '');
        if (/App ID|SECRET/.test(String(e.message))) {
          const adv = document.querySelector('details.adv'); if (adv) adv.open = true;
          document.getElementById('settings-drawer').classList.remove('hidden');
          const f = document.getElementById(/SECRET/.test(String(e.message)) ? 's-secret' : 's-appid');
          f.scrollIntoView({ behavior: 'smooth', block: 'center' });
          setTimeout(() => f.focus(), 400);
        }
      }
    };

    // app-style bottom tabs
    (function () {
      const panel = document.getElementById('app-panel');
      const secs = Array.from(panel.children).filter(el => el.tagName === 'SECTION');
      const setup = secs[0];
      const hero = setup.querySelector('.connect-box');
      const adv = document.createElement('details');
      adv.className = 'adv';
      adv.innerHTML = '<summary>Advanced - status &amp; settings</summary>';
      Array.from(setup.children).filter(c => c !== hero).forEach(c => adv.appendChild(c));
      setup.appendChild(adv);
      const nav = document.createElement('nav');
      nav.id = 'tabbar';
      const tabs = [['\u2699\ufe0f', 'Setup'], ['\u2795', 'Create'], ['📋', 'Rules'], ['📡', 'Logs']];
      nav.innerHTML = tabs.map((t, i) => '<button data-t="' + i + '"><b>' + t[0] + '</b><span>' + t[1] + '</span></button>').join('');
      panel.insertAdjacentElement('afterend', nav);
      function show(i) {
        secs.forEach((el, j) => el.classList.toggle('tab-hidden', j !== i));
        nav.querySelectorAll('button').forEach((b, j) => b.classList.toggle('active', j === i));
        window.scrollTo({ top: 0 });
      }
      nav.addEventListener('click', e => { const b = e.target.closest('button'); if (b) show(Number(b.dataset.t)); });
      show(0);
    })();

    function setLive(on) {
      document.getElementById('live-badge').classList.toggle('off', !on);
      document.getElementById('live-txt').textContent = on ? 'LIVE' : 'OFFLINE';
    }
    setInterval(async () => {
      if (!PIN || document.hidden || appPanel.classList.contains('hidden')) return;
      try { await loadState(true); setLive(true); } catch (e) { setLive(false); }
    }, 5000);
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
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, obj: dict):
        self._send(status, "application/json; charset=utf-8", json.dumps(obj).encode("utf-8"))

    def _check_auth(self) -> bool:
        pin = (self.headers.get("X-Admin-Pin") or "").strip()
        return hmac.compare_digest(pin, get_cfg("ADMIN_PIN") or "5306")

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
        length = int(self.headers.get("Content-Length") or "0")
        return self.rfile.read(min(length, 1024 * 1024)) if length > 0 else b""

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = parse_qs(parsed.query)

        if path == "/health":
            self._json(200, {"ok": True, "service": "srking-ig-comment-dm", "version": 7, "db": DB_PATH})
            return

        if path == "/manifest.json":
            self._send(200, "application/manifest+json", MANIFEST.encode("utf-8"))
            return
        if path == "/icon.svg":
            self._send(200, "image/svg+xml", ICON_SVG.encode("utf-8"))
            return
        if path == "/auth/callback":
            code = ((qs.get("code") or [""])[0]).split("#")[0]
            st = (qs.get("state") or [""])[0]
            err = (qs.get("error_description") or qs.get("error") or [""])[0]
            born = OAUTH_STATES.pop(st, 0)
            if err or not code:
                page = CALLBACK_PAGE % {"delay": 6, "icon": "\u274c", "title": "Connect cancel / fail", "msg": err or "Code nahi mila"}
            elif not born or time.time() - born > 600:
                page = CALLBACK_PAGE % {"delay": 6, "icon": "\u23f3", "title": "Link expire ho gaya", "msg": "Dashboard se dubara Connect Instagram dabao."}
            else:
                ok, msg = complete_oauth(code, public_base(self) + "/auth/callback")
                page = CALLBACK_PAGE % ({"delay": 2, "icon": "\u2705", "title": "Connected " + msg, "msg": "Webhook subscribe ho gaya. Dashboard khul raha hai..."} if ok
                                        else {"delay": 30, "icon": "\u274c", "title": "Connect fail", "msg": msg})
            self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
            return
        if path == "/api/connect/url":
            if not self._check_auth():
                self._json(401, {"error": "Unauthorized"})
                return
            redirect_uri = public_base(self) + "/auth/callback"
            if not get_cfg("META_APP_SECRET"):
                self._json(400, {"error": "META_APP_SECRET saved nahi hai - Settings mein ek baar daalo."})
                return
            app_id = get_cfg("META_APP_ID") or derive_app_id()
            if not app_id:
                self._json(400, {"error": "App ID auto-detect nahi ho paya. Ek baar Meta App ID daalo (App settings > Basic > App ID); secret pehle se saved hai."})
                return
            import secrets as _sec
            st = _sec.token_urlsafe(16)
            OAUTH_STATES[st] = time.time()
            url = f"https://www.facebook.com/{FB_VER}/dialog/oauth?" + urllib.parse.urlencode({
                "client_id": app_id, "redirect_uri": redirect_uri, "response_type": "code", "state": st, "scope": FB_SCOPES})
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
                logs = [dict(r) for r in conn.execute("SELECT * FROM logs ORDER BY id DESC LIMIT 50").fetchall()]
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
                    "token_kind": get_cfg("IG_TOKEN_KIND"),
                    "app_secret_set": bool(get_cfg("IG_APP_SECRET") or get_cfg("META_APP_SECRET")),
                    "redirect_uri": public_base(self) + "/auth/callback",
                    "token_days_left": (int((int(get_cfg("IG_TOKEN_EXPIRES") or 0) - time.time()) / 86400) if get_cfg("IG_TOKEN_EXPIRES") else None),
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

            try:
                summary = "object=%s entries=%d fields=%s" % (
                    payload.get("object"), len(payload.get("entry", [])),
                    sorted({c.get("field") for e in payload.get("entry", []) for c in e.get("changes", [])} |
                           {"messaging" for e in payload.get("entry", []) if e.get("messaging")}))
            except Exception:
                summary = "unparsable structure"
            add_log("meta-webhook", "", "", "-", "WEBHOOK_RAW", summary)
            # Reply 200 immediately; do the slow Meta API calls in the background.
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
            kw = (data.get("keyword") or "").strip()
            media_id = (data.get("media_id") or "").strip()
            dm_text = (data.get("dm_text") or "").strip()
            pub_reply = (data.get("public_reply") or "").strip()
            media_label = (data.get("media_label") or "").strip()
            media_thumb = (data.get("media_thumb") or "").strip()
            media_permalink = (data.get("media_permalink") or "").strip()
            require_follow = 1 if int(data.get("require_follow", 1)) else 0
            follow_prompt = (data.get("follow_prompt") or "").strip()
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
                username=data.get("username", "demo_viewer"),
                comment_text=data.get("text", "APK"),
                media_id=data.get("media_id", ""),
                dry_run=True,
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
            rid = path.split("/")[-1]
            data = self._parse(self._read_body())
            if data is None:
                return
            fields = []
            vals = []
            for col in ("keyword", "media_id", "media_label", "media_thumb", "media_permalink", "dm_text", "public_reply", "require_follow", "follow_prompt", "enabled"):
                if col in data:
                    fields.append(f"{col} = ?")
                    vals.append(int(data[col]) if col in ("enabled", "require_follow") else str(data[col]).strip())
            if not fields:
                self._json(400, {"error": "No fields to update"})
                return
            vals.append(rid)
            with DB_LOCK:
                conn = get_db()
                conn.execute(f"UPDATE rules SET {', '.join(fields)} WHERE id = ?", vals)
                conn.commit()
                conn.close()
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
            rid = path.split("/")[-1]
            with DB_LOCK:
                conn = get_db()
                conn.execute("DELETE FROM rules WHERE id = ?", (rid,))
                conn.commit()
                conn.close()
            self._json(200, {"ok": True})
            return
        self._json(404, {"error": "Not Found"})


def main():
    init_db()
    threading.Thread(target=token_refresher, daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"[SRKingIGDM] Running v7 on http://127.0.0.1:{PORT}/ (DB: {DB_PATH})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
