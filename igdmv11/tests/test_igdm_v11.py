"""End-to-end test suite for IGDM v11 Multi-User Hostless Backend."""

import hashlib
import hmac
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Configure temp DB & dev OTP echo before importing app modules
TMP_DIR = tempfile.mkdtemp(prefix="igdm_v11_test_")
os.environ["DATA_DIR"] = TMP_DIR
os.environ["DEV_OTP_ECHO"] = "1"
os.environ["META_APP_SECRET"] = "test_secret_123456"
os.environ["META_APP_ID"] = "1234567890"
os.environ["META_LOGIN_CONFIG_ID"] = "9876543210"
os.environ["IG_USER_ID"] = "ADMIN_IG_999"
os.environ["IG_ACCESS_TOKEN"] = "ADMIN_TOKEN_XYZ"
os.environ["IG_OWN_USERNAME"] = "srking5306"
os.environ["ADMIN_PIN"] = "7788"
os.environ["APP_MIN_VERSION_CODE"] = "1"
os.environ["APP_LATEST_VERSION_NAME"] = "1.0.0"
os.environ["APP_GITHUB_REPO"] = "srking5306/sr-igdm-app"

import config
import db
import engine
import meta_api
import server


class IgdmV11TestSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def req(self, method: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict | str]:
        url = self.base + path
        hdrs = dict(headers or {})
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        r = urllib.request.Request(url, data=raw, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(r, timeout=8) as resp:
                txt = resp.read().decode("utf-8", errors="replace")
                try:
                    return resp.status, json.loads(txt)
                except Exception:
                    return resp.status, txt
        except urllib.error.HTTPError as e:
            txt = e.read().decode("utf-8", errors="replace")
            try:
                return e.code, json.loads(txt)
            except Exception:
                return e.code, txt

    def _login_user(self, email: str) -> tuple[str, dict]:
        code, res = self.req("POST", "/api/mobile/auth/otp/send", {"email": email})
        self.assertEqual(code, 200, f"OTP send failed: {res}")
        otp = res["dev_code"]
        self.assertEqual(len(otp), 6)

        # Wrong code fails
        bad_code, _ = self.req("POST", "/api/mobile/auth/otp/verify", {"email": email, "code": "000000"})
        self.assertEqual(bad_code, 400)

        # Valid code succeeds
        ok_code, vres = self.req("POST", "/api/mobile/auth/otp/verify", {"email": email, "code": otp, "device_name": "Pixel 9"})
        self.assertEqual(ok_code, 200, f"OTP verify failed: {vres}")
        return vres["token"], vres["user"]

    def test_01_health_and_app_config(self):
        code, h = self.req("GET", "/health")
        self.assertEqual(code, 200)
        self.assertEqual(h["version"], 11)

        code, cfg = self.req("GET", "/api/mobile/app-config")
        self.assertEqual(code, 200)
        self.assertEqual(cfg["min_version_code"], 1)
        self.assertEqual(cfg["admin_ig_username"], "srking5306")
        self.assertIn("https://ig.me/m/srking5306?text=", cfg["activation_dm_url"])

    def test_02_otp_follow_gate_and_admin_activation(self):
        tok, user = self._login_user("creator1@gmail.com")
        auth = {"Authorization": f"Bearer {tok}"}

        # Attach Creator 1 Instagram account (simulating OAuth completion)
        db.attach_user_instagram(user["id"], "IG_CREATOR_1", "creator_one", "TOK_CREATOR_1")

        # Unverified user trying to create rule is blocked with FOLLOW_REQUIRED
        c, r = self.req("POST", "/api/mobile/rules", {"media_id": "*", "keyword": "LINK", "dm_text": "Here is your link"}, headers=auth)
        self.assertEqual(c, 403)
        self.assertEqual(r["code"], "FOLLOW_REQUIRED")

        sent_msgs = []

        def fake_send(payload, ig_user_id=None, access_token=None, graph_host=None):
            sent_msgs.append((ig_user_id, payload))
            return True, json.dumps({"recipient_id": payload.get("recipient", {}).get("id", "PEER_1")}), False

        # Step A: User DMs admin WITHOUT following -> stays locked
        with patch.object(meta_api, "check_user_follows_business_detail", return_value=(False, "creator_one", "{}")), \
             patch.object(meta_api, "send_ig_message", side_effect=fake_send):
            res = engine.handle_admin_app_activation_dm("IGSID_CREATOR_1", "I've followed you, please activate my automation.")
            self.assertEqual(res["status"], "APP_NOT_FOLLOWING")

        c, me = self.req("GET", "/api/mobile/me", headers=auth)
        self.assertFalse(me["user"]["follow_verified"])

        # Step B: User follows admin and DMs again -> unlocks + receives exact activation reply
        sent_msgs.clear()
        with patch.object(meta_api, "check_user_follows_business_detail", return_value=(True, "creator_one", "{}")), \
             patch.object(meta_api, "send_ig_message", side_effect=fake_send):
            res = engine.handle_admin_app_activation_dm("IGSID_CREATOR_1", "I've followed you, please activate my automation.")
            self.assertEqual(res["status"], "APP_USER_ACTIVATED")
            self.assertEqual(len(sent_msgs), 1)
            self.assertIn("Done bro, activated! Check the automation", sent_msgs[0][1]["message"]["text"])

        c, me = self.req("GET", "/api/mobile/me", headers=auth)
        self.assertTrue(me["user"]["follow_verified"])

        # Now Creator 1 can create a rule, toggle it, and simulate it
        c, cr = self.req("POST", "/api/mobile/rules", {
            "media_id": "REEL_101",
            "media_caption": "My Viral Reel",
            "keyword": "LINK,CODE",
            "dm_text": "Hey {username}, here is your link: https://example.com",
            "public_reply": "Sent! | Check your DM | Just sent it",
            "require_follow": False,
        }, headers=auth)
        self.assertEqual(c, 200)
        rid = cr["id"]

        # Quick Test / Simulate
        c, sim = self.req("POST", "/api/mobile/simulate", {
            "media_id": "REEL_101",
            "username": "rahul",
            "comment_text": "send link please",
        }, headers=auth)
        self.assertEqual(c, 200)
        self.assertEqual(sim["status"], "SIMULATED")
        self.assertIn("Hey rahul", sim["final_dm"])
        self.assertIn(sim["public_reply"], ("Sent!", "Check your DM", "Just sent it"))

        # 1-Tap Toggle OFF then ON
        c, tog = self.req("POST", f"/api/mobile/rules/{rid}/toggle", {"enabled": False}, headers=auth)
        self.assertEqual(c, 200)
        self.assertEqual(tog["rule"]["enabled"], 0)
        c, tog = self.req("POST", f"/api/mobile/rules/{rid}/toggle", {"enabled": True}, headers=auth)
        self.assertEqual(tog["rule"]["enabled"], 1)

    def test_03_multi_user_isolation_pause_and_latest_5_chats(self):
        tok1, u1 = self._login_user("iso1@gmail.com")
        tok2, u2 = self._login_user("iso2@gmail.com")
        auth1 = {"Authorization": f"Bearer {tok1}"}
        auth2 = {"Authorization": f"Bearer {tok2}"}

        db.attach_user_instagram(u1["id"], "IG_ISO_1", "iso_one", "TOK_ISO_1")
        db.attach_user_instagram(u2["id"], "IG_ISO_2", "iso_two", "TOK_ISO_2")
        db.set_user_follow_verified(u1["id"], True)
        db.set_user_follow_verified(u2["id"], True)

        # User 1 creates rule
        c, r1 = self.req("POST", "/api/mobile/rules", {"media_id": "*", "keyword": "FREE", "dm_text": "U1 DM"}, headers=auth1)
        self.assertEqual(c, 200)
        r1_id = r1["id"]

        # User 2 CANNOT see, toggle, or delete User 1's rule
        c, list2 = self.req("GET", "/api/mobile/rules", headers=auth2)
        self.assertEqual(len(list2["rules"]), 0)
        c, _ = self.req("POST", f"/api/mobile/rules/{r1_id}/toggle", {"enabled": False}, headers=auth2)
        self.assertEqual(c, 404)
        c, _ = self.req("DELETE", f"/api/mobile/rules/{r1_id}", headers=auth2)
        self.assertEqual(c, 404)

        # Simulate 7 comments routed to User 1 -> verify strictly latest 5 chats returned
        def fake_send_multi(payload, ig_user_id=None, access_token=None, graph_host=None):
            return True, json.dumps({"recipient_id": payload.get("recipient", {}).get("comment_id", "p").replace("cmt_", "peer_")}), False

        with patch.object(meta_api, "send_ig_message", side_effect=fake_send_multi), \
             patch.object(meta_api, "call_meta_api", return_value=(True, "{}", False)):
            for i in range(1, 8):
                payload = {
                    "object": "instagram",
                    "entry": [{
                        "id": "IG_ISO_1",
                        "changes": [{
                            "field": "comments",
                            "value": {
                                "id": f"cmt_{i}",
                                "text": "free link",
                                "from": {"id": f"peer_{i}", "username": f"fan_{i}"},
                                "media": {"id": "REEL_X"},
                            },
                        }],
                    }],
                }
                engine.process_webhook(payload)
                time.sleep(0.01)

            # Peer 7 replies in DM -> should be recorded; random_stranger DM -> ignored!
            engine.process_webhook({
                "object": "instagram",
                "entry": [{
                    "id": "IG_ISO_1",
                    "messaging": [
                        {"sender": {"id": "peer_7"}, "message": {"text": "Thanks got it!"}},
                        {"sender": {"id": "random_stranger"}, "message": {"text": "Hey random chat"}},
                    ],
                }],
            })

        c, chats_res = self.req("GET", "/api/mobile/chats", headers=auth1)
        self.assertEqual(c, 200)
        self.assertEqual(len(chats_res["chats"]), 5)  # strictly capped at 5!
        peer_ids = [ch["peer_igsid"] for ch in chats_res["chats"]]
        self.assertIn("peer_7", peer_ids)
        self.assertNotIn("random_stranger", peer_ids)
        p7 = next(ch for ch in chats_res["chats"] if ch["peer_igsid"] == "peer_7")
        self.assertEqual([m["direction"] for m in p7["messages"]], ["OUT", "IN"])
        self.assertEqual(p7["messages"][-1]["message_text"], "Thanks got it!")

        # Master Pause switch stops User 1 automation
        c, p_res = self.req("POST", "/api/mobile/pause", {"paused": True}, headers=auth1)
        self.assertEqual(c, 200)
        self.assertTrue(p_res["automation_paused"])
        owner1 = db.resolve_owner_account("IG_ISO_1")
        paused_out = engine.handle_comment_event("cmt_paused", "fan_99", "free", "REEL_X", from_id="peer_99", owner=owner1)
        self.assertEqual(paused_out["status"], "PAUSED")

    def test_04_webhook_hmac_and_legacy_admin(self):
        # Unsigned webhook rejected
        c, _ = self.req("POST", "/webhook", {"object": "instagram", "entry": []})
        self.assertEqual(c, 403)

        # Signed webhook accepted
        raw = json.dumps({"object": "instagram", "entry": []}).encode("utf-8")
        sig = "sha256=" + hmac.new(b"test_secret_123456", raw, hashlib.sha256).hexdigest()
        r = urllib.request.Request(
            self.base + "/webhook",
            data=raw,
            method="POST",
            headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
        )
        with urllib.request.urlopen(r, timeout=5) as resp:
            self.assertEqual(resp.status, 200)

        # Legacy Admin Web API works with PIN
        c, state = self.req("GET", "/api/state", headers={"X-Admin-Pin": "7788"})
        self.assertEqual(c, 200)
        self.assertEqual(state["version"], 11)

        # Compliance pages work
        c, priv = self.req("GET", "/privacy")
        self.assertEqual(c, 200)
        self.assertIn("Privacy Policy", priv)


if __name__ == "__main__":
    unittest.main(verbosity=2)
