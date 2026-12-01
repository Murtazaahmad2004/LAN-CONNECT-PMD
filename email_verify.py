import json
import os
import secrets
import smtplib
import ssl
from email.message import EmailMessage

import style

CONFIG_FILE = style.data_path("email_config.json")
CODE_LIFETIME = 10 * 60        # code 10 minute tak valid

TEMPLATE = {
    "smtp_host": "smtp.gmail.com",
    "smtp_port": 587,
    "username": "your_email@gmail.com",
    "password": "your_gmail_app_password",
    "sender_name": "Nexo LAN Messenger",
}


def load_config():
    """Returns the SMTP settings, or None if they are not filled in yet."""
    if not os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(TEMPLATE, f, indent=4)
        return None

    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return None

    if (not cfg.get("username") or not cfg.get("password")
            or cfg["username"] == TEMPLATE["username"]):
        return None
    return cfg


def generate_code():
    return f"{secrets.randbelow(1000000):06d}"


def send_code(to_email, code):
    """Sends the verification code. Raises an Exception with a readable
    message when it fails."""
    cfg = load_config()
    if cfg is None:
        raise RuntimeError(
            "Email sending is not set up.\nFill in your email and app "
            f"password in:\n{CONFIG_FILE}")

    msg = EmailMessage()
    msg["Subject"] = "Your Nexo LAN Messenger verification code"
    msg["From"] = f'{cfg.get("sender_name", "Nexo LAN Messenger")} <{cfg["username"]}>'
    msg["To"] = to_email
    msg.set_content(
        f"Your verification code is: {code}\n\n"
        f"It is valid for {CODE_LIFETIME // 60} minutes.\n"
        "If you did not try to register, ignore this email."
    )

    host = cfg.get("smtp_host", "smtp.gmail.com")
    port = int(cfg.get("smtp_port", 587))
    context = ssl.create_default_context()

    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, context=context, timeout=15) as s:
                s.login(cfg["username"], cfg["password"])
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=15) as s:
                s.starttls(context=context)
                s.login(cfg["username"], cfg["password"])
                s.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise RuntimeError("Email login failed. Check the username and "
                           "app password in email_config.json.")
    except smtplib.SMTPRecipientsRefused:
        raise RuntimeError("This email address was not accepted.")
    except (smtplib.SMTPException, OSError) as e:
        raise RuntimeError(f"Could not send the email. Check your internet "
                           f"connection.\n({e})")