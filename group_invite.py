import html
import re
import secrets
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tkinter import messagebox, simpledialog
from urllib.parse import parse_qs, urlencode, urlsplit

import customgroups
import app_invite

import json
import urllib.request

HTTP_PORT = 8765
LIFETIME = 24 * 60 * 60  # link 24 hours chalega
RETRY_SECONDS = 15

_ctx = {}  # db, me, send, refresh
_server = None
_stop = threading.Event()
_lock = threading.Lock()


def _log(text):
    print("[INVITE]", text)


def _sql(query, args=()):
    conn = sqlite3.connect(_ctx["db"], timeout=30)
    try:
        rows = conn.execute(query, args).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def start(db, me, send_to_peer, refresh):
    """Login ke baad aik dafa call karein."""
    global _server, _stop
    _ctx.update(db=db, me=me, send=send_to_peer, refresh=refresh)
    _sql("CREATE TABLE IF NOT EXISTS invites_sent (token TEXT PRIMARY KEY, "
         "owner TEXT, gid TEXT, expires REAL, used_by TEXT, invited TEXT)")
    # purane database mein 'invited' column add karein
    columns = [row[1] for row in _sql("PRAGMA table_info(invites_sent)")]
    if "invited" not in columns:
        _sql("ALTER TABLE invites_sent ADD COLUMN invited TEXT")
    _sql("CREATE TABLE IF NOT EXISTS invite_requests (token TEXT, me TEXT, "
         "creator TEXT, gid TEXT, expires REAL, PRIMARY KEY (token, me))")

    if _server is None:
        try:
            _server = ThreadingHTTPServer(("127.0.0.1", HTTP_PORT), _Handler)
            threading.Thread(target=_server.serve_forever, daemon=True).start()
        except OSError as e:
            _log(f"Link server could not start: {e}")

    _stop.set()
    _stop = threading.Event()
    threading.Thread(target=_retry_loop, args=(_stop,), daemon=True).start()
    _log(f"Ready for {me}")


def stop():
    _stop.set()
    _ctx.pop("me", None)


def _is_own_email(email):
    """True = ye email isi user ki ha (local register table)."""
    try:
        rows = _sql("SELECT firstname, lastname FROM register "
                    "WHERE lower(trim(email))=lower(?)", (email,))
    except sqlite3.Error:
        return False
    return any(" ".join(p for p in row if p).strip() == _ctx["me"]
               for row in rows)


def _deliver(token, creator):
    """Sends the join request to the creator. True = creator's app got it."""
    try:
        ok = bool(_ctx["send"](creator, {"type": "cgroup_sync",
                                         "action": "invite_join",
                                         "token": token}))
    except Exception as e:
        _log(f"Could not send request: {e}")
        return False
    _log(f"Join request to {creator}: "
         + ("delivered" if ok else "creator is offline / not reachable"))
    return ok


def _retry_loop(stopped):
    """Pending requests creator ko bhejta rehta ha jab tak group na mil jaye."""
    while not stopped.wait(3):
        try:
            me = _ctx.get("me")
            rows = _sql("SELECT token, creator, gid, expires FROM "
                        "invite_requests WHERE me=?", (me,))
            for token, creator, gid, expires in rows:
                group = customgroups.get_group(gid)
                if (group and me in group[2]) or time.time() > expires:
                    _sql("DELETE FROM invite_requests WHERE token=? AND me=?",
                         (token, me))
                    _log(f"{me} is now in the group" if group
                         and me in group[2] else "Request expired")
                    _ctx["refresh"]()
                    continue
                _deliver(token, creator)
        except Exception as e:
            _log(f"Retry error: {e}")
        stopped.wait(RETRY_SECONDS)


def handle(msg):
    """Creator side. True = ye invite message tha."""
    if msg.get("action") != "invite_join":
        return False

    user, token = str(msg.get("from", "")), str(msg.get("token", ""))
    _log(f"Join request received from {user}")
    with _lock:
        rows = _sql("SELECT gid, expires, used_by, invited FROM invites_sent "
                    "WHERE token=? AND owner=?", (token, _ctx.get("me")))
        if not rows or not user:
            _log("Ignored: this token was not created by this account")
            return True
        gid, expires, used_by, invited = rows[0]
        if invited and user != invited:
            _log("Ignored: this invite is for another user")
            return True
        group = customgroups.get_group(gid)
        if not group:
            _log("Ignored: group not found")
            return True

        first_time = used_by is None and time.time() <= expires
        # dobara request = naye user ko group abhi nahi mila, phir bhejo
        resend = used_by == user and user in group[2]
        if not (first_time or resend):
            _log("Ignored: link already used or expired")
            return True

        if not hasattr(customgroups, "add_members"):
            _log("customgroups.py has no add_members(): replace it with "
                 "the new customgroups.py")
            return True
        try:
            customgroups.add_members(_ctx["send"], _ctx["me"], gid, [user])
        except Exception as e:
            _log(f"Add member error: {e}")
            return True

        group = customgroups.get_group(gid)
        if group and user in group[2]:
            _sql("UPDATE invites_sent SET used_by=? WHERE token=?",
                 (user, token))
            _log(f"{user} added to '{group[0]}'")
    _ctx["refresh"]()
    return True


class _Handler(BaseHTTPRequestHandler):
    def _page(self, body):
        data = (
            "<!doctype html><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width'>"
            "<body style='font-family:sans-serif;text-align:center;padding:40px'>"
            f"<h2>Nexo Lan Messenger</h2>{body}</body>"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _invite(self):
        query = parse_qs(urlsplit(self.path).query)
        invite = {k: query.get(k, [""])[0] for k in ("t", "c", "g", "n")}
        me = _ctx.get("me")
        if not me:
            self._page("<p>Log in to the app, then click the link again.</p>")
        elif not all(invite.values()):
            self._page("<p>The link is incomplete. Copy the full link.</p>")
        elif invite["c"] == me:
            self._page(
                f"<p>You are logged in as <b>{html.escape(me)}</b>, who sent "
                "this invite. Open the link on the invited user's computer.</p>"
            )
        else:
            return invite
        return None

    def do_GET(self):
        invite = self._invite()
        if invite:
            self._page(
                f"<p>{html.escape(invite['c'])} invited you to "
                f"<b>{html.escape(invite['n'])}</b></p><form method='post'>"
                f"<button style='padding:12px 24px'>Join as "
                f"{html.escape(_ctx['me'])}</button></form>"
            )

    def do_POST(self):
        invite = self._invite()
        if not invite:
            return
        _sql("INSERT OR REPLACE INTO invite_requests VALUES (?,?,?,?,?)",
             (invite["t"], _ctx["me"], invite["c"], invite["g"],
              time.time() + LIFETIME))
        creator = html.escape(invite["c"])
        if _deliver(invite["t"], invite["c"]):
            self._page(
                f"<p>Request sent to <b>{creator}</b>. If this invite was "
                "sent to your account, the group will appear shortly.</p>"
            )
        else:
            self._page(
                f"<p>Request saved. <b>{creator}</b> is offline. Keep your "
                "app running so the request can be sent again.</p>"
            )

    def log_message(self, *args):
        pass


def ask_email(parent):
    """Email poochta ha. (email, "") ya None."""
    if "me" not in _ctx:
        return None

    email = simpledialog.askstring(
        "Invite by email", "Email address:", parent=parent
    )
    if not email:
        return
    email = email.strip()
    if not re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+", email):
        messagebox.showerror("Invite", "Invalid email address.", parent=parent)
        return

    if _is_own_email(email):
        messagebox.showinfo(
            "Invite", "This is your personal email.", parent=parent)
        return
    return email, ""


def send_invite(parent, gid, chosen=None):
    """chosen = ask_email() ka result. Na ho to yahin poochta ha."""
    group = customgroups.get_group(gid)
    if not group or "me" not in _ctx:
        return
    me = _ctx["me"]

    chosen = chosen or ask_email(parent)
    if not chosen:
        return
    email, invited = chosen
    token = secrets.token_urlsafe(24)
    _sql("INSERT INTO invites_sent (token, owner, gid, expires, used_by, "
         "invited) VALUES (?,?,?,?,NULL,?)",
         (token, me, gid, time.time() + LIFETIME, invited))
    query = urlencode({"t": token, "c": me, "g": gid, "n": group[0]})
    link = f"http://127.0.0.1:{HTTP_PORT}/join?{query}"

    data = {"type": "group", "email": email, "me": me, "group": group[0],
            "invited": invited, "link": link}
    result = {}

    def worker():
        try:
            cfg = app_invite.load_config()
            url = (cfg.get("script_url") or cfg.get("verify_url")
                   or cfg.get("VERIFY_URL"))
            if not url:
                raise RuntimeError("script_url is missing in invite_config.json")
            req = urllib.request.Request(
                url, data=json.dumps(data).encode(),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                answer = r.read().decode().strip()
            _log(f"Email script reply: {answer[:100]!r}")
            if answer != "ok":
                result["error"] = f"Email script replied: {answer[:100]}"
        except Exception as e:
            _log(f"Invite email error: {e}")
            result["error"] = str(e)

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    root = parent._root()  # settings dialog band ho jaye to bhi chale

    def check():
        if thread.is_alive():
            root.after(300, check)
        elif "error" in result:
            messagebox.showerror("Invite not sent", result["error"], parent=root)
        else:
            messagebox.showinfo("Invite", f"Invite sent to {email}", parent=root)

    root.after(300, check)