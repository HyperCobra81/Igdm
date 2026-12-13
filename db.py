"""Thread-safe SQLite storage layer with WAL mode, migrations, settings cache, and pruning."""

import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import config

DB_PATH = config.resolve_db_path()
DB_LOCK = threading.RLock()

_CONN: sqlite3.Connection | None = None
_SETTINGS_CACHE: dict[str, str] | None = None


def _connect() -> sqlite3.Connection:
    global _CONN
    if _CONN is None:
        conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=10.0)
        conn.row_factory = sqlite3.Row
        if DB_PATH != ":memory:":
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        _CONN = conn
    return _CONN


def reset_connection(new_db_path: str | None = None):
    """Close cached connection (useful for graceful shutdown and isolated tests)."""
    global _CONN, _SETTINGS_CACHE, DB_PATH
    with DB_LOCK:
        if _CONN is not None:
            try:
                _CONN.close()
            except Exception:
                pass
            _CONN = None
        _SETTINGS_CACHE = None
        if new_db_path is not None:
            DB_PATH = new_db_path


def is_persistent_db() -> bool:
    return DB_PATH != ":memory:" and not DB_PATH.startswith("/tmp")


def init_db():
    global _SETTINGS_CACHE
    with DB_LOCK:
        conn = _connect()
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
                hit_count INTEGER NOT NULL DEFAULT 0,
                unlock_count INTEGER NOT NULL DEFAULT 0,
                last_triggered_at TEXT NOT NULL DEFAULT '',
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

        # Backwards-compatible schema migrations for older databases (v1-v9)
        rule_cols = {row["name"] for row in conn.execute("PRAGMA table_info(rules)").fetchall()}
        migrations = [
            ("media_label", "ALTER TABLE rules ADD COLUMN media_label TEXT NOT NULL DEFAULT ''"),
            ("media_thumb", "ALTER TABLE rules ADD COLUMN media_thumb TEXT NOT NULL DEFAULT ''"),
            ("media_permalink", "ALTER TABLE rules ADD COLUMN media_permalink TEXT NOT NULL DEFAULT ''"),
            ("require_follow", "ALTER TABLE rules ADD COLUMN require_follow INTEGER NOT NULL DEFAULT 1"),
            ("follow_prompt", "ALTER TABLE rules ADD COLUMN follow_prompt TEXT NOT NULL DEFAULT ''"),
            ("hit_count", "ALTER TABLE rules ADD COLUMN hit_count INTEGER NOT NULL DEFAULT 0"),
            ("unlock_count", "ALTER TABLE rules ADD COLUMN unlock_count INTEGER NOT NULL DEFAULT 0"),
            ("last_triggered_at", "ALTER TABLE rules ADD COLUMN last_triggered_at TEXT NOT NULL DEFAULT ''"),
        ]
        for col, ddl in migrations:
            if col not in rule_cols:
                conn.execute(ddl)

        log_cols = {row["name"] for row in conn.execute("PRAGMA table_info(logs)").fetchall()}
        if "media_id" not in log_cols:
            conn.execute("ALTER TABLE logs ADD COLUMN media_id TEXT DEFAULT ''")

        conn.executescript("""
            CREATE INDEX IF NOT EXISTS idx_rules_enabled ON rules (enabled, id DESC);
            CREATE INDEX IF NOT EXISTS idx_pending_lookup ON pending_unlocks (igsid, unlocked, updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_pending_rule ON pending_unlocks (rule_id);
            CREATE INDEX IF NOT EXISTS idx_logs_status ON logs (status, id DESC);
            CREATE INDEX IF NOT EXISTS idx_processed_at ON processed_comments (processed_at);
        """)
        conn.commit()
        _SETTINGS_CACHE = None
        prune_old_records(config.PRUNE_DAYS)


def _load_settings_cache() -> dict[str, str]:
    global _SETTINGS_CACHE
    with DB_LOCK:
        if _SETTINGS_CACHE is None:
            conn = _connect()
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            _SETTINGS_CACHE = {r["key"]: r["value"].strip() for r in rows if r["value"] and r["value"].strip()}
        return _SETTINGS_CACHE


def get_cfg(key: str) -> str:
    cache = _load_settings_cache()
    val = cache.get(key)
    if val:
        return val
    return config.ENV_DEFAULTS.get(key, "")


def get_all_cfg() -> dict[str, str]:
    cache = _load_settings_cache()
    merged = dict(config.ENV_DEFAULTS)
    merged.update(cache)
    return merged


def set_cfg(updates: dict):
    global _SETTINGS_CACHE
    with DB_LOCK:
        conn = _connect()
        for k, v in updates.items():
            if k not in config.ALLOWED_SETTINGS_KEYS or v is None:
                continue
            val = str(v).strip()
            if k == "IG_OWN_USERNAME":
                val = val.lower().lstrip("@")
            elif k == "IG_GRAPH_HOST":
                val = config.sanitize_graph_host(val) if val else ""
            elif k == "IG_GRAPH_VERSION":
                val = config.sanitize_graph_version(val) if val else ""
            elif k == "MAINTENANCE_MODE":
                val = "1" if val in ("1", "true", "True", "yes") else "0"
            if val == "":
                conn.execute("DELETE FROM settings WHERE key = ?", (k,))
            else:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, val),
                )
        conn.commit()
        _SETTINGS_CACHE = None


def add_log(username: str, comment_text: str, media_id: str, matched_keyword: str, status: str, detail: str = ""):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    secrets_list = [get_cfg("IG_ACCESS_TOKEN"), get_cfg("META_APP_SECRET"), get_cfg("IG_APP_SECRET")]
    safe_detail = config.redact_secrets(str(detail or ""), secrets_list)[:450]
    with DB_LOCK:
        conn = _connect()
        conn.execute(
            "INSERT INTO logs (created_at, username, comment_text, media_id, matched_keyword, status, detail) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                now,
                str(username or "")[:80],
                str(comment_text or "")[:200],
                str(media_id or "")[:80],
                str(matched_keyword or "-")[:80],
                str(status or "INFO")[:40],
                safe_detail,
            ),
        )
        conn.execute(
            f"DELETE FROM logs WHERE id NOT IN (SELECT id FROM logs ORDER BY id DESC LIMIT {config.MAX_LOGS})"
        )
        conn.commit()


def clear_logs() -> int:
    with DB_LOCK:
        conn = _connect()
        cur = conn.execute("DELETE FROM logs")
        conn.commit()
        return cur.rowcount


def mark_processed(comment_id: str) -> bool:
    if not comment_id:
        return True
    now = datetime.now(timezone.utc).isoformat()
    with DB_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO processed_comments (comment_id, processed_at) VALUES (?, ?)",
                (comment_id, now),
            )
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False


def unmark_processed(comment_id: str):
    """Remove comment_id on transient transport failure so Meta retries can recover."""
    if not comment_id:
        return
    with DB_LOCK:
        conn = _connect()
        conn.execute("DELETE FROM processed_comments WHERE comment_id = ?", (comment_id,))
        conn.commit()


def prune_old_records(days: int = 30) -> dict:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, days))).isoformat()
    with DB_LOCK:
        conn = _connect()
        c1 = conn.execute("DELETE FROM processed_comments WHERE processed_at < ?", (cutoff,)).rowcount
        c2 = conn.execute("DELETE FROM pending_unlocks WHERE updated_at < ?", (cutoff,)).rowcount
        conn.commit()
    return {"pruned_comments": c1, "pruned_pending": c2}


def list_rules(enabled_only: bool = False) -> list[dict]:
    with DB_LOCK:
        conn = _connect()
        q = "SELECT * FROM rules WHERE enabled = 1 ORDER BY id DESC" if enabled_only else "SELECT * FROM rules ORDER BY id DESC"
        return [dict(r) for r in conn.execute(q).fetchall()]


def get_rule(rule_id: int) -> dict | None:
    with DB_LOCK:
        conn = _connect()
        row = conn.execute("SELECT * FROM rules WHERE id = ?", (rule_id,)).fetchone()
        return dict(row) if row else None


def create_rule(data: dict) -> int:
    now = datetime.now(timezone.utc).isoformat()
    with DB_LOCK:
        conn = _connect()
        cur = conn.execute(
            """INSERT INTO rules
               (keyword, media_id, media_label, media_thumb, media_permalink, dm_text,
                public_reply, require_follow, follow_prompt, enabled, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                data["keyword"],
                data["media_id"],
                data.get("media_label", ""),
                config.sanitize_http_url(data.get("media_thumb", "")),
                config.sanitize_http_url(data.get("media_permalink", "")),
                data["dm_text"],
                data.get("public_reply", ""),
                1 if data.get("require_follow", 1) else 0,
                data.get("follow_prompt", ""),
                1 if data.get("enabled", 1) else 0,
                now,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)


def update_rule(rule_id: int, updates: dict) -> bool:
    allowed_cols = (
        "keyword", "media_id", "media_label", "media_thumb", "media_permalink",
        "dm_text", "public_reply", "require_follow", "follow_prompt", "enabled",
    )
    fields, vals = [], []
    for col in allowed_cols:
        if col not in updates:
            continue
        fields.append(f"{col} = ?")
        if col in ("enabled", "require_follow"):
            vals.append(1 if updates[col] else 0)
        elif col in ("media_thumb", "media_permalink"):
            vals.append(config.sanitize_http_url(str(updates[col])))
        else:
            vals.append(str(updates[col]).strip())
    if not fields:
        return False
    vals.append(rule_id)
    with DB_LOCK:
        conn = _connect()
        cur = conn.execute(f"UPDATE rules SET {', '.join(fields)} WHERE id = ?", vals)
        conn.commit()
        return cur.rowcount > 0


def delete_rule(rule_id: int) -> bool:
    with DB_LOCK:
        conn = _connect()
        cur = conn.execute("DELETE FROM rules WHERE id = ?", (rule_id,))
        conn.execute("DELETE FROM pending_unlocks WHERE rule_id = ?", (rule_id,))
        conn.commit()
        return cur.rowcount > 0


def increment_rule_stat(rule_id: int, field: str = "hit_count"):
    if field not in ("hit_count", "unlock_count"):
        return
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    with DB_LOCK:
        conn = _connect()
        conn.execute(
            f"UPDATE rules SET {field} = {field} + 1, last_triggered_at = ? WHERE id = ?",
            (now, rule_id),
        )
        conn.commit()


def save_pending_unlock(igsid: str, rule_id: int, username: str = "", unlocked: int = 0):
    if not igsid:
        return
    now = datetime.now(timezone.utc).isoformat()
    with DB_LOCK:
        conn = _connect()
        conn.execute(
            """INSERT INTO pending_unlocks (igsid, rule_id, username, unlocked, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(igsid, rule_id) DO UPDATE SET
                 unlocked = excluded.unlocked,
                 username = CASE WHEN excluded.username != '' THEN excluded.username ELSE pending_unlocks.username END,
                 updated_at = excluded.updated_at""",
            (igsid, rule_id, username, unlocked, now),
        )
        conn.commit()


def get_pending_unlock(igsid: str, rule_id: int | None = None) -> dict | None:
    with DB_LOCK:
        conn = _connect()
        if rule_id is None:
            row = conn.execute(
                "SELECT rule_id, username, unlocked FROM pending_unlocks "
                "WHERE igsid = ? AND unlocked = 0 ORDER BY updated_at DESC LIMIT 1",
                (igsid,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT rule_id, username, unlocked FROM pending_unlocks WHERE igsid = ? AND rule_id = ?",
                (igsid, rule_id),
            ).fetchone()
        return dict(row) if row else None


def list_logs(limit: int = 100) -> list[dict]:
    with DB_LOCK:
        conn = _connect()
        return [dict(r) for r in conn.execute("SELECT * FROM logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]


def record_deletion_request(code: str, user_id: str) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    with DB_LOCK:
        conn = _connect()
        if user_id:
            conn.execute("DELETE FROM pending_unlocks WHERE igsid = ?", (user_id,))
        conn.execute(
            "INSERT INTO deletion_requests (code, user_id, status, created_at) VALUES (?, ?, 'COMPLETED', ?)",
            (code, user_id, now),
        )
        conn.commit()
    return now


def get_deletion_request(code: str) -> dict | None:
    with DB_LOCK:
        conn = _connect()
        row = conn.execute(
            "SELECT code, status, created_at FROM deletion_requests WHERE code = ?",
            (code,),
        ).fetchone()
        return dict(row) if row else None


def get_db_stats() -> dict:
    with DB_LOCK:
        conn = _connect()
        counts = {}
        for tbl in ("rules", "logs", "pending_unlocks", "processed_comments", "deletion_requests"):
            counts[tbl] = int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
        pending_active = int(conn.execute("SELECT COUNT(*) FROM pending_unlocks WHERE unlocked = 0").fetchone()[0])
        unlocked_total = int(conn.execute("SELECT COUNT(*) FROM pending_unlocks WHERE unlocked = 1").fetchone()[0])
    size_bytes = os.path.getsize(DB_PATH) if DB_PATH != ":memory:" and os.path.exists(DB_PATH) else 0
    return {
        "path": DB_PATH,
        "persistent": is_persistent_db(),
        "size_kb": round(size_bytes / 1024, 1),
        "counts": counts,
        "pending_active": pending_active,
        "unlocked_total": unlocked_total,
    }
