"""Configuration, environment defaults, path setup, and input sanitization helpers (v11 Multi-User)."""

import os
import re
import time

VERSION = 11
SERVICE_NAME = "srking-ig-comment-dm"
START_TIME = time.time()

HOST = "0.0.0.0"
PORT = int(os.environ.get("PORT", "8080"))
DATA_DIR = os.environ.get("DATA_DIR", "/data")
if not os.path.isdir(DATA_DIR):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
    except OSError:
        DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
        os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "igdm.db")

MAX_BODY_BYTES = 262_144
PRUNE_DAYS = max(7, min(365, int(os.environ.get("PRUNE_DAYS", "30") or "30")))

ALLOWED_GRAPH_HOSTS = frozenset({"graph.facebook.com", "graph.instagram.com"})
GRAPH_VERSION_RE = re.compile(r"^v\d{2}\.\d$")
EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$")

# Default app activation DM text & auto-reply
DEFAULT_ACTIVATION_DM_TEXT = "I've followed you, please activate my automation."
DEFAULT_ACTIVATION_REPLY = "Done bro, activated! Check the automation \u2705"

ENV_DEFAULTS = {
    "PUBLIC_URL": os.environ.get("PUBLIC_URL", "https://ig.srkings.in").rstrip("/"),
    "IG_ACCESS_TOKEN": os.environ.get("IG_ACCESS_TOKEN", ""),
    "IG_USER_ID": os.environ.get("IG_USER_ID", ""),
    "IG_OWN_USERNAME": os.environ.get("IG_OWN_USERNAME", "srking5306").lstrip("@").lower(),
    "IG_GRAPH_HOST": os.environ.get("IG_GRAPH_HOST", "graph.facebook.com").strip().lower(),
    "IG_GRAPH_VERSION": os.environ.get("IG_GRAPH_VERSION", "v27.0").strip(),
    "IG_TOKEN_KIND": os.environ.get("IG_TOKEN_KIND", "system_user").strip(),
    "IG_TOKEN_EXPIRES": os.environ.get("IG_TOKEN_EXPIRES", "").strip(),
    "WEBHOOK_VERIFY_TOKEN": os.environ.get("WEBHOOK_VERIFY_TOKEN", "srking_dm_verify_2026"),
    "ADMIN_PIN": os.environ.get("ADMIN_PIN", "5306"),
    "META_APP_ID": os.environ.get("META_APP_ID", ""),
    "META_APP_SECRET": os.environ.get("META_APP_SECRET", ""),
    "IG_APP_ID": os.environ.get("IG_APP_ID", ""),
    "IG_APP_SECRET": os.environ.get("IG_APP_SECRET", ""),
    "META_LOGIN_CONFIG_ID": os.environ.get("META_LOGIN_CONFIG_ID", ""),
    "MAINTENANCE_MODE": os.environ.get("MAINTENANCE_MODE", "0"),
    # Mobile app & force-update settings (Admin-only env vars)
    "APP_MIN_VERSION_CODE": os.environ.get("APP_MIN_VERSION_CODE", "1"),
    "APP_LATEST_VERSION_NAME": os.environ.get("APP_LATEST_VERSION_NAME", "1.0.0"),
    "APP_GITHUB_REPO": os.environ.get("APP_GITHUB_REPO", "srking5306/sr-dm-studio"),
    "APP_DEEP_LINK_SCHEME": os.environ.get("APP_DEEP_LINK_SCHEME", "srigdm"),
    "ACTIVATION_DM_TEXT": os.environ.get("ACTIVATION_DM_TEXT", DEFAULT_ACTIVATION_DM_TEXT),
    "ACTIVATION_REPLY_TEXT": os.environ.get("ACTIVATION_REPLY_TEXT", DEFAULT_ACTIVATION_REPLY),
    # Email OTP delivery (Admin-only env vars — never exposed via API)
    "SMTP_HOST": os.environ.get("SMTP_HOST", "smtp.gmail.com"),
    "SMTP_PORT": os.environ.get("SMTP_PORT", "587"),
    "SMTP_USER": os.environ.get("SMTP_USER", ""),
    "SMTP_PASS": os.environ.get("SMTP_PASS", ""),
    "SMTP_FROM": os.environ.get("SMTP_FROM", ""),
    "RESEND_API_KEY": os.environ.get("RESEND_API_KEY", ""),
    "BREVO_API_KEY": os.environ.get("BREVO_API_KEY", ""),
}

SECRET_KEYS = frozenset({
    "IG_ACCESS_TOKEN",
    "ADMIN_PIN",
    "META_APP_SECRET",
    "IG_APP_SECRET",
    "SMTP_PASS",
    "RESEND_API_KEY",
    "BREVO_API_KEY",
})

ALLOWED_SETTING_KEYS = frozenset({
    "PUBLIC_URL",
    "IG_ACCESS_TOKEN",
    "IG_USER_ID",
    "IG_OWN_USERNAME",
    "IG_GRAPH_HOST",
    "IG_GRAPH_VERSION",
    "WEBHOOK_VERIFY_TOKEN",
    "ADMIN_PIN",
    "META_APP_ID",
    "META_APP_SECRET",
    "IG_APP_ID",
    "IG_APP_SECRET",
    "META_LOGIN_CONFIG_ID",
    "MAINTENANCE_MODE",
    "APP_MIN_VERSION_CODE",
    "APP_LATEST_VERSION_NAME",
    "APP_GITHUB_REPO",
})

# Allowed mobile deep-link scheme regex
SCHEME_RE = re.compile(r"^[a-z][a-z0-9+\-.]{1,24}$")


def sanitize_graph_host(host: str) -> str:
    h = (host or "").strip().lower()
    return h if h in ALLOWED_GRAPH_HOSTS else "graph.facebook.com"


def sanitize_graph_version(ver: str) -> str:
    v = (ver or "").strip()
    return v if GRAPH_VERSION_RE.match(v) else "v27.0"


def sanitize_http_url(url: str) -> str:
    u = (url or "").strip()
    if u.startswith("https://") or u.startswith("http://"):
        return u
    return ""


def sanitize_email(email: str) -> str:
    e = (email or "").strip().lower()
    if len(e) > 254 or not EMAIL_RE.match(e):
        return ""
    return e


def sanitize_scheme(scheme: str) -> str:
    s = (scheme or "").strip().lower()
    return s if SCHEME_RE.match(s) else "srigdm"


def safe_int(val, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def redact_secrets(text: str, extra: list[str] | None = None) -> str:
    """Scrub known secrets from error strings before returning or logging."""
    out = str(text or "")
    for secret in (extra or []):
        if secret and len(secret) >= 6:
            out = out.replace(secret, "[REDACTED]")
    out = re.sub(r"access_token=[^&\s\"']+", "access_token=[REDACTED]", out)
    out = re.sub(r"client_secret=[^&\s\"']+", "client_secret=[REDACTED]", out)
    return out
