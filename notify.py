"""Send email notifications about grab results via Gmail SMTP.

.env requires:
    GMAIL_USER=you@gmail.com
    GMAIL_APP_PASSWORD=xxxx xxxx xxxx xxxx   # Gmail app-specific password (not your login password)
    EMAIL_TO=you@gmail.com                   # recipient, defaults to GMAIL_USER
"""
import os
import smtplib
import ssl
from email.message import EmailMessage

import certifi
from dotenv import load_dotenv


def send_email(subject: str, body: str, to: str = None) -> bool:
    """Send a plain-text email. Return True on success; on failure just print and return False (no exception)."""
    load_dotenv()
    user = os.getenv("GMAIL_USER")
    pw = os.getenv("GMAIL_APP_PASSWORD")
    to = to or os.getenv("EMAIL_TO") or user
    if not user or not pw:
        print("[notify] GMAIL_USER / GMAIL_APP_PASSWORD not configured, skipping email.")
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = to
    msg.set_content(body)

    try:
        # use certifi's CA bundle to avoid SSL verification failures from the macOS python.org build missing system certs
        ctx = ssl.create_default_context(cafile=certifi.where())
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ctx, timeout=30) as s:
            s.login(user, pw)
            s.send_message(msg)
        print(f"[notify] Sent email to {to}: {subject}")
        return True
    except Exception as e:  # network/auth and similar issues are non-fatal
        print(f"[notify] Failed to send email: {e}")
        return False


if __name__ == "__main__":
    import datetime as dt
    ok = send_email(
        "[Better] Test email / test",
        "This is a test email from better-ticket.\n"
        f"Time: {dt.datetime.now().isoformat(timespec='seconds')}\n"
        "If you received this, your Gmail SMTP configuration is correct.",
    )
    print("send_email ->", ok)
