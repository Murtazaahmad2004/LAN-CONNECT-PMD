"""Invite by email + build sharing for NEXO LAN Messenger.

While the app runs it serves the build over HTTP on the LAN:
    /download      -> downloads the zip in the browser (also used by updates)
    /save          -> saves the zip into the folder selected with "Browse"
    /version.json  -> version information

The invitation e-mail holds a link. If a save folder is selected, clicking it
saves the zip into that folder (a folder of this PC or a shared folder).

Private data is never shared: email_config.json, the database, logs and other
user files are left out of the zip.
"""
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import sys
import tempfile
import threading
import zipfile
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote
from urllib.request import Request, urlopen

APP_NAME = "NEXO LAN Messenger"
BUILD_PORT = 8766            # group_invite.py uses 8765, the chat uses 37021
PORT_TRIES = 10
CONFIG_NAME = "invite_config.json"
CHUNK = 256 * 1024

EMAIL_RE = re.compile(r"[^@\s,;<>\"']+@[^@\s,;<>\"']+\.[^@\s,;<>\"']+")

# Never put these into the shared zip
PRIVATE_NAMES = {"email_config.json", "invite_config.json"}
PRIVATE_SUFFIXES = (".db", ".db-journal", ".db-wal", ".db-shm", ".sqlite",
                    ".sqlite3", ".log", ".key", ".pem", ".part")

_ctx = {"me": "", "discovery": None, "server": None, "port": None}
_build_lock = threading.Lock()
_save_lock = threading.Lock()
_version_cache = {}


def _log(text):
    print("[INVITE-BUILD]", text)


def _style():
    import style
    return style


# ----------------------------------------------------------------------
# Settings (invite_config.json next to the app)
# ----------------------------------------------------------------------
def load_config():
    try:
        with open(_style().data_path(CONFIG_NAME), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(**changes):
    cfg = load_config()
    for key, value in changes.items():
        if value in (None, ""):
            cfg.pop(key, None)
        else:
            cfg[key] = value
    path = _style().data_path(CONFIG_NAME)
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=4)
    os.replace(path + ".part", path)
    return cfg


def save_folder():
    return (load_config().get("save_dir") or "").strip()


# ----------------------------------------------------------------------
# Versions
# ----------------------------------------------------------------------
def app_version():
    """Version of THIS running app (VERSION.txt that is built into it)."""
    try:
        with open(_style().resource_path("VERSION.txt"), encoding="utf-8") as f:
            return f.read().strip() or "0.0.0"
    except OSError:
        return "0.0.0"


def version_tuple(text):
    numbers = re.findall(r"\d+", str(text))
    return tuple(int(n) for n in numbers[:4]) or (0,)


# ----------------------------------------------------------------------
# Which build is shared
# ----------------------------------------------------------------------
def _install_folder():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return None


def build_source():
    """(kind, path): kind is 'file', 'folder' or None (nothing to share)."""
    chosen = (load_config().get("build_path") or "").strip()
    if chosen:
        if os.path.isfile(chosen):
            return "file", chosen
        if os.path.isdir(chosen):
            return "folder", chosen
    own = _install_folder()
    if own:
        return "folder", own
    return None, ""


def _is_private(rel_path):
    name = os.path.basename(rel_path).lower()
    return name in PRIVATE_NAMES or name.endswith(PRIVATE_SUFFIXES)


def folder_files(root):
    """[(absolute path, path inside the zip)] of the files of the build. With
    the PyInstaller layout (exe + _internal) ONLY those two are taken."""
    root = os.path.abspath(root)
    has_internal = os.path.isdir(os.path.join(root, "_internal"))
    items = []
    for current, dirs, files in os.walk(root):
        rel_dir = os.path.relpath(current, root)
        if rel_dir == "." and has_internal:
            dirs[:] = [d for d in dirs if d == "_internal"]
            files = [f for f in files if f.lower().endswith(".exe")]
        elif rel_dir == ".":
            dirs[:] = [d for d in dirs if d.lower() not in
                       ("received files", "received_files", "__pycache__")]
            files = [f for f in files if not f.lower().endswith(".json")]
        for name in files:
            rel = os.path.normpath(os.path.join(rel_dir, name))
            if not _is_private(rel):
                items.append((os.path.join(current, name),
                              rel.replace("\\", "/")))
    items.sort(key=lambda pair: pair[1])
    return items


def _signature(items):
    digest = hashlib.sha1()
    for absolute, rel in items:
        try:
            info = os.stat(absolute)
        except OSError:
            continue
        digest.update(f"{rel}|{info.st_size}|{info.st_mtime_ns}\n".encode())
    return digest.hexdigest()[:12]


def _folder_version(root):
    for sub in (os.path.join("_internal", "VERSION.txt"), "VERSION.txt"):
        try:
            with open(os.path.join(root, sub), encoding="utf-8") as f:
                text = f.read().strip()
            if text:
                return text
        except OSError:
            pass
    return None


def _zip_version(path):
    try:
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                if name.endswith("VERSION.txt") and name.count("/") <= 2:
                    text = z.read(name).decode("utf-8", "ignore").strip()
                    if text:
                        return text
    except (OSError, zipfile.BadZipFile, KeyError):
        pass
    found = re.search(r"(\d+(?:\.\d+){1,3})", os.path.basename(path))
    return found.group(1) if found else None


def build_version():
    """Version of the build that is being shared right now."""
    kind, path = build_source()
    if kind is None:
        return app_version()
    if kind == "folder":
        return _folder_version(path) or app_version()
    try:
        stamp = os.stat(path).st_mtime_ns
    except OSError:
        return app_version()
    key = (path, stamp)
    if key not in _version_cache:
        _version_cache.clear()
        _version_cache[key] = _zip_version(path) or app_version()
    return _version_cache[key]


def prepare_build(progress=None):
    """Returns (file path, download name). A folder is zipped once and the
    zip is reused until a file in the folder changes."""
    kind, path = build_source()
    if kind is None:
        raise RuntimeError(
            "There is no build to share.\n"
            "Choose a build zip or folder in Settings -> Invite.")
    if kind == "file":
        return path, os.path.basename(path)

    with _build_lock:
        items = folder_files(path)
        if not items:
            raise RuntimeError(f"The build folder is empty:\n{path}")
        name = f"NEXO-LAN-Messenger-{build_version()}.zip"
        cache = os.path.join(tempfile.gettempdir(), "nexo_invite_build")
        os.makedirs(cache, exist_ok=True)
        target = os.path.join(cache, f"{_signature(items)}-{name}")
        if not os.path.exists(target):
            _log(f"Making {name} from {path} ({len(items)} files)")
            partial = target + ".part"
            with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED,
                                 compresslevel=6) as z:
                for index, (absolute, rel) in enumerate(items, 1):
                    z.write(absolute, f"{APP_NAME}/{rel}")
                    if progress:
                        progress(index, len(items))
            os.replace(partial, target)
            for old in os.listdir(cache):
                if old != os.path.basename(target):
                    try:
                        os.remove(os.path.join(cache, old))
                    except OSError:
                        pass
        return target, name


def save_to_selected_folder():
    """Saves the build zip into the folder chosen with Browse."""
    folder = save_folder()
    if not os.path.isdir(folder):
        raise OSError("The selected save folder was not found.")
    source, name = prepare_build()
    target = os.path.join(folder, name)
    with _save_lock:
        if not (os.path.exists(target) and os.path.samefile(source, target)):
            shutil.copyfile(source, target + ".part")
            os.replace(target + ".part", target)
    return target


def describe_source():
    """One line for the Invite tab."""
    chosen = (load_config().get("build_path") or "").strip()
    kind, path = build_source()
    if kind is None:
        return "No build found - choose a build zip or folder."
    version = build_version()
    if chosen and path == chosen:
        what = "zip" if kind == "file" else "folder"
        return f"Chosen {what}: {path}  (version {version})"
    note = f"  (the chosen path was not found: {chosen})" if chosen else ""
    return f"This app's own install folder  (version {version}){note}"


# ----------------------------------------------------------------------
# Download server (runs while the app runs)
# ----------------------------------------------------------------------
def _local_ip():
    """LAN IP of this PC (127.0.0.1 only when there is no network)."""
    for probe in ("8.8.8.8", "10.255.255.255", "192.168.255.255"):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect((probe, 80))      # UDP: nothing is actually sent
            ip = sock.getsockname()[0]
            if not ip.startswith(("127.", "0.", "169.254.")):
                return ip
        except OSError:
            pass
        finally:
            sock.close()
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if not ip.startswith(("127.", "169.254.")):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR would let two programs share one port
    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET,
                                   socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class _Handler(BaseHTTPRequestHandler):
    server_version = "NexoBuild/1.0"

    def log_message(self, *args):
        pass

    def _reply(self, code, body, ctype="text/html; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _page(self, code, body):
        self._reply(code, (
            "<!doctype html><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width'>"
            "<body style='font-family:Segoe UI,Arial,sans-serif;"
            "text-align:center;padding:40px'>"
            f"<h2>{APP_NAME}</h2>{body}</body>"))

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        route = unquote(self.path.split("?", 1)[0])
        if route in ("/", "/index.html"):
            self._home()
        elif route == "/version.json":
            self._version()
        elif route == "/save":
            self._save()
        elif route in ("/download", "/download.zip"):
            self._download()
        else:
            self._page(404, "<p>Page not found.</p>")

    def _home(self):
        who = escape(_ctx.get("me") or "A colleague")
        self._page(200, (
            f"<p>{who} invited you to {APP_NAME} "
            f"(version {escape(build_version())}).</p>"
            "<p><a href='/download'>Download</a></p>"))

    def _version(self):
        info = {"app": APP_NAME, "version": build_version(),
                "host": _ctx.get("me") or ""}
        self._reply(200, json.dumps(info), "application/json")

    def _save(self):
        if self.command == "HEAD":
            self._page(200, "")
            return
        try:
            target = save_to_selected_folder()
        except (RuntimeError, OSError) as e:
            self._page(503, f"<p>Save failed: {escape(str(e))}</p>")
            return
        _log(f"Saved to {target}")
        self._page(200, f"<p>File saved in:<br>{escape(target)}</p>")

    def _download(self):
        try:
            path, name = prepare_build()
            size = os.path.getsize(path)
            source = open(path, "rb")
        except (RuntimeError, OSError) as e:
            self._page(503, f"<p>The download is not available.</p>"
                            f"<pre>{escape(str(e))}</pre>")
            return

        with source:
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition",
                             f'attachment; filename="{name}"')
            self.end_headers()
            if self.command == "HEAD":
                return
            try:
                shutil.copyfileobj(source, self.wfile, CHUNK)
            except OSError:
                pass
        _log(f"{name} downloaded by {self.client_address[0]}")


def start(local_username="", discovery=None):
    """Starts the download server. Call once after login. Returns the port
    (None if every port was busy)."""
    _ctx["me"] = local_username or _ctx.get("me", "")
    if discovery is not None:
        _ctx["discovery"] = discovery
    if _ctx.get("server") is not None:
        return _ctx["port"]

    for offset in range(PORT_TRIES):
        port = BUILD_PORT + offset
        try:
            server = _Server(("0.0.0.0", port), _Handler)
        except OSError:
            continue
        threading.Thread(target=server.serve_forever, daemon=True).start()
        _ctx["server"], _ctx["port"] = server, port
        _log(f"Download server on port {port}")
        return port

    _log("Download server could not start: every port is busy.")
    return None


def stop():
    server = _ctx.pop("server", None)
    _ctx["port"] = None
    if server is not None:
        def close():
            try:
                server.shutdown()
                server.server_close()
            except Exception:
                pass
        threading.Thread(target=close, daemon=True).start()


def lan_link(path="/download"):
    port = _ctx.get("port") or BUILD_PORT
    return f"http://{_local_ip()}:{port}{path}"


def invite_link():
    """Link written into the e-mail."""
    if save_folder():
        return lan_link("/save")
    public = (load_config().get("public_url") or "").strip()
    return public or lan_link("/download")


# ----------------------------------------------------------------------
# E-mail
# ----------------------------------------------------------------------
def parse_recipients(text, own_email=""):
    """(valid, invalid) address lists from free text (any address is fine)."""
    valid, invalid, seen = [], [], set()
    for item in re.split(r"[,;\s]+", text or ""):
        item = item.strip().strip("<>")
        if not item or item.lower() in seen:
            continue
        seen.add(item.lower())
        (valid if EMAIL_RE.fullmatch(item) else invalid).append(item)
    return valid, invalid


def registered_emails(exclude=""):
    """E-mail addresses of all registered users (without `exclude`)."""
    skip = (exclude or "").strip().lower()
    conn = sqlite3.connect(_style().data_path("lan_connect_project.db"),
                           timeout=30)
    try:
        rows = conn.execute("SELECT email FROM register").fetchall()
    finally:
        conn.close()
    result, seen = [], set()
    for (email,) in rows:
        email = (email or "").strip()
        key = email.lower()
        if email and key != skip and key not in seen:
            seen.add(key)
            result.append(email)
    return result


def send_invites(recipients, note="", progress=None):
    """Sends one invitation per address through the online script.
    Returns (sent, failed) where failed is [(address, reason)]."""
    import email_verify

    start(_ctx.get("me", ""))                 # the link needs the server
    prepare_build()                            # zip ready before the 1st click
    link = invite_link()
    if "//127." in link:
        raise RuntimeError("No network found. Connect to Wi-Fi / LAN and "
                           "try again.")
    data = {"type": "invite", "me": _ctx.get("me") or "A colleague",
            "link": link, "version": build_version(), "note": note}

    sent, failed = [], []
    for index, address in enumerate(recipients, 1):
        try:
            email_verify.post(dict(data, email=address))
            sent.append(address)
        except RuntimeError as e:
            failed.append((address, str(e)))
        if progress:
            progress(index, len(recipients))
    return sent, failed


# ----------------------------------------------------------------------
# Updates
# ----------------------------------------------------------------------
def _fetch_json(url, timeout):
    request = Request(url, headers={"User-Agent": APP_NAME})
    with urlopen(request, timeout=timeout) as reply:
        return json.loads(reply.read(65536).decode("utf-8"))


def check_updates(discovery=None, timeout=1.5):
    """Newest build offered by online users (or 'version_url') as
    {"version", "url", "source"}, or None."""
    mine = version_tuple(app_version())
    sources = []
    cfg = load_config()
    if (cfg.get("version_url") or "").strip():
        sources.append(("version_url", cfg["version_url"].strip(), None))

    discovery = discovery or _ctx.get("discovery")
    me = _ctx.get("me")
    local = _local_ip()
    if discovery is not None:
        try:
            users = discovery.get_users()
        except Exception:
            users = []
        done = set()
        for user in users:
            ip = user.get("ip")
            if (not ip or user.get("status") == "Offline" or ip in done
                    or (ip == local and user.get("username") == me)):
                continue
            done.add(ip)
            sources.append((user.get("username") or ip,
                            f"http://{ip}:{BUILD_PORT}/version.json",
                            f"http://{ip}:{BUILD_PORT}/download"))

    found = []

    def ask(name, url, download):
        try:
            info = _fetch_json(url, timeout)
            version = str(info.get("version", ""))
            if version and version_tuple(version) > mine:
                found.append({"version": version,
                              "url": info.get("download") or download,
                              "source": name})
        except Exception:
            pass

    threads = [threading.Thread(target=ask, args=s, daemon=True)
               for s in sources]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout + 1)

    found = [f for f in found if f["url"]]
    return max(found, key=lambda f: version_tuple(f["version"]), default=None)


def download_update(url, folder=None, progress=None):
    """Downloads the zip into `folder`. Returns the file path."""
    folder = folder or os.path.join(os.path.expanduser("~"), "Downloads")
    os.makedirs(folder, exist_ok=True)
    request = Request(url, headers={"User-Agent": APP_NAME})
    with urlopen(request, timeout=15) as reply:
        name = os.path.basename(unquote(url.split("?", 1)[0])) or "update.zip"
        disposition = reply.headers.get("Content-Disposition", "")
        found = re.search(r'filename="?([^";]+)"?', disposition)
        if found:
            name = os.path.basename(found.group(1))
        if not name.lower().endswith(".zip"):
            name += ".zip"
        total = int(reply.headers.get("Content-Length") or 0)
        target = os.path.join(folder, name)
        done = 0
        with open(target + ".part", "wb") as out:
            while True:
                chunk = reply.read(CHUNK)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    os.replace(target + ".part", target)
    return target


# ----------------------------------------------------------------------
# Settings -> "Invite" tab
# ----------------------------------------------------------------------
def build_tab(tab, user_email="", discovery=None, local_username=""):
    """Fills the Invite tab (a frame inside the Settings notebook)."""
    import tkinter as tk
    from tkinter import filedialog, messagebox

    import filestore
    import style

    start(local_username, discovery)

    canvas = tk.Canvas(tab, bg=style.BG, highlightthickness=0)
    scroll = tk.Scrollbar(tab, orient="vertical", command=canvas.yview)
    page = tk.Frame(canvas, bg=style.BG)
    window_id = canvas.create_window((0, 0), window=page, anchor="nw")
    canvas.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    canvas.pack(side="left", fill="both", expand=True)
    page.bind("<Configure>", lambda e: canvas.configure(
        scrollregion=canvas.bbox("all")))
    canvas.bind("<Configure>", lambda e: canvas.itemconfigure(
        window_id, width=e.width))

    def wheel(event):
        canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def bind_wheel(_e=None):
        canvas.bind_all("<MouseWheel>", wheel)

    def unbind_wheel(_e=None):
        canvas.unbind_all("<MouseWheel>")

    canvas.bind("<Enter>", bind_wheel)
    canvas.bind("<Leave>", unbind_wheel)
    page.bind("<Enter>", bind_wheel)
    tab.bind("<Destroy>", unbind_wheel, add="+")

    def ui(fn):
        """Run fn in the window thread (safe to call from worker threads)."""
        try:
            tab.after(0, fn)
        except (tk.TclError, RuntimeError):
            pass

    def label(text, muted=False, **pack):
        tk.Label(page, text=text, bg=style.BG,
                 fg=style.MUTED if muted else style.WHITE,
                 font=style.ui_font(9 if muted else 10),
                 justify="left", anchor="w").pack(
                     anchor="w", padx=pack.get("padx", 28),
                     pady=pack.get("pady", 0))

    def section(title):
        tk.Label(page, text=title, bg=style.BG, fg=style.WHITE,
                 font=style.ui_font(11, True)).pack(anchor="w", padx=25,
                                                    pady=(6, 2))
        tk.Frame(page, bg=style.BORDER, height=1).pack(fill="x", padx=25,
                                                      pady=3)

    tk.Label(page, text="Invite by Email", font=style.ui_font(17, True),
             bg=style.BG, fg=style.WHITE).pack(anchor="w", padx=22,
                                               pady=(10, 2))

    # ---- who to invite -------------------------------------------------
    section("Invite people")
    label("Email addresses - any address, one per line or separated by "
          "commas", muted=True)
    box = tk.Text(page, height=3, wrap="word", font=style.INPUT_FONT,
                  bg=style.INPUT_BG, fg=style.BLACK,
                  insertbackground=style.BLACK, relief="flat", padx=8,
                  pady=6, highlightthickness=1,
                  highlightbackground=style.BORDER,
                  highlightcolor=style.ACCENT)
    box.pack(fill="x", padx=28, pady=(3, 4))

    row = tk.Frame(page, bg=style.BG)
    row.pack(anchor="w", padx=28, pady=2)
    status = tk.Label(page, text="", bg=style.BG, fg=style.MUTED,
                      font=style.ui_font(9), justify="left", anchor="w",
                      wraplength=720)

    def say(text, error=False):
        status.config(text=text, fg=style.RED if error else style.MUTED)

    def add_registered():
        try:
            emails = registered_emails(user_email)
        except sqlite3.Error as e:
            say(f"Could not read the registered users: {e}", True)
            return
        have, _ = parse_recipients(box.get("1.0", "end"))
        have = {h.lower() for h in have}
        new = [e for e in emails if e.lower() not in have]
        if new:
            if box.get("1.0", "end").strip():
                box.insert("end", "\n")
            box.insert("end", "\n".join(new))
        say(f"{len(new)} registered user(s) added.")

    style.make_button(row, "Add all registered users", add_registered,
                      kind="secondary").pack(side="left", padx=(0, 8))
    style.make_button(row, "Clear", lambda: box.delete("1.0", "end"),
                      kind="secondary", width=8).pack(side="left")

    label("Personal message (optional)", muted=True, pady=(6, 0))
    note = style.make_entry(page)
    note.pack(fill="x", padx=28, pady=(3, 6), ipady=3)

    send_row = tk.Frame(page, bg=style.BG)
    send_row.pack(anchor="w", padx=28, pady=(2, 0))
    send_btn = style.make_button(send_row, "Send invitations", None,
                                 kind="primary")
    send_btn.pack(side="left")
    status.pack(anchor="w", padx=28, pady=(3, 0))

    def send():
        valid, invalid = parse_recipients(box.get("1.0", "end"), user_email)
        if invalid:
            say("Not a valid email address: " + ", ".join(invalid[:5]), True)
            return
        if not valid:
            say("Enter at least one email address.", True)
            return
        if not messagebox.askyesno(
                "Send invitations",
                f"Send an invitation to {len(valid)} address(es)?",
                parent=tab.winfo_toplevel()):
            return

        message = note.get()
        send_btn.config(state="disabled")
        say("Preparing the build and sending...")

        def worker():
            try:
                sent, failed = send_invites(
                    valid, message,
                    lambda i, n: ui(lambda: say(f"Sending {i} of {n}...")))
            except Exception as e:
                text, bad = str(e), True
            else:
                text = (f"Invitation sent for "
                        f"{len(sent)} address(es). If it is not in the "
                        f"inbox, check the Spam/Junk folder.")
                if failed:
                    text += "  Failed: " + "; ".join(
                        f"{a} ({r})" for a, r in failed[:4])
                bad = bool(failed) and not sent

            def done():
                send_btn.config(state="normal")
                say(text, bad)
            ui(done)

        threading.Thread(target=worker, daemon=True).start()

    send_btn.config(command=send)

    # ---- the build / link ---------------------------------------------
    section("Build and download link")
    link_var = tk.StringVar()
    source_var = tk.StringVar()

    link_row = tk.Frame(page, bg=style.BG)
    link_row.pack(fill="x", padx=28, pady=2)
    tk.Label(link_row, text="Link in the email:", bg=style.BG,
             fg=style.WHITE, font=style.ui_font(10)).pack(side="left")
    link_entry = style.make_entry(link_row, textvariable=link_var,
                                  state="readonly")
    link_entry.pack(side="left", fill="x", expand=True, padx=8, ipady=2)

    def refresh_build_info():
        link_var.set(invite_link())
        source_var.set("Build to share: " + describe_source()
                       + "\nSave location: " + (save_folder() or "not set"))

    def browse_location():
        folder = filedialog.askdirectory(
            parent=tab.winfo_toplevel(), title="Select save location")
        if not folder:
            return
        save_config(save_dir=os.path.normpath(folder))   # only remembers it
        refresh_build_info()
        say("Save location selected.")

    style.make_button(link_row, "Browse", browse_location, kind="secondary",
                      width=8).pack(side="left")

    tk.Label(page, textvariable=source_var, bg=style.BG, fg=style.MUTED,
             font=style.ui_font(9), justify="left", anchor="w",
             wraplength=720).pack(anchor="w", padx=28, pady=(2, 0))

    def choose_zip():
        path = filedialog.askopenfilename(
            parent=tab.winfo_toplevel(), title="Choose the build zip file",
            filetypes=[("Zip file", "*.zip"), ("All files", "*.*")])
        if path:
            save_config(build_path=os.path.normpath(path))
            refresh_build_info()

    def choose_folder():
        path = filedialog.askdirectory(
            parent=tab.winfo_toplevel(),
            title="Choose the build folder (the PyInstaller dist folder)")
        if path:
            save_config(build_path=os.path.normpath(path))
            refresh_build_info()

    def reset_build():
        save_config(build_path=None)
        refresh_build_info()

    build_row = tk.Frame(page, bg=style.BG)
    build_row.pack(anchor="w", padx=28, pady=4)
    style.make_button(build_row, "Choose build zip...", choose_zip,
                      kind="secondary").pack(side="left", padx=(0, 6))
    style.make_button(build_row, "Choose build folder...", choose_folder,
                      kind="secondary").pack(side="left", padx=(0, 6))
    style.make_button(build_row, "Use this app", reset_build,
                      kind="secondary").pack(side="left")

    public_row = tk.Frame(page, bg=style.BG)
    public_row.pack(fill="x", padx=28, pady=(2, 0))
    tk.Label(public_row, text="Public link (optional):", bg=style.BG,
             fg=style.WHITE, font=style.ui_font(10)).pack(side="left")
    public_entry = style.make_entry(public_row)
    public_entry.pack(side="left", fill="x", expand=True, padx=8, ipady=2)
    public_entry.insert(0, load_config().get("public_url", ""))

    def save_public():
        value = public_entry.get().strip()
        if value and not value.lower().startswith(("http://", "https://")):
            say("The public link must start with http:// or https://", True)
            return
        save_config(public_url=value, save_dir=None)
        refresh_build_info()
        say("Saved. The selected save location was cleared.")

    style.make_button(public_row, "Save", save_public, kind="secondary",
                      width=8).pack(side="left")

    # ---- updates -------------------------------------------------------
    section("Updates")
    update_row = tk.Frame(page, bg=style.BG)
    update_row.pack(anchor="w", padx=28, pady=2)
    update_msg = tk.Label(update_row, text=f"Installed version: "
                          f"{app_version()}", bg=style.BG, fg=style.MUTED,
                          font=style.ui_font(9), anchor="w",
                          wraplength=520, justify="left")
    latest = {"info": None}

    def set_update(text, can_download=False):
        update_msg.config(text=text)
        if can_download:
            download_btn.pack(side="left", padx=(8, 0))
        else:
            download_btn.pack_forget()
        check_btn.config(state="normal")

    def check():
        check_btn.config(state="disabled")
        update_msg.config(text="Checking online users...")

        def worker():
            info = check_updates(discovery)
            latest["info"] = info
            if info:
                ui(lambda: set_update(
                    f"Version {info['version']} is available "
                    f"(from {info['source']}). You have {app_version()}.",
                    True))
            else:
                ui(lambda: set_update(
                    f"You have the newest version found ({app_version()})."))
        threading.Thread(target=worker, daemon=True).start()

    def download():
        info = latest["info"]
        if not info:
            return
        folder = filedialog.askdirectory(
            parent=tab.winfo_toplevel(), title="Choose where to save")
        if not folder:
            return
        folder = os.path.normpath(folder)
        download_btn.config(state="disabled")
        update_msg.config(text="Downloading...")

        def worker():
            try:
                path = download_update(info["url"], folder)
            except Exception as e:
                error = str(e)
                ui(lambda: (download_btn.config(state="normal"),
                            set_update(f"Download failed: {error}", True)))
                return

            def done():
                download_btn.config(state="normal")
                set_update(f"Saved: {path}\nExtract it and run the new "
                           f"version (close this app first).")
                filestore.open_folder(os.path.dirname(path))
            ui(done)
        threading.Thread(target=worker, daemon=True).start()

    check_btn = style.make_button(update_row, "Check for updates", check,
                                  kind="secondary")
    check_btn.pack(side="left", padx=(0, 8))
    download_btn = style.make_button(update_row, "Download", download,
                                     kind="primary", width=10)
    update_msg.pack(side="left")

    refresh_build_info()