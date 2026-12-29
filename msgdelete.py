"""Delete selected messages - on this PC and, for messages I sent, on the PCs
of everyone who received them.

A delete request is kept in `delete_outbox` until the other app confirms it,
so a user who is offline now gets it when both apps are running again.
Only the sender of a message can delete it on somebody else's PC.

scope: "chat"    personal chat, key = the other user's name
       "general" General Group,  key = "general"
       "group"   custom group,   key = group id
"""
import json
import sqlite3
import threading
import time
import uuid

TYPE = "msg_delete"
BATCH = 150                  # ids per network message
KEEP_DAYS = 30               # give up on a request after this long
RETRY_SECONDS = 10

_db = None
_send_json = None
_listeners = []
_wake = threading.Event()
_stop = threading.Event()
_flush_lock = threading.Lock()


def init(db_path):
    """Call once from home.py, after the message tables are created."""
    global _db
    _db = db_path
    conn = _connect()
    try:
        # who got which message of mine (remote_uid differs for group files)
        conn.execute("""CREATE TABLE IF NOT EXISTS msg_sent_to (
                            uid TEXT NOT NULL, target TEXT NOT NULL,
                            remote_uid TEXT NOT NULL,
                            PRIMARY KEY (uid, target, remote_uid))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS delete_outbox (
                            sender TEXT NOT NULL, target TEXT NOT NULL,
                            scope TEXT NOT NULL, gid TEXT NOT NULL,
                            uid TEXT NOT NULL, created REAL NOT NULL,
                            PRIMARY KEY (sender, target, scope, gid, uid))""")
        # deleted messages must not come back if they arrive (again) later
        conn.execute("""CREATE TABLE IF NOT EXISTS msg_deleted (
                            viewer TEXT NOT NULL, sender TEXT NOT NULL,
                            uid TEXT NOT NULL,
                            PRIMARY KEY (viewer, sender, uid))""")
        conn.commit()
    finally:
        conn.close()


def _connect():
    return sqlite3.connect(_db, timeout=30)


def _sql(query, args=()):
    conn = _connect()
    try:
        rows = conn.execute(query, args).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def sent_to(uid, target, remote_uid=None):
    """Remember that `target` received my message `uid`."""
    if _db:
        _sql("INSERT OR IGNORE INTO msg_sent_to VALUES (?,?,?)",
             (uid, target, remote_uid or uid))


def is_deleted(viewer, sender, uid):
    if not _db or not uid:
        return False
    return bool(_sql("SELECT 1 FROM msg_deleted WHERE viewer=? AND sender=? "
                     "AND uid=?", (viewer, sender, uid)))


def on_change(callback):
    """callback(scope, key) is called after messages were deleted.
    It may be called from a network thread."""
    _listeners.append(callback)


def clear_listeners():
    del _listeners[:]


def changed(scope, key):
    for callback in list(_listeners):
        try:
            callback(scope, key)
        except Exception as e:
            print("[DELETE] Refresh error:", e)


# ---------------------------------------------------------------- reading
def rows(me, scope, key):
    """[(row_id, uid, sender, text, timestamp, kind)] of one conversation."""
    if scope == "chat":
        return _sql(
            "SELECT id, msg_uid, sender, message, timestamp, 'message' "
            "FROM messages WHERE (sender=? AND receiver=?) "
            "OR (sender=? AND receiver=?) ORDER BY id", (me, key, key, me))
    if scope == "general":
        return _sql(
            "SELECT id, uid, sender, message, timestamp, kind "
            "FROM group_messages WHERE viewer=? AND group_id=? ORDER BY id",
            (me, key))
    return _sql(
        "SELECT id, msg_uid, sender, message, timestamp, 'message' "
        "FROM custom_group_messages WHERE group_id=? ORDER BY id", (key,))


def _targets(me, scope, key, uid):
    """[(user, uid on that user's PC)] who has a copy of my message."""
    known = _sql("SELECT target, remote_uid FROM msg_sent_to WHERE uid=?",
                 (uid,))
    if scope == "chat":
        return known or [(key, uid)]

    # groups: everyone recorded at send time plus the current members
    # (messages sent by an older version have no record)
    if scope == "general":
        members = [r[0] for r in _sql(
            "SELECT member FROM group_members WHERE viewer=? AND group_id=?",
            (me, key))]
    else:
        found = _sql("SELECT members FROM custom_groups WHERE group_id=?",
                     (key,))
        members = json.loads(found[0][0]) if found else []

    have = {t.lower() for t, _ in known}
    is_file = any(remote != uid for _, remote in known)
    if not is_file:
        known += [(m, uid) for m in members if m.lower() not in have]
    return [(t, r) for t, r in known if t.lower() != me.lower()]


# ---------------------------------------------------------------- deleting
def delete(me, scope, key, row_ids):
    """Deletes the rows here and queues the request for my own messages."""
    wanted = set(row_ids)
    chosen = [r for r in rows(me, scope, key) if r[0] in wanted]
    requests = []
    for row_id, uid, sender, _text, _ts, kind in chosen:
        if uid and sender == me and kind == "message":
            requests += [(me, target, scope, key, remote, time.time())
                         for target, remote in _targets(me, scope, key, uid)]

    table = {"chat": "messages", "general": "group_messages"}.get(
        scope, "custom_group_messages")
    conn = _connect()
    try:
        conn.executemany("INSERT OR IGNORE INTO delete_outbox VALUES "
                         "(?,?,?,?,?,?)", requests)
        for row_id, uid, sender, _text, _ts, _kind in chosen:
            conn.execute(f"DELETE FROM {table} WHERE id=?", (row_id,))
            if not uid:
                continue
            conn.execute("INSERT OR IGNORE INTO msg_deleted VALUES (?,?,?)",
                         (me, sender, uid))
            if sender == me:
                conn.execute("DELETE FROM msg_sent_to WHERE uid=?", (uid,))
                if scope == "group":      # not yet delivered: never send it
                    conn.execute("DELETE FROM custom_group_outbox WHERE "
                                 "msg_uid=? AND sender=?", (uid, me))
        conn.commit()
    finally:
        conn.close()

    changed(scope, key)
    _wake.set()
    return len(chosen)


def handle_incoming(me, msg):
    """A delete request from another user. Only messages written by that user
    are removed."""
    sender = " ".join(str(msg.get("from", "")).split())
    scope = msg.get("scope")
    gid = str(msg.get("gid", "")).strip()
    ids = msg.get("ids")
    if not sender or sender == me or scope not in ("chat", "general", "group") \
            or not isinstance(ids, list):
        return
    ids = [str(i).strip() for i in ids[:BATCH] if str(i).strip()]

    conn = _connect()
    try:
        for uid in ids:
            if scope == "chat":
                conn.execute("DELETE FROM messages WHERE msg_uid=? AND "
                             "sender=? AND receiver=?", (uid, sender, me))
            elif scope == "general":
                conn.execute("DELETE FROM group_messages WHERE viewer=? AND "
                             "group_id=? AND uid=? AND sender=? AND "
                             "kind='message'", (me, gid, uid, sender))
            else:
                conn.execute("DELETE FROM custom_group_messages WHERE "
                             "group_id=? AND msg_uid=? AND sender=?",
                             (gid, uid, sender))
            conn.execute("INSERT OR IGNORE INTO msg_deleted VALUES (?,?,?)",
                         (me, sender, uid))
        conn.commit()
    finally:
        conn.close()

    changed(scope, sender if scope == "chat" else gid)


# ---------------------------------------------------------------- delivery
def flush(me):
    """Sends every waiting delete request of this user."""
    with _flush_lock:
        _sql("DELETE FROM delete_outbox WHERE created < ?",
             (time.time() - KEEP_DAYS * 86400,))
        waiting = _sql("SELECT target, scope, gid, uid FROM delete_outbox "
                       "WHERE sender=? ORDER BY created", (me,))
        batches = {}
        for target, scope, gid, uid in waiting:
            batches.setdefault((target, scope, gid), []).append(uid)

        unreachable = set()
        for (target, scope, gid), uids in batches.items():
            for start in range(0, len(uids), BATCH):
                if target in unreachable:
                    break
                part = uids[start:start + BATCH]
                ok = _send_json(target, {
                    "type": TYPE, "id": uuid.uuid4().hex, "scope": scope,
                    "gid": "" if scope == "chat" else gid, "ids": part})
                if not ok:
                    unreachable.add(target)
                    continue
                for uid in part:
                    _sql("DELETE FROM delete_outbox WHERE sender=? AND "
                         "target=? AND scope=? AND gid=? AND uid=?",
                         (me, target, scope, gid, uid))


def pending(me):
    """Names that still have to receive a delete request."""
    return [r[0] for r in _sql(
        "SELECT DISTINCT target FROM delete_outbox WHERE sender=?", (me,))]


def start(send_json, me):
    """Call once after login: delivers requests in the background."""
    global _send_json, _stop
    _send_json = send_json
    _stop.set()
    _stop = stop = threading.Event()

    def loop():
        while not stop.is_set():
            _wake.wait(RETRY_SECONDS)
            _wake.clear()
            if stop.is_set():
                break
            try:
                flush(me)
            except Exception as e:
                print("[DELETE] Delivery error:", e)

    threading.Thread(target=loop, daemon=True).start()


def stop():
    _stop.set()
    _wake.set()