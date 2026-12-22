"""Plain SMTP email. A mail failure is logged and never fails a request."""
import os
import smtplib
import ssl
from email.message import EmailMessage

from flask import current_app


def _flag(name, default):
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes")


def send(to, subject, text):
    host = os.getenv("MAIL_SERVER")
    user = os.getenv("MAIL_USERNAME")
    if not host:
        return False
    port = int(os.getenv("MAIL_PORT") or 587)
    message = EmailMessage()
    message["Subject"] = " ".join(subject.split())
    message["From"] = os.getenv("MAIL_DEFAULT_SENDER") or user
    message["To"] = to
    message.set_content(text)
    try:
        context = ssl.create_default_context()
        if _flag("MAIL_USE_SSL", "true" if port == 465 else "false"):
            smtp = smtplib.SMTP_SSL(host, port, timeout=8, context=context)
        else:
            smtp = smtplib.SMTP(host, port, timeout=8)
        with smtp:
            if not isinstance(smtp, smtplib.SMTP_SSL) and _flag("MAIL_USE_TLS", "true"):
                smtp.starttls(context=context)
            if user:
                smtp.login(user, os.getenv("MAIL_PASSWORD", ""))
            smtp.send_message(message)
        return True
    except (OSError, smtplib.SMTPException, ValueError):
        current_app.logger.exception("Could not send email")
        return False


def notify_admin(subject, text):
    recipient = os.getenv("ADMIN_EMAIL_RECIPIENT")
    return send(recipient, subject, text) if recipient else False


def student_emails_enabled():
    return _flag("SEND_STUDENT_EMAILS", "true")
