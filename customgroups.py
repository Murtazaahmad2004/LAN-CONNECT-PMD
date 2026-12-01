import json
import sqlite3
import threading
import tkinter as tk
import uuid
from datetime import datetime, timezone
from tkinter import messagebox

import style

_DB = None
_windows = {}


# ---------------------------------------------------------------- database
def init(db_name):
    global _DB
    _DB = db_name
    conn = sqlite3.connect(_DB, timeout=30)
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS custom_groups (
                group_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                creator TEXT NOT NULL,
                members TEXT NOT NULL
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS custom_group_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                group_id TEXT NOT NULL,
                sender TEXT NOT NULL,
                message TEXT NOT NULL,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                msg_uid TEXT UNIQUE
            )""")
        conn.commit()
    finally:
        conn.close()


def _run(sql, args=(), fetch=False):
    conn = sqlite3.connect(_DB, timeout=30)
    try:
        cur = conn.execute(sql, args)
        rows = cur.fetchall() if fetch else None
        count = cur.rowcount
        conn.commit()
        cur.close()
        return rows if fetch else count
    finally:
        conn.close()


def upsert_group(gid, name, creator, members):
    _run("INSERT OR REPLACE INTO custom_groups "
         "(group_id, name, creator, members) VALUES (?, ?, ?, ?)",
         (gid, name, creator, json.dumps(members)))


def get_group(gid):
    rows = _run("SELECT name, creator, members FROM custom_groups "
                "WHERE group_id = ?", (gid,), fetch=True)
    if not rows:
        return None
    name, creator, members = rows[0]
    return name, creator, json.loads(members)


def list_groups(local_user):
    """[(group_id, name)] of every group this user belongs to."""
    result = []
    rows = _run("SELECT group_id, name, members FROM custom_groups "
                "ORDER BY name COLLATE NOCASE", fetch=True)
    for gid, name, members in rows:
        if local_user in json.loads(members):
            result.append((gid, name))
    return result


def get_messages(gid):
    return _run("SELECT sender, message, timestamp FROM custom_group_messages "
                "WHERE group_id = ? ORDER BY id ASC", (gid,), fetch=True)


def departments():
    """{username: department} from the local register table."""
    try:
        rows = _run("SELECT firstname, lastname, department FROM register",
                    fetch=True)
    except sqlite3.Error:
        return {}
    return {" ".join(p for p in (f, l) if p).strip(): (d or "")
            for f, l, d in rows}


def _local(ts=None):
    if ts is None:
        return datetime.now()
    try:
        return datetime.strptime(str(ts)[:19], "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc).astimezone()
    except ValueError:
        return datetime.now()


# ----------------------------------------------------------------- network
def send_to_members(send_json, local_user, gid, kind, text=None, uid=None):
    """Sends to every member except me. Returns the names not reached."""
    group = get_group(gid)
    if not group:
        return []
    name, creator, members = group
    obj = {"type": kind, "gid": gid, "name": name,
           "creator": creator, "members": members}
    if text is not None:
        obj["text"] = text
        obj["id"] = uid
    return [m for m in members
            if m != local_user and not send_json(m, dict(obj))]


def handle_incoming(local_user, msg):
    """Called from the network thread. Returns a dict for the UI or None."""
    gid = str(msg.get("gid", "")).strip()
    name = str(msg.get("name", "")).strip()[:60]
    creator = str(msg.get("creator", "")).strip()
    members = msg.get("members")

    if not gid or not name or not isinstance(members, list):
        return None
    members = [str(m) for m in members]
    if local_user not in members:
        return None

    upsert_group(gid, name, creator, members)

    if msg.get("type") == "cgroup_sync":
        return {"kind": "sync", "gid": gid}

    sender = str(msg.get("from", "")).strip()
    text = str(msg.get("text", ""))
    uid = str(msg.get("id", "")).strip() or None
    if not sender or sender not in members or not text.strip():
        return None

    saved = _run("INSERT OR IGNORE INTO custom_group_messages "
                 "(group_id, sender, message, msg_uid) VALUES (?, ?, ?, ?)",
                 (gid, sender, text, uid))
    if saved == 0:
        return None                      # duplicate message
    return {"kind": "message", "gid": gid, "name": name,
            "sender": sender, "text": text}


# ------------------------------------------------------------- create dialog
def open_create_dialog(parent, local_user, get_candidates, send_json,
                       on_created):
    dept_map = departments()
    my_dept = dept_map.get(local_user, "")
    names = sorted((set(get_candidates()) | set(dept_map)) - {local_user},
                   key=str.lower)

    dlg = tk.Toplevel(parent)
    dlg.title("Create Group")
    dlg.configure(bg=style.BG)
    dlg.transient(parent)
    style.center_window(dlg, 440, 520)

    tk.Label(dlg, text="Create Group", font=style.ui_font(14, True),
             bg=style.BG, fg=style.WHITE).pack(anchor="w", padx=18,
                                               pady=(14, 6))
    tk.Label(dlg, text="Group name:", bg=style.BG,
             fg=style.WHITE).pack(anchor="w", padx=18)
    name_var = tk.StringVar(value=f"{my_dept} Team" if my_dept else "")
    style.make_entry(dlg, textvariable=name_var).pack(
        fill="x", padx=18, pady=(2, 8), ipady=4)

    head = tk.Frame(dlg, bg=style.BG)
    head.pack(fill="x", padx=18)
    tk.Label(head, text="Members:", bg=style.BG,
             fg=style.WHITE).pack(side="left")

    holder = tk.Frame(dlg, bg=style.INPUT_BG, highlightthickness=1,
                      highlightbackground=style.BORDER)
    lb = tk.Listbox(holder, selectmode="multiple", exportselection=False,
                    bg=style.INPUT_BG, fg=style.TEXT_INPUT, bd=0,
                    highlightthickness=0, activestyle="none",
                    selectbackground=style.ACCENT,
                    selectforeground=style.ON_ACCENT,
                    font=style.INPUT_FONT)
    bar = tk.Scrollbar(holder, command=lb.yview)
    lb.config(yscrollcommand=bar.set)
    bar.pack(side="right", fill="y")
    lb.pack(side="left", fill="both", expand=True, padx=4, pady=4)

    for n in names:
        dept = dept_map.get(n, "")
        lb.insert("end", f"{n}   ({dept})" if dept else n)

    def select_department():
        lb.selection_clear(0, "end")
        for i, n in enumerate(names):
            if my_dept and dept_map.get(n, "").lower() == my_dept.lower():
                lb.selection_set(i)

    if my_dept:
        style.make_button(head, "Select my department", select_department,
                          kind="secondary", pady=2,
                          font=style.SMALL_FONT).pack(side="right")
        select_department()

    holder.pack(fill="both", expand=True, padx=18, pady=(4, 6))

    error = tk.Label(dlg, text="", bg=style.BG, fg=style.RED)
    error.pack(anchor="w", padx=18)

    def create():
        name = name_var.get().strip()
        chosen = [names[i] for i in lb.curselection()]
        if not name:
            error.config(text="Enter a group name.")
            return
        if not chosen:
            error.config(text="Select at least one member.")
            return

        gid = uuid.uuid4().hex
        upsert_group(gid, name, local_user, [local_user] + chosen)
        dlg.destroy()
        threading.Thread(
            target=send_to_members,
            args=(send_json, local_user, gid, "cgroup_sync"),
            daemon=True).start()
        on_created(gid)

    btns = tk.Frame(dlg, bg=style.BG)
    btns.pack(fill="x", padx=18, pady=12)
    style.make_button(btns, "Create", create, kind="primary",
                      width=10).pack(side="right", padx=(6, 0))
    style.make_button(btns, "Cancel", dlg.destroy, kind="secondary",
                      width=10).pack(side="right")
    try:
        dlg.grab_set()
    except tk.TclError:
        pass


# -------------------------------------------------------------- group window
class GroupWindow:
    def __init__(self, parent, local_user, gid, send_json, chat_view_cls,
                 font_size):
        self.local = local_user
        self.gid = gid
        self.send_json = send_json
        name, _creator, members = get_group(gid)
        self.members = members

        self.top = tk.Toplevel(parent)
        self.top.title(name)
        self.top.configure(bg=style.BG)
        style.center_window(self.top, 620, 560)
        self.top.protocol("WM_DELETE_WINDOW", self.close)

        header = tk.Frame(self.top, bg=style.CARD)
        header.pack(fill="x")
        tk.Label(header, text=f"👥  {name}", font=style.HEADING_FONT,
                 bg=style.CARD, fg=style.WHITE).pack(side="left", padx=15,
                                                     pady=12)
        style.make_button(header, f"Members ({len(members)})",
                          self.show_members, kind="secondary", pady=3,
                          font=style.SMALL_FONT).pack(side="right", padx=12)
        tk.Frame(self.top, bg=style.BORDER, height=1).pack(fill="x")

        bottom = tk.Frame(self.top, bg=style.CARD)
        bottom.pack(side="bottom", fill="x", padx=10, pady=10)

        self.status = tk.Label(self.top, text="", bg=style.BG, fg=style.RED,
                               anchor="w")
        self.status.pack(side="bottom", fill="x", padx=12)

        self.view = chat_view_cls(self.top, font_size)
        self.view.pack(fill="both", expand=True, padx=10, pady=(10, 4))

        self.box = tk.Text(bottom, font=(style.FONT, font_size), width=1,
                           height=3, wrap="word", bg=style.INPUT_BG,
                           fg=style.BLACK, insertbackground=style.BLACK,
                           relief="flat", padx=10, pady=8,
                           highlightthickness=1,
                           highlightbackground=style.BORDER,
                           highlightcolor=style.ACCENT)
        self.box.pack(side="left", fill="x", expand=True, padx=8, pady=8)
        style.make_button(bottom, "Send", self.send, kind="primary").pack(
            side="right", padx=8, pady=8)
        self.box.bind("<Return>", self._on_enter)
        self.box.focus_set()

        for sender, text, ts in get_messages(gid):
            self._show(sender, text, ts)

    def _show(self, sender, text, ts=None):
        is_me = sender == self.local
        shown = text if is_me else f"{sender}\n{text}"
        when = _local(ts)
        self.view.add_message(shown, when.strftime("%I:%M %p"), is_me,
                              day=when.date())

    def _on_enter(self, event):
        if event.state & 0x1:            # Shift+Enter = new line
            return None
        self.send()
        return "break"

    def send(self):
        text = self.box.get("1.0", "end-1c").strip()
        if not text:
            return
        uid = uuid.uuid4().hex
        try:
            _run("INSERT OR IGNORE INTO custom_group_messages "
                 "(group_id, sender, message, msg_uid) VALUES (?, ?, ?, ?)",
                 (self.gid, self.local, text, uid))
        except sqlite3.Error as e:
            messagebox.showerror("Database Error", str(e), parent=self.top)
            return

        self.box.delete("1.0", "end")
        self._show(self.local, text)

        def worker():
            failed = send_to_members(self.send_json, self.local, self.gid,
                                     "cgroup_msg", text, uid)

            def done():
                try:
                    self.status.config(
                        text=("Not delivered (offline): " + ", ".join(failed))
                        if failed else "")
                except tk.TclError:
                    pass

            try:
                self.top.after(0, done)
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=worker, daemon=True).start()

    def show_members(self):
        messagebox.showinfo("Members", "\n".join(self.members),
                            parent=self.top)

    # called by home.py
    def on_message(self, sender, text):
        self._show(sender, text)

    def is_active(self):
        try:
            return (self.top.state() == "normal"
                    and self.top.focus_displayof() is not None)
        except tk.TclError:
            return False

    def close(self):
        _windows.pop(self.gid, None)
        try:
            self.top.destroy()
        except tk.TclError:
            pass


def get_window(gid):
    win = _windows.get(gid)
    try:
        if win and win.top.winfo_exists():
            return win
    except tk.TclError:
        pass
    _windows.pop(gid, None)
    return None


def open_group_window(parent, local_user, gid, send_json, chat_view_cls,
                      font_size):
    existing = get_window(gid)
    if existing:
        existing.top.deiconify()
        existing.top.lift()
        return existing
    if not get_group(gid):
        return None
    win = GroupWindow(parent, local_user, gid, send_json, chat_view_cls,
                      font_size)
    _windows[gid] = win
    return win