"""File sharing inside the General Group and custom groups.

The file goes to every other member over the same peer-to-peer transfer as a
personal chat; the transfer header carries the group id, so the receiver shows
it in the group instead of the personal chat.
"""
import os
import re
import sqlite3
import threading
import tkinter as tk
import uuid
from tkinter import filedialog, messagebox

import filestore
import filetransfer
import msgdelete
import style
import uikit as ui

_service = None             # MessageService of home.py
_db = None
_FILE_LINE = re.compile(r"^📎 (.+) \([^()]*\)$")


def init(service, db_path):
    """Call once from home.py after the MessageService is created."""
    global _service, _db
    _service, _db = service, db_path
    _sql("CREATE TABLE IF NOT EXISTS group_files (path TEXT PRIMARY KEY)")
    # files received in a group: only these may be removed with the chat
    _sql("CREATE TABLE IF NOT EXISTS group_received (viewer TEXT, gid TEXT, "
         "path TEXT, PRIMARY KEY (viewer, gid, path))")


def _sql(query, args=()):
    conn = sqlite3.connect(_db, timeout=30)
    try:
        rows = conn.execute(query, args).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def _remember(path):
    """Only files really sent or received here get the Open buttons."""
    _sql("INSERT OR IGNORE INTO group_files VALUES (?)",
         (os.path.normpath(path),))


def _remember_received(viewer, gid, path):
    _remember(path)
    _sql("INSERT OR IGNORE INTO group_received VALUES (?,?,?)",
         (viewer, gid, os.path.normpath(path)))


def delete_files(parent, viewer, gid):
    """Asks, then deletes the files received in this group from the folder.
    Files you sent are your own originals and are never touched."""
    rows = _sql("SELECT path FROM group_received r WHERE viewer=? AND gid=? "
                "AND NOT EXISTS (SELECT 1 FROM group_received o WHERE "
                "o.path=r.path AND (o.viewer<>r.viewer OR o.gid<>r.gid))",
                (viewer, gid))
    paths = [r[0] for r in rows if os.path.isfile(r[0])]
    _sql("DELETE FROM group_received WHERE viewer=? AND gid=?", (viewer, gid))
    if not paths:
        return

    names = "\n".join(os.path.basename(p) for p in paths[:10])
    if len(paths) > 10:
        names += f"\n... and {len(paths) - 10} more"
    if not messagebox.askyesno(
            "Delete files",
            f"Also delete {len(paths)} received file(s) from the folder?\n\n"
            f"{names}\n\nThey are deleted permanently.",
            icon="warning", default="no", parent=parent):
        return

    failed = []
    for path in paths:
        try:
            os.remove(path)
        except OSError:
            failed.append(os.path.basename(path))
    if failed:
        messagebox.showwarning(
            "Delete files",
            "Could not delete (the file may be open):\n" + "\n".join(failed),
            parent=parent)


def delete_message_files(parent, viewer, gid, texts):
    """After messages were deleted: asks whether their received files should
    be removed too. Only files recorded as received in this group."""
    paths = []
    for text in texts:
        lines = str(text).split("\n")
        for name_line, path_line in zip(lines, lines[1:]):
            match = _FILE_LINE.match(name_line)
            if match and path_line.startswith("Saved to: "):
                path = os.path.normpath(os.path.join(
                    path_line[len("Saved to: "):], match.group(1)))
                if os.path.isfile(path) and _sql(
                        "SELECT 1 FROM group_received WHERE viewer=? AND "
                        "gid=? AND path=?", (viewer, gid, path)):
                    paths.append(path)
    if not paths:
        return
    names = "\n".join(os.path.basename(p) for p in paths[:10])
    if not messagebox.askyesno(
            "Delete files",
            f"Also delete {len(paths)} received file(s) from the folder?\n\n"
            f"{names}\n\nThey are deleted permanently.",
            icon="warning", default="no", parent=parent):
        return
    failed = []
    for path in paths:
        try:
            os.remove(path)
            _sql("DELETE FROM group_received WHERE viewer=? AND gid=? AND path=?",
                 (viewer, gid, path))
        except OSError:
            failed.append(os.path.basename(path))
    if failed:
        messagebox.showwarning(
            "Delete files",
            "Could not delete (the file may be open):\n" + "\n".join(failed),
            parent=parent)


def actions(parent, text):
    """[(label, function)] for a group file message, else None."""
    lines = str(text).split("\n")
    for i, line in enumerate(lines[:-1]):      # received text starts with name
        match = _FILE_LINE.match(line)
        if not match:
            continue
        for prefix in ("Saved to: ", "Sent from: "):
            if lines[i + 1].startswith(prefix):
                path = os.path.normpath(os.path.join(
                    lines[i + 1][len(prefix):], match.group(1)))
                if not _sql("SELECT 1 FROM group_files WHERE path=?", (path,)):
                    return None

                def open_it(p=path):
                    if os.path.exists(p):
                        filestore.open_file(p)
                    else:
                        messagebox.showinfo(
                            "File not found",
                            f"This file was moved or deleted:\n{p}",
                            parent=parent)

                return [("Open file", open_it),
                        ("Show folder", lambda p=path:
                            filestore.open_folder(os.path.dirname(p)))]
    return None


def add_button(box, command):
    """Puts an attach button left of the message box."""
    style.make_button(box.master, "📎", command, kind="secondary",
                      width=3).pack(side="left", before=box, padx=(0, 12))


class _Progress:
    """Tracker for filetransfer: shows the progress in the status line."""
    cancelled = False

    def __init__(self, window, text):
        self.window, self.text, self.last = window, text, -1

    def update(self, done, total):
        percent = int(done * 100 / total) if total else 100
        if percent != self.last:
            self.last = percent
            _ui(self.window, f"{self.text}  {percent}%")


def _ui(window, text, error=False):
    def show():
        ui.set_status(window.status, text, error=error)
    try:
        window.top.after(0, show)
    except (tk.TclError, RuntimeError):
        pass


def send_files(window, me, gid, title, members, on_sent):
    """Asks for files, confirms, then sends them to the other members.
    on_sent(uid, text) runs in the window thread for every delivered file."""
    if _service is None:
        messagebox.showerror("File Transfer", "Message service is not running.",
                             parent=window.top)
        return

    targets = [m for m in members if m.lower() != me.lower()]
    if not targets:
        messagebox.showinfo(title, "There are no other members in the group.",
                            parent=window.top)
        return

    paths = filedialog.askopenfilenames(parent=window.top,
                                        title=f"Send files to {title}")
    if not paths:
        return
    paths = list(paths)

    names = "\n".join(os.path.basename(p) for p in paths[:10])
    if len(paths) > 10:
        names += f"\n... and {len(paths) - 10} more"
    if not messagebox.askyesno(
            "Confirm Send",
            f"Send {len(paths)} file(s) to {title} "
            f"({len(targets)} member(s))?\n\n{names}",
            parent=window.top):
        return

    def work():
        problems = []
        for path in paths:
            name = os.path.basename(path)
            delivered = []
            for member in targets:
                tracker = _Progress(window, f"Sending {name} to {member}...")
                status, detail, uid = _service.send_file(
                    member, path, tracker, group=gid)
                if status == "sent":
                    delivered.append((member, uid))
                else:
                    reason = {"declined": "declined",
                              "skipped": "already has this file",
                              "offline": "offline"}.get(status, detail)
                    problems.append(f"{member} ({reason})")

            if delivered:
                try:
                    size = filetransfer.human_size(os.path.getsize(path))
                except OSError:
                    size = "?"
                full = os.path.abspath(path)
                _remember(full)
                text = (f"📎 {name} ({size})\n"
                        f"Sent from: {os.path.dirname(full)}\n"
                        f"Sent to {len(delivered)} of {len(targets)} member(s)")
                local_uid = uuid.uuid4().hex
                for member, uid in delivered:
                    msgdelete.sent_to(local_uid, member, uid)
                try:
                    window.top.after(0, on_sent, local_uid, text)
                except (tk.TclError, RuntimeError):
                    pass

        if problems:
            _ui(window, "Not sent to: " + ", ".join(dict.fromkeys(problems)),
                error=True)
        else:
            _ui(window, "File(s) sent.")

    threading.Thread(target=work, daemon=True).start()


def incoming_message(me, saved, text):
    """Turns a received group file into a normal group message for home.py.
    None = not a group file (or the sender is not a member): show it in the
    personal chat."""
    gid, sender = saved.get("group"), saved["sender"]
    if not gid:
        return None
    uid = saved.get("id") or uuid.uuid4().hex

    import groupchat
    if gid == groupchat.GROUP_ID:
        if sender.lower() not in (m.lower() for m in groupchat.get_members(me)):
            return None
        _remember_received(me, gid, saved["path"])
        return {"type": "group_msg", "from": sender, "id": uid, "text": text}

    import customgroups
    group = customgroups.get_group(gid)
    if not group or sender not in group[2] or me not in group[2]:
        return None
    name, creator, members = group
    _remember_received(me, gid, saved["path"])
    return {"type": "cgroup_msg", "gid": gid, "name": name, "creator": creator,
            "members": members, "from": sender, "id": uid, "text": text}