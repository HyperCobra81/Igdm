"""Multi-User Comment-to-DM engine, Admin Follow-Gate activation, Mini 5-Chat recorder, and Webhook router (v11)."""

import json
import random
import re

import config
import db
import meta_api

FOLLOW_CONFIRM_RE = re.compile(
    r"\b(done|followed|following|ok|okay|yes|haan|ha|kar diya|kardiya|ho gaya|hogaya|check)\b",
    re.IGNORECASE,
)

ADMIN_ACTIVATION_RE = re.compile(
    r"\b(activate|automation|verified|followed|follow|unlock|start|hi|hello|done)\b",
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


def find_matching_rule(
    comment_text: str,
    media_id: str,
    owner_ig_id: str | None = None,
    user_id: int | None = None,
) -> dict | None:
    incoming_media = (media_id or "").strip()
    rows = db.list_rules(enabled_only=True, owner_ig_id=owner_ig_id, user_id=user_id)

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
    uname = (username or "").strip().lstrip("@") or "friend"
    return (text or "").replace("{username}", uname)


def pick_public_reply(reply_spec: str, username: str = "") -> str:
    raw = (reply_spec or "").strip()
    if not raw:
        return ""
    variants = [v.strip() for v in raw.split("|") if v.strip()]
    if not variants:
        return ""
    return render_template(random.choice(variants), username)


def build_follow_gate_text(rule: dict, with_button: bool = True, username: str = "", owner_username: str = "") -> str:
    custom = (rule.get("follow_prompt") or "").strip()
    if custom:
        return render_template(custom, username)
    own = (owner_username or db.get_cfg("IG_OWN_USERNAME") or "srking5306").lstrip("@")
    if with_button:
        return f"Hey! Follow @{own} first to get the link, then tap 'I'm Following' below (or reply DONE)."
    return f"Hey! Follow @{own} first to get the link, then reply DONE in this chat."


def _default_owner_account(owner: dict | None = None) -> dict:
    if owner:
        return owner
    return {
        "user_id": 0,
        "ig_user_id": db.get_cfg("IG_USER_ID"),
        "ig_username": db.get_cfg("IG_OWN_USERNAME") or "srking5306",
        "ig_access_token": db.get_cfg("IG_ACCESS_TOKEN"),
        "ig_graph_host": db.get_cfg("IG_GRAPH_HOST") or "graph.facebook.com",
        "follow_verified": True,
        "automation_paused": db.get_cfg("MAINTENANCE_MODE") == "1",
        "is_admin": True,
    }


def handle_admin_app_activation_dm(sender_id: str, message_text: str) -> dict | None:
    """When a mobile app user DMs the admin (@srking5306) to activate their account:
    1. Verify via Meta API (`is_user_follow_business`) that they actually follow admin.
    2. Unlock `follow_verified = 1` on their app_users record.
    3. Auto-reply from admin: 'Done bro, activated! Check the automation ✅'
    """
    if not sender_id or not message_text:
        return None
    if not ADMIN_ACTIVATION_RE.search(message_text):
        return None

    admin_uid = db.get_cfg("IG_USER_ID")
    admin_tok = db.get_cfg("IG_ACCESS_TOKEN")
    admin_host = db.get_cfg("IG_GRAPH_HOST") or "graph.facebook.com"
    admin_uname = (db.get_cfg("IG_OWN_USERNAME") or "srking5306").lstrip("@")
    if not admin_uid or not admin_tok:
        return None

    follows, sender_uname, raw_detail = meta_api.check_user_follows_business_detail(
        sender_id, access_token=admin_tok, graph_host=admin_host
    )

    # Match the sender to a registered mobile app user (by IG username or IG ID)
    app_user = None
    if sender_uname:
        app_user = db.get_user_by_ig_username(sender_uname)
    if not app_user:
        app_user = db.get_user_by_ig_id(sender_id)
    if not app_user:
        # Not a pending mobile app user — let normal webhook flow handle it
        return None

    if app_user.get("follow_verified") == 1:
        reply_txt = db.get_cfg("ACTIVATION_REPLY_TEXT") or config.DEFAULT_ACTIVATION_REPLY
        meta_api.send_ig_message(
            {"recipient": {"id": sender_id}, "message": {"text": reply_txt}},
            ig_user_id=admin_uid,
            access_token=admin_tok,
            graph_host=admin_host,
        )
        return {"status": "APP_ALREADY_ACTIVATED", "user_id": app_user["id"], "username": sender_uname}

    if follows is True:
        db.set_user_follow_verified(int(app_user["id"]), True)
        reply_txt = db.get_cfg("ACTIVATION_REPLY_TEXT") or config.DEFAULT_ACTIVATION_REPLY
        ok, resp, _ = meta_api.send_ig_message(
            {"recipient": {"id": sender_id}, "message": {"text": reply_txt}},
            ig_user_id=admin_uid,
            access_token=admin_tok,
            graph_host=admin_host,
        )
        db.add_log(
            sender_uname or sender_id,
            message_text,
            "",
            "APP_ACTIVATE",
            "APP_USER_ACTIVATED",
            f"Unlocked app_user #{app_user['id']} | Reply={'OK' if ok else resp[:120]}",
            owner_ig_id=admin_uid,
        )
        return {"status": "APP_USER_ACTIVATED", "user_id": app_user["id"], "username": sender_uname, "replied": ok}

    retry_txt = (
        f"Looks like you haven't followed @{admin_uname} yet. "
        "Tap Follow on this profile first, then send that message again."
    )
    meta_api.send_ig_message(
        {"recipient": {"id": sender_id}, "message": {"text": retry_txt}},
        ig_user_id=admin_uid,
        access_token=admin_tok,
        graph_host=admin_host,
    )
    db.add_log(
        sender_uname or sender_id,
        message_text,
        "",
        "APP_ACTIVATE",
        "APP_NOT_FOLLOWING",
        raw_detail[:180],
        owner_ig_id=admin_uid,
    )
    return {"status": "APP_NOT_FOLLOWING", "user_id": app_user["id"], "username": sender_uname}


def handle_comment_event(
    comment_id: str,
    username: str,
    comment_text: str,
    media_id: str,
    dry_run: bool = False,
    from_id: str = "",
    owner: dict | None = None,
) -> dict:
    acc = _default_owner_account(owner)
    own_user = (acc.get("ig_username") or "").strip().lower().lstrip("@")
    own_uid = (acc.get("ig_user_id") or "").strip()
    own_tok = (acc.get("ig_access_token") or "").strip()
    own_host = acc.get("ig_graph_host") or "graph.facebook.com"
    user_id = int(acc.get("user_id") or 0)
    uname = (username or "").strip().lower().lstrip("@")

    if not dry_run:
        if (uname and own_user and uname == own_user) or (from_id and own_uid and from_id == own_uid):
            return {"status": "SKIPPED", "detail": "Ignored own account comment"}
        if db.get_cfg("MAINTENANCE_MODE") == "1" or acc.get("automation_paused"):
            db.add_log(username or "unknown", comment_text, media_id, "-", "PAUSED", "Automation paused", owner_ig_id=own_uid)
            return {"status": "PAUSED", "detail": "Automation paused"}
        if not acc.get("is_admin") and not acc.get("follow_verified"):
            db.add_log(username or "unknown", comment_text, media_id, "-", "LOCKED", "Account awaiting follow activation", owner_ig_id=own_uid)
            return {"status": "LOCKED", "detail": "Account not activated yet"}
        if not db.mark_processed(comment_id):
            return {"status": "SKIPPED", "detail": "Duplicate comment_id ignored"}

    rule = find_matching_rule(
        comment_text,
        media_id,
        owner_ig_id=(None if user_id > 0 else own_uid) if (user_id > 0 or own_uid) else None,
        user_id=(user_id if user_id > 0 else None),
    )
    if not rule:
        db.add_log(username or "unknown", comment_text, media_id, "-", "NO_MATCH", f"No rule matched for Reel {media_id or 'unknown'}", owner_ig_id=own_uid)
        return {"status": "NO_MATCH", "detail": f"No active rule matched for Reel {media_id or 'unknown'}"}

    matched_kw = rule.get("_matched_kw") or rule["keyword"]
    req_follow = bool(rule.get("require_follow"))
    final_dm = render_template(rule["dm_text"], username)
    pub_reply_text = pick_public_reply(rule.get("public_reply", ""), username)

    if dry_run:
        mode = "FOLLOW_GATE -> VERIFY -> DM" if req_follow else "DIRECT_DM"
        preview = build_follow_gate_text(rule, username=username, owner_username=own_user) if req_follow else final_dm
        db.add_log(username or "test_user", comment_text, media_id, matched_kw, "SIMULATED", f"[{mode}] Reel {media_id} -> {preview[:160]}", owner_ig_id=own_uid)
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

    if not own_tok or not own_uid:
        db.unmark_processed(comment_id)
        db.add_log(username or "unknown", comment_text, media_id, matched_kw, "CONFIG_MISSING", "Connect Instagram first", owner_ig_id=own_uid)
        return {"status": "CONFIG_MISSING", "detail": "Connect Instagram first"}

    transient_fail = False
    sent_text = ""
    recipient_igsid = str(from_id or "")

    if req_follow:
        gate_text = build_follow_gate_text(rule, with_button=True, username=username, owner_username=own_user)
        sent_text = gate_text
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
        dm_ok, dm_resp, transient_fail = meta_api.send_ig_message(
            btn_payload, ig_user_id=own_uid, access_token=own_tok, graph_host=own_host
        )
        if not dm_ok and not transient_fail:
            sent_text = build_follow_gate_text(rule, with_button=False, username=username, owner_username=own_user)
            dm_ok, dm_resp, transient_fail = meta_api.send_ig_message(
                {"recipient": {"comment_id": comment_id}, "message": {"text": sent_text}},
                ig_user_id=own_uid,
                access_token=own_tok,
                graph_host=own_host,
            )
        if dm_ok:
            db.increment_rule_stat(int(rule["id"]), "hit_count")
            try:
                parsed = json.loads(dm_resp)
                rid_str = str(parsed.get("recipient_id") or "")
                if rid_str:
                    recipient_igsid = rid_str
                for sid in {rid_str, str(from_id or "")}:
                    if sid:
                        db.save_pending_unlock(sid, int(rule["id"]), username or "", unlocked=0, owner_ig_id=own_uid)
            except Exception:
                if from_id:
                    db.save_pending_unlock(str(from_id), int(rule["id"]), username or "", unlocked=0, owner_ig_id=own_uid)
        status = "FOLLOW_GATE_SENT" if dm_ok else "DM_ERROR"
    else:
        sent_text = final_dm
        dm_ok, dm_resp, transient_fail = meta_api.send_ig_message(
            {"recipient": {"comment_id": comment_id}, "message": {"text": final_dm}},
            ig_user_id=own_uid,
            access_token=own_tok,
            graph_host=own_host,
        )
        if dm_ok:
            db.increment_rule_stat(int(rule["id"]), "hit_count")
            try:
                parsed = json.loads(dm_resp)
                if parsed.get("recipient_id"):
                    recipient_igsid = str(parsed["recipient_id"])
            except Exception:
                pass
        status = "DM_SENT" if dm_ok else "DM_ERROR"

    if dm_ok and recipient_igsid and sent_text:
        db.record_chat_message(own_uid, recipient_igsid, username or "", "OUT", sent_text, int(rule["id"]))

    if not dm_ok and transient_fail:
        db.unmark_processed(comment_id)

    pub_detail = ""
    if pub_reply_text:
        pub_ok, pub_resp, _ = meta_api.call_meta_api(
            f"{comment_id}/replies",
            {"message": pub_reply_text},
            method="POST",
            host=own_host,
            retries=1,
            access_token=own_tok,
        )
        pub_detail = f" | PublicReply={'OK' if pub_ok else pub_resp[:120]}"

    db.add_log(username or "unknown", comment_text, media_id, matched_kw, status, dm_resp[:220] + pub_detail, owner_ig_id=own_uid)
    return {"status": status, "matched_keyword": matched_kw, "detail": dm_resp + pub_detail}


def handle_follow_verify_event(
    igsid: str,
    rule_id: int | None = None,
    trigger_text: str = "",
    dry_run_follows: bool | None = None,
    owner: dict | None = None,
) -> dict:
    if not igsid:
        return {"status": "SKIPPED", "detail": "No sender IGSID"}

    acc = _default_owner_account(owner)
    own_uid = (acc.get("ig_user_id") or "").strip()
    own_tok = (acc.get("ig_access_token") or "").strip()
    own_host = acc.get("ig_graph_host") or "graph.facebook.com"
    own_user = (acc.get("ig_username") or "srking5306").lstrip("@")

    if dry_run_follows is None and (db.get_cfg("MAINTENANCE_MODE") == "1" or acc.get("automation_paused")):
        return {"status": "PAUSED", "detail": "Automation paused"}

    pending = db.get_pending_unlock(igsid, rule_id, owner_ig_id=own_uid or None)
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
        follows, check_detail = meta_api.check_user_follows_business(igsid, access_token=own_tok, graph_host=own_host)

    if follows is True:
        if dry_run_follows is not None:
            status = "SIMULATED_UNLOCKED"
            db.add_log(uname, trigger_text or "I'm Following", rule["media_id"], rule["keyword"], status, f"Follow verified -> {final_dm[:140]}", owner_ig_id=own_uid)
            return {"status": status, "unlocked": True, "dm_text": final_dm}

        ok, resp, _ = meta_api.send_ig_message(
            {"recipient": {"id": igsid}, "message": {"text": final_dm}},
            ig_user_id=own_uid,
            access_token=own_tok,
            graph_host=own_host,
        )
        if ok:
            db.save_pending_unlock(igsid, rule_id, uname, unlocked=1, owner_ig_id=own_uid)
            db.increment_rule_stat(rule_id, "unlock_count")
            db.record_chat_message(own_uid, igsid, uname, "OUT", final_dm, rule_id)
        status = "DM_UNLOCKED" if ok else "DM_ERROR"
        db.add_log(uname, trigger_text or "I'm Following", rule["media_id"], rule["keyword"], status, f"Follow verified | {resp[:160]}", owner_ig_id=own_uid)
        return {"status": status, "unlocked": ok, "detail": resp}

    if follows is None:
        nf_status = "VERIFY_ERROR"
        retry_text = f"Couldn't check your follow status right now. Follow @{own_user} and reply DONE in a moment."
    else:
        nf_status = "NOT_FOLLOWING"
        retry_text = f"Looks like you aren't following @{own_user} yet. Tap Follow first, then tap below again."

    if dry_run_follows is not None:
        db.add_log(uname, trigger_text or "I'm Following", rule["media_id"], rule["keyword"], "SIMULATED_NOT_FOLLOWING", retry_text, owner_ig_id=own_uid)
        return {"status": "SIMULATED_NOT_FOLLOWING", "unlocked": False, "reply": retry_text}

    ok, resp, _ = meta_api.send_ig_message(
        {
            "recipient": {"id": igsid},
            "message": {
                "attachment": {
                    "type": "template",
                    "payload": {
                        "template_type": "button",
                        "text": retry_text,
                        "buttons": [{"type": "postback", "title": "I'm Following", "payload": f"VERIFY_FOLLOW:{rule_id}"}],
                    },
                }
            },
        },
        ig_user_id=own_uid,
        access_token=own_tok,
        graph_host=own_host,
    )
    if not ok:
        ok, resp, _ = meta_api.send_ig_message(
            {"recipient": {"id": igsid}, "message": {"text": retry_text}},
            ig_user_id=own_uid,
            access_token=own_tok,
            graph_host=own_host,
        )
    if ok:
        db.record_chat_message(own_uid, igsid, uname, "OUT", retry_text, rule_id)
    db.add_log(uname, trigger_text or "I'm Following", rule["media_id"], rule["keyword"], nf_status, f"{check_detail[:90]} | {resp[:150]}", owner_ig_id=own_uid)
    return {"status": nf_status, "unlocked": False, "detail": resp}


def process_webhook(payload: dict):
    results = []
    handled_any = False
    admin_uid = db.get_cfg("IG_USER_ID")
    try:
        for entry in payload.get("entry", []):
            if not isinstance(entry, dict):
                continue
            entry_ig_id = str(entry.get("id") or "").strip()
            owner = db.resolve_owner_account(entry_ig_id)
            own_uid = (owner or {}).get("ig_user_id") or admin_uid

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
                                owner=owner,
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
                        if own_uid and db.has_automation_chat(own_uid, sender_id):
                            db.record_chat_message(own_uid, sender_id, "", "IN", "Tapped: I'm Following", rid or 0)
                        results.append(
                            handle_follow_verify_event(sender_id, rid, trigger_text="Button: I'm Following", owner=owner)
                        )
                    continue

                msg = msg_ev.get("message")
                if msg and isinstance(msg, dict) and not msg.get("is_echo"):
                    txt = str(msg.get("text") or "").strip()
                    if not txt:
                        continue

                    # 1. Check if this DM is a mobile app user activating their account via Admin DM
                    if admin_uid and (not entry_ig_id or entry_ig_id == admin_uid):
                        act_res = handle_admin_app_activation_dm(sender_id, txt)
                        if act_res is not None:
                            handled_any = True
                            results.append(act_res)
                            continue

                    # 2. Record incoming message in Mini Automation Inbox ONLY if this peer has an automation chat
                    if own_uid and db.has_automation_chat(own_uid, sender_id):
                        db.record_chat_message(own_uid, sender_id, "", "IN", txt, 0)
                        handled_any = True

                    # 3. Check if this is a Follow-Gate confirmation ("DONE", etc.)
                    if FOLLOW_CONFIRM_RE.search(txt):
                        handled_any = True
                        results.append(handle_follow_verify_event(sender_id, None, trigger_text=txt, owner=owner))

        if not handled_any:
            fields = sorted(
                {c.get("field") for e in payload.get("entry", []) if isinstance(e, dict) for c in e.get("changes", []) if isinstance(c, dict)}
                | {"messaging" for e in payload.get("entry", []) if isinstance(e, dict) and e.get("messaging")}
            )
            db.add_log("meta-webhook", "", "", "-", "WEBHOOK_RAW", f"object={payload.get('object')} entries={len(payload.get('entry', []))} fields={fields}", owner_ig_id=admin_uid)

        for r in results:
            if r.get("status") in ("NO_PENDING", "NO_RULE"):
                db.add_log("system", "", "", "-", r["status"], str(r.get("detail", ""))[:200], owner_ig_id=admin_uid)
    except Exception as e:
        db.add_log("system", "", "", "-", "WEBHOOK_ERROR", repr(e)[:300], owner_ig_id=admin_uid)
