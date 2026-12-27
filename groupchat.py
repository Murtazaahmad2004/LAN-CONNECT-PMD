import sqlite3
import threading
import tkinter as tk
import uuid
from datetime import datetime, timezone
from tkinter import messagebox

import groupfiles
import style
import uikit as ui

GROUP_ID = "general"
GROUP_NAME = "General Group"
UNREAD_KEY = "__group__"  # key used in home.py's `unread` dict
MAX_MEMBERS = 200
MAX_NAME_LEN = 100

_DB = None
_window = None


# ==========================================================================
# Database
# ==========================================================================
def _connect():
    return sqlite3.connect(_DB, timeout=30)


def _q(sql, args=()):
    conn = _connect()
    try:
        rows = conn.execute(sql, args).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _clean(name):
    """Trims a user name and collapses repeated spaces."""
    return " ".join(str(name).split())[:MAX_NAME_LEN]


def _add_column(conn, table, column, definition):
    columns = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init(db_path):
    """Call once from home.py, next to sharedfiles.init().
    Creates the tables and upgrades tables made by an older version."""
    global _DB
    _DB = db_path
    conn = _connect()
    try:
        conn.execute("""CREATE TABLE IF NOT EXISTS group_members (
                            viewer TEXT NOT NULL, group_id TEXT NOT NULL,
                            member TEXT NOT NULL, added_by TEXT, added_at TEXT,
                            PRIMARY KEY (viewer, group_id, member))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS group_messages (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            viewer TEXT NOT NULL, group_id TEXT NOT NULL,
                            uid TEXT NOT NULL, sender TEXT NOT NULL,
                            message TEXT NOT NULL,
                            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                            kind TEXT NOT NULL DEFAULT 'message',
                            UNIQUE (viewer, group_id, uid))""")

        # upgrade tables created by the first version
        _add_column(conn, "group_members", "added_by", "TEXT")
        _add_column(conn, "group_members", "added_at", "TEXT")
        _add_column(conn, "group_messages", "kind", "TEXT NOT NULL DEFAULT 'message'")

        # remove duplicate members that differ only in upper/lower case,
        # then make such duplicates impossible
        conn.execute("""DELETE FROM group_members WHERE rowid NOT IN (
                            SELECT MIN(rowid) FROM group_members
                            GROUP BY viewer, group_id, member COLLATE NOCASE)""")
        conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_group_members_nocase
                        ON group_members (viewer, group_id, member COLLATE NOCASE)""")
        conn.execute("""CREATE INDEX IF NOT EXISTS idx_group_messages_order
                        ON group_messages (viewer, group_id, id)""")
        conn.commit()
    finally:
        conn.close()


def get_members(me):
    rows = _q(
        "SELECT member FROM group_members WHERE viewer=? AND group_id=? "
        "ORDER BY member COLLATE NOCASE",
        (me, GROUP_ID),
    )
    return [r[0] for r in rows]


def add_members(me, names, added_by=None):
    """Saves the names as members.  Returns only the names that were really
    new (a name that is already a member is never stored twice)."""
    clean, seen = [], set()
    for name in names:
        name = _clean(name)
        if name and name.lower() not in seen:
            seen.add(name.lower())
            clean.append(name)
    if not clean:
        return []

    added = []
    conn = _connect()
    try:
        for name in clean:
            cur = conn.execute(
                "INSERT OR IGNORE INTO group_members "
                "(viewer, group_id, member, added_by, added_at) VALUES (?,?,?,?,?)",
                (me, GROUP_ID, name, added_by, _now()),
            )
            if cur.rowcount:
                added.append(name)
        conn.commit()
    finally:
        conn.close()
    return added


def remove_members(me, names):
    """Removes the given names from this viewer's member list."""
    conn = _connect()
    try:
        for name in names:
            conn.execute(
                "DELETE FROM group_members "
                "WHERE viewer=? AND group_id=? AND member=? COLLATE NOCASE",
                (me, GROUP_ID, _clean(name)))
        conn.commit()
    finally:
        conn.close()


def save_message(me, uid, sender, text, kind="message"):
    """Stores one message.  Returns True if it is new, False if a message with
    this uid was stored before (so nothing is ever saved twice)."""
    conn = _connect()
    try:
        cur = conn.execute(
            "INSERT OR IGNORE INTO group_messages "
            "(viewer, group_id, uid, sender, message, kind, timestamp) "
            "VALUES (?,?,?,?,?,?,?)",
            (me, GROUP_ID, uid, sender, text, kind, _now()),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def get_history(me, after_id=0):
    """Rows (id, sender, message, timestamp, kind) newer than `after_id`."""
    return _q(
        "SELECT id, sender, message, timestamp, kind FROM group_messages "
        "WHERE viewer=? AND group_id=? AND id>? ORDER BY id ASC",
        (me, GROUP_ID, after_id),
    )


def handle_incoming(me, msg):
    """Called by home.py (network thread) for 'group_sync' / 'group_msg'.
    Returns {'kind': 'sync'} or {'kind': 'msg', 'sender', 'text'} or None."""
    kind = msg.get("type")
    sender = _clean(msg.get("from", ""))
    if not sender:
        return None

    if kind == "group_sync":
        removed = [_clean(n) for n in (msg.get("removed") or []) if _clean(n)]
        if removed:
            sync_id = str(msg.get("sync_id", "")).strip()

            # I am the one who was removed: clear my member list
            if any(n.lower() == me.lower() for n in removed):
                remove_members(me, get_members(me))
                return {"kind": "removed"}

            remove_members(me, removed)
            add_members(
                me,
                [str(n) for n in (msg.get("members") or [])][:MAX_MEMBERS],
                added_by=sender,
            )
            if sync_id:
                if len(removed) == 1 and removed[0].lower() == sender.lower():
                    text = f"{sender} left the group"
                else:
                    text = f"{sender} removed {', '.join(removed)}"
                save_message(me, f"sys-{sync_id}", sender, text, kind="system")
            return {"kind": "sync"}

        names = [str(n) for n in (msg.get("members") or [])][:MAX_MEMBERS]
        add_members(me, [sender, me])
        add_members(me, names, added_by=sender)

        # "Ali added you, Sara" - the same sync_id is never shown twice
        added = [_clean(n) for n in (msg.get("added") or []) if _clean(n)]
        sync_id = str(msg.get("sync_id", "")).strip()
        if added and sync_id:
            shown = ["you" if n.lower() == me.lower() else n for n in added]
            save_message(
                me,
                f"sys-{sync_id}",
                sender,
                f"{sender} added {', '.join(shown)}",
                kind="system",
            )
        return {"kind": "sync"}

    if kind == "group_msg":
        text = str(msg.get("text", ""))
        uid = str(msg.get("id", "")).strip() or uuid.uuid4().hex
        if not text.strip():
            return None
        add_members(me, [me, sender])
        if not save_message(me, uid, sender, text):
            return None
        return {"kind": "msg", "sender": sender, "text": text}

    return None


def _local(ts=None):
    if ts is None:
        return datetime.now()
    try:
        return (
            datetime.strptime(str(ts)[:19], "%Y-%m-%d %H:%M:%S")
            .replace(tzinfo=timezone.utc)
            .astimezone()
        )
    except ValueError:
        return datetime.now()


def _deliver(send_json, names, payload, done=None):
    """Sends `payload` to every name in a background thread.
    done(ok_list, failed_list) is called when finished."""

    def work():
        ok, failed = [], []
        for name in names:
            try:
                good = send_json(name, dict(payload))
            except Exception as e:
                print(f"[GROUP] Could not send to {name}: {e}")
                good = False
            (ok if good else failed).append(name)
        if done:
            done(ok, failed)

    threading.Thread(target=work, daemon=True).start()


# ==========================================================================
# Window
# ==========================================================================
def open_group_window(parent, me, discovery, send_json, chat_view_cls, font_size=13):
    """send_json(name, dict) -> bool   (MessageService.send_json in home.py)
    chat_view_cls: the ChatView class of home.py (bubbles)."""
    global _window
    try:
        if _window is not None and _window.top.winfo_exists():
            _window.top.deiconify()
            _window.top.lift()
            _window.top.focus_force()
            return _window
    except tk.TclError:
        pass
    _window = GroupWindow(parent, me, discovery, send_json, chat_view_cls, font_size)
    return _window


def window_open():
    """The open GroupWindow or None."""
    try:
        if _window is not None and _window.top.winfo_exists():
            return _window
    except tk.TclError:
        pass
    return None


class GroupWindow:
    def __init__(self, parent, me, discovery, send_json, chat_view_cls, font_size):
        self.me, self.discovery, self.send_json = me, discovery, send_json
        self.last_id = 0  # id of the last message shown
        add_members(me, [me])  # the first person to open it is a member

        self.top = tk.Toplevel(parent)
        top = self.top
        top.title(GROUP_NAME)
        top.configure(bg=style.BG)
        top.minsize(520, 440)
        try:
            style.set_app_icon(top)
        except Exception:
            pass
        try:
            style.center_window(top, 720, 600)
        except Exception:
            top.geometry("720x600")

        # ---- header
        self.members_label, actions = ui.window_header(top, GROUP_NAME)
        ui.header_button(actions, "＋ Add", self.add_members_dialog, "primary")
        ui.header_button(actions, "Remove", self.remove_dialog)
        ui.header_button(actions, "Leave", self.leave_group)
        ui.header_button(actions, "🗑 Delete chat", self.delete_chat)

        # ---- composer (packed before the chat so it stays visible)
        self.input, self.status = ui.build_composer(
            top, font_size, f"Message {GROUP_NAME}...", self.send)
        groupfiles.add_button(self.input, self.attach_files)

        # ---- messages
        self.chat = chat_view_cls(top, font_size)
        self.chat.pack(fill="both", expand=True, padx=ui.MARGIN, pady=(12, 4))

        self.sync_new()  # shows the saved history
        top.protocol("WM_DELETE_WINDOW", self.close)
        top.bind("<Escape>", lambda e: self.close())
        self.input.focus_set()

    # ---------------- helpers ----------------
    def ui(self, fn):
        try:
            self.top.after(0, fn)
        except (tk.TclError, RuntimeError):
            pass

    def close(self):
        global _window
        _window = None
        try:
            self.top.destroy()
        except tk.TclError:
            pass

    def is_active(self):
        try:
            return (
                self.top.state() in ("normal", "zoomed")
                and self.top.focus_displayof() is not None
            )
        except tk.TclError:
            return False

    def refresh_members(self):
        members = get_members(self.me)
        names = [("You" if m.lower() == self.me.lower() else m) for m in members]
        names.sort(key=lambda n: (n != "You", n.lower()))
        preview = ", ".join(names[:4])
        if len(names) > 4:
            preview += f" +{len(names) - 4} more"
        word = "member" if len(members) == 1 else "members"
        self.members_label.config(text=f"{len(members)} {word}  •  {preview}")

    def add_line(self, sender, text, ts=None, kind="message"):
        moment = _local(ts)
        time_text = moment.strftime("%I:%M %p")
        if kind == "system":
            if hasattr(self.chat, "add_notice"):
                self.chat.add_notice(text, day=moment.date())
            else:
                self.chat.add_message(f"ℹ  {text}", time_text, False,
                                      day=moment.date())
            return
        is_me = sender == self.me
        shown = text if is_me else f"{sender}\n{text}"
        self.chat.add_message(shown, time_text, is_me, day=moment.date(),
                              actions=groupfiles.actions(self.top, text))

    def sync_new(self):
        """Shows every saved message that is not on the screen yet and updates
        the member list.  The database is the single source, so nothing can be
        shown twice."""
        for rid, sender, text, ts, kind in get_history(self.me, self.last_id):
            self.last_id = rid
            self.add_line(sender, text, ts, kind)
        self.refresh_members()

    # ---------------- called from home.py ----------------
    def on_message(self, sender=None, text=None):
        self.sync_new()  # the message is already saved

    def on_members_changed(self):
        self.sync_new()

    # ---------------- delete history ----------------
    def delete_chat(self):
        if not messagebox.askyesno(
                "Delete chat",
                "Delete the whole chat history of this group on this PC?\n"
                "Other members keep their copy. This cannot be undone.",
                icon="warning", parent=self.top):
            return
        try:
            _q("DELETE FROM group_messages WHERE viewer=? AND group_id=?",
               (self.me, GROUP_ID))
        except sqlite3.Error as e:
            messagebox.showerror("Database Error", str(e), parent=self.top)
            return
        self.chat.clear()
        groupfiles.delete_files(self.top, self.me, GROUP_ID)
        ui.set_status(self.status, "Chat history deleted.")

    # ---------------- sending ----------------
    def attach_files(self):
        def sent(uid, text):
            save_message(self.me, uid, self.me, text)
            if self.top.winfo_exists():
                self.sync_new()

        groupfiles.send_files(self, self.me, GROUP_ID, GROUP_NAME,
                              get_members(self.me), sent)

    def send(self):
        text = self.input.value()
        if not text:
            return
        targets = [m for m in get_members(self.me) if m.lower() != self.me.lower()]
        if not targets:
            messagebox.showinfo(
                GROUP_NAME,
                "There are no other members in the group yet.\n\n"
                "Click '＋ Add' to add the users who are online.",
                parent=self.top,
            )
            return

        uid = uuid.uuid4().hex
        try:
            save_message(self.me, uid, self.me, text)
        except sqlite3.Error as e:
            messagebox.showerror("Database Error", str(e), parent=self.top)
            return

        self.sync_new()
        self.input.clear()
        ui.set_status(self.status, "Sending...")

        def done(ok, failed):
            if failed:
                self.ui(lambda: ui.set_status(
                    self.status,
                    "Not delivered (offline): " + ", ".join(failed),
                    error=True))
            else:
                self.ui(lambda: ui.set_status(
                    self.status, f"Delivered to {len(ok)} member(s)."))

        _deliver(
            self.send_json,
            targets,
            {"type": "group_msg", "id": uid, "group": GROUP_ID, "text": text},
            done,
        )

    # ---------------- shared dialog skeleton ----------------
    def _picker_dialog(self, title, subtitle, items, sub, empty_text,
                       action_text, on_action, quick=()):
        """Builds an add/remove dialog: header, searchable list, buttons."""
        dlg = tk.Toplevel(self.top)
        dlg.title(title)
        dlg.configure(bg=style.BG)
        dlg.transient(self.top)
        try:
            style.center_window(dlg, 440, 560)
        except Exception:
            dlg.geometry("440x560")

        ui.dialog_header(dlg, title, subtitle)
        bar = ui.footer(dlg)

        if not items:
            ui.button_bar(bar, [("Close", dlg.destroy, "secondary")])
            tk.Label(dlg, text=empty_text, bg=style.BG, fg=ui.MUTED,
                     justify="center", font=style.INPUT_FONT).pack(
                expand=True, padx=20, pady=20)
        else:
            body = tk.Frame(dlg, bg=style.BG)
            body.pack(fill="both", expand=True, padx=ui.MARGIN, pady=(16, 0))
            picker = ui.Picker(body, items, title="Users", sub=sub,
                               placeholder="Search by name...", quick=quick)
            picker.frame.pack(fill="both", expand=True, pady=(0, 4))

            def run():
                chosen = picker.chosen()
                if not chosen:
                    messagebox.showinfo(
                        GROUP_NAME, "Please select at least one user.",
                        parent=dlg)
                    return
                if on_action(dlg, chosen):
                    dlg.destroy()

            ui.button_bar(bar, [("Cancel", dlg.destroy, "secondary"),
                                (action_text, run, "primary")])
        try:
            dlg.grab_set()
        except tk.TclError:
            pass

    # ---------------- add members ----------------
    def add_members_dialog(self):
        current = {m.lower() for m in get_members(self.me)}
        online = {}
        for u in self.discovery.get_users():
            name = _clean(u.get("username") or "")
            status = u.get("status", "Offline")
            if (
                name
                and name.lower() != self.me.lower()
                and status != "Offline"
                and name.lower() not in current
            ):
                online[name] = status
        names = sorted(online, key=str.lower)

        def sub(n):
            return {"Busy": "Busy", "Inactive": "Away"}.get(online[n], "Online")

        def on_action(dlg, chosen):
            self.add_chosen(chosen)
            return True

        self._picker_dialog(
            "Add new members", "Users who are online and not in the group yet.",
            names, sub,
            "No other user is online right now,\n"
            "or everyone online is already in the group.",
            "Add selected", on_action,
            quick=[("Select all", lambda p: p.select_all()),
                   ("Clear", lambda p: p.clear())])

    def add_chosen(self, chosen):
        sync_id = uuid.uuid4().hex
        try:
            add_members(self.me, [self.me])
            newly = add_members(self.me, chosen, added_by=self.me)
            if not newly:
                ui.set_status(self.status,
                              "Selected user(s) are already members.")
                return
            everyone = get_members(self.me)
            save_message(
                self.me,
                f"sys-{sync_id}",
                self.me,
                f"You added {', '.join(newly)}",
                kind="system",
            )
        except sqlite3.Error as e:
            messagebox.showerror("Database Error", str(e), parent=self.top)
            return

        self.sync_new()
        ui.set_status(self.status, "Adding " + ", ".join(newly) + "...")

        def done(ok, failed):
            msg = "Added: " + ", ".join(newly) + "."
            if failed:
                msg += "  Could not reach: " + ", ".join(failed) + "."
            self.ui(lambda: ui.set_status(self.status, msg))

        # every member (new and old) gets the full member list
        _deliver(
            self.send_json,
            [m for m in everyone if m.lower() != self.me.lower()],
            {
                "type": "group_sync",
                "group": GROUP_ID,
                "members": everyone,
                "added": newly,
                "sync_id": sync_id,
            },
            done,
        )

    # ---------------- remove members / leave ----------------
    def remove_dialog(self):
        names = [m for m in get_members(self.me) if m.lower() != self.me.lower()]

        def on_action(dlg, chosen):
            if messagebox.askyesno(
                "Remove members",
                "Remove from the group:\n\n" + "\n".join(chosen),
                parent=dlg,
            ):
                self.remove_chosen(chosen)
                return True
            return False

        self._picker_dialog(
            "Remove members", "Choose who to remove from the group.",
            names, None,
            "There are no other members to remove.",
            "Remove selected", on_action,
            quick=[("Select all", lambda p: p.select_all()),
                   ("Clear", lambda p: p.clear())])

    def remove_chosen(self, chosen):
        sync_id = uuid.uuid4().hex
        try:
            before = get_members(self.me)
            remove_members(self.me, chosen)
            remaining = get_members(self.me)
            save_message(
                self.me,
                f"sys-{sync_id}",
                self.me,
                f"You removed {', '.join(chosen)}",
                kind="system",
            )
        except sqlite3.Error as e:
            messagebox.showerror("Database Error", str(e), parent=self.top)
            return

        self.sync_new()
        ui.set_status(self.status, "Removing " + ", ".join(chosen) + "...")

        def done(ok, failed):
            msg = "Removed: " + ", ".join(chosen) + "."
            if failed:
                msg += "  Could not reach: " + ", ".join(failed) + "."
            self.ui(lambda: ui.set_status(self.status, msg))

        # removed people are told too, so their group is cleared
        _deliver(
            self.send_json,
            [m for m in before if m.lower() != self.me.lower()],
            {
                "type": "group_sync",
                "group": GROUP_ID,
                "members": remaining,
                "removed": chosen,
                "sync_id": sync_id,
            },
            done,
        )

    def leave_group(self):
        if not messagebox.askyesno(
            GROUP_NAME, "Leave the General Group?", parent=self.top
        ):
            return
        sync_id = uuid.uuid4().hex
        others = [m for m in get_members(self.me) if m.lower() != self.me.lower()]
        remove_members(self.me, get_members(self.me))
        _deliver(
            self.send_json,
            others,
            {
                "type": "group_sync",
                "group": GROUP_ID,
                "members": others,
                "removed": [self.me],
                "sync_id": sync_id,
            },
        )
        self.close()