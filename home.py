import atexit
import json
import os
import re
import socket
import sqlite3
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import uuid
from datetime import datetime, timezone
from tkinter import filedialog, messagebox, ttk

import pystray
from PIL import Image, ImageDraw

from discovery import CHAT_PORT, LANDiscovery
import manual
import style
import settings
import netconfig
import filestore
import filetransfer
import history_viewer
import sharedfiles
import groupchat
import about
import icons

import secrets
import email_verify

from PIL import ImageTk
from tkinter import simpledialog
import customgroups
import groupfiles
import msgdelete
import scrolling
import group_invite
import app_invite
import netstatus

# Optional spell checker:  pip install pyspellchecker
try:
    from spellchecker import SpellChecker

    _SPELL = SpellChecker()
except Exception:
    _SPELL = None

try:
    import winsound  # Windows system sounds (other systems: bell)
except ImportError:
    winsound = None

DB_NAME = style.data_path("lan_connect_project.db")

PORT_TRIES = 10  # ports CHAT_PORT .. CHAT_PORT+9 are tried (several apps on one PC)
RECENT_LIMIT = 30  # how many old messages "Display recent messages" shows
WORD_RE = re.compile(r"[A-Za-z']+")


def create_chat_table():
    conn = sqlite3.connect(DB_NAME, timeout=30)
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sender TEXT NOT NULL,
                receiver TEXT NOT NULL,
                message TEXT NOT NULL,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Unique id per message: the same message is never stored twice
        columns = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
        if "msg_uid" not in columns:
            conn.execute("ALTER TABLE messages ADD COLUMN msg_uid TEXT")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_uid " "ON messages(msg_uid)"
        )
        conn.commit()
    finally:
        conn.close()


def save_message(sender, receiver, message, uid=None):
    """Stores a message permanently (messages are never deleted)."""
    conn = sqlite3.connect(DB_NAME, timeout=30)
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO messages (sender, receiver, message, msg_uid)
            VALUES (?, ?, ?, ?)
            """,
            (sender, receiver, message, uid),
        )
        conn.commit()
    finally:
        conn.close()


def get_chat_history(local_username, peer_username):
    conn = sqlite3.connect(DB_NAME, timeout=30)
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT sender, message, timestamp
            FROM messages
            WHERE
                (sender = ? AND receiver = ?)
                OR
                (sender = ? AND receiver = ?)
            ORDER BY id ASC
            """,
            (
                local_username,
                peer_username,
                peer_username,
                local_username,
            ),
        )
        return cursor.fetchall()
    finally:
        conn.close()


def get_registered_usernames():
    conn = sqlite3.connect(DB_NAME, timeout=30)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT firstname, lastname FROM register")
        usernames = []

        for firstname, lastname in cursor.fetchall():
            username = " ".join(part for part in (firstname, lastname) if part).strip()

            if username and username not in usernames:
                usernames.append(username)

        return usernames
    finally:
        conn.close()


class MessageService:

    def __init__(
        self,
        username,
        on_message,
        find_peer,
        on_file=None,
        on_group=None,
        on_cgroup=None,
    ):
        self.username = username
        self.on_group = on_group  # on_group(msg) for group_msg / group_sync
        self.on_cgroup = (
            on_cgroup  # on_cgroup(msg) for custom_group_msg / custom_group_sync
        )
        self.on_message = on_message
        self.find_peer = find_peer
        self.on_file = on_file  # on_file(conn, header, leftover)
        self.running = False
        self.server = None

    def start(self):
        # Several copies of the app can run on one PC (testing), so we try
        # CHAT_PORT, CHAT_PORT+1, ... and keep the first free one.
        for offset in range(PORT_TRIES):
            port = CHAT_PORT + offset
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

            try:
                # On Windows SO_REUSEADDR lets TWO programs share one port,
                # and messages then go to the wrong one. Use an exclusive bind.
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                else:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

                sock.bind(("", port))
                sock.listen(10)
                sock.settimeout(1)

            except OSError as e:
                sock.close()
                print(f"[CHAT] Port {port} is busy: {e}")
                continue

            self.server = sock
            self.port = port
            self.running = True

            threading.Thread(target=self._accept_loop, daemon=True).start()

            print(f"[CHAT] Server started for {self.username} " f"on port {port}")
            return True

        print("[CHAT] Server could not start on any port.")
        return False

    def _accept_loop(self):
        while self.running:
            try:
                conn, address = self.server.accept()
                print(f"[CHAT] Incoming connection from {address}")

                threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

            except socket.timeout:
                continue
            except OSError:
                break

    def _handle(self, conn):
        accepted = False

        try:
            conn.settimeout(5)
            data = b""

            while b"\n" not in data:
                chunk = conn.recv(4096)

                if not chunk:
                    break

                data += chunk

                if len(data) > 65536:
                    return

            if b"\n" not in data:
                return

            raw_message = data.split(b"\n", 1)[0]
            msg = json.loads(raw_message.decode("utf-8"))

            if msg.get("type") not in (
                "chat",
                "file",
                "share_list",
                "share_get",
                "share_notify",
                "group_msg",
                "group_sync",
                "cgroup_msg",
                "cgroup_sync",
                msgdelete.TYPE,
            ):
                return

            if msg.get("to") != self.username:
                # Message is for another copy of the app on this PC.
                # We answer "NO" (in finally) so the sender tries the next port.
                print("[CHAT] Message receiver does not match.")
                return

            if msg.get("type") == msgdelete.TYPE:
                # "OK" only after it is done, otherwise the sender tries again
                msgdelete.handle_incoming(self.username, msg)
                accepted = True
                conn.sendall(b"OK\n")
                return

            if msg.get("type") in ("share_list", "share_get", "share_notify"):
                accepted = True
                sharedfiles.serve(conn, msg)
                return

            if msg.get("type") in ("cgroup_msg", "cgroup_sync"):
                accepted = True
                try:
                    conn.sendall(b"OK\n")
                except OSError:
                    pass
                if self.on_cgroup is not None:
                    self.on_cgroup(msg)
                return

            if msg.get("type") in ("group_msg", "group_sync"):
                accepted = True
                try:
                    conn.sendall(b"OK\n")
                except OSError:
                    pass
                if self.on_group is not None:
                    self.on_group(msg)
                return

            if msg.get("type") == "file":
                # The file code answers the sender itself (OK / DECLINED ...)
                accepted = True
                if self.on_file is None:
                    conn.sendall(b"NO\n")
                    return
                leftover = data.split(b"\n", 1)[1]
                self.on_file(conn, msg, leftover)
                return

            sender = str(msg.get("from", "")).strip()
            message = str(msg.get("text", ""))
            uid = str(msg.get("id", "")).strip() or None

            if sender and message.strip():
                accepted = True

                try:
                    conn.sendall(b"OK\n")
                except OSError:
                    pass

                print(f"[CHAT] Message received from {sender}: {message}")
                self.on_message(sender, message, uid)

        except (
            OSError,
            ValueError,
            UnicodeDecodeError,
            TypeError,
            sqlite3.Error,
        ) as e:
            print("[CHAT] Receive error:", e)

        finally:
            if not accepted:
                try:
                    conn.sendall(b"NO\n")
                except OSError:
                    pass

            try:
                conn.close()
            except OSError:
                pass

    def _try_send(self, ip, port, payload):
        """Returns 'ok', 'rejected' (someone else owns that port),
        'refused' (nobody listening) or 'error'."""
        try:
            with socket.create_connection((ip, port), timeout=2) as sock:
                sock.sendall(payload)
                sock.settimeout(3)
                reply = sock.recv(16).strip()

            return "ok" if reply == b"OK" else "rejected"

        except ConnectionRefusedError:
            return "refused"
        except OSError as e:
            print(f"[CHAT] Send error to {ip}:{port}: {e}")
            return "error"

    def send(self, receiver, message):
        peer = self.find_peer(receiver)

        if not peer:
            print(f"[CHAT] Peer not found: {receiver}")
            return False

        ip, port = peer

        uid = uuid.uuid4().hex

        payload = (
            json.dumps(
                {
                    "type": "chat",
                    "id": uid,
                    "from": self.username,
                    "to": receiver,
                    "text": message,
                }
            ).encode("utf-8")
            + b"\n"
        )

        # Try the advertised port first, then the other ports of the range
        ports = [port] + [
            p for p in range(CHAT_PORT, CHAT_PORT + PORT_TRIES) if p != port
        ]

        for p in ports:
            result = self._try_send(ip, p, payload)

            if result == "ok":
                print(f"[CHAT] Message sent to {receiver} at {ip}:{p}")
                return uid

            if result == "error":
                break

        print(f"[CHAT] Could not send message to {receiver}")
        return False

    def send_json(self, receiver, obj):
        """Sends any JSON message (used by the group chat). True = delivered."""
        peer = self.find_peer(receiver)

        if not peer:
            return False

        ip, port = peer
        data = dict(obj)
        data["from"] = self.username
        data["to"] = receiver
        payload = json.dumps(data).encode("utf-8") + b"\n"

        ports = [port] + [
            p for p in range(CHAT_PORT, CHAT_PORT + PORT_TRIES) if p != port
        ]

        for p in ports:
            result = self._try_send(ip, p, payload)

            if result == "ok":
                return True

            if result == "error":
                break

        return False

    def send_file(self, receiver, path, tracker=None, group=""):
        """Sends one file. Returns (status, detail, id), see filetransfer."""
        peer = self.find_peer(receiver)

        if not peer:
            return "offline", "The other user is offline.", ""

        ip, port = peer
        ports = [port] + [
            p for p in range(CHAT_PORT, CHAT_PORT + PORT_TRIES) if p != port
        ]
        return filetransfer.send_file(ip, ports, self.username, receiver, path,
                                      tracker, group)

    def stop(self):
        self.running = False

        if self.server is not None:
            try:
                self.server.close()
            except OSError:
                pass

            self.server = None

        print("[CHAT] Message service stopped.")


def create_tray_image():
    """Tray icon made from logo.png (a plain circle if the file is missing)."""
    try:
        return (
            Image.open(style.resource_path("logo.png"))
            .convert("RGBA")
            .resize((64, 64), Image.LANCZOS)
        )
    except Exception:
        img = Image.new("RGB", (64, 64), "#2563eb")
        draw = ImageDraw.Draw(img)
        draw.ellipse((16, 16, 48, 48), fill="white")
        return img


def open_screen(screen_title):
    screen = tk.Toplevel()
    screen.title(screen_title)
    screen.geometry("700x450")
    screen.configure(bg=style.BG)

    tk.Label(
        screen, text=screen_title, font=style.TITLE_FONT, bg=style.BG, fg=style.WHITE
    ).pack(pady=30)

    style.make_button(screen, "Close", screen.destroy, kind="primary").pack(pady=10)


def open_received_files():
    open_screen("Received Files")


def open_message_history():
    open_screen("Message History")


def open_help():
    open_screen("Help")


def open_about():
    open_screen("About")


def blend(base, tint, amount):
    """base colour mein tint ki 'amount' (0..1) milao. Fail ho to base wapas."""
    try:
        b = base.lstrip("#")
        t = tint.lstrip("#")
        out = "#"
        for i in (0, 2, 4):
            x = int(b[i:i + 2], 16)
            y = int(t[i:i + 2], 16)
            out += f"{round(x + (y - x) * amount):02x}"
        return out
    except Exception:
        return base

def day_label(day):
    """Heading above the messages of one day: Today / Yesterday / weekday."""
    delta = (datetime.now().date() - day).days

    if delta == 0:
        return "Today"
    if delta == 1:
        return "Yesterday"
    return day.strftime("%A, %d %b %Y")  # Monday, 09 Nov 2026


FILE_LINE = re.compile(r"^📎 (.+) \([^()]*\)$")


def file_message_path(text):
    """A file message looks like
         📎 report.pdf (1.2 MB)
         Saved to: C:\\folder          (or  Sent from: ...)
    Returns the full path of that file, or None for a normal message."""
    lines = str(text).split("\n")
    match = FILE_LINE.match(lines[0])

    if not match or len(lines) < 2:
        return None

    for prefix in ("Saved to: ", "Sent from: "):
        if lines[1].startswith(prefix):
            return os.path.join(lines[1][len(prefix) :], match.group(1))
    return None


class ChatView(tk.Frame):
    """Scrollable conversation area with chat bubbles.

    My messages: right side, accent coloured bubble.
    Other person's messages: left side, card coloured bubble.
    Right-click a bubble to copy its text.
    """

    def __init__(self, parent, font_size=13):
        super().__init__(parent, bg=style.BG)
        self.font_size = font_size
        self._width = 600
        self._bubbles = []  # (text_label, time_label)
        self._copy_text = ""
        self._last_day = None  # day of the last message shown
        self._separators = []  # (label, day) of the day headings
        self.pal = (style.BG, style.CARD, style.ACCENT)   # (bg, card, accent)

        self.canvas = tk.Canvas(self, bg=style.BG, highlightthickness=0, bd=0)
        self.scroll = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.inner = tk.Frame(self.canvas, bg=style.BG)
        self._window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")

        self.inner.bind("<Configure>", self._on_inner_resize)
        self.canvas.bind("<Configure>", self._on_canvas_resize)

        self.menu = tk.Menu(self, tearoff=0)
        self.menu.add_command(label="Copy", command=self._copy)

        self.bind_all("<MouseWheel>", self._on_wheel)
        self.bind_all("<Button-4>", self._on_wheel)
        self.bind_all("<Button-5>", self._on_wheel)

    # ---- layout helpers
    def _wrap(self):
        return max(220, int(self._width * 0.62))

    def _on_inner_resize(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_resize(self, event):
        self._width = event.width
        self.canvas.itemconfigure(self._window, width=event.width)

        wrap = self._wrap()
        for text_label, _time_label in self._bubbles:
            try:
                text_label.config(wraplength=wrap)
            except tk.TclError:
                pass

    def _on_wheel(self, event):
        try:
            if not self.winfo_exists():
                return
            widget = self.winfo_containing(event.x_root, event.y_root)
        except (tk.TclError, KeyError):
            return

        while widget is not None and widget is not self:
            widget = widget.master
        if widget is None:
            return

        if event.num == 4:
            step = -1
        elif event.num == 5:
            step = 1
        else:
            step = -1 if event.delta > 0 else 1

        if self.inner.winfo_height() > self.canvas.winfo_height():
            self.canvas.yview_scroll(step * 2, "units")

    def _copy(self):
        try:
            self.clipboard_clear()
            self.clipboard_append(self._copy_text)
        except tk.TclError:
            pass

    def _popup_menu(self, event, text):
        self._copy_text = text
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def scroll_to_end(self):
        self.update_idletasks()
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self.canvas.yview_moveto(1.0)

    # ---- public API
    def clear(self):
        """Removes every bubble from the screen."""
        for child in self.inner.winfo_children():
            child.destroy()
        self._bubbles, self._separators, self._last_day = [], [], None
        self.update_idletasks()
        self.canvas.yview_moveto(0)

    def set_font(self, size):
        self.font_size = size
        for text_label, time_label in self._bubbles:
            try:
                text_label.config(font=(style.FONT, size))
                time_label.config(font=(style.FONT, max(size - 4, 8)))
            except tk.TclError:
                pass

    def _add_separator(self, day):
        row = tk.Frame(self.inner, bg=style.BG)
        row.pack(fill="x", pady=(6, 12))

        label = tk.Label(
            row,
            text=day_label(day),
            bg=self.pal[1],
            fg=style.MUTED,
            font=(style.FONT, 9, "bold"),
            padx=14,
            pady=3,
            highlightthickness=1,
            highlightbackground=style.BORDER,
        )
        label.pack()
        self._separators.append((label, day))

    def _refresh_separators(self):
        """'Today' becomes 'Yesterday' after midnight, even while open."""
        for label, day in self._separators:
            text = day_label(day)
            try:
                if label.cget("text") != text:
                    label.config(text=text)
            except tk.TclError:
                pass

    def add_notice(self, text, day=None):
        """Centered small line for system messages (added / removed / left)."""
        if day is not None and day != self._last_day:
            self._add_separator(day)
            self._last_day = day
        self._refresh_separators()

        row = tk.Frame(self.inner, bg=style.BG)
        row.pack(fill="x", pady=(0, 10))
        tk.Label(
            row, text=text, bg=style.BG, fg=style.MUTED, font=(style.FONT, 9)
        ).pack()
        self.after_idle(self.scroll_to_end)

    def add_message(self, text, time_text, is_me, day=None, actions=None):
        """day: date of the message (a heading is added when the day
        changes).  actions: [(label, function)] shown under the text."""
        if day is not None and day != self._last_day:
            self._add_separator(day)
            self._last_day = day
        self._refresh_separators()

        row = tk.Frame(self.inner, bg=self.pal[0])
        row.pack(fill="x", pady=(0, 10))

        if is_me:
            bubble_bg, text_fg, time_fg = self.pal[2], style.ON_ACCENT, style.ON_ACCENT
            border = self.pal[2]
            side, pad = "right", (70, 16)
        else:
            bubble_bg, text_fg, time_fg = self.pal[1], style.TEXT, style.MUTED
            border = style.BORDER
            side, pad = "left", (16, 70)

        bubble = tk.Frame(
            row,
            bg=bubble_bg,
            highlightthickness=1,
            highlightbackground=border,
            padx=14,
            pady=8,
        )
        bubble.pack(side=side, padx=pad)

        text_label = tk.Label(
            bubble,
            text=text,
            bg=bubble_bg,
            fg=text_fg,
            font=(style.FONT, self.font_size),
            justify="left",
            anchor="w",
            wraplength=self._wrap(),
        )
        text_label.pack(anchor="w")

        if actions:
            action_row = tk.Frame(bubble, bg=bubble_bg)
            action_row.pack(anchor="w", pady=(6, 0))
            for action_text, action in actions:
                link = tk.Label(
                    action_row,
                    text=action_text,
                    bg=bubble_bg,
                    fg=text_fg,
                    font=(style.FONT, max(self.font_size - 2, 8), "underline"),
                    cursor="hand2",
                )
                link.pack(side="left", padx=(0, 14))
                link.bind("<Button-1>", lambda e, f=action: f())

        time_label = tk.Label(
            bubble,
            text=time_text,
            bg=bubble_bg,
            fg=time_fg,
            font=(style.FONT, max(self.font_size - 4, 8)),
        )
        time_label.pack(anchor="e", pady=(4, 0))

        for widget in (bubble, text_label, time_label):
            widget.bind(
                "<Button-3>",
                lambda e, t=text: self._popup_menu(e, t),
            )

        self._bubbles.append((text_label, time_label))
        self.after_idle(self.scroll_to_end)


class TransferWindow:
    """Small progress window for one file being sent or received.

    Used as the "tracker" of filetransfer.py: update() and close() may be
    called from any thread; `cancelled` becomes True after the Cancel button.
    """

    def __init__(self, parent, title, name, total):
        self._cancel = threading.Event()
        self._total = max(1, total)
        self._last = -1
        self.top = tk.Toplevel(parent)
        self.top.title(title)
        self.top.configure(bg=style.BG)
        self.top.resizable(False, False)
        style.center_window(self.top, 420, 170)

        tk.Label(
            self.top,
            text=title,
            font=style.ui_font(11, True),
            bg=style.BG,
            fg=style.WHITE,
        ).pack(anchor="w", padx=18, pady=(14, 0))
        tk.Label(
            self.top,
            text=f"{name}  ({filetransfer.human_size(total)})",
            bg=style.BG,
            fg=style.MUTED,
        ).pack(anchor="w", padx=18)

        self.bar = ttk.Progressbar(self.top, maximum=100, length=380)
        self.bar.pack(padx=18, pady=(12, 4))
        self.info = tk.Label(self.top, text="Starting...", bg=style.BG, fg=style.MUTED)
        self.info.pack(anchor="w", padx=18)

        style.make_button(
            self.top, "Cancel", self._cancel.set, kind="secondary", width=10
        ).pack(side="right", padx=18, pady=10)
        self.top.protocol("WM_DELETE_WINDOW", self._cancel.set)

    @property
    def cancelled(self):
        return self._cancel.is_set()

    def update(self, done, total=None):
        percent = int(done * 100 / self._total)
        if percent == self._last:
            return
        self._last = percent

        def apply():
            try:
                self.bar["value"] = percent
                self.info.config(
                    text=f"{percent}%   {filetransfer.human_size(done)} of "
                    f"{filetransfer.human_size(self._total)}"
                )
            except tk.TclError:
                pass

        try:
            self.top.after(0, apply)
        except (tk.TclError, RuntimeError):
            pass

    def close(self):
        def destroy():
            try:
                self.top.destroy()
            except tk.TclError:
                pass

        try:
            self.top.after(0, destroy)
        except (tk.TclError, RuntimeError):
            pass


def show_image_preview(parent, sender, path):
    """'Show previews of incoming images': a window with the picture."""
    try:
        from PIL import ImageTk

        picture = Image.open(path)
        picture.thumbnail((480, 360))
        photo = ImageTk.PhotoImage(picture)
    except Exception as error:
        print("[FILE] No preview:", error)
        return None

    top = tk.Toplevel(parent)
    top.title(f"Image from {sender}")
    top.configure(bg=style.BG)

    tk.Label(
        top,
        text=f"{sender} sent you  {os.path.basename(path)}",
        font=style.ui_font(10, True),
        bg=style.BG,
        fg=style.WHITE,
    ).pack(padx=16, pady=(12, 6))

    label = tk.Label(top, image=photo, bg=style.BG, cursor="hand2")
    label.image = photo  # keep a reference
    label.pack(padx=16, pady=4)
    label.bind("<Button-1>", lambda e: filestore.open_file(path))

    buttons = tk.Frame(top, bg=style.BG)
    buttons.pack(fill="x", padx=16, pady=12)
    style.make_button(buttons, "Close", top.destroy, kind="secondary", width=10).pack(
        side="right", padx=4
    )
    style.make_button(
        buttons,
        "Show folder",
        lambda: filestore.open_folder(os.path.dirname(path)),
        kind="secondary",
        width=12,
    ).pack(side="right", padx=4)
    style.make_button(
        buttons, "Open", lambda: filestore.open_file(path), kind="primary", width=10
    ).pack(side="right", padx=4)

    top.lift()
    return top


class ToolTip:
    """Small label that appears when the mouse rests on a widget."""

    def __init__(self, widget, text, delay=400):
        self.widget, self.text, self.delay = widget, text, delay
        self.tip = None
        self.job = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event=None):
        self._cancel()
        self.job = self.widget.after(self.delay, self._show)

    def _cancel(self):
        if self.job is not None:
            try:
                self.widget.after_cancel(self.job)
            except tk.TclError:
                pass
            self.job = None

    def _show(self):
        self.job = None
        if self.tip is not None:
            return
        try:
            x = self.widget.winfo_rootx() + self.widget.winfo_width() // 2
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
            self.tip = tk.Toplevel(self.widget)
            self.tip.wm_overrideredirect(True)
            self.tip.attributes("-topmost", True)
            tk.Label(
                self.tip,
                text=self.text,
                bg="#1f2937",
                fg="#ffffff",
                font=(style.FONT, 9),
                padx=9,
                pady=4,
            ).pack()
            self.tip.update_idletasks()
            self.tip.wm_geometry(f"+{x - self.tip.winfo_width() // 2}+{y}")
        except tk.TclError:
            self.tip = None

    def _hide(self, _event=None):
        self._cancel()
        if self.tip is not None:
            try:
                self.tip.destroy()
            except tk.TclError:
                pass
            self.tip = None

def create_app_files(user_email, username):
    """Login par zaroori files aur folder aik saath banata ha."""

    def settings_file():
        settings.save_settings(user_email, settings.load_settings(user_email))

    def invite_file():
        changes = {}
        if not app_invite.load_config().get("script_url"):
            try:
                with open(style.resource_path("default_config.json"),
                          encoding="utf-8-sig") as f:
                    changes["script_url"] = json.load(f).get("script_url")
            except (OSError, ValueError) as e:
                print("[SETUP] default_config.json:", e)
        app_invite.save_config(**changes)

    def received_folder():
        cfg = settings.load_settings(user_email)
        os.makedirs(filestore.base_folder(cfg, username), exist_ok=True)

    for step in (settings_file, invite_file, received_folder):
        try:
            step()
        except Exception as e:
            print(f"[SETUP] {step.__name__}: {e}")

def home_page(user_email):

    user_settings = settings.load_settings(user_email)

    state = {
        "theme_mode": user_settings.get("theme", "Auto"),
        "inactive_on_minimize": bool(user_settings.get("inactive_on_minimize", 1)),
        "inactive_minutes": int(user_settings.get("inactive_minutes", 5) or 5),
        "hide_offline_users": bool(user_settings.get("hide_offline_users", 0)),
        "hide_away_users": bool(user_settings.get("hide_away_users", 0)),
        # Set from the tray menu: None = automatic (Available), or
        # "Busy" / "Away" = kept until the user picks another one
        "manual_status": None,
        # ---- Messaging tab settings ----
        "message_mode": user_settings.get("message_mode", "conversation"),
        "display_recent_messages": bool(
            user_settings.get("display_recent_messages", 1)
        ),
        "hide_date_in_timestamp": bool(user_settings.get("hide_date_in_timestamp", 1)),
        "incoming_behavior": user_settings.get("incoming_behavior", "foreground"),
        "keep_focus": bool(user_settings.get("keep_focus", 0)),
        "spell_check": bool(user_settings.get("spell_check", 1)),
        "font_size": user_settings.get("font_size", "Large"),
        "enter_to_send": bool(user_settings.get("enter_to_send", 1)),
        "quick_messages": settings.get_quick_messages(user_settings),
        # ---- Sound Events tab ----
        "sound_enabled": bool(user_settings.get("sound_enabled", 1)),
        "sound_incoming_message": bool(user_settings.get("sound_incoming_message", 1)),
        "sound_broadcast": bool(user_settings.get("sound_broadcast", 1)),
        "sound_when": user_settings.get("sound_when", "background"),
        "sound_tune": user_settings.get("sound_tune", "Classic Bell"),
        "repeat_sound": bool(user_settings.get("repeat_sound", 0)),
        "repeat_seconds": int(user_settings.get("repeat_seconds", 5) or 5),
        "sound_user_online": bool(user_settings.get("sound_user_online", 0)),
        "sound_incoming_file": bool(user_settings.get("sound_incoming_file", 1)),
        "sound_incoming_call": bool(user_settings.get("sound_incoming_call", 1)),
    }

    style.set_theme(state["theme_mode"])
    style.save_preference(state["theme_mode"])

    win = tk.Tk()
    icons.clear()
    win.title("Nexo Lan Messenger")
    win.configure(bg=style.BG)
    style.set_app_icon(win)
    style.center_window(win)
    style.setup_ttk(win)

    create_chat_table()
    sharedfiles.init(DB_NAME)
    groupchat.init(DB_NAME)
    customgroups.init(DB_NAME)
    msgdelete.init(DB_NAME)

    conn = sqlite3.connect(DB_NAME)
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT firstname, lastname
            FROM register
            WHERE email = ?
            """,
            (user_email,),
        )
        logged_in_user = cursor.fetchone()
        cursor.close()  # a half-read SELECT would keep the database locked
    finally:
        conn.close()

    if logged_in_user:
        local_username = " ".join(part for part in logged_in_user if part).strip()
    else:
        local_username = user_email

    print("[HOME] Logged in user:", local_username)
    create_app_files(user_email, local_username)

    # Diagnostic: shows exactly which database file the app is reading
    try:
        _c = sqlite3.connect(DB_NAME, timeout=30)
        _n = _c.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        _c.close()
        print(f"[DATABASE] File in use: {os.path.abspath(DB_NAME)}")
        print(f"[DATABASE] Messages stored in it: {_n}")
    except sqlite3.Error as e:
        print("[DATABASE] Diagnostic error:", e)

    try:
        registered_usernames = get_registered_usernames()
    except sqlite3.Error as e:
        print("[DATABASE] Could not load registered users:", e)
        registered_usernames = []

    registered_usernames = [
        name for name in registered_usernames if name != local_username
    ]

    known_users = {}
    unread = {}  # username -> number of unread messages
    expanded_groups = set()  # jin groups ki member list khuli hai

    active_chat = {
        "username": None,
        "conversation": None,
        "input": None,
    }

    last_activity = time.monotonic()
    minimized_since = None
    status_after_id = None
    theme_after_id = None
    tray_icon = None
    message_service = None
    PANEL_FONT = style.ui_font(11)
    PANEL_FONT_BOLD = PANEL_FONT

    top_menu_frame = tk.Frame(win, bg=style.CARD)
    top_menu_frame.pack(fill="x")

    tk.Frame(win, bg=style.BORDER, height=1).pack(fill="x")

    main_frame = tk.Frame(win, bg=style.BG)
    main_frame.pack(fill="both", expand=True, pady=4)

    content_frame = tk.Frame(main_frame, bg=style.BG)
    content_frame.pack(side="right", fill="both", expand=True)

    tk.Label(
        content_frame,
        text="Select a user to start a conversation",
        font=style.ui_font(12),
        bg=style.BG,
        fg=style.MUTED,
    ).pack(expand=True)

    users_frame = tk.Frame(main_frame, bg=style.CARD, width=220)
    users_frame.pack(side="left", fill="y", before=content_frame)
    users_frame.pack_propagate(False)

    online_users_frame = tk.Frame(users_frame, bg=style.CARD)
    online_users_frame.pack(fill="both", expand=True)

    INACTIVE_TIMEOUT = 10 * 60

    STATUS_COLORS = {
        "Online": style.STATUS_ONLINE,
        "Busy": style.RED,
        "Inactive": style.STATUS_INACTIVE,
        "Offline": style.STATUS_OFFLINE,
    }

    # ------------------------------------------------------------------
    # Messaging-settings helpers
    # ------------------------------------------------------------------
    def font_px():
        return settings.FONT_SIZES.get(state["font_size"], 13)

    def local_time(ts=None):
        """Local date/time of a message (None = now)."""
        if ts is None:
            return datetime.now()
        try:
            # SQLite CURRENT_TIMESTAMP is stored in UTC
            return (
                datetime.strptime(str(ts)[:19], "%Y-%m-%d %H:%M:%S")
                .replace(tzinfo=timezone.utc)
                .astimezone()
            )
        except ValueError:
            return datetime.now()

    def format_timestamp(ts=None):
        """Time stamp text. Respects 'Do not show date in time stamp'."""
        fmt = "%I:%M %p" if state["hide_date_in_timestamp"] else "%d-%m-%Y %I:%M %p"
        return local_time(ts).strftime(fmt)

    def apply_chat_fonts():
        """Applies the chosen Font Size to the open chat (live)."""
        size = font_px()
        try:
            conv = active_chat["conversation"]
            if conv is not None and conv.winfo_exists():
                conv.set_font(size)
            box = active_chat["input"]
            if box is not None and box.winfo_exists():
                box.config(font=(style.FONT, size))
        except tk.TclError:
            pass

    def append_message(sender, message, ts=None):
        conv = active_chat["conversation"]
        try:
            if conv is None or not conv.winfo_exists():
                return
        except tk.TclError:
            return

        is_me = sender == local_username

        # A file message keeps "Open" / "Show folder" links for good
        actions = None
        path = file_message_path(message)
        if path:
            actions = [
                ("Open file", lambda p=path: open_saved_file(p)),
                (
                    "Show folder",
                    lambda p=path: filestore.open_folder(os.path.dirname(p)),
                ),
            ]

        conv.add_message(
            message,
            format_timestamp(ts),
            is_me,
            day=local_time(ts).date(),
            actions=actions,
        )

    def open_saved_file(path):
        if not os.path.exists(path):
            messagebox.showinfo(
                "File not found",
                f"This file is no longer there:\n{path}\n\n"
                "It was moved or deleted after it was saved.",
                parent=win,
            )
            return
        filestore.open_file(path)

    def check_spelling(event=None):
        """Red underline for misspelled words (needs pyspellchecker)."""
        box = active_chat["input"]
        try:
            if box is None or not box.winfo_exists():
                return
            box.tag_remove("misspelled", "1.0", "end")
            if not state["spell_check"] or _SPELL is None:
                return
            text = box.get("1.0", "end-1c")
            for m in WORD_RE.finditer(text):
                if m.end() == len(text):  # word still being typed
                    continue
                word = m.group().strip("'").lower()
                if len(word) > 2 and word in _SPELL.unknown([word]):
                    box.tag_add("misspelled", f"1.0+{m.start()}c", f"1.0+{m.end()}c")
        except tk.TclError:
            pass

    def bring_to_front():
        try:
            if win.state() == "withdrawn":
                stop_tray()
            win.deiconify()
            win.lift()
            win.attributes("-topmost", True)
            win.after(300, lambda: win.attributes("-topmost", False))
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # Sound events (Settings -> Sound Events)
    # ------------------------------------------------------------------
    repeat_jobs = {}  # sender -> pending "repeat sound" timer
    app_started = time.monotonic()

    SOUND_KEYS = {
        "message": "sound_incoming_message",
        "broadcast": "sound_broadcast",
        "online": "sound_user_online",
        "file": "sound_incoming_file",
        "call": "sound_incoming_call",
    }

    def play_event_sound(kind):
        """Plays the sound of one event, only if 'Play sounds on' and that
        event are both enabled.  kind: message, broadcast, online, file, call
        (file / call / broadcast are ready for when those features exist)."""
        if not state["sound_enabled"] or not state.get(SOUND_KEYS[kind]):
            return

        try:
            if kind in ("message", "broadcast"):
                # the notification tune chosen in Settings -> Sound Events
                if not settings.play_tune(state["sound_tune"]):
                    win.bell()
            elif winsound is not None:
                tones = {
                    "message": winsound.MB_ICONASTERISK,
                    "broadcast": winsound.MB_ICONQUESTION,
                    "online": winsound.MB_OK,
                    "file": winsound.MB_ICONEXCLAMATION,
                    "call": winsound.MB_ICONHAND,
                }
                winsound.MessageBeep(tones[kind])
            else:
                win.bell()
        except Exception as e:
            print("[SOUND] Could not play sound:", e)

    def conversation_active(sender):
        """True when the user is looking at the chat with this sender."""
        try:
            return (
                state["message_mode"] != "single"
                and win.state() in ("normal", "zoomed")
                and win.focus_displayof() is not None
                and active_chat["username"] == sender
            )
        except tk.TclError:
            return False

    def stop_repeat(sender):
        job = repeat_jobs.pop(sender, None)

        if job is not None:
            try:
                win.after_cancel(job)
            except tk.TclError:
                pass

    def start_repeat(sender):
        """Repeat the sound every N seconds until the chat is active."""
        stop_repeat(sender)
        delay = max(1, int(state["repeat_seconds"])) * 1000

        def tick():
            repeat_jobs.pop(sender, None)

            try:
                if not win.winfo_exists():
                    return
            except tk.TclError:
                return

            if (
                conversation_active(sender)
                or not state["sound_enabled"]
                or not state["repeat_sound"]
            ):
                return

            play_event_sound("message")
            repeat_jobs[sender] = win.after(delay, tick)

        repeat_jobs[sender] = win.after(delay, tick)

    def incoming_sound(sender, was_active):
        """Sound for a new chat message (rules from Sound Events tab)."""
        if not state["sound_enabled"] or not state["sound_incoming_message"]:
            return

        # "only when conversation window stays in background"
        if state["sound_when"] == "background" and was_active:
            return

        play_event_sound("message")

        if state["repeat_sound"] and not was_active:
            start_repeat(sender)

    def incoming_file_sound(sender, was_active):
        """Sound for a received file (Sound Events -> Incoming file)."""
        if state["sound_when"] == "background" and was_active:
            return

        play_event_sound("file")

    def open_user_chat(peer_username):
        active_chat["username"] = peer_username
        stop_repeat(peer_username)
        unread.pop(peer_username, None)
        render_users()

        for widget in content_frame.winfo_children():
            widget.destroy()

        chat_header = tk.Frame(content_frame, bg=style.CARD)
        chat_header.pack(fill="x")
        tk.Frame(content_frame, bg=style.BORDER, height=1).pack(fill="x")

        tk.Label(
            chat_header,
            text=f"💬  {peer_username}",
            font=style.HEADING_FONT,
            bg=style.CARD,
            fg=style.WHITE,
        ).pack(side="left", padx=15, pady=15)

        conversation = ChatView(content_frame, font_px())
        conversation.pack(fill="both", expand=True, padx=10, pady=(10, 4))

        active_chat["conversation"] = conversation

        # Every saved message between the two users is always shown.
        # Nothing is ever removed from the chat.
        try:
            history = get_chat_history(local_username, peer_username)
            apply_chat_fonts()

            for sender, message, timestamp in history:
                append_message(sender, message, timestamp)

            print(
                f"[CHAT] Loaded {len(history)} saved message(s) "
                f"with {peer_username}"
            )
        except sqlite3.Error as e:
            print("[DATABASE] History error:", e)

        bottom_frame = tk.Frame(content_frame, bg=style.CARD)
        bottom_frame.pack(
            side="bottom", fill="x", padx=10, pady=10, before=conversation
        )

        message_input = tk.Text(
            bottom_frame,
            font=(style.FONT, font_px()),
            width=1,
            height=3,
            wrap="word",
            bg=style.INPUT_BG,
            fg=style.BLACK,
            insertbackground=style.BLACK,
            relief="flat",
            padx=10,
            pady=8,
            highlightthickness=1,
            highlightbackground=style.BORDER,
            highlightcolor=style.ACCENT,
        )
        message_input.pack(side="left", fill="x", expand=True, padx=8, pady=8)
        message_input.tag_config("misspelled", foreground=style.RED, underline=True)

        active_chat["input"] = message_input
        apply_chat_fonts()

        def send_message(text=None):
            from_box = text is None
            message = (message_input.get("1.0", "end-1c") if from_box else text).strip()

            if not message:
                return

            receiver = active_chat["username"]

            if not receiver:
                return

            if message_service is None:
                messagebox.showerror(
                    "Chat Error", "Message service is not running.", parent=win
                )
                return

            success = message_service.send(receiver, message)

            if not success:
                messagebox.showerror(
                    "Message Not Sent",
                    "Could not send the message.\n\n"
                    "Please check that the other computer is online "
                    "and connected to the same LAN.",
                    parent=win,
                )
                return

            try:
                save_message(local_username, receiver, message, success)
            except sqlite3.Error as e:
                messagebox.showerror("Database Error", str(e), parent=win)
                return

            append_message(local_username, message)

            if from_box:
                message_input.delete("1.0", "end")
                check_spelling()

        style.make_button(bottom_frame, "Send", send_message, kind="primary").pack(
            side="right", padx=8, pady=8
        )

        # ---- Quick Messages (one click = send) ----
        quick_btn = tk.Menubutton(
            bottom_frame,
            text="⚡ Quick",
            font=style.ui_font(10, True),
            bg=style.CARD,
            fg=style.WHITE,
            activebackground=style.CARD,
            activeforeground=style.ACCENT,
            relief="flat",
            cursor="hand2",
        )

        def fill_quick_menu():
            quick_menu.delete(0, "end")
            items = state["quick_messages"]
            if not items:
                quick_menu.add_command(label="(no quick messages)", state="disabled")
            for item in items:
                quick_menu.add_command(
                    label=item, command=lambda t=item: send_message(t)
                )

        quick_menu = tk.Menu(quick_btn, tearoff=0, postcommand=fill_quick_menu)
        quick_btn.config(menu=quick_menu)
        quick_btn.pack(side="right", padx=4)

        attach_btn = tk.Button(
            bottom_frame,
            text="📎 Attach",
            font=style.ui_font(10, True),
            bg=style.CARD,
            fg=style.WHITE,
            activebackground=style.CARD,
            activeforeground=style.ACCENT,
            relief="flat",
            bd=0,
            cursor="hand2",
            command=attach_files,
        )
        attach_btn.pack(side="right", padx=4)
        style.hover_text(attach_btn)

        # ---- Enter key behaviour ("Press Enter to send messages") ----
        def handle_enter(event):
            shift = bool(event.state & 0x1)
            ctrl = bool(event.state & 0x4)

            if state["enter_to_send"]:
                if shift:
                    return None  # Shift+Enter = new line
                send_message()
                return "break"

            if ctrl:  # Enter off: Ctrl+Enter sends
                send_message()
                return "break"
            return None  # plain Enter = new line

        message_input.bind("<Return>", handle_enter)
        message_input.bind("<KeyRelease>", check_spelling)
        message_input.focus_set()

    def find_peer(username):
        users = discovery.get_users()

        for user in users:
            if user.get("username") == username:
                if user.get("status") == "Offline":
                    continue

                ip = user.get("ip")
                port = user.get("port", CHAT_PORT)

                if ip and port:
                    return ip, int(port)

        return None

    # ------------------------------------------------------------------
    # Incoming messages
    # ------------------------------------------------------------------
    def show_single_popup(sender, message):
        """Single message mode: every message gets its own small window."""
        pop = tk.Toplevel(win)
        pop.title(f"Message from {sender}")
        pop.configure(bg=style.BG)
        style.center_window(pop, 400, 240)

        tk.Label(
            pop, text=sender, font=style.ui_font(13, True), bg=style.BG, fg=style.ACCENT
        ).pack(anchor="w", padx=15, pady=(12, 0))
        tk.Label(pop, text=format_timestamp(), bg=style.BG, fg=style.MUTED).pack(
            anchor="w", padx=15
        )
        tk.Label(
            pop,
            text=message,
            wraplength=360,
            justify="left",
            font=(style.FONT, font_px()),
            bg=style.BG,
            fg=style.WHITE,
        ).pack(anchor="w", padx=15, pady=10)

        def close():
            stop_repeat(sender)
            pop.destroy()

        pop.protocol("WM_DELETE_WINDOW", close)

        def reply():
            pop.destroy()
            bring_to_front()
            open_user_chat(sender)

        btns = tk.Frame(pop, bg=style.BG)
        btns.pack(side="bottom", fill="x", padx=15, pady=12)
        style.make_button(btns, "Reply", reply, kind="primary", width=10).pack(
            side="right", padx=5
        )
        style.make_button(btns, "Close", close, kind="secondary", width=10).pack(
            side="right", padx=5
        )

        # "Minimize incoming messages to taskbar" / "foreground"
        if state["incoming_behavior"] == "taskbar":
            pop.iconify()
        else:
            pop.lift()
            pop.attributes("-topmost", True)
            pop.after(300, lambda: pop.attributes("-topmost", False))
            if state["keep_focus"]:
                pop.focus_force()

    def notify_incoming(sender):
        """Conversation mode: foreground / taskbar behaviour."""
        if state["incoming_behavior"] == "foreground":
            bring_to_front()

            if active_chat["username"] is None:
                open_user_chat(sender)

            if state["keep_focus"]:
                win.focus_force()
                box = active_chat["input"]
                if box is not None and active_chat["username"] == sender:
                    box.focus_set()
        else:
            # Taskbar: do not steal the screen. If the app is hidden in the
            # tray, show it minimized in the taskbar instead.
            try:
                if win.state() == "withdrawn":
                    stop_tray()
                    win.iconify()
            except tk.TclError:
                pass

    # ------------------------------------------------------------------
    # File transfer (Settings -> File Transfer decides what happens)
    # ------------------------------------------------------------------
    def run_in_main(fn, timeout=10):
        """Runs fn() in the window thread and returns its result (for
        use from the network threads)."""
        box = {}
        finished = threading.Event()

        def runner():
            try:
                box["value"] = fn()
            except Exception as e:
                print("[UI] Error:", e)
            finally:
                finished.set()

        try:
            win.after(0, runner)
        except (tk.TclError, RuntimeError):
            return None

        finished.wait(timeout)
        return box.get("value")

    def ask_file_permission(sender, name, size):
        """'Ask for permission first': True = accept.  Called from the
        network thread, waits for the user (no answer in 2 min = decline)."""
        answered = threading.Event()
        result = {"ok": False}
        box = {}

        def finish(ok):
            if answered.is_set():
                return
            result["ok"] = ok
            answered.set()
            try:
                box["pop"].destroy()
            except (KeyError, tk.TclError):
                pass

        def build():
            if win.state() == "withdrawn":
                stop_tray()
                win.deiconify()

            pop = tk.Toplevel(win)
            box["pop"] = pop
            pop.title("Incoming file")
            pop.configure(bg=style.BG)
            style.center_window(pop, 420, 210)

            tk.Label(
                pop,
                text=f"{sender} wants to send you a file",
                font=style.ui_font(12, True),
                bg=style.BG,
                fg=style.WHITE,
            ).pack(anchor="w", padx=18, pady=(16, 6))
            tk.Label(
                pop,
                text=name,
                font=style.ui_font(11),
                bg=style.BG,
                fg=style.ACCENT,
                wraplength=380,
                justify="left",
            ).pack(anchor="w", padx=18)
            tk.Label(
                pop, text=filetransfer.human_size(size), bg=style.BG, fg=style.MUTED
            ).pack(anchor="w", padx=18, pady=(2, 0))

            buttons = tk.Frame(pop, bg=style.BG)
            buttons.pack(side="bottom", fill="x", padx=18, pady=14)
            style.make_button(
                buttons, "Decline", lambda: finish(False), kind="secondary", width=10
            ).pack(side="right", padx=4)
            style.make_button(
                buttons, "Accept", lambda: finish(True), kind="primary", width=10
            ).pack(side="right", padx=4)

            pop.protocol("WM_DELETE_WINDOW", lambda: finish(False))
            pop.after(filetransfer.ASK_TIMEOUT * 1000, lambda: finish(False))
            pop.lift()
            pop.attributes("-topmost", True)
            pop.after(300, lambda: pop.attributes("-topmost", False))

        run_in_main(build)
        answered.wait(filetransfer.ASK_TIMEOUT + 5)
        finish(False)  # no answer = decline
        return result["ok"]

    def handle_incoming_file(conn, header, leftover):
        """Called by MessageService when another user sends us a file."""
        cfg = settings.load_settings(user_email)
        stamp = datetime.now()

        def decide(sender, name, size):
            if not filestore.wants_permission(cfg):
                return True
            return ask_file_permission(sender, name, size)

        def resolve(sender, name, create):
            return filestore.resolve(
                cfg, local_username, sender, name, stamp=stamp, create=create
            )

        def begin(sender, name, size):
            return run_in_main(
                lambda: TransferWindow(win, f"Receiving from {sender}", name, size)
            )

        saved = filetransfer.receive_file(
            conn, header, leftover, decide, resolve, begin
        )

        if not saved:
            return

        print(
            f"[FILE] Received {saved['name']} from {saved['sender']} "
            f"-> {saved['path']}"
        )

        text = (
            f"📎 {saved['name']} ({filetransfer.human_size(saved['size'])})"
            f"\nSaved to: {os.path.dirname(saved['path'])}"
        )
        group_msg = groupfiles.incoming_message(local_username, saved, text)
        if group_msg is None:
            on_incoming_message(saved["sender"], text, saved["id"] or None,
                                kind="file")
        elif group_msg["type"] == "group_msg":
            on_group_event(group_msg)
        else:
            on_cgroup_event(group_msg)

        if filestore.is_image(saved["name"]) and filestore.wants_preview(cfg):
            try:
                win.after(
                    0, lambda: show_image_preview(win, saved["sender"], saved["path"])
                )
            except (tk.TclError, RuntimeError):
                pass

    def send_files_worker(receiver, paths):
        problems = []

        for path in paths:
            name = os.path.basename(path)

            try:
                size = os.path.getsize(path)
            except OSError as e:
                problems.append(f"{name}: cannot read the file ({e})")
                continue

            tracker = run_in_main(
                lambda: TransferWindow(win, f"Sending to {receiver}", name, size)
            )
            status, detail, uid = message_service.send_file(receiver, path, tracker)
            if tracker is not None:
                tracker.close()

            if status == "sent":
                text = (
                    f"📎 {name} ({filetransfer.human_size(size)})"
                    f"\nSent from: {os.path.dirname(os.path.abspath(path))}"
                )
                try:
                    save_message(local_username, receiver, text, uid)
                except sqlite3.Error as e:
                    print("[DATABASE] File message save error:", e)

                def show(r=receiver, t=text):
                    if active_chat["username"] == r:
                        append_message(local_username, t)

                try:
                    win.after(0, show)
                except (tk.TclError, RuntimeError):
                    return
                continue

            if status == "cancelled":
                problems.append(f"{name}: cancelled")
                break

            reasons = {
                "declined": f"{receiver} declined the file.",
                "skipped": f"{receiver} already has a file with this name "
                "(their setting skips existing files).",
            }
            problems.append(f"{name}: {reasons.get(status, detail)}")

        if problems:
            try:
                win.after(
                    0,
                    lambda: messagebox.showwarning(
                        "File Transfer", "\n".join(problems), parent=win
                    ),
                )
            except (tk.TclError, RuntimeError):
                pass

    def attach_files():
        receiver = active_chat["username"]

        if not receiver:
            return

        if message_service is None:
            messagebox.showerror(
                "File Transfer", "Message service is not running.", parent=win
            )
            return

        if not find_peer(receiver):
            messagebox.showwarning(
                "File Transfer",
                f"{receiver} is offline.\n\nFiles can only be sent to users "
                "who are online on the same LAN.",
                parent=win,
            )
            return

        paths = filedialog.askopenfilenames(
            parent=win, title=f"Send files to {receiver}"
        )

        if not paths:
            return

        names = "\n".join(os.path.basename(p) for p in paths[:10])
        if len(paths) > 10:
            names += f"\n... and {len(paths) - 10} more"

        if messagebox.askyesno(
            "Confirm Send",
            f"Send {len(paths)} file(s) to {receiver}?\n\n{names}",
            parent=win,
        ):
            threading.Thread(
                target=send_files_worker, args=(receiver, list(paths)), daemon=True
            ).start()

    def on_incoming_message(sender, message, uid=None, kind="message"):
        play_sound = incoming_file_sound if kind == "file" else incoming_sound
        print(f"[HOME] Incoming message from {sender}: {message}")

        try:
            if msgdelete.is_deleted(local_username, sender, uid):
                return
            save_message(sender, local_username, message, uid)
        except sqlite3.Error as e:
            print("[DATABASE] Incoming save error:", e)
            return

        def handle():
            try:
                if not win.winfo_exists():
                    return

                was_active = conversation_active(sender)

                if state["message_mode"] == "single":
                    show_single_popup(sender, message)
                    play_sound(sender, was_active)
                    return

                if active_chat["username"] == sender:
                    append_message(sender, message)
                else:
                    unread[sender] = unread.get(sender, 0) + 1
                    render_users()

                notify_incoming(sender)
                play_sound(sender, was_active)

            except tk.TclError as e:
                print("[UI] Incoming message UI error:", e)

        try:
            win.after(0, handle)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # General Group
    # ------------------------------------------------------------------
    def on_group_event(msg):
        """Network thread: a group message or a membership update arrived."""
        try:
            result = groupchat.handle_incoming(local_username, msg)
        except sqlite3.Error as e:
            print("[GROUP] Database error:", e)
            return

        if not result:
            return

        def handle():
            try:
                if not win.winfo_exists():
                    return

                group_win = groupchat.window_open()

                if result["kind"] == "removed":
                    if group_win:
                        group_win.close()
                    messagebox.showinfo(
                        "Group", "You were removed from the General Group.", parent=win
                    )
                    return

                if result["kind"] == "sync":
                    if group_win:
                        group_win.on_members_changed()
                    return

                was_active = False
                if group_win:
                    group_win.on_message(result["sender"], result["text"])
                    was_active = group_win.is_active()

                if not was_active:
                    key = groupchat.UNREAD_KEY
                    unread[key] = unread.get(key, 0) + 1
                    render_users()

                if not (state["sound_when"] == "background" and was_active):
                    play_event_sound("message")

            except tk.TclError as e:
                print("[GROUP] UI error:", e)

        try:
            win.after(0, handle)
        except tk.TclError:
            pass

    def open_group_chat():
        unread.pop(groupchat.UNREAD_KEY, None)
        render_users()
        gw = groupchat.open_group_window(
            win,
            local_username,
            discovery,
            lambda name, obj: (
                message_service.send_json(name, obj) if message_service else False
            ),
            ChatView,
            font_px(),
        )
        if gw is not None:
            apply_group_theme(gw.top, "general")

    def send_to_peer(name, obj):
        return message_service.send_json(name, obj) if message_service else False

    def on_cgroup_event(msg):
        """Network thread: a custom group message / group update arrived."""
        if group_invite.handle(msg):
            return
        try:
            result = customgroups.handle_incoming(local_username, msg)
        except sqlite3.Error as e:
            print("[CGROUP] Database error:", e)
            return

        if not result:
            return

        def handle():
            try:
                if not win.winfo_exists():
                    return

                if result["kind"] == "removed":
                    group_win = customgroups.get_window(result["gid"])
                    if group_win:
                        group_win.close()
                    unread.pop("cg:" + result["gid"], None)
                    render_users()
                    messagebox.showinfo(
                        "Group",
                        f"You are no longer in the group '{result['name']}'.",
                        parent=win,
                    )
                    return

                if result["kind"] == "sync":
                    render_users()
                    return

                group_win = customgroups.get_window(result["gid"])
                was_active = False
                if group_win:
                    group_win.on_message(result["sender"], result["text"])
                    was_active = group_win.is_active()

                if not was_active:
                    key = "cg:" + result["gid"]
                    unread[key] = unread.get(key, 0) + 1

                render_users()

                if not (state["sound_when"] == "background" and was_active):
                    play_event_sound("message")

            except tk.TclError as e:
                print("[CGROUP] UI error:", e)

        try:
            win.after(0, handle)
        except tk.TclError:
            pass

    def open_custom_group(gid):
        unread.pop("cg:" + gid, None)
        render_users()
        w = customgroups.open_group_window(
            win, local_username, gid, send_to_peer, ChatView, font_px(), render_users
        )
        if w:
            apply_group_theme(w.top, gid)

    def create_group_clicked():
        chosen = {"invite": None}  # (email, username)
        before = set(win.winfo_children())

        def find_cancel(widget):
            for child in widget.winfo_children():
                try:
                    if str(child.cget("text")).strip().lower() == "cancel":
                        return child
                except tk.TclError:
                    pass
                found = find_cancel(child)
                if found:
                    return found
            return None

        def add_link():
            """Cancel / Create Group ke upar 'Invite by email' link."""
            for dlg in win.winfo_children():
                if dlg in before or not isinstance(dlg, tk.Toplevel):
                    continue
                cancel = find_cancel(dlg)
                if cancel is None:
                    print("[INVITE] Cancel button nahi mila")
                    return

                row = cancel if cancel.master is dlg else cancel.master
                while row.master is not dlg:
                    row = row.master

                link = tk.Label(
                    dlg, text="✉  Invite by email", bg=style.BG,
                    fg=style.ACCENT, cursor="hand2",
                    font=(style.FONT, 11, "bold"),
                )

                def pick(_event, d=dlg, lbl=link):
                    result = group_invite.ask_email(d)  # OK / Cancel wali window
                    if not result:  # Cancel
                        try:
                            d.grab_set()
                        except tk.TclError:
                            pass
                        return

                    chosen["invite"] = result
                    lbl.config(text=f"✉  Invite: {result[0]}")

                    def find_create(widget):
                        for child in widget.winfo_children():
                            try:
                                text = str(child.cget("text")).lower()
                            except tk.TclError:
                                text = ""
                            if "create" in text and hasattr(child, "invoke"):
                                return child
                            found = find_create(child)
                            if found:
                                return found
                        return None

                    button = find_create(d)
                    if button is None:
                        print("[INVITE] Create button nahi mila")
                        return
                    try:
                        d.grab_set()
                    except tk.TclError:
                        pass
                    button.invoke()  # group banega, phir invite send hogi

                link.bind("<Button-1>", pick)

                if row.winfo_manager() == "grid":
                    at = int(row.grid_info()["row"])
                    for w in dlg.grid_slaves():
                        r = int(w.grid_info()["row"])
                        if r >= at:
                            w.grid_configure(row=r + 1)
                    link.grid(row=at, column=0, columnspan=10,
                              sticky="w", padx=20, pady=6)
                elif row.pack_info()["side"] == "bottom":
                    link.pack(side="bottom", anchor="w", padx=20, pady=6,
                              after=row)
                else:
                    link.pack(anchor="w", padx=20, pady=6, before=row)

                dlg.update_idletasks()
                dlg.geometry(f"{dlg.winfo_width()}x{dlg.winfo_height() + 45}")
                return

        def created(gid):
            open_custom_group(gid)
            if chosen["invite"]:
                win.after(300, lambda: group_invite.send_invite(
                    win, gid, chosen["invite"]))

        win.after(100, add_link)
        customgroups.open_create_dialog(
            win,
            local_username,
            lambda: list(known_users.keys()),
            send_to_peer,
            created,
            allow_empty=lambda: chosen["invite"] is not None,
        )

        # ---------- member nicknames (sirf is PC par) ----------

    def nick_init():
        c = sqlite3.connect(DB_NAME, timeout=30)
        try:
            c.execute("""CREATE TABLE IF NOT EXISTS group_nicknames (
                         gid TEXT, member TEXT, nick TEXT,
                         PRIMARY KEY (gid, member))""")
            c.commit()
        finally:
            c.close()

    def get_nick(gid, member):
        try:
            c = sqlite3.connect(DB_NAME, timeout=30)
            row = c.execute(
                "SELECT nick FROM group_nicknames WHERE gid=? AND member=?",
                (gid, member),
            ).fetchone()
            c.close()
            return row[0] if row else member
        except sqlite3.Error:
            return member

    def set_nick(gid, member, nick):
        c = sqlite3.connect(DB_NAME, timeout=30)
        try:
            c.execute(
                "INSERT OR REPLACE INTO group_nicknames VALUES (?,?,?)",
                (gid, member, nick),
            )
            c.commit()
        finally:
            c.close()

    nick_init()

    def rename_member(gid, member):
        new = simpledialog.askstring(
            "Edit name",
            f"New name for {member}:",
            initialvalue=get_nick(gid, member),
            parent=win,
        )
        if new and new.strip():
            set_nick(gid, member, new.strip())
            render_users()

    def group_members(gid):
        group = customgroups.get_group(gid)  # (name, creator, members)
        if not group:
            return []
        return [m for m in group[2] if m != local_username]

    def remove_member(gid, member):
        group = customgroups.get_group(gid)
        if not group or group[1] != local_username:
            messagebox.showinfo(
                "Group",
                "Sirf group ka creator members remove kar sakta hai.",
                parent=win,
            )
            return
        if not messagebox.askyesno(
            "Remove member", f"Remove {member} from this group?", parent=win
        ):
            return
        customgroups.remove_members(send_to_peer, local_username, gid, [member])
        render_users()

    def member_menu(event, gid, member):
        group = customgroups.get_group(gid)
        is_creator = bool(group) and group[1] == local_username

        menu = tk.Menu(win, tearoff=0)
        menu.add_command(label="💬  Message", command=lambda: open_user_chat(member))
        menu.add_command(
            label="✏  Edit name", command=lambda: rename_member(gid, member)
        )
        if is_creator:
            menu.add_separator()
            menu.add_command(
                label="🗑  Remove from group", command=lambda: remove_member(gid, member)
            )
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def toggle_group(gid):
        if gid in expanded_groups:
            expanded_groups.discard(gid)
        else:
            expanded_groups.add(gid)
        render_users()

    # ---------- per-group settings (icon + theme colour, sirf is PC par) ----------
    GROUP_ICONS = ["g_team", "g_briefcase", "g_target", "g_chat",
        "g_bulb", "g_book", "g_shield", "g_star",
        "g_building", "g_globe", "g_bolt", "g_flag"]
    GROUP_COLORS = {
        "Indigo": "#4F46E5", "Blue": "#2563EB", "Sky": "#0284C7",
        "Teal": "#0F766E", "Emerald": "#059669", "Amber": "#B45309",
        "Rose": "#BE123C", "Violet": "#7C3AED", "Slate": "#475569",
        "Plum": "#86198F",
    }

    def make_group_icon(parent, icon, color, bg=None, size=20):
        bg = bg or style.CARD
        key = icon if str(icon).startswith("g_") else "g_team"
        pic = icons.get(key, size, color)
        lbl = tk.Label(parent, image=pic, bg=bg, cursor="hand2")
        lbl.image = pic
        return lbl

    def gs_init():
        c = sqlite3.connect(DB_NAME, timeout=30)
        try:
            c.execute("""CREATE TABLE IF NOT EXISTS group_settings (
                         gid TEXT PRIMARY KEY, icon TEXT, color TEXT)""")
            c.commit()
        finally:
            c.close()

    def get_group_style(gid):
        """(icon, color). color None = default theme accent."""
        try:
            c = sqlite3.connect(DB_NAME, timeout=30)
            row = c.execute(
                "SELECT icon, color FROM group_settings " "WHERE gid=?", (gid,)
            ).fetchone()
            c.close()
            if row:
                return (row[0] or "g_team"), row[1]
        except sqlite3.Error:
            pass
        return "g_team", None

    def set_group_style(gid, icon, color):
        c = sqlite3.connect(DB_NAME, timeout=30)
        try:
            c.execute(
                "INSERT OR REPLACE INTO group_settings VALUES (?,?,?)",
                (gid, icon, color),
            )
            c.commit()
        finally:
            c.close()

    gs_init()

    _UNSET = object()
    DEFAULT_PAL = lambda: (style.BG, style.CARD, style.ACCENT)

    def group_palette(color):
        if color:
            return (
                blend(style.BG, color, 0.14),
                blend(style.CARD, color, 0.22),
                color,
            )
        return DEFAULT_PAL()

    def recolor_tree(widget, mapping, new):
        """Widget aur uske bachon ka rang badalta hai (dusri Toplevel ko chhor kar)."""
        for opt in ("bg", "activebackground", "highlightbackground"):
            try:
                cur = str(widget.cget(opt)).lower()
            except tk.TclError:
                continue
            if cur in mapping:
                try:
                    widget.configure(**{opt: mapping[cur]})
                except tk.TclError:
                    pass
        if isinstance(widget, ChatView):
            widget.pal = new
        for child in widget.winfo_children():
            if isinstance(child, tk.Toplevel):
                continue
            recolor_tree(child, mapping, new)

    def theme_window(w, new):
        old = getattr(w, "_pal", None) or DEFAULT_PAL()
        if tuple(old) != tuple(new):
            mapping = {
                o.lower(): n for o, n in zip(old, new) if o.lower() != n.lower()
            }
            recolor_tree(w, mapping, new)
        w._pal = new
    def sweep(top):
        """Group window ke andar khuli har dialog ko theme + icon do."""
        def walk(widget):
            for child in widget.winfo_children():
                if isinstance(child, tk.Toplevel):
                    theme_window(child, top._target)
                    apply_group_icon(child, top._gid, *top._gstyle)
                walk(child)
        walk(top)

    def watch(top):
        try:
            if not top.winfo_exists():
                return
            sweep(top)
            top.after(400, lambda: watch(top))
        except tk.TclError:
            pass

    def apply_group_icon(w, gid, icon, color):
        """Window ke title bar icon aur header ke icon slot ma sirf picker ka icon lagata ha."""
        col = color or style.ACCENT
        key = (icon, col)
        if getattr(w, "_gik", None) == key:
            return
        if not str(icon).startswith("g_"):
            return
        try:
            from PIL import ImageTk
            big = icons.render(icon, 32, col)
            if big is not None:
                w._gphoto = ImageTk.PhotoImage(big)
                w.iconphoto(False, w._gphoto)

            small = icons.get(icon, 28, col)

            def find_slots(x, out):
                for c in x.winfo_children():
                    if isinstance(c, tk.Toplevel):
                        continue
                    if getattr(c, "_group_icon_slot", False):
                        out.append(c)
                    find_slots(c, out)
                return out

            for slot in find_slots(w, []):
                if small is not None:
                    slot.configure(image=small, text="")
                    slot.image = small

            w._gik = key
        except tk.TclError:
            pass

    def apply_group_theme(top, gid, color=_UNSET, icon=_UNSET):
        """Group window + uski saari dialogs ko group ke colour aur icon mein karo."""
        saved_icon, saved_color = get_group_style(gid)
        if color is _UNSET:
            color = saved_color
        if icon is _UNSET:
            icon = saved_icon
        new = group_palette(color)
        try:
            top._gid = gid
            top._gstyle = (icon, color)
            top._target = new
            theme_window(top, new)
            apply_group_icon(top, gid, icon, color)
            sweep(top)
            if not getattr(top, "_watching", False):
                top._watching = True
                watch(top)
        except tk.TclError:
            pass

    def open_group_settings(gid):
        if gid == "general":
            gname = groupchat.GROUP_NAME
        else:
            group = customgroups.get_group(gid)
            if not group:
                return
            gname = group[0]
        icon0, color0 = get_group_style(gid)
        chosen = {"icon": icon0, "color": color0}

        dlg = tk.Toplevel(win)
        dlg.title(f"{gname} - Settings")
        dlg.configure(bg=style.BG)
        dlg.transient(win)
        dlg.resizable(False, True)
        style.center_window(dlg, 460, 600)

        def card_bg():
            return (getattr(dlg, "_pal", None)
                    or (style.BG, style.CARD, style.ACCENT))[1]

        body = scrolling.area(dlg, style.BG)
        tk.Label(body, text="Group Settings", font=(style.FONT, 16, "bold"),
                 bg=style.BG, fg=style.WHITE).pack(anchor="w", padx=22,
                                                   pady=(18, 8))

        # ---- live preview
        preview = tk.Frame(body, bg=style.CARD)
        preview.pack(fill="x", padx=22)

        def refresh():
            card = card_bg()
            col = chosen["color"] or style.ACCENT
            preview.configure(bg=card)
            for w in preview.winfo_children():
                w.destroy()
            ic = make_group_icon(preview, chosen["icon"], col, bg=card,
                                 size=28)
            ic.config(cursor="arrow")
            ic.pack(side="left", padx=(16, 10), pady=12)
            lbl_name = tk.Label(preview, text=gname, bg=card, fg=col, font=(style.FONT, 13, "bold"))
            lbl_name._no_gicon = True
            lbl_name.pack(side="left")
        # ---- icons
        tk.Label(body, text="Group icon", font=(style.FONT, 10, "bold"),
                 bg=style.BG, fg=style.WHITE).pack(anchor="w", padx=22,
                                                   pady=(18, 6))
        tiles = tk.Frame(body, bg=style.BG)
        tiles.pack(anchor="w", padx=19)

        def draw_tiles():
            card = card_bg()
            col = chosen["color"] or style.ACCENT
            for w in tiles.winfo_children():
                w.destroy()
            for i, key in enumerate(GROUP_ICONS):
                sel = chosen["icon"] == key
                cell = tk.Frame(tiles, bg=card, highlightthickness=2,
                                highlightbackground=col if sel else card,
                                cursor="hand2")
                cell.grid(row=i // 6, column=i % 6, padx=3, pady=3)
                lbl = make_group_icon(cell, key, col, bg=card, size=24)
                lbl.pack(padx=9, pady=8)
                for w in (cell, lbl):
                    w.bind("<Button-1>", lambda e, k=key: pick_icon(k))

        # ---- colours
        tk.Label(body, text="Theme colour", font=(style.FONT, 10, "bold"),
                 bg=style.BG, fg=style.WHITE).pack(anchor="w", padx=22,
                                                   pady=(18, 6))
        swatches = tk.Frame(body, bg=style.BG)
        swatches.pack(anchor="w", padx=19)

        def draw_swatches():
            for w in swatches.winfo_children():
                w.destroy()
            for i, (cname, hexcol) in enumerate(GROUP_COLORS.items()):
                sel = chosen["color"] == hexcol
                s = tk.Label(swatches, bg=hexcol, fg="#ffffff",
                             text="✓" if sel else "",
                             font=(style.FONT, 11, "bold"), width=5,
                             height=2, cursor="hand2")
                s.grid(row=i // 5, column=i % 5, padx=3, pady=3)
                s.bind("<Button-1>", lambda e, h=hexcol: pick_color(h))
                ToolTip(s, cname)

        d = tk.Label(body, text="Use default theme colour", bg=style.BG,
                     fg=style.ACCENT, cursor="hand2",
                     font=(style.FONT, 9, "underline"))
        d.pack(anchor="w", padx=22, pady=(8, 0))
        d.bind("<Button-1>", lambda e: pick_color(None))
        
        group = None if gid == "general" else customgroups.get_group(gid)
        if group and group[1] == local_username:  # sirf creator
            inv = tk.Label(body, text="✉  Invite by email", bg=style.BG,
                           fg=style.ACCENT, cursor="hand2",
                           font=(style.FONT, 11, "bold"))
            inv.pack(anchor="w", padx=22, pady=(12, 0))
            inv.bind("<Button-1>",
                     lambda e: group_invite.send_invite(dlg, gid))

        def redraw():
            refresh()
            draw_tiles()
            draw_swatches()

        def pick_icon(key):
            chosen["icon"] = key
            apply_group_theme(dlg, gid, chosen["color"], key)
            redraw()

        def pick_color(col):
            chosen["color"] = col
            apply_group_theme(dlg, gid, col, chosen["icon"])
            redraw()

        def reset():
            chosen["icon"], chosen["color"] = "g_team", None
            apply_group_theme(dlg, gid, None, "g_team")
            redraw()

        def save():
            set_group_style(gid, chosen["icon"] or "g_team", chosen["color"])
            dlg.destroy()
            render_users()
            if gid == "general":
                gw = groupchat.window_open()
                top = getattr(gw, "top", None)
            else:
                gw = customgroups.get_window(gid)
                top = gw.top if gw else None
            if top is not None:
                top._gik = None          # naya icon zaroor lage
                apply_group_theme(top, gid)
                
        btns = tk.Frame(dlg, bg=style.BG)
        btns.pack(side="bottom", fill="x", padx=22, pady=16,
                  before=body.outer)     # buttons stay visible
        style.make_button(btns, "Save", save, kind="primary",
                          width=10).pack(side="right", padx=(6, 0))
        style.make_button(btns, "Reset", reset, kind="secondary",
                          width=10).pack(side="right", padx=6)
        style.make_button(btns, "Cancel", dlg.destroy, kind="secondary",
                          width=10).pack(side="right")

        redraw()
        apply_group_theme(dlg, gid)
        try:
            dlg.grab_set()
        except tk.TclError:
            pass

    def add_custom_groups():
        """Apne groups. Click karne par members ki list khulti hai."""
        try:
            groups = customgroups.list_groups(local_username)
        except sqlite3.Error as e:
            print("[CGROUP] Could not load groups:", e)
            groups = []

        for gid, name in groups:
            count = unread.get("cg:" + gid, 0)
            opened = gid in expanded_groups

            g_icon, g_color = get_group_style(gid)
            g_color = g_color or style.ACCENT

            row = tk.Frame(online_users_frame, bg=style.CARD)
            row.pack(fill="x", padx=10, pady=3)

            icon = make_group_icon(row, g_icon, g_color)
            icon.pack(side="left", padx=(0, 7))
            ToolTip(icon, "Group settings")
            
            label = tk.Label(
                row,
                text=f"{name}  ({count})" if count else name,
                font=PANEL_FONT,
                bg=style.CARD,
                fg=style.ACCENT if count else style.WHITE,
                cursor="hand2",
                anchor="w",
            )
            label.pack(side="left", fill="x", expand=True)
            arrow = tk.Label(
                row,
                text="▲" if opened else "▼",
                bg=style.CARD,
                fg=style.MUTED,
                font=style.ui_font(8),
                cursor="hand2",
            )
            arrow.pack(side="right")

            for widget in (row, label, arrow):
                widget.bind("<Button-1>", lambda e, g=gid: toggle_group(g))
            icon.bind("<Button-1>", lambda e, g=gid: open_group_settings(g))

            if not opened:
                continue

            # --- dropdown: group chat + members ---
            drop = tk.Frame(online_users_frame, bg=style.CARD)
            drop.pack(fill="x", padx=(28, 10), pady=(0, 4))

            chat_item = tk.Label(
                drop,
                text="💬  Open group chat",
                bg=style.CARD,
                fg=style.ACCENT,
                font=style.ui_font(10),
                anchor="w",
                cursor="hand2",
            )
            chat_item.pack(fill="x", pady=2)
            chat_item.bind("<Button-1>", lambda e, g=gid: open_custom_group(g))

            members = group_members(gid)
            if not members:
                tk.Label(
                    drop,
                    text="No members",
                    bg=style.CARD,
                    fg=style.MUTED,
                    font=style.ui_font(10),
                    anchor="w",
                ).pack(fill="x", pady=2)
            for member in members:
                online = known_users.get(member, {}).get("status", "Offline")
                m_row = tk.Frame(drop, bg=style.CARD)
                m_row.pack(fill="x", pady=1)
                tk.Label(
                    m_row,
                    text="●",
                    bg=style.CARD,
                    fg=STATUS_COLORS.get(online, STATUS_COLORS["Offline"]),
                    font=style.ui_font(9),
                ).pack(side="left", padx=(0, 6))
                m_label = tk.Label(
                    m_row,
                    text=get_nick(gid, member),
                    bg=style.CARD,
                    fg=style.WHITE,
                    font=style.ui_font(10),
                    anchor="w",
                    cursor="hand2",
                )
                m_label.pack(side="left", fill="x", expand=True)
                # left click ya right click, dono par menu khulega
                for w in (m_row, m_label):
                    w.bind(
                        "<Button-1>", lambda e, g=gid, m=member: member_menu(e, g, m)
                    )
                    w.bind(
                        "<Button-3>", lambda e, g=gid, m=member: member_menu(e, g, m)
                    )

    def add_group_row():
        """'Groups  +' heading, then 'General Group' pinned below it."""
        head = tk.Frame(online_users_frame, bg=style.CARD)
        head.pack(fill="x", padx=10, pady=(4, 0))

        tk.Label(
            head,
            text="Groups",
            font=style.ui_font(10, True),
            bg=style.CARD,
            fg=style.WHITE,
            anchor="w",
        ).pack(side="left")

        plus = tk.Label(
            head,
            text="＋",
            font=style.ui_font(18, True),
            bg=style.CARD,
            fg=style.ACCENT,
            cursor="hand2",
        )
        plus.pack(side="right", padx=(0, 4))
        
        plus.bind("<Button-1>", lambda e: create_group_clicked())
        ToolTip(plus, "Create Group")

        count = unread.get(groupchat.UNREAD_KEY, 0)

        g_icon, g_color = get_group_style("general")
        g_color = g_color or style.ACCENT

        row = tk.Frame(online_users_frame, bg=style.CARD)
        row.pack(fill="x", padx=10, pady=(0, 0))

        icon = make_group_icon(row, g_icon, g_color)
        icon.pack(side="left", padx=(0, 7))
        ToolTip(icon, "Group settings")

        name_label = tk.Label(
            row,
            text=(
                f"{groupchat.GROUP_NAME}  ({count})" if count else groupchat.GROUP_NAME
            ),
            font=PANEL_FONT,
            bg=style.CARD,
            fg=style.ACCENT if count else style.WHITE,
            cursor="hand2",
            anchor="w",
        )
        name_label.pack(side="left", fill="x", expand=True)

        for widget in (row, name_label):
            widget.bind("<Button-1>", lambda event: open_group_chat())
        icon.bind("<Button-1>", lambda event: open_group_settings("general"))

    def render_users():
        for widget in online_users_frame.winfo_children():
            widget.destroy()

        add_group_row()
        add_custom_groups()

        tk.Label(
            online_users_frame,
            text="Lan Users",
            font=style.ui_font(10, True),
            bg=style.CARD,
            fg=style.WHITE,
            anchor="w",
        ).pack(fill="x", padx=10, pady=(4, 0))

        visible_users = [
            user
            for user in known_users.values()
            if not (state["hide_offline_users"] and user.get("status") == "Offline")
            and not (state["hide_away_users"] and user.get("status") == "Inactive")
        ]

        if not visible_users:
            tk.Label(
                online_users_frame,
                text="No users to show",
                font=style.ui_font(9, True),
                bg=style.CARD,
                fg=style.MUTED,
                anchor="w",
            ).pack(fill="x", padx=10, pady=5)
            return

        status_order = {"Online": 0, "Busy": 1, "Inactive": 2, "Offline": 3}

        sorted_users = sorted(
            visible_users,
            key=lambda user: (
                status_order.get(user.get("status", "Offline"), 3),
                user["username"].lower(),
            ),
        )

        for user in sorted_users:
            username = user["username"]
            status = user.get("status", "Offline")
            count = unread.get(username, 0)

            row = tk.Frame(online_users_frame, bg=style.CARD)
            row.pack(fill="x", padx=10, pady=0)

            tk.Label(
                row,
                text="●",
                fg=STATUS_COLORS.get(status, STATUS_COLORS["Offline"]),
                bg=style.CARD,
                font=style.ui_font(11),
            ).pack(side="left", padx=(0, 7))

            name_label = tk.Label(
                row,
                text=f"{username}  ({count})" if count else username,
                font=PANEL_FONT_BOLD if count else PANEL_FONT,
                bg=style.CARD,
                fg=style.ACCENT if count else style.WHITE,
                cursor="hand2",
                anchor="w",
                pady=0,
            )
            name_label.pack(side="left", fill="x", expand=True)

            for widget in (row, name_label):
                widget.bind(
                    "<Button-1>", lambda event, name=username: open_user_chat(name)
                )

    def update_online_users(users):
        current_names = set()
        came_online = False

        for user in users:
            username = user.get("username")

            if not username or username == local_username:
                continue

            previous = known_users.get(username, {}).get("status", "Offline")

            if previous == "Offline" and user.get("status") == "Online":
                came_online = True

            current_names.add(username)
            known_users[username] = user.copy()

        for username in list(known_users):
            if username not in current_names:
                known_users[username]["status"] = "Offline"

        # (no sounds while the first users are still being discovered)
        if came_online and time.monotonic() - app_started > 8:
            play_event_sound("online")

        render_users()

    def safe_update_users(users):
        try:
            if win.winfo_exists():
                win.after(
                    0,
                    lambda snapshot=users: (
                        update_online_users(snapshot) if win.winfo_exists() else None
                    ),
                )
        except tk.TclError:
            pass

    discovery = LANDiscovery(username=local_username, on_update=safe_update_users)
    discovery.set_roster(registered_usernames)

    sharedfiles.start_sync(local_username, discovery)

    def apply_network_config():
        """Gives discovery the broadcast list and network tag chosen in
        Settings -> Network.  Runs at start-up and after every Settings save."""
        targets = netconfig.get_send_targets()
        tag = netconfig.get_network_tag()
        print(f"[NETWORK] Broadcast targets: {targets}  tag: {tag or '(none)'}")

        setter = getattr(discovery, "set_broadcasts", None)
        if not callable(setter):
            print(
                "[NETWORK] discovery.py has no set_broadcasts() yet - "
                "the Network settings are saved but not used for discovery."
            )
            return
        try:
            setter(targets, tag)
        except Exception as e:
            print("[NETWORK] Could not apply network settings:", e)

    apply_network_config()

    message_service = MessageService(
        username=local_username,
        on_message=on_incoming_message,
        find_peer=find_peer,
        on_file=handle_incoming_file,
        on_group=on_group_event,
        on_cgroup=on_cgroup_event,
    )

    groupfiles.init(message_service, DB_NAME)

    def refresh_after_delete(scope, key):
        if scope == "chat":
            conv = active_chat["conversation"]
            if active_chat["username"] == key and conv is not None:
                if conv.winfo_exists():
                    conv.clear()
                    for sender, message, ts in get_chat_history(local_username, key):
                        append_message(sender, message, ts)
        else:
            group_win = (
                groupchat.window_open()
                if scope == "general"
                else customgroups.get_window(key)
            )
            if group_win:
                group_win.reload()
        history_viewer.refresh_open()

    def on_messages_deleted(scope, key):
        try:
            win.after(0, refresh_after_delete, scope, key)
        except (tk.TclError, RuntimeError):
            pass

    msgdelete.clear_listeners()
    msgdelete.on_change(on_messages_deleted)
    chat_started = message_service.start()
    msgdelete.start(message_service.send_json, local_username)
    group_invite.start(DB_NAME, local_username, send_to_peer, lambda: win.after(0, render_users))
    app_invite.start(local_username, discovery)

    if not chat_started:
        messagebox.showwarning(
            "Chat Service Warning",
            f"Could not start the chat server on port {CHAT_PORT}.\n"
            "You may not receive incoming messages.",
            parent=win,
        )

    def mark_activity(event=None):
        nonlocal last_activity

        last_activity = time.monotonic()

        if state["manual_status"]:  # Busy / Away chosen by the user
            return

        if discovery.status != "Online":
            discovery.set_status("Online")

    def check_status():
        nonlocal minimized_since, status_after_id

        try:
            if not win.winfo_exists():
                return
        except tk.TclError:
            return

        if state["manual_status"]:  # the user chose Busy / Away
            status_after_id = win.after(1000, check_status)
            return

        now = time.monotonic()
        is_hidden = win.state() in ("iconic", "withdrawn")

        if is_hidden:
            if minimized_since is None:
                minimized_since = now

            if (
                state["inactive_on_minimize"]
                and now - minimized_since >= state["inactive_minutes"] * 60
            ):
                if discovery.status != "Inactive":
                    discovery.set_status("Inactive")

        else:
            minimized_since = None

            if now - last_activity >= INACTIVE_TIMEOUT:
                if discovery.status != "Inactive":
                    discovery.set_status("Inactive")
            elif discovery.status != "Online":
                discovery.set_status("Online")

        status_after_id = win.after(1000, check_status)

    def follow_system_theme():
        nonlocal theme_after_id

        try:
            if not win.winfo_exists():
                return
        except tk.TclError:
            return

        if state["theme_mode"] == "Auto":
            if style.resolve_theme("Auto") != style.CURRENT_THEME:
                style.apply_theme(win, "Auto")

        theme_after_id = win.after(10000, follow_system_theme)

    def on_settings_saved(new):
        state.update(
            theme_mode=new["theme"],
            inactive_on_minimize=bool(new["inactive_on_minimize"]),
            inactive_minutes=int(new["inactive_minutes"]),
            hide_offline_users=bool(new["hide_offline_users"]),
            hide_away_users=bool(new.get("hide_away_users", state["hide_away_users"])),
            # ---- Messaging tab ----
            message_mode=new.get("message_mode", state["message_mode"]),
            display_recent_messages=bool(new.get("display_recent_messages", 1)),
            hide_date_in_timestamp=bool(new.get("hide_date_in_timestamp", 1)),
            incoming_behavior=new.get("incoming_behavior", state["incoming_behavior"]),
            keep_focus=bool(new.get("keep_focus", 0)),
            spell_check=bool(new.get("spell_check", 1)),
            font_size=new.get("font_size", state["font_size"]),
            enter_to_send=bool(new.get("enter_to_send", 1)),
            quick_messages=settings.get_quick_messages(new),
            sound_enabled=bool(new.get("sound_enabled", 1)),
            sound_incoming_message=bool(new.get("sound_incoming_message", 1)),
            sound_broadcast=bool(new.get("sound_broadcast", 1)),
            sound_when=new.get("sound_when", state["sound_when"]),
            sound_tune=new.get("sound_tune", state["sound_tune"]),
            repeat_sound=bool(new.get("repeat_sound", 0)),
            repeat_seconds=int(new.get("repeat_seconds", 5)),
            sound_user_online=bool(new.get("sound_user_online", 0)),
            sound_incoming_file=bool(new.get("sound_incoming_file", 1)),
            sound_incoming_call=bool(new.get("sound_incoming_call", 1)),
        )

        apply_chat_fonts()  # font size changes live in the open chat
        check_spelling()  # spell checking on/off live
        apply_network_config()  # new broadcasts / network tag take effect now
        render_users()

    def open_received_files_folder():
        """'Received Files' opens the folder chosen in Settings -> File Transfer."""
        cfg = settings.load_settings(user_email)
        target = filestore.base_folder(cfg, local_username)

        if not filestore.open_folder(target):
            messagebox.showerror(
                "Received Files",
                f"Could not open the incoming files folder:\n{target}",
                parent=win,
            )

    def open_settings_window():
        settings.open_settings(
            user_email=user_email,
            main_window=win,
            discovery=discovery,
            on_save=on_settings_saved,
        )

    def choose_theme(new_mode):
        """Applies the theme picked from the theme list."""
        try:
            saved = settings.load_settings(user_email)
            saved["theme"] = new_mode
            settings.save_settings(user_email, saved)
        except Exception as e:
            print("[THEME] Save error:", e)

        state["theme_mode"] = new_mode
        style.apply_theme(win, new_mode)
        style.save_preference(new_mode)

    def show_theme_menu():
        """Theme icon click: opens the list of themes under the icon."""
        menu = tk.Menu(win, tearoff=0)
        current = state["theme_mode"]

        for name in style.THEME_NAMES:
            label = f"✔  {name}" if name == current else f"     {name}"
            menu.add_command(label=label, command=lambda n=name: choose_theme(n))

        try:
            x = theme_btn.winfo_rootx()
            y = theme_btn.winfo_rooty() + theme_btn.winfo_height()
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def stop_tray():
        nonlocal tray_icon

        if tray_icon is not None:
            try:
                tray_icon.stop()
            except Exception:
                pass

            tray_icon = None

    def shutdown():
        nonlocal status_after_id, theme_after_id

        for after_id in (status_after_id, theme_after_id):
            if after_id is not None:
                try:
                    win.after_cancel(after_id)
                except tk.TclError:
                    pass

        status_after_id = None
        theme_after_id = None

        for name in list(repeat_jobs):
            stop_repeat(name)

        try:
            win.unbind_all("<KeyPress>")
            win.unbind_all("<Button>")
            win.unbind_all("<Motion>")
        except tk.TclError:
            pass
        
        group_invite.stop()
        app_invite.stop()
                
        sharedfiles.stop_sync()
        stop_tray()

        msgdelete.stop()

        if message_service is not None:
            message_service.stop()

        try:
            discovery.stop()
        except Exception as e:
            print("[DISCOVERY] Stop error:", e)

    def restore_window():
        stop_tray()
        win.deiconify()
        win.lift()
        win.focus_force()

    def exit_app():
        shutdown()
        win.destroy()

    # ------------------------------------------------------------------
    # System tray menu:  Restore / Start Conversation / status / Exit
    # ------------------------------------------------------------------
    STATUS_CHOICES = {"Available": "Online", "Busy": "Busy", "Away": "Inactive"}

    def tray_choice():
        return state["manual_status"] or "Available"

    def apply_manual_status(choice):
        """Available = automatic again; Busy / Away stay until changed."""
        state["manual_status"] = None if choice == "Available" else choice

        if choice == "Available":
            mark_activity()
        else:
            discovery.set_status(STATUS_CHOICES[choice])

    def start_conversation_from_tray(name):
        def go():
            restore_window()
            open_user_chat(name)

        win.after(0, go)

    def tray_user_items():
        """The 'Start Conversation' list: everyone who is online now."""
        people = {}
        for user in discovery.get_users():
            name = user.get("username")
            status = user.get("status", "Offline")
            if name and name != local_username and status != "Offline":
                people[name] = status

        if not people:
            return (pystray.MenuItem("No users online", None, enabled=False),)

        def make(name):
            label = name.replace("&", "&&")
            if people[name] == "Busy":
                label += "  (Busy)"
            elif people[name] == "Inactive":
                label += "  (Away)"
            return pystray.MenuItem(
                label, lambda icon, item: start_conversation_from_tray(name)
            )

        return tuple(make(n) for n in sorted(people, key=str.lower))

    def tray_status_item(choice):
        return pystray.MenuItem(
            choice,
            lambda icon, item: win.after(0, lambda: apply_manual_status(choice)),
            checked=lambda item: tray_choice() == choice,
            radio=True,
        )

    def build_tray_menu():
        return pystray.Menu(
            pystray.MenuItem(
                "Restore", lambda icon, item: win.after(0, restore_window), default=True
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Start Conversation", pystray.Menu(tray_user_items)),
            pystray.Menu.SEPARATOR,
            tray_status_item("Available"),
            tray_status_item("Busy"),
            tray_status_item("Away"),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Exit", lambda icon, item: win.after(0, exit_app)),
        )

    def hide_to_tray():
        nonlocal tray_icon

        win.withdraw()

        if tray_icon is None:
            tray_icon = pystray.Icon(
                "Nexo Lan Messenger",
                create_tray_image(),
                "Nexo Lan Messenger",
                build_tray_menu(),
            )

            tray_icon.run_detached()

    def open_logout():
        shutdown()
        win.destroy()

        from login import show_login

        show_login()

    # Toolbar icons are drawn by icons.py (coloured, flat).  If they cannot be
    # made, this text symbol is shown instead.
    ICON_SIZE = 20
    FALLBACK_SYMBOLS = {
        "settings": "⚙",
        "received": "📥",
        "history": "💬",
        "shared": "📁",
        "help": "❓",
        "about": "ⓘ",
        "logout": "⇥",
        "theme": "🌓",
    }

    menu_items = [
        ("settings", "Settings", open_settings_window),
        ("received", "Received Files", open_received_files_folder),
        (
            "history",
            "Message History",
            lambda: history_viewer.open_history(
                win, DB_NAME, local_username, select=active_chat["username"]
            ),
        ),
        (
            "shared",
            "Shared Files",
            lambda: sharedfiles.open_shared_files(
                win, DB_NAME, local_username, discovery
            ),
        ),
        ("help", "Help", lambda: manual.open_manual(win)),
        ("about", "About", lambda: about.open_about(win)),
        ("logout", "Logout", open_logout),
    ]

    def make_icon_button(key, tip, command):
        picture = icons.get(key, ICON_SIZE)
        options = dict(
            bg=style.CARD,
            activebackground=style.BG,
            relief="flat",
            bd=0,
            cursor="hand2",
            highlightthickness=0,
            command=command,
        )

        if picture is not None:
            btn = tk.Button(top_menu_frame, image=picture, padx=7, pady=4, **options)
            btn.image = picture  # keep a reference
        else:
            btn = tk.Button(
                top_menu_frame,
                text=FALLBACK_SYMBOLS[key],
                font=("Segoe UI Symbol", 14),
                fg=style.WHITE,
                activeforeground=style.ACCENT,
                width=3,
                pady=0,
                **options,
            )
            style.hover_text(btn)

        # soft background under the icon while the mouse is on it
        btn.bind("<Enter>", lambda e: btn.config(bg=style.BG), add="+")
        btn.bind("<Leave>", lambda e: btn.config(bg=style.CARD), add="+")
        ToolTip(btn, tip)
        return btn

    def add_separator(side):
        tk.Frame(top_menu_frame, bg=style.BORDER, width=1, height=16).pack(
            side=side, padx=3, pady=0
        )

    for icon_key, item_title, screen_function in menu_items:
        make_icon_button(icon_key, item_title, screen_function).pack(
            side="left", padx=0, pady=3
        )
        add_separator("left")

    theme_btn = make_icon_button("theme", "Theme", show_theme_menu)
    theme_btn.pack(side="right", padx=0, pady=0)
    add_separator("right")

    # ------------------------------------------------------------------
    # Notifications (bell icon)
    # ------------------------------------------------------------------
    def ensure_verified_column():
        c = sqlite3.connect(DB_NAME, timeout=30)
        try:
            cols = {r[1] for r in c.execute("PRAGMA table_info(register)")}
            if "email_verified" not in cols:
                c.execute(
                    "ALTER TABLE register "
                    "ADD COLUMN email_verified INTEGER DEFAULT 1"
                )
                c.commit()
        finally:
            c.close()

    def is_email_verified():
        try:
            c = sqlite3.connect(DB_NAME, timeout=30)
            row = c.execute(
                "SELECT email_verified FROM register " "WHERE email = ?", (user_email,)
            ).fetchone()
            c.close()
            return row is None or row[0] != 0
        except sqlite3.Error:
            return True

    def mark_verified():
        c = sqlite3.connect(DB_NAME, timeout=30)
        try:
            c.execute(
                "UPDATE register SET email_verified = 1 " "WHERE email = ?",
                (user_email,),
            )
            c.commit()
        finally:
            c.close()
        state["email_verified"] = True
        refresh_bell()

    def get_notifications():
        """[(text, action)]. Naye notifications yahan add kar sakte hain."""
        items = []
        if not state["email_verified"]:
            items.append(("⚠  Verify your email", open_verify_dialog))
        return items

    def refresh_bell():
        n = len(get_notifications())
        bell_btn.config(text=f"🔔 {n}" if n else "🔔")

    def show_notifications():
        menu = tk.Menu(win, tearoff=0)
        items = get_notifications()
        if not items:
            menu.add_command(label="No new notifications", state="disabled")
        for text, action in items:
            menu.add_command(label=text, command=action)
        try:
            x = bell_btn.winfo_rootx()
            y = bell_btn.winfo_rooty() + bell_btn.winfo_height()
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def blink_bell():
        try:
            if not win.winfo_exists():
                return
            if state["email_verified"]:
                bell_btn.config(fg=style.WHITE)  # blink band
                return
            now_color = bell_btn.cget("fg")
            bell_btn.config(fg=style.WHITE if now_color == style.RED else style.RED)
            win.after(600, blink_bell)
        except tk.TclError:
            pass

    def open_verify_dialog():
        MAX_TRIES, COOLDOWN = 5, 30
        st = {"code": None, "expires": 0, "tries": 0}

        dlg = tk.Toplevel(win)
        dlg.title("Verify your email")
        dlg.configure(bg=style.BG)
        dlg.transient(win)
        dlg.resizable(False, False)
        style.center_window(dlg, 420, 330)

        tk.Label(
            dlg,
            text="Verify your email",
            font=(style.FONT, 16, "bold"),
            bg=style.BG,
            fg=style.WHITE,
        ).pack(anchor="w", padx=22, pady=(18, 4))
        tk.Label(
            dlg,
            text=f"We will send a 6-digit code to:\n{user_email}",
            justify="left",
            bg=style.BG,
            fg=style.MUTED,
            font=(style.FONT, 10),
        ).pack(anchor="w", padx=22)

        code_var = tk.StringVar()
        code_entry = style.make_entry(dlg, textvariable=code_var, justify="center")
        code_entry.config(font=(style.FONT, 16, "bold"))
        code_entry.pack(fill="x", padx=22, pady=(14, 0), ipady=6)

        status = tk.Label(
            dlg,
            text="Sending code...",
            bg=style.BG,
            fg=style.MUTED,
            wraplength=370,
            justify="left",
            font=(style.FONT, 9),
        )
        status.pack(anchor="w", padx=22, pady=(8, 0))

        btns = tk.Frame(dlg, bg=style.BG)
        btns.pack(side="bottom", fill="x", padx=22, pady=16)

        def set_status(text, color):
            try:
                status.config(text=text, fg=color)
            except tk.TclError:
                pass

        def cooldown(left):
            try:
                if not dlg.winfo_exists():
                    return
                if left > 0:
                    resend_btn.config(state="disabled", text=f"Resend ({left})")
                    dlg.after(1000, lambda: cooldown(left - 1))
                else:
                    resend_btn.config(state="normal", text="Resend code")
            except tk.TclError:
                pass

        def send_new_code():
            code = email_verify.generate_code()
            set_status("Sending code...", style.MUTED)
            resend_btn.config(state="disabled")

            def worker():
                error = None
                try:
                    email_verify.send_code(user_email, code)
                except Exception as e:
                    error = str(e)

                def done():
                    try:
                        if not dlg.winfo_exists():
                            return
                    except tk.TclError:
                        return
                    if error:
                        set_status(error, style.RED)
                        resend_btn.config(state="normal")
                        return
                    st.update(
                        code=code,
                        tries=0,
                        expires=time.time() + email_verify.CODE_LIFETIME,
                    )
                    set_status("Code sent. Check your inbox (and spam).", style.MUTED)
                    cooldown(COOLDOWN)

                try:
                    dlg.after(0, done)
                except (tk.TclError, RuntimeError):
                    pass

            threading.Thread(target=worker, daemon=True).start()

        def verify(event=None):
            entered = code_var.get().strip()
            if st["code"] is None:
                set_status("Wait for the code to be sent first.", style.RED)
                return
            if time.time() > st["expires"]:
                set_status("This code has expired. Click Resend code.", style.RED)
                return
            if st["tries"] >= MAX_TRIES:
                set_status("Too many wrong attempts. Click Resend code.", style.RED)
                return
            if secrets.compare_digest(entered, st["code"]):
                dlg.destroy()
                mark_verified()
                messagebox.showinfo("Verified", "Your email is verified.", parent=win)
                return
            st["tries"] += 1
            set_status(
                f"Wrong code. {MAX_TRIES - st['tries']} attempt(s) left.", style.RED
            )

        verify_btn = style.make_button(btns, "Verify", verify, kind="primary", width=12)
        verify_btn.pack(side="right", padx=(6, 0))
        resend_btn = style.make_button(
            btns, "Resend code", send_new_code, kind="secondary", width=14
        )
        resend_btn.pack(side="right")

        code_entry.bind("<Return>", verify)
        dlg.bind("<Escape>", lambda e: dlg.destroy())
        try:
            dlg.grab_set()
        except tk.TclError:
            pass
        code_entry.focus_set()
        send_new_code()

    # ---- bell button (theme icon ke bilkul saath, right side)
    bell_btn = tk.Button(
        top_menu_frame,
        text="🔔",
        font=("Segoe UI Emoji", 13),
        bg=style.CARD,
        fg=style.WHITE,
        activebackground=style.BG,
        activeforeground=style.WHITE,
        relief="flat",
        bd=0,
        cursor="hand2",
        highlightthickness=0,
        padx=6,
        command=show_notifications,
    )
    bell_btn.pack(side="right", padx=0, pady=0)
    bell_btn.bind("<Enter>", lambda e: bell_btn.config(bg=style.BG), add="+")
    bell_btn.bind("<Leave>", lambda e: bell_btn.config(bg=style.CARD), add="+")
    ToolTip(bell_btn, "Notifications")
    add_separator("right")

    netstatus.attach(win, "Nexo Lan Messenger", parent=top_menu_frame)
    
    ensure_verified_column()
    state["email_verified"] = is_email_verified()
    refresh_bell()
    if not state["email_verified"]:
        blink_bell()

    win.bind_all("<KeyPress>", mark_activity)
    win.bind_all("<Button>", mark_activity)
    win.bind_all("<Motion>", mark_activity)

    win.protocol("WM_DELETE_WINDOW", hide_to_tray)

    discovery.start()

    atexit.register(discovery.stop)

    status_after_id = win.after(1000, check_status)
    theme_after_id = win.after(10000, follow_system_theme)

    render_users()

    print("[HOME] Nexo Lan Messenger started successfully.")

    win.mainloop()


if __name__ == "__main__":
    from login import show_login

    show_login()