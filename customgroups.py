import json
import sqlite3
import threading
import time
import tkinter as tk
import uuid
from datetime import datetime, timezone
from tkinter import messagebox

import groupfiles
import style
import uikit as ui

_DB = None
_windows = {}
_outbox_stop = threading.Event()

OUTBOX_KEEP_DAYS = 30
OUTBOX_RETRY_SECONDS = 5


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
        # messages waiting for an offline member (kept on the sender's side)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS custom_group_outbox (
                msg_uid TEXT NOT NULL,
                member TEXT NOT NULL,
                sender TEXT NOT NULL,
                group_id TEXT NOT NULL,
                message TEXT NOT NULL,
                created REAL NOT NULL,
                PRIMARY KEY (msg_uid, member)
            )""")
        # which user already received which message (stops double delivery)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS custom_group_received (
                msg_uid TEXT NOT NULL,
                member TEXT NOT NULL,
                PRIMARY KEY (msg_uid, member)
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


# ------------------------------------------- offline members (outbox)
def queue_pending(local_user, gid, uid, text, names):
    """Remember a message for members who were offline."""
    for member in names:
        _run("INSERT OR IGNORE INTO custom_group_outbox "
             "(msg_uid, member, sender, group_id, message, created) "
             "VALUES (?, ?, ?, ?, ?, ?)",
             (uid, member, local_user, gid, text, time.time()))


def flush_outbox(send_json, local_user):
    """Tries to deliver every waiting message of this user."""
    rows = _run("SELECT msg_uid, member, group_id, message, created "
                "FROM custom_group_outbox WHERE sender = ? "
                "ORDER BY created", (local_user,), fetch=True)
    for uid, member, gid, text, created in rows:
        group = get_group(gid)
        expired = time.time() - created > OUTBOX_KEEP_DAYS * 86400
        if not group or member not in group[2] or expired:
            done = True                  # group gone / member removed
        else:
            name, creator, members = group
            done = send_json(member, {
                "type": "cgroup_msg", "gid": gid, "name": name,
                "creator": creator, "members": members,
                "text": text, "id": uid})
        if done:
            _run("DELETE FROM custom_group_outbox "
                 "WHERE msg_uid = ? AND member = ?", (uid, member))


def start_outbox(send_json, local_user):
    """Call once after login: retries waiting messages in the background."""
    global _outbox_stop
    _outbox_stop.set()
    _outbox_stop = stop = threading.Event()

    def loop():
        while not stop.wait(OUTBOX_RETRY_SECONDS):
            try:
                flush_outbox(send_json, local_user)
            except Exception as e:
                print("[CGROUP] Outbox error:", e)

    threading.Thread(target=loop, daemon=True).start()


def stop_outbox():
    _outbox_stop.set()


def delete_group_local(gid):
    _run("DELETE FROM custom_groups WHERE group_id = ?", (gid,))
    _run("DELETE FROM custom_group_messages WHERE group_id = ?", (gid,))
    _run("DELETE FROM custom_group_outbox WHERE group_id = ?", (gid,))


def _broadcast_sync(send_json, local_user, gid, name, creator, members,
                    targets):
    obj = {"type": "cgroup_sync", "gid": gid, "name": name,
           "creator": creator, "members": members}
    for target in targets:
        if target != local_user:
            send_json(target, dict(obj))


def add_members(send_json, local_user, gid, names):
    """Creator only. Adds the names and tells everyone (new members too).
    Returns True if somebody new was added.  Calling it again for a user who
    is already a member just sends the group to that user once more."""
    group = get_group(gid)
    if not group:
        return False
    name, creator, members = group
    if local_user != creator:
        return False
    new = [n for n in dict.fromkeys(names) if n and n not in members]
    new_members = members + new
    if new:
        upsert_group(gid, name, creator, new_members)
    threading.Thread(
        target=_broadcast_sync,
        args=(send_json, local_user, gid, name, creator, new_members,
              new_members),
        daemon=True).start()
    return bool(new)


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
                # Delete only if my copy still lists me. If the row already
                # lacks me, another app sharing this database (same-PC
                # testing) has updated it, and deleting would destroy the
                # creator's group.
                if local_user in existing[2]:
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

    _run("INSERT OR IGNORE INTO custom_group_messages "
         "(group_id, sender, message, msg_uid) VALUES (?, ?, ?, ?)",
         (gid, sender, text, uid))
    if uid:
        # Checked per user, so two copies of the app sharing one database
        # (testing on one PC) still show the message live.
        first = _run("INSERT OR IGNORE INTO custom_group_received "
                     "(msg_uid, member) VALUES (?, ?)", (uid, local_user))
        if first == 0:
            return None                  # this user already got it (retry)
    return {"kind": "message", "gid": gid, "name": existing[0],
            "sender": sender, "text": text}


# ----------- members dialog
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
    style.center_window(dlg, 520, 500)

    count = len(members)
    ui.dialog_header(dlg, "Group Members",
                     f"{name}  •  {count} member{'s' if count != 1 else ''}")

    def finish():
        dlg.destroy()
        on_changed()

    def remove_selected():
        names = [n for n in member_list.chosen_keys() if n != creator]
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

    # footer first so it always stays visible
    bar = ui.footer(dlg)
    if is_creator:
        ui.button_bar(bar, [("Close", dlg.destroy, "secondary"),
                            ("Delete group", do_delete, "secondary"),
                            ("Remove selected", remove_selected, "secondary")])
        tk.Label(dlg, text="Select members to remove them from this group.",
                 font=style.SMALL_FONT, bg=style.BG, fg=ui.MUTED,
                 padx=0).pack(side="bottom", anchor="w", padx=ui.MARGIN,
                              pady=(0, 8))
    else:
        ui.button_bar(bar, [("Close", dlg.destroy, "secondary"),
                            ("Leave group", do_leave, "secondary")])

    dept_map = departments()
    rows = []
    for m in sorted(members,
                    key=lambda x: (x != creator, x != local_user, x.lower())):
        parts = [p for p in (dept_map.get(m, ""),
                             "You" if m == local_user else "") if p]
        rows.append({"key": m, "name": m, "sub": "  •  ".join(parts),
                     "badge": "Creator" if m == creator else ""})
    member_list = ui.MemberList(dlg, selectable=is_creator,
                                empty_text="No members")
    member_list.pack(fill="both", expand=True, padx=ui.MARGIN, pady=(16, 8))
    member_list.set_rows(rows)


# ------------------------------------------------------------- create dialog
def open_create_dialog(parent, local_user, get_candidates, send_json,
                       on_created, allow_empty=None):
    dept_map = departments()
    my_dept = dept_map.get(local_user, "")
    names = sorted((set(get_candidates()) | set(dept_map)) - {local_user},
                   key=str.lower)

    dlg = tk.Toplevel(parent)
    dlg.title("Create Group")
    dlg.configure(bg=style.BG)
    dlg.transient(parent)
    style.center_window(dlg, 480, 640)

    ui.dialog_header(dlg, "Create Group",
                     "Name your group and choose who to add.")

    # footer first so it never gets pushed out of view
    bar = ui.footer(dlg)

    body = tk.Frame(dlg, bg=style.BG)
    body.pack(fill="both", expand=True, padx=ui.MARGIN, pady=(16, 0))

    ui.field_label(body, "Group name").pack(anchor="w")
    name_var = tk.StringVar(value=f"{my_dept} Team" if my_dept else "")
    ui.make_input(body, name_var, "e.g. Design Team").pack(
        fill="x", pady=(6, 16))

    def pick_department(picker):
        picker.set_selected(
            n for n in names
            if my_dept and dept_map.get(n, "").lower() == my_dept.lower())

    quick = []
    if my_dept:
        quick.append(("My department", pick_department))
    quick += [("Select all", lambda p: p.select_all()),
              ("Clear", lambda p: p.clear())]

    picker = ui.Picker(body, names, title="Members",
                       sub=lambda n: dept_map.get(n, ""),
                       placeholder="Search by name or department...",
                       quick=quick)
    picker.frame.pack(fill="both", expand=True)
    if my_dept:
        pick_department(picker)

    error = tk.Label(body, text="", bg=style.BG, fg=style.RED,
                     font=style.SMALL_FONT, padx=0)
    # packed before the list so the message is never squeezed out of view
    error.pack(side="bottom", anchor="w", pady=(6, 6), before=picker.frame)

    def create():
        name = name_var.get().strip()
        chosen = picker.chosen()
        if not name:
            error.config(text="Enter a group name.")
            return
        if not chosen and not (allow_empty and allow_empty()):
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

    ui.button_bar(bar, [("Cancel", dlg.destroy, "secondary"),
                        ("Create group", create, "primary")])
    # (buttons share the row equally, same as every other dialog)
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
        style.center_window(self.top, 720, 600)
        self.top.minsize(520, 440)
        self.top.protocol("WM_DELETE_WINDOW", self.close)

        # ---- header
        self.subtitle, actions = ui.window_header(
            self.top, name, self._member_text(len(members)))
        ui.header_button(actions, "Members", self.show_members)
        ui.header_button(actions, "🗑 Delete chat", self.delete_chat)

        # ---- composer (packed before the chat so it stays visible)
        self.box, self.status = ui.build_composer(
            self.top, font_size, f"Message {name}...", self.send)
        groupfiles.add_button(self.box, self.attach_files)

        # ---- messages
        self.view = chat_view_cls(self.top, font_size)
        self.view.pack(fill="both", expand=True, padx=ui.MARGIN,
                       pady=(12, 4))

        for sender, text, ts in get_messages(gid):
            self._show(sender, text, ts)
        self.box.focus_set()

    @staticmethod
    def _member_text(n):
        return f"{n} member{'s' if n != 1 else ''}"

    def _show(self, sender, text, ts=None):
        is_me = sender == self.local
        shown = text if is_me else f"{sender}\n{text}"
        when = _local(ts)
        self.view.add_message(shown, when.strftime("%I:%M %p"), is_me,
                              day=when.date(),
                              actions=groupfiles.actions(self.top, text))

    def send(self):
        text = self.box.value()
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

        self.box.clear()
        self._show(self.local, text)

        def worker():
            failed = send_to_members(self.send_json, self.local, self.gid,
                                     "cgroup_msg", text, uid)
            if failed:                   # offline: deliver when they are back
                try:
                    queue_pending(self.local, self.gid, uid, text, failed)
                except sqlite3.Error as e:
                    print("[CGROUP] Could not queue message:", e)

            def done():
                if failed:
                    ui.set_status(self.status,
                                  "Offline, will be delivered later: "
                                  + ", ".join(failed))
                else:
                    ui.set_status(self.status)

            try:
                self.top.after(0, done)
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=worker, daemon=True).start()

    def delete_chat(self):
        if not messagebox.askyesno(
                "Delete chat",
                "Delete the whole chat history of this group on this PC?\n"
                "Other members keep their copy. This cannot be undone.",
                icon="warning", parent=self.top):
            return
        try:
            _run("DELETE FROM custom_group_messages WHERE group_id = ?",
                 (self.gid,))
        except sqlite3.Error as e:
            messagebox.showerror("Database Error", str(e), parent=self.top)
            return
        self.view.clear()
        groupfiles.delete_files(self.top, self.local, self.gid)
        ui.set_status(self.status, "Chat history deleted.")

    def attach_files(self):
        group = get_group(self.gid)
        if not group:
            return

        def sent(uid, text):
            _run("INSERT OR IGNORE INTO custom_group_messages "
                 "(group_id, sender, message, msg_uid) VALUES (?, ?, ?, ?)",
                 (self.gid, self.local, text, uid))
            if self.top.winfo_exists():
                self._show(self.local, text)

        groupfiles.send_files(self, self.local, self.gid, group[0],
                              group[2], sent)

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