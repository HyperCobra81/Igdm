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


def call_meta_api(endpoint: str, payload: dict | None = None, method: str = "POST") -> tuple[bool, str]:
    token = get_cfg("IG_ACCESS_TOKEN")
    graph_host = get_cfg("IG_GRAPH_HOST") or "graph.facebook.com"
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
        return False, f"HTTP {e.code}: {err_body}"
    except Exception as e:
        return False, str(e)


def send_ig_message(payload: dict) -> tuple[bool, str]:
    user_id = get_cfg("IG_USER_ID")
    if not user_id:
        return False, "IG_USER_ID not configured"
    ok, resp = call_meta_api(f"{user_id}/messages", payload, method="POST")
    if not ok and get_cfg("IG_GRAPH_HOST") == "graph.facebook.com":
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
    target = user_id if user_id else "me"
    fields = urllib.parse.quote("id,caption,media_type,permalink,thumbnail_url,media_url,timestamp,like_count,comments_count")
    ok, body = call_meta_api(f"{target}/media?fields={fields}&limit={limit}", method="GET")
    if not ok and target != "me":
        # Preserve original error if fallback also fails
        fb_ok, fb_body = call_meta_api(f"me/media?fields={fields}&limit={limit}", method="GET")
        if fb_ok:
            ok, body = fb_ok, fb_body
    if not ok:
        return False, body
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


def build_follow_gate_text(rule: dict) -> str:
    custom = (rule.get("follow_prompt") or "").strip()
    if custom:
        return custom
    own = get_cfg("IG_OWN_USERNAME") or "srking5306"
    return f"Hey! Link/Prompt unlock karne ke liye pehle @{own} ko Follow karo, phir neeche 'I'm Following' button tap karo (ya DONE reply karo)."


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


def handle_comment_event(comment_id: str, username: str, comment_text: str, media_id: str, dry_run: bool = False) -> dict:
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
                "message": {"text": gate_text},
            })
        # Extract recipient_id (IGSID) returned by Meta so we can track pending unlock
        if dm_ok:
            try:
                parsed = json.loads(dm_resp)
                igsid = str(parsed.get("recipient_id") or "")
                if igsid:
                    save_pending_unlock(igsid, int(rule["id"]), username or "")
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

    # Fail-open if Meta profile API errors (follows is None) so genuine followers aren't blocked
    if follows is True or follows is None:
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
        note = "Follow verified" if follows is True else f"Fail-open ({check_detail[:90]})"
        status = "DM_UNLOCKED" if ok else "DM_ERROR"
        add_log(uname, trigger_text or "I'm Following", rule["media_id"], rule["keyword"], status, f"{note} | {resp[:160]}")
        return {"status": status, "unlocked": ok, "detail": resp}

    # Not following yet!
    own = get_cfg("IG_OWN_USERNAME") or "srking5306"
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
    add_log(uname, trigger_text or "I'm Following", rule["media_id"], rule["keyword"], "NOT_FOLLOWING", f"Asked to follow first | {resp[:150]}")
    return {"status": "NOT_FOLLOWING", "unlocked": False, "detail": resp}


def verify_meta_signature(raw_body: bytes, sig_header: str) -> bool:
    secret = get_cfg("META_APP_SECRET")
    if not secret:
        return True
    if not sig_header or not sig_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig_header.strip())


DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>SR KING | Per-Reel Comment-to-DM v4</title>
  <style>
    :root {
      --bg: #0D0D0F;
      --card: #141417;
      --card2: #101013;
      --border: rgba(244, 240, 232, 0.14);
      --ink: #F4F0E8;
      --muted: rgba(244, 240, 232, 0.68);
      --brass: #C8A252;
      --green: #34D399;
      --red: #F87171;
    }
    * { box-sizing: border-box; border-radius: 0px; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--ink);
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      line-height: 1.5;
      padding: 18px 14px 64px;
    }
    .wrap { max-width: 960px; margin: 0 auto; }
    header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
      padding-bottom: 16px;
      border-bottom: 1px solid var(--border);
      margin-bottom: 20px;
    }
    h1 { margin: 0; font-size: 1.38rem; letter-spacing: 0.03em; font-weight: 700; }
    .tag { font-family: ui-monospace, monospace; font-size: 0.76rem; color: var(--brass); letter-spacing: 0.08em; text-transform: uppercase; }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      padding: 18px;
      margin-bottom: 16px;
    }
    .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 12px; }
    label { display: block; font-size: 0.75rem; font-family: ui-monospace, monospace; color: var(--brass); margin-bottom: 6px; text-transform: uppercase; }
    input, textarea, select {
      width: 100%;
      background: #0B0B0D;
      border: 1px solid var(--border);
      color: var(--ink);
      padding: 10px 12px;
      font-size: 0.92rem;
      font-family: inherit;
    }
    textarea { min-height: 76px; resize: vertical; }
    button {
      background: var(--brass);
      color: #0D0D0F;
      border: 1px solid var(--brass);
      padding: 9px 16px;
      font-weight: 700;
      font-size: 0.85rem;
      cursor: pointer;
    }
    button.outline { background: transparent; color: var(--ink); border: 1px solid var(--border); }
    button.sm { padding: 6px 10px; font-size: 0.76rem; }
    button.danger { background: transparent; color: var(--red); border: 1px solid rgba(248, 113, 113, 0.45); padding: 6px 10px; font-size: 0.76rem; }
    .status-row { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 10px; font-family: ui-monospace, monospace; font-size: 0.78rem; }
    .pill { border: 1px solid var(--border); padding: 5px 9px; display: inline-block; }
    .ok { border-color: var(--green); color: var(--green); }
    .warn { border-color: var(--red); color: var(--red); }
    .brass-pill { border-color: var(--brass); color: var(--brass); }
    .pair-badge { border: 1px solid var(--brass); color: var(--brass); padding: 2px 6px; font-family: ui-monospace, monospace; font-size: 0.68rem; display: inline-block; margin-bottom: 4px; }
    .reel-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(165px, 1fr));
      gap: 10px;
      margin-top: 12px;
      max-height: 390px;
      overflow-y: auto;
      padding-right: 4px;
    }
    .reel-card {
      background: var(--card2);
      border: 1px solid var(--border);
      padding: 8px;
      cursor: pointer;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .reel-card.selected { border-color: var(--brass); background: #1B1810; }
    .reel-thumb {
      width: 100%;
      aspect-ratio: 9 / 12;
      object-fit: cover;
      background: #080809;
      border: 1px solid var(--border);
    }
    .reel-cap { font-size: 0.78rem; color: var(--ink); line-height: 1.35; }
    .reel-meta { font-family: ui-monospace, monospace; font-size: 0.7rem; color: var(--muted); word-break: break-all; }
    .reel-link { color: var(--brass); font-size: 0.72rem; text-decoration: none; font-family: ui-monospace, monospace; }
    .rule-item, .log-item {
      border: 1px solid var(--border);
      padding: 13px;
      margin-top: 10px;
      background: var(--card2);
    }
    .rule-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
    .kw { font-family: ui-monospace, monospace; font-size: 0.96rem; color: var(--brass); font-weight: 700; }
    .muted { color: var(--muted); font-size: 0.84rem; }
    .hidden { display: none; }
    .mono { font-family: ui-monospace, monospace; font-size: 0.8rem; word-break: break-all; }
    .row-actions { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
    .selected-banner {
      border: 1px solid var(--brass);
      background: #1B1810;
      padding: 10px 12px;
      margin-top: 10px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
    }
    .check-row { display: flex; align-items: center; gap: 8px; margin-top: 10px; font-size: 0.84rem; color: var(--ink); }
    .check-row input { width: auto; }
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div>
        <div class="tag">SR KING SELF-HOSTED ENGINE V4</div>
        <h1>Per-Reel Comment-to-DM + Follow Gate</h1>
      </div>
      <div id="auth-controls" class="row-actions"></div>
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

    async function loadState() {
      const data = await api('/api/state');
      cachedRules = data.rules || [];
      loginBox.classList.add('hidden');
      appPanel.classList.remove('hidden');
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
      `;

      document.getElementById('s-uid').value = env.user_id || '';
      document.getElementById('s-verify').value = env.verify_token || '';
      document.getElementById('s-host').value = env.graph_host || 'graph.facebook.com';
      document.getElementById('s-own').value = env.own_username || 'srking5306';

      const rulesEl = document.getElementById('rules-list');
      rulesEl.innerHTML = cachedRules.length ? cachedRules.map(r => {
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
      logsEl.innerHTML = data.logs.length ? data.logs.map(l => {
        const good = ['DM_SENT', 'DM_UNLOCKED', 'FOLLOW_GATE_SENT', 'SIMULATED', 'SIMULATED_UNLOCKED'].includes(l.status);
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
        grid.innerHTML = res.items.map(m => `
          <div class="reel-card ${selectedReel.id === m.id ? 'selected' : ''}" data-id="${esc(m.id)}"
               onclick='selectReelCard(${JSON.stringify(m.id)}, ${JSON.stringify(m.caption || m.media_type)}, ${JSON.stringify(m.thumb || "")}, ${JSON.stringify(m.permalink || "")}, ${m.pair_count || 1})'>
            ${m.pair_count > 1 ? `<div class="pair-badge">${m.pair_count} LINKED (TRIAL + PUBLIC)</div>` : ''}
            ${m.thumb ? `<img class="reel-thumb" src="${esc(m.thumb)}" loading="lazy" alt="" />` : '<div class="reel-thumb"></div>'}
            <div class="reel-meta">${esc(m.timestamp)} | ${m.like_count || 0} likes</div>
            <div class="reel-cap">${esc(m.caption || '(No caption)')}</div>
            ${m.permalink ? `<a class="reel-link" href="${esc(m.permalink)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">Open Reel ↗</a>` : ''}
            <div class="reel-meta">ID: ${esc(m.id)}</div>
          </div>
        `).join('');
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

    document.getElementById('refresh-btn').onclick = loadState;

    if (PIN) loadState().catch(() => {});
  </script>
</body>
</html>
"""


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

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or "0")
        return self.rfile.read(min(length, 1024 * 1024)) if length > 0 else b""

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = parse_qs(parsed.query)

        if path == "/health":
            self._json(200, {"ok": True, "service": "srking-ig-comment-dm", "version": 4, "db": DB_PATH})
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

            results = []
            for entry in payload.get("entry", []):
                # 1. Comment events (field == "comments")
                for change in entry.get("changes", []):
                    if change.get("field") == "comments":
                        val = change.get("value") or {}
                        comment_id = str(val.get("id") or "")
                        text = str(val.get("text") or "")
                        username = str((val.get("from") or {}).get("username") or "")
                        media_id = str((val.get("media") or {}).get("id") or "")
                        if comment_id and text:
                            results.append(handle_comment_event(comment_id, username, text, media_id, dry_run=False))

                # 2. Messaging postbacks ("I'm Following" button) & DM replies ("DONE")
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

            self._json(200, {"ok": True, "handled": len(results), "results": results})
            return

        if path == "/api/settings":
            if not self._check_auth():
                self._json(401, {"error": "Unauthorized"})
                return
            data = json.loads(raw.decode("utf-8") or "{}")
            set_cfg(data)
            self._json(200, {"ok": True})
            return

        if path == "/api/rules":
            if not self._check_auth():
                self._json(401, {"error": "Unauthorized"})
                return
            data = json.loads(raw.decode("utf-8") or "{}")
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
            data = json.loads(raw.decode("utf-8") or "{}")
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
            data = json.loads(self._read_body().decode("utf-8") or "{}")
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
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"[SRKingIGDM] Running v4 on http://127.0.0.1:{PORT}/ (DB: {DB_PATH})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
