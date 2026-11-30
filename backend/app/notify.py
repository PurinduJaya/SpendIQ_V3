"""Optional e-mail for review requests. Set SMTP_HOST (and SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM) to enable; otherwise notifications stay in the app."""
import os
import smtplib
from email.message import EmailMessage


def send_email(to, subject, body):
    host = os.getenv("SMTP_HOST")
    if not host:
        return False
    try:
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = os.getenv("SMTP_FROM", "spendiq@localhost"), to, subject
        m.set_content(body)
        with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=10) as s:
            if os.getenv("SMTP_USER"):
                s.starttls()
                s.login(os.getenv("SMTP_USER"), os.getenv("SMTP_PASSWORD", ""))
            s.send_message(m)
        return True
    except Exception:
        return False  # a mail problem must never block a data load
