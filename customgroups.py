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

# Muted text colour: uses the theme's if it exists, otherwise falls back.
_MUTED = getattr(style, "MUTED", getattr(style, "TEXT_MUTED", style.WHITE))
_HINT = "Enter to send  •  Shift+Enter for a new line"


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


def delete_group_local(gid):
    _run("DELETE FROM custom_groups WHERE group_id = ?", (gid,))
    _run("DELETE FROM custom_group_messages WHERE group_id = ?", (gid,))


def _broadcast_sync(send_json, local_user, gid, name, creator, members,
                    targets):
    obj = {"type": "cgroup_sync", "gid": gid, "name": name,
           "creator": creator, "members": members}
    for target in targets:
        if target != local_user:
            send_json(target, dict(obj))


def remove_members(send_json, local_user, gid, names):
    """Creator only. Returns True if something was removed."""
    group = get_group(gid)
    if not group:
        return False
    name, creator, members = group
    if local_user != creator:
        return False
    names = [n for n in names if n != creator and n in members]
    if not names:
        return False
    new_members = [m for m in members if m not in names]
    upsert_group(gid, name, creator, new_members)
    threading.Thread(
        target=_broadcast_sync,
        args=(send_json, local_user, gid, name, creator, new_members,
              members),            # old list: removed people get told too
        daemon=True).start()
    return True


def leave_group(send_json, local_user, gid):
    group = get_group(gid)
    if not group:
        return False
    name, creator, members = group
    if local_user == creator:
        return False                     # creator must delete instead
    new_members = [m for m in members if m != local_user]
    delete_group_local(gid)
    threading.Thread(
        target=_broadcast_sync,
        args=(send_json, local_user, gid, name, creator, new_members,
              new_members),
        daemon=True).start()
    return True


def delete_group(send_json, local_user, gid):
    group = get_group(gid)
    if not group:
        return False
    name, creator, members = group
    if local_user != creator:
        return False
    delete_group_local(gid)
    threading.Thread(
        target=_broadcast_sync,
        args=(send_json, local_user, gid, name, creator, [], members),
        daemon=True).start()
    return True


# --------------------------------------------------------------- ui helpers
def _dialog_header(parent, title, subtitle=""):
    """Card-style header with a title, optional subtitle and a divider."""
    header = tk.Frame(parent, bg=style.CARD)
    header.pack(fill="x")
    tk.Label(header, text=title, font=style.ui_font(14, True),
             bg=style.CARD, fg=style.WHITE).pack(anchor="w", padx=20,
                                                 pady=(14, 0 if subtitle else 14))
    if subtitle:
        tk.Label(header, text=subtitle, font=style.SMALL_FONT,
                 bg=style.CARD, fg=_MUTED).pack(anchor="w", padx=20,
                                                pady=(0, 12))
    tk.Frame(parent, bg=style.BORDER, height=1).pack(fill="x")
    return header


def _field_label(parent, text):
    return tk.Label(parent, text=text, font=style.ui_font(10, True),
                    bg=style.BG, fg=style.WHITE)


def _make_listbox(parent, selectmode):
    """Bordered listbox with a scrollbar. Returns (holder, listbox)."""
    holder = tk.Frame(parent, bg=style.INPUT_BG, highlightthickness=1,
                      highlightbackground=style.BORDER)
    lb = tk.Listbox(holder, selectmode=selectmode, exportselection=False,
                    bg=style.INPUT_BG, fg=style.TEXT_INPUT, bd=0,
                    highlightthickness=0, activestyle="none",
                    selectbackground=style.ACCENT,
                    selectforeground=style.ON_ACCENT,
                    font=style.INPUT_FONT)
    bar = tk.Scrollbar(holder, command=lb.yview)
    lb.config(yscrollcommand=bar.set)
    bar.pack(side="right", fill="y")
    lb.pack(side="left", fill="both", expand=True, padx=6, pady=6)
    return holder, lb


def _footer(parent):
    """Divider + button bar pinned to the bottom of a dialog."""
    bar = tk.Frame(parent, bg=style.BG)
    bar.pack(side="bottom", fill="x")
    tk.Frame(bar, bg=style.BORDER, height=1).pack(fill="x")
    inner = tk.Frame(bar, bg=style.BG)
    inner.pack(fill="x", padx=20, pady=12)
    return inner


# ----------------------------------------------------------- members dialog
def open_members_dialog(parent, local_user, gid, send_json, on_changed):
    group = get_group(gid)
    if not group:
        return
    name, creator, members = group
    is_creator = local_user == creator

    dlg = tk.Toplevel(parent)
    dlg.title(f"{name} - Members")
    dlg.configure(bg=style.BG)
    dlg.transient(parent)
    style.center_window(dlg, 420, 500)

    count = len(members)
    _dialog_header(dlg, "Group Members",
                   f"{name}  •  {count} member{'s' if count != 1 else ''}")

    # footer is packed first so it always stays visible
    btns = _footer(dlg)

    if is_creator:
        tk.Label(dlg, text="Select members to remove them from this group.",
                 font=style.SMALL_FONT, bg=style.BG,
                 fg=_MUTED).pack(side="bottom", anchor="w", padx=20,
                                 pady=(0, 6))

    holder, lb = _make_listbox(dlg, "extended")
    holder.pack(fill="both", expand=True, padx=20, pady=(16, 8))

    shown = []
    for m in sorted(members,
                    key=lambda x: (x != creator, x != local_user, x.lower())):
        if m == creator and m == local_user:
            tag = "   (creator, you)"
        elif m == creator:
            tag = "   (creator)"
        elif m == local_user:
            tag = "   (you)"
        else:
            tag = ""
        lb.insert("end", f"  {m}{tag}")
        shown.append(m)

    def finish():
        dlg.destroy()
        on_changed()

    def remove_selected():
        names = [shown[i] for i in lb.curselection()]
        names = [n for n in names if n != creator]
        if not names:
            messagebox.showinfo("Remove", "Select a member to remove.",
                                parent=dlg)
            return
        if messagebox.askyesno("Remove members",
                               "Remove from the group:\n\n" + "\n".join(names),
                               parent=dlg):
            remove_members(send_json, local_user, gid, names)
            finish()

    def do_leave():
        if messagebox.askyesno("Leave group", f"Leave '{name}'?", parent=dlg):
            leave_group(send_json, local_user, gid)
            finish()

    def do_delete():
        if messagebox.askyesno("Delete group",
                               f"Delete '{name}' for everyone?", parent=dlg):
            delete_group(send_json, local_user, gid)
            finish()

    style.make_button(btns, "Close", dlg.destroy, kind="secondary",
                      width=9).pack(side="right")
    if is_creator:
        style.make_button(btns, "Delete group", do_delete, kind="secondary",
                          width=12).pack(side="right", padx=6)
        style.make_button(btns, "Remove selected", remove_selected,
                          kind="primary", width=15).pack(side="right")
    else:
        style.make_button(btns, "Leave group", do_leave, kind="primary",
                          width=12).pack(side="right", padx=6)


def handle_incoming(local_user, msg):
    """Called from the network thread. Returns a dict for the UI or None."""
    kind = msg.get("type")
    gid = str(msg.get("gid", "")).strip()
    name = str(msg.get("name", "")).strip()[:60]
    creator = str(msg.get("creator", "")).strip()
    sender = str(msg.get("from", "")).strip()
    members = msg.get("members")

    if not gid or not name or not isinstance(members, list):
        return None
    members = [str(m) for m in members]
    existing = get_group(gid)

    if kind == "cgroup_sync":
        if local_user not in members:
            # I was removed (or the group was deleted)
            if existing and sender == existing[1]:
                delete_group_local(gid)
                return {"kind": "removed", "gid": gid, "name": existing[0]}
            return None
        if existing:
            old = existing[2]
            by_creator = sender == existing[1]
            by_leaver = sender in old and set(members) == set(old) - {sender}
            if not (by_creator or by_leaver):
                return None
        upsert_group(gid, name, creator, members)
        return {"kind": "sync", "gid": gid}

    # ---- normal group message
    if local_user not in members:
        return None
    if existing is None or sender == existing[1]:
        upsert_group(gid, name, creator, members)
        existing = get_group(gid)

    text = str(msg.get("text", ""))
    uid = str(msg.get("id", "")).strip() or None
    if not sender or sender not in existing[2] or not text.strip():
        return None

    saved = _run("INSERT OR IGNORE INTO custom_group_messages "
                 "(group_id, sender, message, msg_uid) VALUES (?, ?, ?, ?)",
                 (gid, sender, text, uid))
    if saved == 0:
        return None                      # duplicate message
    return {"kind": "message", "gid": gid, "name": existing[0],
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
    style.center_window(dlg, 460, 600)

    _dialog_header(dlg, "Create Group",
                   "Name your group and choose who to add.")

    # footer first so it never gets pushed out of view
    btns = _footer(dlg)

    body = tk.Frame(dlg, bg=style.BG)
    body.pack(fill="both", expand=True, padx=20, pady=(14, 0))

    _field_label(body, "Group name").pack(anchor="w")
    name_var = tk.StringVar(value=f"{my_dept} Team" if my_dept else "")
    style.make_entry(body, textvariable=name_var).pack(
        fill="x", pady=(4, 12), ipady=5)

    # ---- members header: label + live count
    head = tk.Frame(body, bg=style.BG)
    head.pack(fill="x")
    _field_label(head, "Members").pack(side="left")
    count_lbl = tk.Label(head, text="0 selected", font=style.SMALL_FONT,
                         bg=style.BG, fg=_MUTED)
    count_lbl.pack(side="right")

    # ---- search box
    search_var = tk.StringVar()
    style.make_entry(body, textvariable=search_var).pack(
        fill="x", pady=(4, 6), ipady=4)

    # ---- quick actions
    quick = tk.Frame(body, bg=style.BG)
    quick.pack(fill="x", pady=(0, 6))

    holder, lb = _make_listbox(body, "multiple")
    holder.pack(fill="both", expand=True, pady=(0, 6))

    selected = set()
    visible = []

    def update_count():
        n = len(selected)
        count_lbl.config(text=f"{n} selected")

    def refresh(*_):
        q = search_var.get().strip().lower()
        lb.delete(0, "end")
        visible[:] = [n for n in names
                      if not q or q in n.lower()
                      or q in dept_map.get(n, "").lower()]
        for i, n in enumerate(visible):
            dept = dept_map.get(n, "")
            lb.insert("end", f"  {n}   ({dept})" if dept else f"  {n}")
            if n in selected:
                lb.selection_set(i)
        update_count()

    def on_select(_event=None):
        current = set(lb.curselection())
        for i, n in enumerate(visible):
            if i in current:
                selected.add(n)
            else:
                selected.discard(n)
        update_count()

    def select_department():
        selected.clear()
        for n in names:
            if my_dept and dept_map.get(n, "").lower() == my_dept.lower():
                selected.add(n)
        refresh()

    def select_all():
        selected.update(visible)
        refresh()

    def clear_all():
        selected.clear()
        refresh()

    lb.bind("<<ListboxSelect>>", on_select)
    search_var.trace_add("write", refresh)

    if my_dept:
        style.make_button(quick, "My department", select_department,
                          kind="secondary", pady=2,
                          font=style.SMALL_FONT).pack(side="left")
    style.make_button(quick, "Select all", select_all, kind="secondary",
                      pady=2, font=style.SMALL_FONT).pack(side="left",
                                                          padx=(6, 0))
    style.make_button(quick, "Clear", clear_all, kind="secondary", pady=2,
                      font=style.SMALL_FONT).pack(side="left", padx=(6, 0))

    if my_dept:
        select_department()
    else:
        refresh()

    error = tk.Label(body, text="", bg=style.BG, fg=style.RED,
                     font=style.SMALL_FONT)
    error.pack(anchor="w", pady=(0, 4))

    def create():
        name = name_var.get().strip()
        chosen = [n for n in names if n in selected]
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

    style.make_button(btns, "Create group", create, kind="primary",
                      width=13).pack(side="right", padx=(6, 0))
    style.make_button(btns, "Cancel", dlg.destroy, kind="secondary",
                      width=10).pack(side="right")
    try:
        dlg.grab_set()
    except tk.TclError:
        pass


# -------------------------------------------------------------- group window
class GroupWindow:
    def __init__(self, parent, local_user, gid, send_json, chat_view_cls,
                 font_size, on_changed=None):
        self.local = local_user
        self.gid = gid
        self.send_json = send_json
        self.on_changed = on_changed

        self.top = tk.Toplevel(parent)
        name, _creator, members = get_group(gid)
        self.top.title(name)
        self.top.configure(bg=style.BG)
        style.center_window(self.top, 640, 600)
        self.top.minsize(460, 420)
        self.top.protocol("WM_DELETE_WINDOW", self.close)

        # ---- header: title + member count on the left, button on the right
        header = tk.Frame(self.top, bg=style.CARD)
        header.pack(fill="x")
        titles = tk.Frame(header, bg=style.CARD)
        titles.pack(side="left", padx=18, pady=10)
        tk.Label(titles, text=f"👥  {name}", font=style.HEADING_FONT,
                 bg=style.CARD, fg=style.WHITE).pack(anchor="w")
        self.subtitle = tk.Label(
            titles, text=self._member_text(len(members)),
            font=style.SMALL_FONT, bg=style.CARD, fg=_MUTED)
        self.subtitle.pack(anchor="w")
        style.make_button(header, "Members", self.show_members,
                          kind="secondary", pady=3,
                          font=style.SMALL_FONT).pack(side="right", padx=16)
        tk.Frame(self.top, bg=style.BORDER, height=1).pack(fill="x")

        # ---- input area (pinned to bottom)
        bottom = tk.Frame(self.top, bg=style.CARD)
        bottom.pack(side="bottom", fill="x")
        tk.Frame(bottom, bg=style.BORDER, height=1).pack(fill="x")
        row = tk.Frame(bottom, bg=style.CARD)
        row.pack(fill="x", padx=12, pady=10)

        # ---- status / hint line
        self.status = tk.Label(self.top, text=_HINT, font=style.SMALL_FONT,
                               bg=style.BG, fg=_MUTED, anchor="w")
        self.status.pack(side="bottom", fill="x", padx=14, pady=(4, 2))

        self.view = chat_view_cls(self.top, font_size)
        self.view.pack(fill="both", expand=True, padx=10, pady=(10, 4))

        self.box = tk.Text(row, font=(style.FONT, font_size), width=1,
                           height=3, wrap="word", bg=style.INPUT_BG,
                           fg=style.BLACK, insertbackground=style.BLACK,
                           relief="flat", padx=10, pady=8,
                           highlightthickness=1,
                           highlightbackground=style.BORDER,
                           highlightcolor=style.ACCENT)
        self.box.pack(side="left", fill="x", expand=True)
        style.make_button(row, "Send", self.send, kind="primary").pack(
            side="right", padx=(10, 0))
        self.box.bind("<Return>", self._on_enter)
        self.box.focus_set()

        for sender, text, ts in get_messages(gid):
            self._show(sender, text, ts)

    @staticmethod
    def _member_text(n):
        return f"{n} member{'s' if n != 1 else ''}"

    def _set_status(self, text="", error=False):
        try:
            if text:
                self.status.config(text=text, fg=style.RED if error else _MUTED)
            else:
                self.status.config(text=_HINT, fg=_MUTED)
        except tk.TclError:
            pass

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
                if failed:
                    self._set_status(
                        "Not delivered (offline): " + ", ".join(failed),
                        error=True)
                else:
                    self._set_status()

            try:
                self.top.after(0, done)
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=worker, daemon=True).start()

    def show_members(self):
        open_members_dialog(self.top, self.local, self.gid, self.send_json,
                            self.after_change)

    def after_change(self):
        group = get_group(self.gid)
        if not group or self.local not in group[2]:
            self.close()
        else:
            try:
                self.subtitle.config(text=self._member_text(len(group[2])))
            except tk.TclError:
                pass
        if self.on_changed:
            self.on_changed()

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
                      font_size, on_changed=None):
    existing = get_window(gid)
    if existing:
        existing.top.deiconify()
        existing.top.lift()
        return existing
    if not get_group(gid):
        return None
    win = GroupWindow(parent, local_user, gid, send_json, chat_view_cls,
                      font_size, on_changed)
    _windows[gid] = win
    return win