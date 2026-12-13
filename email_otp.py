"""Zero-dependency 6-digit Email OTP sender (Resend, Brevo, or SMTP/Gmail App Password)."""

import json
import os
import smtplib
import ssl
import urllib.error
import urllib.request
from email.message import EmailMessage

import config
import db


def _build_otp_body(code: str, app_name: str = "SR DM Studio") -> tuple[str, str, str]:
    subject = f"{code} is your {app_name} login code"
    plain = (
        f"Your {app_name} verification code is: {code}\n\n"
        "This code expires in 10 minutes. If you did not request this, ignore this email."
    )
    html = (
        "<div style=\"font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;"
        "max-width:440px;margin:0 auto;padding:24px;color:#111827;\">"
        f"<h2 style=\"margin:0 0 12px;font-size:20px;\">{app_name} Verification</h2>"
        "<p style=\"margin:0 0 18px;font-size:15px;color:#374151;\">"
        "Enter this code in the app to sign in:</p>"
        f"<div style=\"font-size:32px;font-weight:700;letter-spacing:8px;padding:16px 20px;"
        f"background:#f3f4f6;border-radius:10px;text-align:center;color:#111827;\">{code}</div>"
        "<p style=\"margin:18px 0 0;font-size:13px;color:#6b7280;\">"
        "Expires in 10 minutes. If you didn't request this, you can safely ignore it.</p>"
        "</div>"
    )
    return subject, plain, html


def _send_via_resend(api_key: str, from_addr: str, to_email: str, subject: str, html: str, plain: str) -> tuple[bool, str]:
    payload = json.dumps({
        "from": from_addr,
        "to": [to_email],
        "subject": subject,
        "html": html,
        "text": plain,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": f"SRKingIGDM/{config.VERSION}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return (200 <= resp.status < 300), f"Resend HTTP {resp.status}"
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:200]
        return False, f"Resend HTTP {e.code}: {body}"
    except Exception as e:
        return False, f"Resend error: {e}"


def _send_via_brevo(api_key: str, from_addr: str, to_email: str, subject: str, html: str, plain: str) -> tuple[bool, str]:
    sender_email = from_addr
    sender_name = "SR DM Studio"
    if "<" in from_addr and ">" in from_addr:
        parts = from_addr.split("<", 1)
        sender_name = parts[0].strip().strip('"') or "SR IGDM"
        sender_email = parts[1].split(">", 1)[0].strip()
    payload = json.dumps({
        "sender": {"name": sender_name, "email": sender_email},
        "to": [{"email": to_email}],
        "subject": subject,
        "htmlContent": html,
        "textContent": plain,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email",
        data=payload,
        method="POST",
        headers={
            "api-key": api_key,
            "Content-Type": "application/json",
            "User-Agent": f"SRKingIGDM/{config.VERSION}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return (200 <= resp.status < 300), f"Brevo HTTP {resp.status}"
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:200]
        return False, f"Brevo HTTP {e.code}: {body}"
    except Exception as e:
        return False, f"Brevo error: {e}"


def _send_via_smtp(host: str, port: int, user: str, password: str, from_addr: str, to_email: str, subject: str, html: str, plain: str) -> tuple[bool, str]:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_addr
    msg["To"] = to_email
    msg.set_content(plain)
    msg.add_alternative(html, subtype="html")

    ctx = ssl.create_default_context()
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=12, context=ctx) as server:
                if user and password:
                    server.login(user, password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=12) as server:
                server.ehlo()
                server.starttls(context=ctx)
                server.ehlo()
                if user and password:
                    server.login(user, password)
                server.send_message(msg)
        return True, "SMTP OK"
    except Exception as e:
        return False, f"SMTP error: {config.redact_secrets(str(e), [password])}"


def send_otp_email(to_email: str, code: str) -> tuple[bool, str]:
    """Deliver a 6-digit OTP using whichever admin provider is configured in env vars."""
    subject, plain, html = _build_otp_body(code)

    resend_key = os.environ.get("RESEND_API_KEY", "").strip() or db.get_cfg("RESEND_API_KEY")
    brevo_key = os.environ.get("BREVO_API_KEY", "").strip() or db.get_cfg("BREVO_API_KEY")
    smtp_user = os.environ.get("SMTP_USER", "").strip() or db.get_cfg("SMTP_USER")
    smtp_pass = os.environ.get("SMTP_PASS", "").strip() or db.get_cfg("SMTP_PASS")
    smtp_host = os.environ.get("SMTP_HOST", "").strip() or db.get_cfg("SMTP_HOST") or "smtp.gmail.com"
    smtp_port = config.safe_int(os.environ.get("SMTP_PORT", "").strip() or db.get_cfg("SMTP_PORT"), 587)
    from_addr = (
        os.environ.get("SMTP_FROM", "").strip()
        or db.get_cfg("SMTP_FROM")
        or smtp_user
        or "SR DM Studio <onboarding@resend.dev>"
    )
    if from_addr.upper().startswith("SMTP_FROM="):
        from_addr = from_addr.split("=", 1)[1].strip()

    if resend_key:
        return _send_via_resend(resend_key, from_addr, to_email, subject, html, plain)
    if brevo_key:
        return _send_via_brevo(brevo_key, from_addr, to_email, subject, html, plain)
    if smtp_user and smtp_pass:
        return _send_via_smtp(smtp_host, smtp_port, smtp_user, smtp_pass, from_addr, to_email, subject, html, plain)

    if os.environ.get("DEV_OTP_ECHO", "").strip() == "1":
        return True, "DEV_OTP_ECHO"
    return False, "Email provider not configured. Set RESEND_API_KEY, BREVO_API_KEY, or SMTP_USER + SMTP_PASS in Hostless env vars."
