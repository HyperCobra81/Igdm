"""Comment-to-DM matching engine, Follow-Gate state machine, templating, and webhook processor."""

import json
import random
import re

import db
import meta_api

FOLLOW_CONFIRM_RE = re.compile(
    r"\b(done|followed|following|ok|okay|yes|haan|ha|kar diya|kardiya|ho gaya|hogaya|check)\b",
    re.IGNORECASE,
)


def keyword_matches(comment_text: str, keyword_spec: str) -> str | None:
    text_low = (comment_text or "").strip().lower()
    if not text_low:
        return None
    parts = [p.strip().lower() for p in (keyword_spec or "").split(",") if p.strip()]
    for kw in parts:
        if kw == "*":
            return "ANY(*)"
        if re.fullmatch(r"[a-z0-9_]+", kw):
            if re.search(rf"(?<![a-z0-9_]){re.escape(kw)}(?![a-z0-9_])", text_low):
                return kw.upper()
        else:
            if kw in text_low:
                return kw.upper()
    return None


def find_matching_rule(comment_text: str, media_id: str) -> dict | None:
    incoming_media = (media_id or "").strip()
    rows = db.list_rules(enabled_only=True)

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


def render_template(text: str, username: str = "") -> str:
    """Substitute {username} safely without failing on unrelated braces."""
    uname = (username or "").strip().lstrip("@") or "friend"
    return (text or "").replace("{username}", uname)


def pick_public_reply(reply_spec: str, username: str = "") -> str:
    """Support pipe-separated public reply variants to avoid repetitive comment spam."""
    raw = (reply_spec or "").strip()
    if not raw:
        return ""
    variants = [v.strip() for v in raw.split("|") if v.strip()]
    if not variants:
        return ""
    chosen = random.choice(variants)
    return render_template(chosen, username)


def build_follow_gate_text(rule: dict, with_button: bool = True, username: str = "") -> str:
    custom = (rule.get("follow_prompt") or "").strip()
    if custom:
        return render_template(custom, username)
    own = db.get_cfg("IG_OWN_USERNAME") or "srking5306"
    if with_button:
        return f"Hey! Link unlock karne ke liye pehle @{own} ko Follow karo, phir neeche 'I'm Following' button tap karo (ya DONE reply karo)."
    return f"Hey! Link unlock karne ke liye pehle @{own} ko Follow karo, phir is chat mein DONE likh ke bhejo."


def handle_comment_event(
    comment_id: str,
    username: str,
    comment_text: str,
    media_id: str,
    dry_run: bool = False,
    from_id: str = "",
) -> dict:
    own_user = db.get_cfg("IG_OWN_USERNAME")
    own_uid = db.get_cfg("IG_USER_ID")
    uname = (username or "").strip().lower().lstrip("@")
    if not dry_run:
        if (uname and own_user and uname == own_user) or (from_id and own_uid and from_id == own_uid):
            return {"status": "SKIPPED", "detail": "Ignored own account comment"}
        if db.get_cfg("MAINTENANCE_MODE") == "1":
            db.add_log(username or "unknown", comment_text, media_id, "-", "PAUSED", "Maintenance mode active")
            return {"status": "PAUSED", "detail": "Automation paused (maintenance mode)"}
        if not db.mark_processed(comment_id):
            return {"status": "SKIPPED", "detail": "Duplicate comment_id ignored"}

    rule = find_matching_rule(comment_text, media_id)
    if not rule:
        db.add_log(username or "unknown", comment_text, media_id, "-", "NO_MATCH", f"No rule matched for Reel {media_id or 'unknown'}")
        return {"status": "NO_MATCH", "detail": f"No active rule matched for Reel {media_id or 'unknown'}"}

    matched_kw = rule.get("_matched_kw") or rule["keyword"]
    req_follow = bool(rule.get("require_follow"))
    final_dm = render_template(rule["dm_text"], username)
    pub_reply_text = pick_public_reply(rule.get("public_reply", ""), username)

    if dry_run:
        mode = "FOLLOW_GATE -> VERIFY -> DM" if req_follow else "DIRECT_DM"
        preview = build_follow_gate_text(rule, username=username) if req_follow else final_dm
        db.add_log(username or "test_user", comment_text, media_id, matched_kw, "SIMULATED", f"[{mode}] Reel {media_id} -> {preview[:160]}")
        return {
            "status": "SIMULATED",
            "mode": mode,
            "rule_id": rule["id"],
            "matched_keyword": matched_kw,
            "rule_media_id": rule["media_id"],
            "step1_dm": preview,
            "final_dm": final_dm,
            "public_reply": pub_reply_text,
        }

    if not db.get_cfg("IG_ACCESS_TOKEN") or not own_uid:
        db.unmark_processed(comment_id)
        db.add_log(username or "unknown", comment_text, media_id, matched_kw, "CONFIG_MISSING", "Set IG_ACCESS_TOKEN and IG_USER_ID")
        return {"status": "CONFIG_MISSING", "detail": "Set IG_ACCESS_TOKEN and IG_USER_ID"}

    transient_fail = False
    if req_follow:
        gate_text = build_follow_gate_text(rule, with_button=True, username=username)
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
        dm_ok, dm_resp, transient_fail = meta_api.send_ig_message(btn_payload)
        if not dm_ok and not transient_fail:
            dm_ok, dm_resp, transient_fail = meta_api.send_ig_message({
                "recipient": {"comment_id": comment_id},
                "message": {"text": build_follow_gate_text(rule, with_button=False, username=username)},
            })
        if dm_ok:
            db.increment_rule_stat(int(rule["id"]), "hit_count")
            try:
                parsed = json.loads(dm_resp)
                for sid in {str(parsed.get("recipient_id") or ""), str(from_id or "")}:
                    if sid:
                        db.save_pending_unlock(sid, int(rule["id"]), username or "", unlocked=0)
            except Exception:
                if from_id:
                    db.save_pending_unlock(str(from_id), int(rule["id"]), username or "", unlocked=0)
        status = "FOLLOW_GATE_SENT" if dm_ok else "DM_ERROR"
    else:
        dm_ok, dm_resp, transient_fail = meta_api.send_ig_message({
            "recipient": {"comment_id": comment_id},
            "message": {"text": final_dm},
        })
        if dm_ok:
            db.increment_rule_stat(int(rule["id"]), "hit_count")
        status = "DM_SENT" if dm_ok else "DM_ERROR"

    if not dm_ok and transient_fail:
        db.unmark_processed(comment_id)

    pub_detail = ""
    if pub_reply_text:
        pub_ok, pub_resp, _ = meta_api.call_meta_api(
            f"{comment_id}/replies",
            {"message": pub_reply_text},
            method="POST",
            retries=1,
        )
        pub_detail = f" | PublicReply={'OK' if pub_ok else pub_resp[:120]}"

    db.add_log(username or "unknown", comment_text, media_id, matched_kw, status, dm_resp[:220] + pub_detail)
    return {"status": status, "matched_keyword": matched_kw, "detail": dm_resp + pub_detail}


def handle_follow_verify_event(
    igsid: str,
    rule_id: int | None = None,
    trigger_text: str = "",
    dry_run_follows: bool | None = None,
) -> dict:
    if not igsid:
        return {"status": "SKIPPED", "detail": "No sender IGSID"}

    if dry_run_follows is None and db.get_cfg("MAINTENANCE_MODE") == "1":
        return {"status": "PAUSED", "detail": "Automation paused (maintenance mode)"}

    pending = db.get_pending_unlock(igsid, rule_id)
    if rule_id is None:
        if not pending:
            return {"status": "NO_PENDING", "detail": "No pending follow-unlock for this user"}
        rule_id = int(pending["rule_id"])
        uname = pending["username"] or igsid
    else:
        if pending and pending["unlocked"] == 1 and dry_run_follows is None:
            return {"status": "ALREADY_UNLOCKED", "detail": "Already unlocked once"}
        uname = (pending["username"] if pending else "") or igsid

    rule = db.get_rule(rule_id)
    if not rule:
        return {"status": "NO_RULE", "detail": f"Rule #{rule_id} not found"}

    final_dm = render_template(rule["dm_text"], uname)

    if dry_run_follows is not None:
        follows, check_detail = dry_run_follows, "Simulated follow check"
    else:
        follows, check_detail = meta_api.check_user_follows_business(igsid)

    if follows is True:
        if dry_run_follows is not None:
            status = "SIMULATED_UNLOCKED"
            db.add_log(uname, trigger_text or "I'm Following", rule["media_id"], rule["keyword"], status, f"Follow verified -> {final_dm[:140]}")
            return {"status": status, "unlocked": True, "dm_text": final_dm}

        ok, resp, _ = meta_api.send_ig_message({
            "recipient": {"id": igsid},
            "message": {"text": final_dm},
        })
        if ok:
            db.save_pending_unlock(igsid, rule_id, uname, unlocked=1)
            db.increment_rule_stat(rule_id, "unlock_count")
        status = "DM_UNLOCKED" if ok else "DM_ERROR"
        db.add_log(uname, trigger_text or "I'm Following", rule["media_id"], rule["keyword"], status, f"Follow verified | {resp[:160]}")
        return {"status": status, "unlocked": ok, "detail": resp}

    own = db.get_cfg("IG_OWN_USERNAME") or "srking5306"
    if follows is None:
        nf_status = "VERIFY_ERROR"
        retry_text = f"Follow status abhi check nahi ho paya. Pehle @{own} ko follow karo, phir thodi der baad DONE likh ke bhejo."
    else:
        nf_status = "NOT_FOLLOWING"
        retry_text = f"Abhi @{own} follow nahi hua dikh raha hai! Pehle Follow button dabao, phir neeche dobara tap karo."

    if dry_run_follows is not None:
        db.add_log(uname, trigger_text or "I'm Following", rule["media_id"], rule["keyword"], "SIMULATED_NOT_FOLLOWING", retry_text)
        return {"status": "SIMULATED_NOT_FOLLOWING", "unlocked": False, "reply": retry_text}

    ok, resp, _ = meta_api.send_ig_message({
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
        ok, resp, _ = meta_api.send_ig_message({"recipient": {"id": igsid}, "message": {"text": retry_text}})
    db.add_log(uname, trigger_text or "I'm Following", rule["media_id"], rule["keyword"], nf_status, f"{check_detail[:90]} | {resp[:150]}")
    return {"status": nf_status, "unlocked": False, "detail": resp}


def process_webhook(payload: dict):
    results = []
    handled_any = False
    try:
        own_uid = db.get_cfg("IG_USER_ID")
        for entry in payload.get("entry", []):
            if not isinstance(entry, dict):
                continue
            for change in entry.get("changes", []):
                if not isinstance(change, dict):
                    continue
                if change.get("field") == "comments":
                    val = change.get("value") or {}
                    comment_id = str(val.get("id") or "")
                    text = str(val.get("text") or "")
                    frm = val.get("from") or {}
                    username = str(frm.get("username") or "")
                    media_id = str((val.get("media") or {}).get("id") or "")
                    if comment_id and text:
                        handled_any = True
                        results.append(
                            handle_comment_event(
                                comment_id,
                                username,
                                text,
                                media_id,
                                dry_run=False,
                                from_id=str(frm.get("id") or ""),
                            )
                        )

            for msg_ev in entry.get("messaging", []):
                if not isinstance(msg_ev, dict):
                    continue
                sender_id = str((msg_ev.get("sender") or {}).get("id") or "")
                if not sender_id or (own_uid and sender_id == own_uid):
                    continue
                pb = msg_ev.get("postback")
                if pb and isinstance(pb, dict):
                    pb_payload = str(pb.get("payload") or "")
                    if pb_payload.startswith("VERIFY_FOLLOW:"):
                        handled_any = True
                        try:
                            rid = int(pb_payload.split(":", 1)[1])
                        except ValueError:
                            rid = None
                        results.append(handle_follow_verify_event(sender_id, rid, trigger_text="Button: I'm Following"))
                    continue
                msg = msg_ev.get("message")
                if msg and isinstance(msg, dict) and not msg.get("is_echo"):
                    txt = str(msg.get("text") or "").strip()
                    if txt and FOLLOW_CONFIRM_RE.search(txt):
                        handled_any = True
                        results.append(handle_follow_verify_event(sender_id, None, trigger_text=txt))

        if not handled_any:
            fields = sorted(
                {c.get("field") for e in payload.get("entry", []) if isinstance(e, dict) for c in e.get("changes", []) if isinstance(c, dict)}
                | {"messaging" for e in payload.get("entry", []) if isinstance(e, dict) and e.get("messaging")}
            )
            db.add_log("meta-webhook", "", "", "-", "WEBHOOK_RAW", f"object={payload.get('object')} entries={len(payload.get('entry', []))} fields={fields}")

        for r in results:
            if r.get("status") in ("NO_PENDING", "NO_RULE"):
                db.add_log("system", "", "", "-", r["status"], str(r.get("detail", ""))[:200])
    except Exception as e:
        db.add_log("system", "", "", "-", "WEBHOOK_ERROR", repr(e)[:300])
