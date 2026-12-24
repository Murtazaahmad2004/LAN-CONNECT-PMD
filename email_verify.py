import json
import secrets
from urllib.request import Request, urlopen

import style

CODE_LIFETIME = 10 * 60        # code 10 minute tak valid

ERRORS = {
    "wait": "Please wait one minute and try again.",
    "limit": "Today's email limit is finished. Try again tomorrow.",
    "invalid": "The email address or link was not accepted.",
}

def load_config():
    """Reads the URL from invite_config.json."""
    try:
        with open(style.data_path("invite_config.json"),
                  encoding="utf-8-sig") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as e:
        print("[EMAIL] Could not read invite_config.json:", e)
        cfg = {}
    url = (cfg.get("verify_url") or cfg.get("VERIFY_URL")
           or cfg.get("script_url") or "")
    return {"url": url.strip()}


def generate_code():
    return f"{secrets.randbelow(1000000):06d}"


def post(data):
    url = load_config()["url"]
    if not url:
        raise RuntimeError("The email URL is missing in invite_config.json")
    try:
        request = Request(url, data=json.dumps(data).encode("utf-8"),
                          headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=30) as reply:
            answer = reply.read().decode("utf-8", "ignore").strip()
    except (OSError, ValueError) as e:
        raise RuntimeError(f"Could not send the email.\n({e})")
    if answer != "ok":
        raise RuntimeError(ERRORS.get(answer, "The email could not be sent."))


def send_code(to_email, code):
    post({"type": "code", "email": to_email, "code": code})