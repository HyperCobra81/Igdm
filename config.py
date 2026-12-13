"""Configuration, constants, validation helpers, and log redaction."""

import os
import re
import time

VERSION = 10
SERVICE_NAME = "srking-ig-comment-dm"
START_TIME = time.time()

HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8080"))

ALLOWED_GRAPH_HOSTS = frozenset({"graph.facebook.com", "graph.instagram.com"})
GRAPH_VERSION_RE = re.compile(r"^v\d+\.\d+$")
URL_HTTP_RE = re.compile(r"^https?://", re.IGNORECASE)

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
    "MAINTENANCE_MODE": os.environ.get("MAINTENANCE_MODE", "0").strip(),
}

ALLOWED_SETTINGS_KEYS = frozenset({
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
    "MAINTENANCE_MODE",
})

MAX_LOGS = 500
WEBHOOK_MAX_WORKERS = int(os.environ.get("WEBHOOK_MAX_WORKERS", "8"))
PRUNE_DAYS = 30
MAX_BODY_BYTES = 1024 * 1024  # 1 MB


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


def safe_int(val, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def sanitize_graph_host(host: str) -> str:
    cleaned = (host or "").strip().lower().rstrip("/")
    if cleaned in ALLOWED_GRAPH_HOSTS:
        return cleaned
    return "graph.facebook.com"


def sanitize_graph_version(ver: str) -> str:
    cleaned = (ver or "").strip()
    if GRAPH_VERSION_RE.fullmatch(cleaned):
        return cleaned
    return "v27.0"


def sanitize_http_url(url: str) -> str:
    val = (url or "").strip()
    if val and URL_HTTP_RE.match(val):
        return val[:2048]
    return ""


def redact_secrets(text: str, secrets_to_mask: list[str] | None = None) -> str:
    """Mask access tokens, secrets, and query token params before logging."""
    if not text:
        return ""
    out = re.sub(r"(access_token|client_secret)=([^&\s\"']+)", r"\1=[REDACTED]", text, flags=re.IGNORECASE)
    if secrets_to_mask:
        for sec in secrets_to_mask:
            if sec and len(sec) >= 8 and sec in out:
                out = out.replace(sec, "[REDACTED]")
    return out
