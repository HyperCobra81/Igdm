"""Meta Graph API client with per-user tokens, retry/backoff, Unified Login OAuth, Reels grouping, and crypto (v11)."""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import config
import db

OAUTH_STATES: dict[str, dict] = {}
OAUTH_LOCK = threading.Lock()
TRANSIENT_HTTP_CODES = frozenset({429, 500, 502, 503, 504})


def get_graph_version() -> str:
    return config.sanitize_graph_version(db.get_cfg("IG_GRAPH_VERSION") or "v27.0")


def get_graph_host() -> str:
    return config.sanitize_graph_host(db.get_cfg("IG_GRAPH_HOST") or "graph.facebook.com")


def _http_request(
    url: str,
    method: str = "GET",
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 12,
    retries: int = 2,
) -> tuple[bool, int, str, bool]:
    req_headers = {"User-Agent": f"SRKingIGDM/{config.VERSION}"}
    if headers:
        req_headers.update(headers)
    data = None
    if method == "POST" and payload is not None:
        req_headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")

    last_code = 0
    last_body = ""
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, method=method, headers=req_headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                return True, int(resp.status), body, False
        except urllib.error.HTTPError as e:
            last_code = int(e.code)
            err_body = e.read().decode("utf-8", errors="replace")
            if last_code in TRANSIENT_HTTP_CODES and attempt < retries:
                retry_after = config.safe_int(e.headers.get("Retry-After"), 0) if e.headers else 0
                delay = min(max(retry_after, 0.6 * (2 ** attempt)), 5.0)
                time.sleep(delay)
                continue
            tag = "TOKEN_EXPIRED_OR_INVALID " if '"code":190' in err_body.replace(" ", "") else ""
            return False, last_code, f"{tag}HTTP {last_code}: {err_body}", (last_code in TRANSIENT_HTTP_CODES)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_body = str(e)
            if attempt < retries:
                time.sleep(0.6 * (2 ** attempt))
                continue
            return False, 0, last_body, True
        except Exception as e:
            return False, 0, str(e), False
    return False, last_code, last_body, True


def call_meta_api(
    endpoint: str,
    payload: dict | None = None,
    method: str = "POST",
    host: str | None = None,
    retries: int = 2,
    access_token: str | None = None,
) -> tuple[bool, str, bool]:
    token = access_token if access_token is not None else db.get_cfg("IG_ACCESS_TOKEN")
    if not token:
        return False, "IG_ACCESS_TOKEN not configured", False
    graph_host = config.sanitize_graph_host(host) if host else get_graph_host()
    graph_ver = get_graph_version()
    url = f"https://{graph_host}/{graph_ver}/{endpoint.lstrip('/')}"
    ok, _code, body, transient = _http_request(
        url,
        method=method,
        payload=payload if method == "POST" else None,
        headers={"Authorization": f"Bearer {token}"},
        timeout=12,
        retries=retries,
    )
    return ok, body, transient


def http_json(url: str, headers: dict[str, str] | None = None) -> tuple[bool, dict | str]:
    ok, _code, body, _transient = _http_request(url, method="GET", headers=headers, timeout=15, retries=1)
    if not ok:
        return False, body[:300]
    try:
        return True, json.loads(body or "{}")
    except json.JSONDecodeError as e:
        return False, f"Invalid JSON response: {e}"


def send_ig_message(
    payload: dict,
    ig_user_id: str | None = None,
    access_token: str | None = None,
    graph_host: str | None = None,
) -> tuple[bool, str, bool]:
    user_id = ig_user_id if ig_user_id is not None else db.get_cfg("IG_USER_ID")
    if not user_id:
        return False, "IG_USER_ID not configured", False
    ok, resp, transient = call_meta_api(
        f"{user_id}/messages", payload, method="POST", host=graph_host, access_token=access_token
    )
    if not ok and not transient:
        fb_ok, fb_resp, fb_transient = call_meta_api(
            "me/messages", payload, method="POST", host=graph_host, retries=0, access_token=access_token
        )
        if fb_ok:
            return fb_ok, fb_resp, fb_transient
    return ok, resp, transient


def check_user_follows_business_detail(
    igsid: str,
    access_token: str | None = None,
    graph_host: str | None = None,
) -> tuple[bool | None, str, str]:
    """Return (follows_bool_or_None, username, raw_body)."""
    if not igsid:
        return None, "", "Missing IGSID"
    ok, body, _ = call_meta_api(
        f"{igsid}?fields=username,is_user_follow_business",
        method="GET",
        host=graph_host,
        retries=1,
        access_token=access_token,
    )
    if not ok:
        return None, "", body
    try:
        data = json.loads(body)
        uname = str(data.get("username") or "").strip().lower().lstrip("@")
        if "is_user_follow_business" in data:
            return bool(data["is_user_follow_business"]), uname, body
        return None, uname, f"Field absent: {body}"
    except Exception as e:
        return None, "", str(e)


def check_user_follows_business(
    igsid: str,
    access_token: str | None = None,
    graph_host: str | None = None,
) -> tuple[bool | None, str]:
    follows, _uname, body = check_user_follows_business_detail(igsid, access_token=access_token, graph_host=graph_host)
    return follows, body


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


def fetch_instagram_reels(
    limit: int = 30,
    group_pairs: bool = True,
    access_token: str | None = None,
    ig_user_id: str | None = None,
    graph_host: str | None = None,
) -> tuple[bool, list | str]:
    token = access_token if access_token is not None else db.get_cfg("IG_ACCESS_TOKEN")
    user_id = ig_user_id if ig_user_id is not None else db.get_cfg("IG_USER_ID")
    if not token:
        return False, "Connect your Instagram account first."
    fields = urllib.parse.quote("id,caption,media_type,permalink,thumbnail_url,media_url,timestamp,like_count,comments_count")
    cfg_host = config.sanitize_graph_host(graph_host) if graph_host else get_graph_host()
    other_host = "graph.instagram.com" if cfg_host == "graph.facebook.com" else "graph.facebook.com"
    attempts, ok, body = [], False, ""
    for host in (cfg_host, other_host):
        for target in (["me", user_id] if user_id else ["me"]):
            a_ok, a_body, _ = call_meta_api(
                f"{target}/media?fields={fields}&limit={limit}",
                method="GET",
                host=host,
                retries=1,
                access_token=token,
            )
            if a_ok:
                ok, body = True, a_body
                if access_token is None and host != cfg_host:
                    db.set_cfg({"IG_GRAPH_HOST": host})
                break
            attempts.append(f"{host}/{'me' if target == 'me' else 'ID'}: {a_body[:150]}")
        if ok:
            break
    if not ok:
        return False, "Instagram session expired or rejected. Please reconnect Instagram. Details: " + " || ".join(attempts)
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
                "permalink": config.sanitize_http_url(m.get("permalink") or ""),
                "thumb": config.sanitize_http_url(m.get("thumbnail_url") or m.get("media_url") or ""),
                "timestamp": (m.get("timestamp") or "")[:10],
                "like_count": int(m.get("like_count") or 0),
                "comments_count": int(m.get("comments_count") or 0),
            })
        if group_pairs:
            items = group_trial_public_reels(items)
        return True, items
    except Exception as e:
        return False, f"Parse error: {e}"


def verify_meta_signature(raw_body: bytes, sig_header: str) -> bool:
    secrets_list = [x for x in (db.get_cfg("META_APP_SECRET"), db.get_cfg("IG_APP_SECRET")) if x]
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

    secrets_list = [x for x in (db.get_cfg("META_APP_SECRET"), db.get_cfg("IG_APP_SECRET")) if x]
    if not secrets_list:
        if os.environ.get("ALLOW_UNSIGNED_DEV", "").strip() == "1":
            return True, data
        return False, "META_APP_SECRET not configured"

    for sec in secrets_list:
        expected = hmac.new(sec.encode("utf-8"), payload_b64.encode("utf-8"), hashlib.sha256).digest()
        if hmac.compare_digest(sig, expected):
            return True, data
    return False, "Invalid signed_request signature"


def issue_oauth_state(user_id: int = 0, source: str = "web") -> str:
    now = time.time()
    st = secrets.token_urlsafe(18)
    with OAUTH_LOCK:
        cutoff = now - 600
        for k in [k for k, v in OAUTH_STATES.items() if v.get("ts", 0) < cutoff]:
            OAUTH_STATES.pop(k, None)
        if len(OAUTH_STATES) >= 500:
            oldest = sorted(OAUTH_STATES.items(), key=lambda x: x[1].get("ts", 0))[:100]
            for k, _ in oldest:
                OAUTH_STATES.pop(k, None)
        OAUTH_STATES[st] = {"ts": now, "user_id": int(user_id), "source": source}
    return st


def consume_oauth_state(st: str) -> dict | None:
    with OAUTH_LOCK:
        info = OAUTH_STATES.pop(st, None)
    if not info:
        return None
    if time.time() - float(info.get("ts", 0)) > 600:
        return None
    return info


def derive_app_id() -> str:
    tok = db.get_cfg("IG_ACCESS_TOKEN")
    if not tok:
        return ""
    ver = get_graph_version()
    ok, r = http_json(f"https://graph.facebook.com/{ver}/app", headers={"Authorization": f"Bearer {tok}"})
    if ok and isinstance(r, dict) and r.get("id"):
        db.set_cfg({"META_APP_ID": str(r["id"])})
        return str(r["id"])
    return ""


def build_oauth_url(redirect_uri: str, user_id: int = 0, source: str = "web") -> tuple[bool, str]:
    if not db.get_cfg("META_APP_SECRET"):
        return False, "Server Meta App Secret is not configured by admin."
    app_id = db.get_cfg("META_APP_ID") or derive_app_id()
    if not app_id:
        return False, "Server Meta App ID is not configured by admin."
    config_id = db.get_cfg("META_LOGIN_CONFIG_ID")
    if not config_id or not config_id.isdigit():
        return False, "Server META_LOGIN_CONFIG_ID is not configured by admin."
    st = issue_oauth_state(user_id=user_id, source=source)
    ver = get_graph_version()
    url = f"https://www.facebook.com/{ver}/dialog/oauth?" + urllib.parse.urlencode({
        "client_id": app_id,
        "config_id": config_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "state": st,
    })
    return True, url


def complete_oauth(code: str, redirect_uri: str, user_id: int = 0) -> tuple[bool, str]:
    """Exchange Unified Login code and attach the shared Instagram professional account.

    If user_id > 0 (mobile app user), stores credentials on app_users[user_id].
    Otherwise (legacy web admin), stores credentials in global settings.
    """
    app_id = db.get_cfg("META_APP_ID")
    secret = db.get_cfg("META_APP_SECRET")
    config_id = db.get_cfg("META_LOGIN_CONFIG_ID")
    if not app_id or not secret or not config_id:
        return False, "Server Unified Login setup incomplete."

    ver = get_graph_version()
    q = urllib.parse.urlencode({
        "client_id": app_id,
        "redirect_uri": redirect_uri,
        "client_secret": secret,
        "code": code,
    })
    ok, token_data = http_json(f"https://graph.facebook.com/{ver}/oauth/access_token?" + q)
    if not ok or not isinstance(token_data, dict) or not token_data.get("access_token"):
        return False, f"Login failed: {config.redact_secrets(str(token_data), [secret])}"

    system_user_token = str(token_data["access_token"])
    auth_hdr = {"Authorization": f"Bearer {system_user_token}"}
    ok, accounts = http_json(
        f"https://graph.facebook.com/{ver}/me/assigned_instagram_accounts?fields=id,username&limit=100",
        headers=auth_hdr,
    )
    if not ok or not isinstance(accounts, dict):
        return False, f"Could not load Instagram account: {config.redact_secrets(str(accounts), [system_user_token])}"

    assigned = list(accounts.get("data") or [])
    next_url = (accounts.get("paging") or {}).get("next")
    page_count = 0
    while next_url and page_count < 10:
        page_count += 1
        page_ok, page_data = http_json(str(next_url), headers=auth_hdr)
        if not page_ok or not isinstance(page_data, dict):
            break
        assigned.extend(page_data.get("data") or [])
        next_url = (page_data.get("paging") or {}).get("next")

    accounts_by_id = {
        str(item.get("id")): item for item in assigned
        if isinstance(item, dict) and item.get("id")
    }
    if not accounts_by_id:
        return False, "No Instagram Business or Creator account was selected during login."

    current_id = ""
    if user_id > 0:
        u = db.get_user_by_id(user_id)
        current_id = (u or {}).get("ig_user_id", "")
    else:
        current_id = db.get_cfg("IG_USER_ID")

    ig = accounts_by_id.get(current_id) or next(iter(accounts_by_id.values()))
    ig_id = str(ig.get("id") or "")
    ig_uname = str(ig.get("username") or "").strip().lstrip("@")
    if not ig_id:
        return False, "Meta returned an Instagram account without an ID."

    if user_id > 0:
        db.attach_user_instagram(
            user_id=user_id,
            ig_user_id=ig_id,
            ig_username=ig_uname,
            access_token=system_user_token,
            graph_host="graph.facebook.com",
            token_kind="system_user",
        )
    else:
        db.set_cfg({
            "IG_ACCESS_TOKEN": system_user_token,
            "IG_USER_ID": ig_id,
            "IG_GRAPH_HOST": "graph.facebook.com",
            "IG_TOKEN_KIND": "system_user",
            "IG_TOKEN_EXPIRES": "",
            "IG_OWN_USERNAME": ig_uname or db.get_cfg("IG_OWN_USERNAME"),
        })

    sub_ok, sub, _ = call_meta_api(
        f"{ig_id}/subscribed_apps?subscribed_fields=comments,messages",
        {},
        method="POST",
        retries=1,
        access_token=system_user_token,
    )
    if not sub_ok:
        db.add_log("system", "", "", "-", "CONNECTED_SUBSCRIBE_FAILED", str(sub)[:300], owner_ig_id=ig_id)
        return True, "@" + (ig_uname or ig_id)

    db.add_log(
        "system", "", "", "-", "CONNECTED",
        f"@{ig_uname or ig_id} connected via Unified Login | webhook subscribe: ok",
        owner_ig_id=ig_id,
    )
    return True, "@" + (ig_uname or ig_id)


def run_live_diagnostics() -> dict:
    cfg = db.get_all_cfg()
    result = {
        "version": config.VERSION,
        "uptime_sec": int(time.time() - config.START_TIME),
        "db": db.get_db_stats(),
        "maintenance_mode": cfg.get("MAINTENANCE_MODE") == "1",
        "default_pin_warning": (cfg.get("ADMIN_PIN") in ("", "5306", "CHANGE_THIS_TO_A_PRIVATE_PIN")),
        "signature_check": bool(cfg.get("META_APP_SECRET") or cfg.get("IG_APP_SECRET")),
        "otp_provider_ready": bool(
            os.environ.get("RESEND_API_KEY") or os.environ.get("BREVO_API_KEY")
            or (os.environ.get("SMTP_USER") and os.environ.get("SMTP_PASS"))
            or cfg.get("RESEND_API_KEY") or cfg.get("BREVO_API_KEY")
            or (cfg.get("SMTP_USER") and cfg.get("SMTP_PASS"))
        ),
        "graph_host": get_graph_host(),
        "graph_version": get_graph_version(),
        "token_check": {"ok": False, "detail": "No IG_ACCESS_TOKEN configured"},
        "subscription_check": {"ok": False, "detail": "Skipped (no token/user_id)"},
    }
    uid = cfg.get("IG_USER_ID", "")
    if cfg.get("IG_ACCESS_TOKEN") and uid:
        ok, body, _ = call_meta_api(f"{uid}?fields=id,username", method="GET", retries=0)
        if ok:
            try:
                parsed = json.loads(body)
                result["token_check"] = {"ok": True, "detail": f"Valid for @{parsed.get('username') or uid} ({parsed.get('id')})"}
            except Exception:
                result["token_check"] = {"ok": True, "detail": "Token accepted by Meta Graph API"}
        else:
            result["token_check"] = {"ok": False, "detail": config.redact_secrets(body, [cfg["IG_ACCESS_TOKEN"]])[:220]}

        sub_ok, sub_body, _ = call_meta_api(f"{uid}/subscribed_apps", method="GET", retries=0)
        if sub_ok:
            result["subscription_check"] = {"ok": True, "detail": sub_body[:220]}
        else:
            result["subscription_check"] = {"ok": False, "detail": config.redact_secrets(sub_body, [cfg["IG_ACCESS_TOKEN"]])[:220]}
    return result


def background_maintenance_loop(stop_event: threading.Event):
    while not stop_event.wait(6 * 3600):
        try:
            db.prune_old_records(config.PRUNE_DAYS)
            exp = config.safe_int(db.get_cfg("IG_TOKEN_EXPIRES"), 0)
            tok = db.get_cfg("IG_ACCESS_TOKEN")
            if tok and exp and exp - time.time() < 15 * 86400 and get_graph_host() == "graph.instagram.com":
                ok, r = http_json(
                    "https://graph.instagram.com/refresh_access_token?"
                    + urllib.parse.urlencode({"grant_type": "ig_refresh_token", "access_token": tok})
                )
                if ok and isinstance(r, dict) and r.get("access_token"):
                    db.set_cfg({
                        "IG_ACCESS_TOKEN": r["access_token"],
                        "IG_TOKEN_EXPIRES": str(int(time.time()) + int(r.get("expires_in") or 5184000)),
                    })
                    db.add_log("system", "", "", "-", "TOKEN_REFRESHED", "Auto-refreshed for 60 more days")
                else:
                    db.add_log("system", "", "", "-", "TOKEN_REFRESH_FAILED", str(r)[:200])
        except Exception as e:
            db.add_log("system", "", "", "-", "MAINTENANCE_ERROR", repr(e)[:200])


PROFILE_CACHE: dict[str, tuple[float, dict]] = {}
PROFILE_LOCK = threading.Lock()


def fetch_instagram_profile(
    ig_user_id: str,
    access_token: str,
    graph_host: str = "graph.facebook.com",
    ttl_sec: int = 300,
) -> dict:
    """Fetch live Instagram profile with graceful field & host fallbacks (5-min cache)."""
    uid = (ig_user_id or "").strip()
    if not uid or not access_token:
        return {}
    now = time.time()
    with PROFILE_LOCK:
        hit = PROFILE_CACHE.get(uid)
        if hit and now - hit[0] < ttl_sec:
            return dict(hit[1])

    field_sets = [
        "id,username,name,profile_picture_url,biography,followers_count,follows_count,media_count",
        "id,username,name,profile_picture_url,followers_count,follows_count,media_count",
        "id,username,name,profile_picture_url,followers_count,media_count",
        "id,username,profile_picture_url,media_count",
    ]
    cfg_host = config.sanitize_graph_host(graph_host)
    other_host = "graph.instagram.com" if cfg_host == "graph.facebook.com" else "graph.facebook.com"

    parsed = None
    for host in (cfg_host, other_host):
        for fs in field_sets:
            ok, body, _ = call_meta_api(
                f"{uid}?fields={urllib.parse.quote(fs)}",
                method="GET",
                host=host,
                retries=0,
                access_token=access_token,
            )
            if ok:
                try:
                    parsed = json.loads(body)
                    if isinstance(parsed, dict) and (parsed.get("id") or parsed.get("username")):
                        break
                except Exception:
                    parsed = None
        if parsed:
            break

    if not parsed:
        return {}

    prof = {
        "id": str(parsed.get("id") or uid),
        "username": str(parsed.get("username") or "").lstrip("@"),
        "name": str(parsed.get("name") or ""),
        "profile_picture_url": config.sanitize_http_url(str(parsed.get("profile_picture_url") or "")),
        "biography": str(parsed.get("biography") or "")[:200],
        "media_count": config.safe_int(parsed.get("media_count"), 0),
        "followers_count": config.safe_int(parsed.get("followers_count"), 0),
        "follows_count": config.safe_int(parsed.get("follows_count"), 0),
    }
    with PROFILE_LOCK:
        PROFILE_CACHE[uid] = (now, prof)
    return prof
