"""Thread-safe SQLite (WAL) persistence layer for IGDM v11 Multi-User + Mobile API."""

import hashlib
import os
import secrets
import sqlite3
import threading
import time

import config

DB_LOCK = threading.RLock()


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(config.DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def _sha256(val: str) -> str:
    return hashlib.sha256(val.encode("utf-8")).hexdigest()


def _ensure_column(c: sqlite3.Connection, table: str, col: str, col_def: str):
    existing = {r["name"] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in existing:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")


def init_db():
    with DB_LOCK, _connect() as c:
        c.execute("CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT NOT NULL)")

        # Multi-user accounts table
        c.execute(
            """CREATE TABLE IF NOT EXISTS app_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL,
                ig_user_id TEXT NOT NULL DEFAULT '',
                ig_username TEXT NOT NULL DEFAULT '',
                ig_access_token TEXT NOT NULL DEFAULT '',
                ig_graph_host TEXT NOT NULL DEFAULT 'graph.facebook.com',
                ig_token_kind TEXT NOT NULL DEFAULT 'system_user',
                ig_token_expires TEXT NOT NULL DEFAULT '',
                follow_verified INTEGER NOT NULL DEFAULT 0,
                follow_verified_at INTEGER NOT NULL DEFAULT 0,
                automation_paused INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )"""
        )
        c.execute("CREATE INDEX IF NOT EXISTS idx_app_users_ig_id ON app_users(ig_user_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_app_users_ig_uname ON app_users(ig_username)")

        # Email OTP table
        c.execute(
            """CREATE TABLE IF NOT EXISTS email_otps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL,
                code_hash TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                used INTEGER NOT NULL DEFAULT 0,
                expires_at INTEGER NOT NULL,
                created_at INTEGER NOT NULL
            )"""
        )
        c.execute("CREATE INDEX IF NOT EXISTS idx_email_otps_email ON email_otps(email, created_at DESC)")

        # Mobile bearer sessions
        c.execute(
            """CREATE TABLE IF NOT EXISTS user_sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                device_name TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL,
                last_seen_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL
            )"""
        )
        c.execute("CREATE INDEX IF NOT EXISTS idx_user_sessions_uid ON user_sessions(user_id)")

        # Automation-only mini chat inbox (latest 5 conversations per creator)
        c.execute(
            """CREATE TABLE IF NOT EXISTS automation_chats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_ig_id TEXT NOT NULL,
                peer_igsid TEXT NOT NULL,
                peer_username TEXT NOT NULL DEFAULT '',
                direction TEXT NOT NULL,
                message_text TEXT NOT NULL,
                rule_id INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL
            )"""
        )
        c.execute(
            "CREATE INDEX IF NOT EXISTS idx_chats_owner_peer ON automation_chats(owner_ig_id, peer_igsid, created_at DESC)"
        )
        c.execute(
            "CREATE INDEX IF NOT EXISTS idx_chats_owner_time ON automation_chats(owner_ig_id, created_at DESC)"
        )

        # Core v10 tables (migrated safely to support multi-user)
        c.execute(
            """CREATE TABLE IF NOT EXISTS rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_ig_id TEXT NOT NULL DEFAULT '',
                user_id INTEGER NOT NULL DEFAULT 0,
                media_id TEXT NOT NULL,
                media_caption TEXT NOT NULL DEFAULT '',
                media_thumb TEXT NOT NULL DEFAULT '',
                keyword TEXT NOT NULL,
                dm_text TEXT NOT NULL,
                public_reply TEXT NOT NULL DEFAULT '',
                require_follow INTEGER NOT NULL DEFAULT 0,
                follow_prompt TEXT NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 1,
                hit_count INTEGER NOT NULL DEFAULT 0,
                unlock_count INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL
            )"""
        )
        c.execute("CREATE TABLE IF NOT EXISTS processed_comments (comment_id TEXT PRIMARY KEY, created_at INTEGER NOT NULL)")
        c.execute(
            """CREATE TABLE IF NOT EXISTS pending_unlocks (
                igsid TEXT NOT NULL,
                rule_id INTEGER NOT NULL,
                owner_ig_id TEXT NOT NULL DEFAULT '',
                username TEXT NOT NULL DEFAULT '',
                unlocked INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (igsid, rule_id)
            )"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts INTEGER NOT NULL,
                owner_ig_id TEXT NOT NULL DEFAULT '',
                username TEXT,
                comment_text TEXT,
                media_id TEXT,
                matched_keyword TEXT,
                status TEXT,
                detail TEXT
            )"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS deletion_requests (
                code TEXT PRIMARY KEY,
                ig_user_id TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )"""
        )

        # Idempotent migrations for existing v10 SQLite files
        _ensure_column(c, "rules", "owner_ig_id", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(c, "rules", "user_id", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(c, "rules", "media_caption", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(c, "rules", "media_thumb", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(c, "rules", "require_follow", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(c, "rules", "follow_prompt", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(c, "rules", "hit_count", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(c, "rules", "unlock_count", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(c, "pending_unlocks", "owner_ig_id", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(c, "logs", "owner_ig_id", "TEXT NOT NULL DEFAULT ''")

        c.execute("CREATE INDEX IF NOT EXISTS idx_rules_enabled ON rules(enabled)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_rules_owner ON rules(owner_ig_id, user_id, enabled)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_logs_ts ON logs(ts DESC)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_logs_owner_ts ON logs(owner_ig_id, ts DESC)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_processed_ts ON processed_comments(created_at)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_pending_ts ON pending_unlocks(created_at)")

        # Seed env defaults (Admin-only env vars)
        for k, default_v in config.ENV_DEFAULTS.items():
            row = c.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
            env_v = os.environ.get(k)
            if row is None:
                c.execute("INSERT INTO settings(k, v) VALUES(?, ?)", (k, default_v))
            elif env_v is not None and env_v.strip() != "" and (row["v"] == "" or k in ("PUBLIC_URL", "APP_GITHUB_REPO", "APP_MIN_VERSION_CODE", "APP_LATEST_VERSION_NAME")):
                c.execute("UPDATE settings SET v=? WHERE k=?", (env_v.strip().rstrip("/") if k == "PUBLIC_URL" else env_v.strip(), k))

        # Backfill legacy v10 rules/logs with admin's IG_USER_ID if present
        admin_ig_id = (c.execute("SELECT v FROM settings WHERE k='IG_USER_ID'").fetchone() or {"v": ""})["v"]
        if admin_ig_id:
            c.execute("UPDATE rules SET owner_ig_id=? WHERE owner_ig_id='' AND user_id=0", (admin_ig_id,))
            c.execute("UPDATE logs SET owner_ig_id=? WHERE owner_ig_id=''", (admin_ig_id,))


# ---------------------------------------------------------------------------
# Admin settings (v10 compatible)
# ---------------------------------------------------------------------------

def get_cfg(key: str, default: str = "") -> str:
    with DB_LOCK, _connect() as c:
        r = c.execute("SELECT v FROM settings WHERE k=?", (key,)).fetchone()
        return r["v"] if r is not None else default


def get_all_cfg() -> dict[str, str]:
    with DB_LOCK, _connect() as c:
        return {r["k"]: r["v"] for r in c.execute("SELECT k, v FROM settings").fetchall()}


def set_cfg(updates: dict[str, str]):
    with DB_LOCK, _connect() as c:
        for k, v in updates.items():
            val = str(v).strip()
            if k == "PUBLIC_URL":
                val = val.rstrip("/")
            elif k == "IG_OWN_USERNAME":
                val = val.lstrip("@").lower()
            elif k == "IG_GRAPH_HOST":
                val = config.sanitize_graph_host(val)
            elif k == "IG_GRAPH_VERSION":
                val = config.sanitize_graph_version(val)
            elif k == "MAINTENANCE_MODE":
                val = "1" if val in ("1", "true", "True", "yes") else "0"
            c.execute(
                "INSERT INTO settings(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                (k, val),
            )


# ---------------------------------------------------------------------------
# Multi-user accounts, Email OTP & Bearer Sessions
# ---------------------------------------------------------------------------

def get_or_create_user_by_email(email: str) -> dict:
    clean = config.sanitize_email(email)
    if not clean:
        raise ValueError("Invalid email address")
    now = int(time.time())
    with DB_LOCK, _connect() as c:
        row = c.execute("SELECT * FROM app_users WHERE email=?", (clean,)).fetchone()
        if row:
            return dict(row)
        cur = c.execute(
            "INSERT INTO app_users(email, created_at, updated_at) VALUES(?, ?, ?)",
            (clean, now, now),
        )
        row = c.execute("SELECT * FROM app_users WHERE id=?", (cur.lastrowid,)).fetchone()
        return dict(row)


def get_user_by_id(user_id: int) -> dict | None:
    with DB_LOCK, _connect() as c:
        r = c.execute("SELECT * FROM app_users WHERE id=?", (int(user_id),)).fetchone()
        return dict(r) if r else None


def get_user_by_ig_id(ig_user_id: str) -> dict | None:
    uid = (ig_user_id or "").strip()
    if not uid:
        return None
    with DB_LOCK, _connect() as c:
        r = c.execute("SELECT * FROM app_users WHERE ig_user_id=?", (uid,)).fetchone()
        return dict(r) if r else None


def get_user_by_ig_username(username: str) -> dict | None:
    uname = (username or "").strip().lower().lstrip("@")
    if not uname:
        return None
    with DB_LOCK, _connect() as c:
        r = c.execute("SELECT * FROM app_users WHERE lower(ig_username)=?", (uname,)).fetchone()
        return dict(r) if r else None


def resolve_owner_account(owner_ig_id: str) -> dict | None:
    """Resolve an Instagram Business/Creator account for webhook routing.

    Checks app_users first, then falls back to the admin account in settings.
    """
    oid = (owner_ig_id or "").strip()
    if oid:
        u = get_user_by_ig_id(oid)
        if u and u.get("ig_access_token"):
            return {
                "user_id": int(u["id"]),
                "ig_user_id": u["ig_user_id"],
                "ig_username": u["ig_username"],
                "ig_access_token": u["ig_access_token"],
                "ig_graph_host": u["ig_graph_host"] or "graph.facebook.com",
                "follow_verified": bool(u["follow_verified"]),
                "automation_paused": bool(u["automation_paused"]),
                "is_admin": False,
            }

    admin_uid = get_cfg("IG_USER_ID")
    admin_tok = get_cfg("IG_ACCESS_TOKEN")
    if admin_uid and (not oid or oid == admin_uid):
        return {
            "user_id": 0,
            "ig_user_id": admin_uid,
            "ig_username": get_cfg("IG_OWN_USERNAME") or "srking5306",
            "ig_access_token": admin_tok,
            "ig_graph_host": get_cfg("IG_GRAPH_HOST") or "graph.facebook.com",
            "follow_verified": True,
            "automation_paused": get_cfg("MAINTENANCE_MODE") == "1",
            "is_admin": True,
        }
    return None


def attach_user_instagram(
    user_id: int,
    ig_user_id: str,
    ig_username: str,
    access_token: str,
    graph_host: str = "graph.facebook.com",
    token_kind: str = "system_user",
    token_expires: str = "",
) -> dict | None:
    now = int(time.time())
    uname = (ig_username or "").strip().lower().lstrip("@")
    admin_uname = (get_cfg("IG_OWN_USERNAME") or "").strip().lower().lstrip("@")
    admin_uid = (get_cfg("IG_USER_ID") or "").strip()
    auto_verified = 1 if ((uname and admin_uname and uname == admin_uname) or (ig_user_id and admin_uid and ig_user_id == admin_uid)) else 0
    with DB_LOCK, _connect() as c:
        existing = c.execute("SELECT follow_verified FROM app_users WHERE id=?", (int(user_id),)).fetchone()
        if not existing:
            return None
        fv = 1 if (existing["follow_verified"] == 1 or auto_verified == 1) else 0
        fv_at = now if fv and existing["follow_verified"] == 0 else (now if fv else 0)
        c.execute(
            """UPDATE app_users
               SET ig_user_id=?, ig_username=?, ig_access_token=?, ig_graph_host=?,
                   ig_token_kind=?, ig_token_expires=?, follow_verified=?,
                   follow_verified_at=CASE WHEN follow_verified_at=0 THEN ? ELSE follow_verified_at END,
                   updated_at=?
               WHERE id=?""",
            (
                str(ig_user_id).strip(),
                uname,
                str(access_token).strip(),
                config.sanitize_graph_host(graph_host),
                token_kind,
                str(token_expires or ""),
                fv,
                fv_at,
                now,
                int(user_id),
            ),
        )
        # Keep any rules created by this user linked to their new ig_user_id
        c.execute("UPDATE rules SET owner_ig_id=? WHERE user_id=?", (str(ig_user_id).strip(), int(user_id)))
        r = c.execute("SELECT * FROM app_users WHERE id=?", (int(user_id),)).fetchone()
        return dict(r) if r else None


def disconnect_user_instagram(user_id: int) -> bool:
    now = int(time.time())
    with DB_LOCK, _connect() as c:
        cur = c.execute(
            """UPDATE app_users
               SET ig_user_id='', ig_username='', ig_access_token='', ig_token_expires='', updated_at=?
               WHERE id=?""",
            (now, int(user_id)),
        )
        return cur.rowcount > 0


def set_user_follow_verified(user_id: int, verified: bool = True) -> bool:
    now = int(time.time())
    with DB_LOCK, _connect() as c:
        cur = c.execute(
            "UPDATE app_users SET follow_verified=?, follow_verified_at=?, updated_at=? WHERE id=?",
            (1 if verified else 0, now if verified else 0, now, int(user_id)),
        )
        return cur.rowcount > 0


def set_user_paused(user_id: int, paused: bool) -> bool:
    now = int(time.time())
    with DB_LOCK, _connect() as c:
        cur = c.execute(
            "UPDATE app_users SET automation_paused=?, updated_at=? WHERE id=?",
            (1 if paused else 0, now, int(user_id)),
        )
        return cur.rowcount > 0


def create_email_otp(email: str, cooldown_sec: int = 30, ttl_sec: int = 600) -> tuple[bool, str]:
    """Generate a 6-digit OTP with per-email cooldown. Returns (ok, code_or_error)."""
    clean = config.sanitize_email(email)
    if not clean:
        return False, "Enter a valid email address."
    now = int(time.time())
    with DB_LOCK, _connect() as c:
        recent = c.execute(
            "SELECT created_at FROM email_otps WHERE email=? ORDER BY created_at DESC LIMIT 1",
            (clean,),
        ).fetchone()
        if recent and (now - int(recent["created_at"])) < cooldown_sec:
            wait_s = cooldown_sec - (now - int(recent["created_at"]))
            return False, f"Please wait {wait_s}s before requesting a new code."
        code = f"{secrets.randbelow(900000) + 100000}"
        c.execute("UPDATE email_otps SET used=1 WHERE email=? AND used=0", (clean,))
        c.execute(
            "INSERT INTO email_otps(email, code_hash, attempts, used, expires_at, created_at) VALUES(?, ?, 0, 0, ?, ?)",
            (clean, _sha256(f"{clean}:{code}"), now + ttl_sec, now),
        )
        return True, code


def verify_email_otp(email: str, code: str) -> tuple[bool, str]:
    clean = config.sanitize_email(email)
    clean_code = (code or "").strip()
    if not clean or len(clean_code) != 6 or not clean_code.isdigit():
        return False, "Enter the 6-digit code sent to your email."
    now = int(time.time())
    with DB_LOCK, _connect() as c:
        row = c.execute(
            "SELECT * FROM email_otps WHERE email=? AND used=0 ORDER BY created_at DESC LIMIT 1",
            (clean,),
        ).fetchone()
        if not row:
            return False, "No active code found. Request a new code."
        if now > int(row["expires_at"]):
            c.execute("UPDATE email_otps SET used=1 WHERE id=?", (row["id"],))
            return False, "Code expired. Request a new code."
        if int(row["attempts"]) >= 5:
            c.execute("UPDATE email_otps SET used=1 WHERE id=?", (row["id"],))
            return False, "Too many wrong attempts. Request a new code."
        expected_hash = _sha256(f"{clean}:{clean_code}")
        if not secrets.compare_digest(str(row["code_hash"]), expected_hash):
            c.execute("UPDATE email_otps SET attempts=attempts+1 WHERE id=?", (row["id"],))
            return False, "Wrong code. Please check and try again."
        c.execute("UPDATE email_otps SET used=1 WHERE id=?", (row["id"],))
        return True, "OK"


def create_session(user_id: int, device_name: str = "", ttl_days: int = 90) -> str:
    raw_token = "srig_" + secrets.token_urlsafe(32)
    now = int(time.time())
    with DB_LOCK, _connect() as c:
        c.execute(
            "INSERT INTO user_sessions(token_hash, user_id, device_name, created_at, last_seen_at, expires_at) VALUES(?, ?, ?, ?, ?, ?)",
            (_sha256(raw_token), int(user_id), (device_name or "")[:80], now, now, now + ttl_days * 86400),
        )
    return raw_token


def get_user_by_session_token(raw_token: str) -> dict | None:
    tok = (raw_token or "").strip()
    if not tok:
        return None
    now = int(time.time())
    th = _sha256(tok)
    with DB_LOCK, _connect() as c:
        row = c.execute(
            """SELECT u.* FROM user_sessions s
               JOIN app_users u ON u.id = s.user_id
               WHERE s.token_hash=? AND s.expires_at > ?""",
            (th, now),
        ).fetchone()
        if not row:
            return None
        c.execute("UPDATE user_sessions SET last_seen_at=? WHERE token_hash=?", (now, th))
        return dict(row)


def revoke_session(raw_token: str):
    tok = (raw_token or "").strip()
    if not tok:
        return
    with DB_LOCK, _connect() as c:
        c.execute("DELETE FROM user_sessions WHERE token_hash=?", (_sha256(tok),))


# ---------------------------------------------------------------------------
# Rules (supports both legacy admin & multi-user scoping)
# ---------------------------------------------------------------------------

def list_rules(enabled_only: bool = False, owner_ig_id: str | None = None, user_id: int | None = None) -> list[dict]:
    clauses = []
    params = []
    if enabled_only:
        clauses.append("enabled=1")
    if user_id is not None:
        clauses.append("user_id=?")
        params.append(int(user_id))
    elif owner_ig_id is not None:
        clauses.append("owner_ig_id=?")
        params.append(str(owner_ig_id).strip())
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    with DB_LOCK, _connect() as c:
        return [dict(r) for r in c.execute(f"SELECT * FROM rules{where} ORDER BY id DESC", params).fetchall()]


def get_rule(rule_id: int, user_id: int | None = None) -> dict | None:
    with DB_LOCK, _connect() as c:
        if user_id is not None:
            r = c.execute("SELECT * FROM rules WHERE id=? AND user_id=?", (int(rule_id), int(user_id))).fetchone()
        else:
            r = c.execute("SELECT * FROM rules WHERE id=?", (int(rule_id),)).fetchone()
        return dict(r) if r else None


def upsert_rule(
    rule_id,
    media_id: str,
    keyword: str,
    dm_text: str,
    public_reply: str,
    enabled: int = 1,
    require_follow: int = 0,
    follow_prompt: str = "",
    owner_ig_id: str | None = None,
    user_id: int = 0,
    media_caption: str = "",
    media_thumb: str = "",
) -> int:
    oid = (owner_ig_id if owner_ig_id is not None else get_cfg("IG_USER_ID")) or ""
    with DB_LOCK, _connect() as c:
        if rule_id:
            if user_id > 0:
                cur = c.execute(
                    """UPDATE rules
                       SET owner_ig_id=?, media_id=?, media_caption=?, media_thumb=?, keyword=?, dm_text=?,
                           public_reply=?, require_follow=?, follow_prompt=?, enabled=?
                       WHERE id=? AND user_id=?""",
                    (
                        oid, media_id, media_caption[:120], config.sanitize_http_url(media_thumb),
                        keyword, dm_text, public_reply, int(bool(require_follow)), follow_prompt,
                        int(bool(enabled)), int(rule_id), int(user_id),
                    ),
                )
                if cur.rowcount == 0:
                    raise PermissionError("Rule not found for this account")
            else:
                c.execute(
                    """UPDATE rules
                       SET owner_ig_id=?, media_id=?, media_caption=?, media_thumb=?, keyword=?, dm_text=?,
                           public_reply=?, require_follow=?, follow_prompt=?, enabled=?
                       WHERE id=?""",
                    (
                        oid, media_id, media_caption[:120], config.sanitize_http_url(media_thumb),
                        keyword, dm_text, public_reply, int(bool(require_follow)), follow_prompt,
                        int(bool(enabled)), int(rule_id),
                    ),
                )
            return int(rule_id)
        cur = c.execute(
            """INSERT INTO rules(
                owner_ig_id, user_id, media_id, media_caption, media_thumb,
                keyword, dm_text, public_reply, require_follow, follow_prompt, enabled, created_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                oid, int(user_id), media_id, media_caption[:120], config.sanitize_http_url(media_thumb),
                keyword, dm_text, public_reply, int(bool(require_follow)), follow_prompt,
                int(bool(enabled)), int(time.time()),
            ),
        )
        return int(cur.lastrowid)


def toggle_rule(rule_id: int, enabled: bool | None = None, user_id: int | None = None) -> dict | None:
    with DB_LOCK, _connect() as c:
        if user_id is not None:
            r = c.execute("SELECT * FROM rules WHERE id=? AND user_id=?", (int(rule_id), int(user_id))).fetchone()
        else:
            r = c.execute("SELECT * FROM rules WHERE id=?", (int(rule_id),)).fetchone()
        if not r:
            return None
        new_val = (1 if enabled else 0) if enabled is not None else (0 if r["enabled"] else 1)
        c.execute("UPDATE rules SET enabled=? WHERE id=?", (new_val, int(rule_id)))
        updated = c.execute("SELECT * FROM rules WHERE id=?", (int(rule_id),)).fetchone()
        return dict(updated) if updated else None


def delete_rule(rule_id: int, user_id: int | None = None) -> bool:
    with DB_LOCK, _connect() as c:
        if user_id is not None:
            cur = c.execute("DELETE FROM rules WHERE id=? AND user_id=?", (int(rule_id), int(user_id)))
        else:
            cur = c.execute("DELETE FROM rules WHERE id=?", (int(rule_id),))
        return cur.rowcount > 0


def increment_rule_stat(rule_id: int, column: str):
    if column not in ("hit_count", "unlock_count"):
        return
    with DB_LOCK, _connect() as c:
        c.execute(f"UPDATE rules SET {column} = {column} + 1 WHERE id=?", (int(rule_id),))


def get_user_stats(user_id: int, owner_ig_id: str) -> dict:
    """Top 3 clean home stats for the mobile app: DMs Sent, Active Rules, Follows Unlocked."""
    with DB_LOCK, _connect() as c:
        r = c.execute(
            """SELECT
                 COALESCE(SUM(CASE WHEN enabled=1 THEN 1 ELSE 0 END), 0) AS active_rules,
                 COUNT(*) AS total_rules,
                 COALESCE(SUM(hit_count), 0) AS dms_sent,
                 COALESCE(SUM(unlock_count), 0) AS follows_unlocked
               FROM rules WHERE user_id=?""",
            (int(user_id),),
        ).fetchone()
        return {
            "dms_sent": int(r["dms_sent"] or 0),
            "active_rules": int(r["active_rules"] or 0),
            "total_rules": int(r["total_rules"] or 0),
            "follows_unlocked": int(r["follows_unlocked"] or 0),
        }


# ---------------------------------------------------------------------------
# Deduplication, Pending Unlocks, Logs & Mini Automation Chats (Latest 5)
# ---------------------------------------------------------------------------

def mark_processed(comment_id: str) -> bool:
    with DB_LOCK, _connect() as c:
        try:
            c.execute(
                "INSERT INTO processed_comments(comment_id, created_at) VALUES(?, ?)",
                (comment_id, int(time.time())),
            )
            return True
        except sqlite3.IntegrityError:
            return False


def unmark_processed(comment_id: str):
    with DB_LOCK, _connect() as c:
        c.execute("DELETE FROM processed_comments WHERE comment_id=?", (comment_id,))


def save_pending_unlock(igsid: str, rule_id: int, username: str, unlocked: int = 0, owner_ig_id: str = ""):
    if not igsid:
        return
    with DB_LOCK, _connect() as c:
        c.execute(
            """INSERT INTO pending_unlocks(igsid, rule_id, owner_ig_id, username, unlocked, created_at)
               VALUES(?, ?, ?, ?, ?, ?)
               ON CONFLICT(igsid, rule_id) DO UPDATE SET
                 owner_ig_id=excluded.owner_ig_id,
                 username=excluded.username,
                 unlocked=excluded.unlocked,
                 created_at=excluded.created_at""",
            (str(igsid), int(rule_id), str(owner_ig_id or ""), username or "", int(unlocked), int(time.time())),
        )


def get_pending_unlock(igsid: str, rule_id: int | None = None, owner_ig_id: str | None = None) -> dict | None:
    if not igsid:
        return None
    with DB_LOCK, _connect() as c:
        if rule_id is not None:
            r = c.execute(
                "SELECT * FROM pending_unlocks WHERE igsid=? AND rule_id=?",
                (str(igsid), int(rule_id)),
            ).fetchone()
        elif owner_ig_id:
            r = c.execute(
                "SELECT * FROM pending_unlocks WHERE igsid=? AND owner_ig_id=? AND unlocked=0 ORDER BY created_at DESC LIMIT 1",
                (str(igsid), str(owner_ig_id)),
            ).fetchone()
        else:
            r = c.execute(
                "SELECT * FROM pending_unlocks WHERE igsid=? AND unlocked=0 ORDER BY created_at DESC LIMIT 1",
                (str(igsid),),
            ).fetchone()
        return dict(r) if r else None


def add_log(username: str, comment_text: str, media_id: str, matched_keyword: str, status: str, detail: str, owner_ig_id: str = ""):
    with DB_LOCK, _connect() as c:
        c.execute(
            "INSERT INTO logs(ts, owner_ig_id, username, comment_text, media_id, matched_keyword, status, detail) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (int(time.time()), str(owner_ig_id or ""), username, comment_text, media_id, matched_keyword, status, detail[:500]),
        )


def list_logs(limit: int = 80, owner_ig_id: str | None = None) -> list[dict]:
    lim = max(1, min(300, int(limit)))
    with DB_LOCK, _connect() as c:
        if owner_ig_id is not None:
            rows = c.execute(
                "SELECT * FROM logs WHERE owner_ig_id=? ORDER BY id DESC LIMIT ?",
                (str(owner_ig_id), lim),
            ).fetchall()
        else:
            rows = c.execute("SELECT * FROM logs ORDER BY id DESC LIMIT ?", (lim,)).fetchall()
        return [dict(r) for r in rows]


def clear_logs(owner_ig_id: str | None = None):
    with DB_LOCK, _connect() as c:
        if owner_ig_id is not None:
            c.execute("DELETE FROM logs WHERE owner_ig_id=?", (str(owner_ig_id),))
        else:
            c.execute("DELETE FROM logs")


def record_chat_message(
    owner_ig_id: str,
    peer_igsid: str,
    peer_username: str,
    direction: str,
    message_text: str,
    rule_id: int = 0,
):
    """Store an automation-triggered DM (OUT) or reply from an active automation peer (IN)."""
    if not owner_ig_id or not peer_igsid or not message_text:
        return
    dir_clean = "OUT" if str(direction).upper() == "OUT" else "IN"
    with DB_LOCK, _connect() as c:
        c.execute(
            """INSERT INTO automation_chats(owner_ig_id, peer_igsid, peer_username, direction, message_text, rule_id, created_at)
               VALUES(?, ?, ?, ?, ?, ?, ?)""",
            (
                str(owner_ig_id),
                str(peer_igsid),
                (peer_username or "").strip().lstrip("@"),
                dir_clean,
                str(message_text)[:800],
                int(rule_id or 0),
                int(time.time()),
            ),
        )


def has_automation_chat(owner_ig_id: str, peer_igsid: str) -> bool:
    """Only record incoming DMs for peers who already interacted with our automation."""
    if not owner_ig_id or not peer_igsid:
        return False
    with DB_LOCK, _connect() as c:
        r = c.execute(
            "SELECT 1 FROM automation_chats WHERE owner_ig_id=? AND peer_igsid=? LIMIT 1",
            (str(owner_ig_id), str(peer_igsid)),
        ).fetchone()
        return r is not None


def get_latest_chats(owner_ig_id: str, max_chats: int = 5, max_messages_per_chat: int = 20) -> list[dict]:
    """Return strictly the latest N (default 5) automation-triggered conversations."""
    if not owner_ig_id:
        return []
    limit_chats = max(1, min(5, int(max_chats)))
    with DB_LOCK, _connect() as c:
        peers = c.execute(
            """SELECT peer_igsid,
                      MAX(created_at) AS last_ts,
                      MAX(CASE WHEN peer_username != '' THEN peer_username ELSE '' END) AS peer_username
               FROM automation_chats
               WHERE owner_ig_id=?
               GROUP BY peer_igsid
               ORDER BY last_ts DESC, MAX(id) DESC
               LIMIT ?""",
            (str(owner_ig_id), limit_chats),
        ).fetchall()
        out = []
        for p in peers:
            msgs = c.execute(
                """SELECT id, direction, message_text, rule_id, created_at
                   FROM automation_chats
                   WHERE owner_ig_id=? AND peer_igsid=?
                   ORDER BY id DESC LIMIT ?""",
                (str(owner_ig_id), p["peer_igsid"], max_messages_per_chat),
            ).fetchall()
            msg_list = [dict(m) for m in reversed(msgs)]
            last_msg = msg_list[-1] if msg_list else None
            out.append({
                "peer_igsid": p["peer_igsid"],
                "peer_username": p["peer_username"] or p["peer_igsid"],
                "last_ts": int(p["last_ts"] or 0),
                "last_message": last_msg["message_text"] if last_msg else "",
                "last_direction": last_msg["direction"] if last_msg else "OUT",
                "messages": msg_list,
            })
        return out


# ---------------------------------------------------------------------------
# Compliance & Housekeeping
# ---------------------------------------------------------------------------

def record_deletion_request(code: str, ig_user_id: str, status: str = "completed"):
    with DB_LOCK, _connect() as c:
        c.execute(
            "INSERT OR REPLACE INTO deletion_requests(code, ig_user_id, status, created_at) VALUES(?, ?, ?, ?)",
            (code, ig_user_id, status, int(time.time())),
        )


def get_deletion_request(code: str) -> dict | None:
    with DB_LOCK, _connect() as c:
        r = c.execute("SELECT * FROM deletion_requests WHERE code=?", (code,)).fetchone()
        return dict(r) if r else None


def purge_user_data(ig_user_id: str) -> int:
    uid = str(ig_user_id or "").strip()
    if not uid:
        return 0
    removed = 0
    with DB_LOCK, _connect() as c:
        removed += c.execute("DELETE FROM pending_unlocks WHERE igsid=? OR owner_ig_id=?", (uid, uid)).rowcount
        removed += c.execute("DELETE FROM logs WHERE username=? OR owner_ig_id=?", (uid, uid)).rowcount
        removed += c.execute("DELETE FROM automation_chats WHERE owner_ig_id=? OR peer_igsid=?", (uid, uid)).rowcount
        removed += c.execute("DELETE FROM rules WHERE owner_ig_id=?", (uid,)).rowcount
        removed += c.execute(
            "UPDATE app_users SET ig_user_id='', ig_username='', ig_access_token='' WHERE ig_user_id=?",
            (uid,),
        ).rowcount
    return removed


def prune_old_records(days: int = 30) -> dict[str, int]:
    cutoff = int(time.time()) - max(7, int(days)) * 86400
    now = int(time.time())
    with DB_LOCK, _connect() as c:
        p = c.execute("DELETE FROM processed_comments WHERE created_at < ?", (cutoff,)).rowcount
        u = c.execute("DELETE FROM pending_unlocks WHERE created_at < ?", (cutoff,)).rowcount
        l = c.execute("DELETE FROM logs WHERE ts < ?", (cutoff,)).rowcount
        ch = c.execute("DELETE FROM automation_chats WHERE created_at < ?", (cutoff,)).rowcount
        o = c.execute("DELETE FROM email_otps WHERE expires_at < ?", (now - 3600,)).rowcount
        s = c.execute("DELETE FROM user_sessions WHERE expires_at < ?", (now,)).rowcount
    return {"processed_comments": p, "pending_unlocks": u, "logs": l, "automation_chats": ch, "otps": o, "sessions": s}


def get_db_stats() -> dict[str, int]:
    with DB_LOCK, _connect() as c:
        return {
            "users": c.execute("SELECT COUNT(*) FROM app_users").fetchone()[0],
            "rules": c.execute("SELECT COUNT(*) FROM rules").fetchone()[0],
            "enabled_rules": c.execute("SELECT COUNT(*) FROM rules WHERE enabled=1").fetchone()[0],
            "processed_comments": c.execute("SELECT COUNT(*) FROM processed_comments").fetchone()[0],
            "pending_unlocks": c.execute("SELECT COUNT(*) FROM pending_unlocks WHERE unlocked=0").fetchone()[0],
            "logs": c.execute("SELECT COUNT(*) FROM logs").fetchone()[0],
            "chats": c.execute("SELECT COUNT(*) FROM automation_chats").fetchone()[0],
        }
