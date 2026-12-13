"""Zero-dependency unit and integration test suite for SR KING IG Comment-to-DM v10."""

import base64
import hashlib
import hmac
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import db
import engine
import meta_api
import server
import ui


def make_signed_request(payload_dict: dict, secret: str) -> str:
    raw = json.dumps(payload_dict).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(secret.encode("utf-8"), payload_b64.encode("utf-8"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return f"{sig_b64}.{payload_b64}"


class TestEngineAndCrypto(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        db.reset_connection(os.path.join(self.tmpdir.name, "test.db"))
        db.init_db()
        db.set_cfg({
            "ADMIN_PIN": "9876",
            "META_APP_SECRET": "test_app_secret_123",
            "WEBHOOK_VERIFY_TOKEN": "verify_tok_test",
            "IG_OWN_USERNAME": "srking5306",
            "IG_USER_ID": "178414000000",
            "IG_ACCESS_TOKEN": "EAATESTTOKEN1234567890",
            "MAINTENANCE_MODE": "0",
        })

    def tearDown(self):
        db.reset_connection()
        self.tmpdir.cleanup()

    def test_keyword_matching(self):
        self.assertEqual(engine.keyword_matches("please send apk link", "APK, CODE"), "APK")
        self.assertIsNone(engine.keyword_matches("napkin", "APK"))
        self.assertEqual(engine.keyword_matches("bhai लिंक भेजो", "लिंक"), "लिंक")
        self.assertEqual(engine.keyword_matches("anything at all", "*"), "ANY(*)")
        self.assertIsNone(engine.keyword_matches("   ", "*"))

    def test_rule_priority_specific_over_wildcard(self):
        r_wild = db.create_rule({"keyword": "APK", "media_id": "*", "dm_text": "Wildcard DM", "require_follow": 0})
        r_spec = db.create_rule({"keyword": "APK", "media_id": "111,222", "dm_text": "Specific DM", "require_follow": 1})
        matched = engine.find_matching_rule("send apk", "222")
        self.assertEqual(matched["id"], r_spec)
        matched_other = engine.find_matching_rule("send apk", "999")
        self.assertEqual(matched_other["id"], r_wild)

    def test_templating_and_public_reply_variants(self):
        self.assertEqual(engine.render_template("Hey @{username}!", "@rahul"), "Hey @rahul!")
        self.assertEqual(engine.render_template("Hey @{username}!", ""), "Hey @friend!")
        reply = engine.pick_public_reply("Check DM! | Sent @{username}", "neha")
        self.assertIn(reply, {"Check DM!", "Sent @neha"})

    def test_hmac_signature_and_signed_request(self):
        body = b'{"object":"instagram","entry":[]}'
        good_sig = "sha256=" + hmac.new(b"test_app_secret_123", body, hashlib.sha256).hexdigest()
        self.assertTrue(meta_api.verify_meta_signature(body, good_sig))
        self.assertFalse(meta_api.verify_meta_signature(body, "sha256=deadbeef"))
        self.assertFalse(meta_api.verify_meta_signature(body, ""))

        sr = make_signed_request({"user_id": "999888", "algorithm": "HMAC-SHA256"}, "test_app_secret_123")
        ok, data = meta_api.parse_signed_request(sr)
        self.assertTrue(ok)
        self.assertEqual(data["user_id"], "999888")

        bad_sr = make_signed_request({"user_id": "999888", "algorithm": "HMAC-SHA256"}, "wrong_secret")
        ok2, _ = meta_api.parse_signed_request(bad_sr)
        self.assertFalse(ok2)

    def test_follow_gate_full_flow_and_analytics(self):
        rid = db.create_rule({
            "keyword": "LINK",
            "media_id": "reel_42",
            "dm_text": "Hey @{username}, link: https://srkings.in",
            "public_reply": "Check DM @{username}",
            "require_follow": 1,
        })
        with mock.patch("meta_api.send_ig_message", return_value=(True, '{"recipient_id":"igsid_77"}', False)), \
             mock.patch("meta_api.call_meta_api", return_value=(True, '{"id":"rep_1"}', False)):
            res = engine.handle_comment_event("c_100", "viewer1", "LINK please", "reel_42", from_id="igsid_77")
            self.assertEqual(res["status"], "FOLLOW_GATE_SENT")

            # Duplicate comment ignored
            dup = engine.handle_comment_event("c_100", "viewer1", "LINK please", "reel_42", from_id="igsid_77")
            self.assertEqual(dup["status"], "SKIPPED")

        rule_after_hit = db.get_rule(rid)
        self.assertEqual(rule_after_hit["hit_count"], 1)
        self.assertEqual(rule_after_hit["unlock_count"], 0)

        # Follow check: NOT following first, then FOLLOWING
        with mock.patch("meta_api.check_user_follows_business", return_value=(False, "false")), \
             mock.patch("meta_api.send_ig_message", return_value=(True, '{"ok":true}', False)):
            nf = engine.handle_follow_verify_event("igsid_77", rid)
            self.assertEqual(nf["status"], "NOT_FOLLOWING")

        with mock.patch("meta_api.check_user_follows_business", return_value=(True, "true")), \
             mock.patch("meta_api.send_ig_message", return_value=(True, '{"ok":true}', False)) as m_send:
            ok_u = engine.handle_follow_verify_event("igsid_77", rid)
            self.assertEqual(ok_u["status"], "DM_UNLOCKED")
            sent_text = m_send.call_args[0][0]["message"]["text"]
            self.assertIn("@viewer1", sent_text)

            # Second tap is idempotent
            again = engine.handle_follow_verify_event("igsid_77", rid)
            self.assertEqual(again["status"], "ALREADY_UNLOCKED")

        rule_after_unlock = db.get_rule(rid)
        self.assertEqual(rule_after_unlock["unlock_count"], 1)

    def test_transient_failure_unmarks_comment(self):
        db.create_rule({"keyword": "APK", "media_id": "reel_9", "dm_text": "DM", "require_follow": 0})
        with mock.patch("meta_api.send_ig_message", return_value=(False, "HTTP 503", True)):
            res = engine.handle_comment_event("c_retry", "userA", "APK", "reel_9")
            self.assertEqual(res["status"], "DM_ERROR")
        # Because it was transient, retry with same comment_id should NOT be skipped
        with mock.patch("meta_api.send_ig_message", return_value=(True, '{"ok":true}', False)):
            res2 = engine.handle_comment_event("c_retry", "userA", "APK", "reel_9")
            self.assertEqual(res2["status"], "DM_SENT")

    def test_secret_redaction_in_logs(self):
        db.add_log("sys", "", "", "-", "DM_ERROR", "failed access_token=EAATESTTOKEN1234567890 secret=test_app_secret_123")
        logs = db.list_logs(1)
        self.assertNotIn("EAATESTTOKEN1234567890", logs[0]["detail"])
        self.assertNotIn("test_app_secret_123", logs[0]["detail"])
        self.assertIn("[REDACTED]", logs[0]["detail"])

    def test_anti_ai_slop_and_version_consistency(self):
        dash = ui.render_dashboard_html()
        self.assertNotIn("\u2014", dash, "Dashboard HTML must not contain em dashes")
        self.assertIn(f"v{config.VERSION}", dash)
        priv = ui.render_legal_page("Privacy Policy", "Sub", ui.PRIVACY_BODY)
        self.assertNotIn("\u2014", priv, "Legal page HTML must not contain em dashes")


class TestHTTPServerIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        db.reset_connection(os.path.join(cls.tmpdir.name, "http_test.db"))
        db.init_db()
        db.set_cfg({
            "ADMIN_PIN": "4321",
            "META_APP_SECRET": "http_secret_xyz",
            "WEBHOOK_VERIFY_TOKEN": "verify_http_2026",
        })
        server.AUTH_FAILS.clear()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        db.reset_connection()
        cls.tmpdir.cleanup()

    def _req(self, method: str, path: str, body: bytes | dict | None = None, headers: dict | None = None):
        hdrs = dict(headers or {})
        data = None
        if isinstance(body, dict):
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif isinstance(body, bytes):
            data = body
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def test_public_and_compliance_routes(self):
        for route in ("/", "/health", "/privacy", "/terms", "/data-deletion", "/auth/deauthorize", "/manifest.json", "/icon.svg"):
            code, hdrs, _ = self._req("GET", route)
            self.assertEqual(code, 200, f"Route {route} returned {code}")
            self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(hdrs.get("X-Frame-Options"), "DENY")

        code, _, body = self._req("GET", "/webhook?hub.mode=subscribe&hub.verify_token=verify_http_2026&hub.challenge=CHAL99")
        self.assertEqual(code, 200)
        self.assertEqual(body, b"CHAL99")

        code_bad, _, _ = self._req("GET", "/webhook?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=CHAL99")
        self.assertEqual(code_bad, 403)

    def test_auth_and_rate_limit_429(self):
        code, _, _ = self._req("GET", "/api/state", headers={"X-Admin-Pin": "wrong", "X-Forwarded-For": "203.0.113.55"})
        self.assertEqual(code, 401)
        for _ in range(11):
            self._req("GET", "/api/state", headers={"X-Admin-Pin": "wrong", "X-Forwarded-For": "203.0.113.55"})
        code_429, hdrs_429, _ = self._req("GET", "/api/state", headers={"X-Admin-Pin": "4321", "X-Forwarded-For": "203.0.113.55"})
        self.assertEqual(code_429, 429)
        self.assertIsNotNone(hdrs_429.get("Retry-After"))

        # Different IP still succeeds
        code_ok, _, _ = self._req("GET", "/api/state", headers={"X-Admin-Pin": "4321", "X-Forwarded-For": "198.51.100.7"})
        self.assertEqual(code_ok, 200)

    def test_rules_crud_export_import_and_ssrf_guard(self):
        auth = {"X-Admin-Pin": "4321"}
        # SSRF guard rejects arbitrary host
        c_ssrf, _, _ = self._req("POST", "/api/settings", {"IG_GRAPH_HOST": "evil.example.com"}, auth)
        self.assertEqual(c_ssrf, 400)

        # Create rule
        c_new, _, b_new = self._req("POST", "/api/rules", {"keyword": "CODE", "media_id": "m_1", "dm_text": "Link here"}, auth)
        self.assertEqual(c_new, 200)
        rid = json.loads(b_new)["id"]

        # Reject empty keyword on PATCH
        c_empty, _, _ = self._req("PATCH", f"/api/rules/{rid}", {"keyword": "   "}, auth)
        self.assertEqual(c_empty, 400)

        # Export & import
        c_exp, _, b_exp = self._req("GET", "/api/rules/export", headers=auth)
        self.assertEqual(c_exp, 200)
        exported = json.loads(b_exp)["rules"]
        self.assertGreaterEqual(len(exported), 1)

        c_imp, _, b_imp = self._req("POST", "/api/rules/import", {"rules": exported[:1]}, auth)
        self.assertEqual(c_imp, 200)
        self.assertEqual(json.loads(b_imp)["imported"], 1)

        # Delete
        c_del, _, _ = self._req("DELETE", f"/api/rules/{rid}", headers=auth)
        self.assertEqual(c_del, 200)

    def test_data_deletion_callback(self):
        sr = make_signed_request({"user_id": "uid_del_1", "algorithm": "HMAC-SHA256"}, "http_secret_xyz")
        code, _, body = self._req("POST", "/data-deletion", {"signed_request": sr})
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertTrue(data["confirmation_code"].startswith("del_"))

        # Verify confirmation status page
        code_page, _, page_bytes = self._req("GET", f"/data-deletion?code={data['confirmation_code']}")
        self.assertEqual(code_page, 200)
        self.assertIn(data["confirmation_code"].encode("utf-8"), page_bytes)


if __name__ == "__main__":
    unittest.main()
