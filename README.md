# SR KING IG Comment-to-DM v11 (Multi-User Hostless Backend)

Zero-dependency Python 3.11 + SQLite (WAL) multi-user backend powering both the Admin Web Panel and the Android App.

## Key Upgrades in v11
- **Multi-User Isolation:** Separate `app_users`, `user_sessions`, `email_otps`, and `automation_chats` tables; rules, logs, pending follow-unlocks, and webhook routing are scoped per creator (`owner_ig_id` / `user_id`).
- **Gmail Picker + 6-Digit OTP Auth:** `/api/mobile/auth/otp/send` and `/api/mobile/auth/otp/verify` with Resend, Brevo, or Gmail SMTP App Password support.
- **Real Admin Follow-Gate Auto-Activation:** When a creator sends the pre-filled activation DM to `@srking5306`, `/webhook` verifies `is_user_follow_business` via Meta API, unlocks their account (`follow_verified = 1`), and auto-replies: `"Done bro, activated! Check the automation ✅"`.
- **Per-User Master Pause + Per-Reel Toggle:** `POST /api/mobile/pause` and `POST /api/mobile/rules/<id>/toggle`.
- **Mini Automation Inbox (Latest 5 Chats):** `GET /api/mobile/chats` returns strictly the latest 5 automation-triggered conversations (outbound DMs + peer replies only).
- **Force-Update Config:** `GET /api/mobile/app-config` serves `min_version_code`, `latest_version_name`, and `github_repo`.
- **100% v10 Backward Compatible:** All Meta compliance endpoints (`/privacy`, `/terms`, `/data-deletion`, `/auth/deauthorize`), `/webhook`, `/auth/callback`, and Admin Web UI routes remain intact.
