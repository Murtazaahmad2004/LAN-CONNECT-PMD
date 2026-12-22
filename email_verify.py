"""Sends e-mails through the online Apps Script (no password in the app)."""
import json
import secrets
from urllib.request import Request, urlopen

CODE_LIFETIME = 10 * 60        # code 10 minute tak valid
VERIFY_URL = "https://script.google.com/macros/s/AKfycbxNWW5nnUyZ4J51mXaIe8ZVNbmc9in0E3F1MDbynkQHLjF9tEBHu5YcSWOkVSXsWDNHDA/exec"

ERRORS = {
    "wait": "Please wait one minute and try again.",
    "limit": "Today's email limit is finished. Try again tomorrow.",
    "invalid": "The email address or link was not accepted.",
}


def load_config():
    """Kept for code that checks whether e-mail is set up."""
    return {"url": VERIFY_URL}


def generate_code():
    return f"{secrets.randbelow(1000000):06d}"


def post(data):
    request = Request(VERIFY_URL, data=json.dumps(data).encode("utf-8"),
                      headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=30) as reply:
            answer = reply.read().decode("utf-8", "ignore").strip()
    except OSError as e:
        raise RuntimeError(f"Could not send the email.\n({e})")
    if answer != "ok":
        raise RuntimeError(ERRORS.get(answer, "The email could not be sent."))


def send_code(to_email, code):
    post({"type": "code", "email": to_email, "code": code})