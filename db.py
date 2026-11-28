"""SQLite storage for Outreach Queue.

One file, no server. Every function opens its own short-lived connection so
the web threads and the background draft generator never share one.
"""

import os
import re
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
DB_PATH = os.path.join(DATA_DIR, "outreach.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS senders (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    token       TEXT NOT NULL UNIQUE,
    daily_cap   INTEGER NOT NULL DEFAULT 20,
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS leads (
    id           INTEGER PRIMARY KEY,
    first_name   TEXT NOT NULL DEFAULT '',
    last_name    TEXT NOT NULL DEFAULT '',
    company      TEXT NOT NULL DEFAULT '',
    role         TEXT NOT NULL DEFAULT '',
    profile_url  TEXT NOT NULL UNIQUE,
    notes        TEXT NOT NULL DEFAULT '',
    kind         TEXT NOT NULL DEFAULT 'message',   -- 'message' (already connected) or 'connection' (new request)
    sender_id    INTEGER REFERENCES senders(id) ON DELETE SET NULL,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS templates (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'message',
    body        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

-- One outreach message per lead.
-- status: queued -> draft -> sent -> replied   (or skipped / failed)
CREATE TABLE IF NOT EXISTS messages (
    id            INTEGER PRIMARY KEY,
    lead_id       INTEGER NOT NULL UNIQUE REFERENCES leads(id) ON DELETE CASCADE,
    template_id   INTEGER REFERENCES templates(id) ON DELETE SET NULL,
    custom_line   TEXT NOT NULL DEFAULT '',
    body          TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'queued',
    error         TEXT NOT NULL DEFAULT '',
    sent_at       TEXT,
    replied_at    TEXT,
    followed_up_at TEXT,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

DEFAULT_TEMPLATES = [
    (
        "Message to an existing connection",
        "message",
        "Hi {first_name},\n\n{custom_line}\n\nI'm reaching out because [your reason in one sentence]. "
        "Would you be open to a quick 15-minute chat next week?\n\nBest,\n[Your name]",
    ),
    (
        "Connection request note",
        "connection",
        "Hi {first_name}, {custom_line} I'd love to connect and swap notes on [topic].",
    ),
]


def now():
    return datetime.now().isoformat(timespec="seconds")


def today_start():
    return datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    os.makedirs(DATA_DIR, exist_ok=True)
    with connect() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        if conn.execute("SELECT COUNT(*) FROM templates").fetchone()[0] == 0:
            conn.executemany(
                "INSERT INTO templates (name, kind, body, created_at) VALUES (?, ?, ?, ?)",
                [(n, k, b, now()) for n, k, b in DEFAULT_TEMPLATES],
            )
        # Upgrade older databases: the "send" column from the CSV (yes = send, no = hold back).
        lead_cols = {r["name"] for r in conn.execute("PRAGMA table_info(leads)")}
        if "on_hold" not in lead_cols:
            conn.execute("ALTER TABLE leads ADD COLUMN on_hold INTEGER NOT NULL DEFAULT 0")
        # Anything left "queued" by a crash or restart goes back to the generator.
        conn.execute("UPDATE messages SET status = 'queued' WHERE status = 'generating'")


def get_setting(key, default=None):
    with connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(key, value):
    with connect() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


# ---------------------------------------------------------------- senders

def new_token():
    return secrets.token_urlsafe(18)


def add_sender(name, daily_cap=20):
    with connect() as conn:
        conn.execute(
            "INSERT INTO senders (name, token, daily_cap, created_at) VALUES (?, ?, ?, ?)",
            (name.strip(), new_token(), int(daily_cap), now()),
        )


def list_senders(active_only=False):
    sql = "SELECT * FROM senders"
    if active_only:
        sql += " WHERE active = 1"
    with connect() as conn:
        return conn.execute(sql + " ORDER BY id").fetchall()


def get_sender(sender_id):
    with connect() as conn:
        return conn.execute("SELECT * FROM senders WHERE id = ?", (sender_id,)).fetchone()


def sender_by_token(token):
    with connect() as conn:
        return conn.execute("SELECT * FROM senders WHERE token = ? AND active = 1", (token,)).fetchone()


def update_sender(sender_id, name, daily_cap, active):
    with connect() as conn:
        conn.execute(
            "UPDATE senders SET name = ?, daily_cap = ?, active = ? WHERE id = ?",
            (name.strip(), int(daily_cap), 1 if active else 0, sender_id),
        )


def reset_sender_token(sender_id):
    with connect() as conn:
        conn.execute("UPDATE senders SET token = ? WHERE id = ?", (new_token(), sender_id))


def delete_sender(sender_id):
    with connect() as conn:
        conn.execute("DELETE FROM senders WHERE id = ?", (sender_id,))


def sender_stats():
    """Per-sender counts for the dashboard."""
    with connect() as conn:
        return conn.execute(
            """
            SELECT s.*,
                   COUNT(l.id) AS assigned,
                   SUM(CASE WHEN m.status = 'draft' THEN 1 ELSE 0 END) AS drafts,
                   SUM(CASE WHEN m.status IN ('sent', 'replied') THEN 1 ELSE 0 END) AS sent,
                   SUM(CASE WHEN m.status = 'replied' THEN 1 ELSE 0 END) AS replied,
                   SUM(CASE WHEN m.sent_at >= ? THEN 1 ELSE 0 END) AS sent_today
            FROM senders s
            LEFT JOIN leads l ON l.sender_id = s.id
            LEFT JOIN messages m ON m.lead_id = l.id
            GROUP BY s.id ORDER BY s.id
            """,
            (today_start(),),
        ).fetchall()


# ---------------------------------------------------------------- leads

def normalize_url(url):
    url = (url or "").strip()
    if not url:
        return ""
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    url = url.split("?")[0].split("#")[0].rstrip("/")
    return re.sub(r"^https?://(www\.)?", "https://www.", url, flags=re.I).lower()


def least_loaded_sender(conn):
    row = conn.execute(
        """
        SELECT s.id FROM senders s LEFT JOIN leads l ON l.sender_id = s.id
        WHERE s.active = 1 GROUP BY s.id ORDER BY COUNT(l.id), s.id LIMIT 1
        """
    ).fetchone()
    return row["id"] if row else None


def add_leads(rows):
    """Insert parsed lead dicts. Returns (added, duplicates, invalid, updated).

    A row's "send" value (True / False / None) sets whether the lead is held back.
    For someone already in the list, an explicit yes/no updates their send setting ("updated").
    """
    added = duplicates = invalid = updated = 0
    with connect() as conn:
        for r in rows:
            url = normalize_url(r.get("profile_url"))
            if not url or "linkedin.com/" not in url:
                invalid += 1
                continue
            send = r.get("send")
            existing = conn.execute("SELECT id, on_hold FROM leads WHERE profile_url = ?", (url,)).fetchone()
            if existing:
                want_hold = 0 if send else 1
                if send is not None and existing["on_hold"] != want_hold:
                    conn.execute("UPDATE leads SET on_hold = ? WHERE id = ?", (want_hold, existing["id"]))
                    updated += 1
                else:
                    duplicates += 1
                continue
            conn.execute(
                """INSERT INTO leads (first_name, last_name, company, role, profile_url, notes, kind, sender_id, on_hold, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    r.get("first_name", ""), r.get("last_name", ""), r.get("company", ""), r.get("role", ""),
                    url, r.get("notes", ""), r.get("kind", "message"), least_loaded_sender(conn),
                    0 if send is None or send else 1, now(),
                ),
            )
            added += 1
    return added, duplicates, invalid, updated


def set_hold(lead_id, on_hold):
    with connect() as conn:
        conn.execute("UPDATE leads SET on_hold = ? WHERE id = ?", (1 if on_hold else 0, lead_id))


def assign_unassigned():
    with connect() as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM leads WHERE sender_id IS NULL ORDER BY id")]
        for lead_id in ids:
            sender_id = least_loaded_sender(conn)
            if sender_id is None:
                break
            conn.execute("UPDATE leads SET sender_id = ? WHERE id = ?", (sender_id, lead_id))
        return len(ids)


def list_leads():
    with connect() as conn:
        return conn.execute(
            """
            SELECT l.*, s.name AS sender_name, m.status, m.id AS message_id
            FROM leads l
            LEFT JOIN senders s ON s.id = l.sender_id
            LEFT JOIN messages m ON m.lead_id = l.id
            ORDER BY l.id
            """
        ).fetchall()


def reassign_lead(lead_id, sender_id):
    with connect() as conn:
        conn.execute("UPDATE leads SET sender_id = ? WHERE id = ?", (sender_id or None, lead_id))


def set_lead_kind(lead_id, kind):
    if kind in ("message", "connection"):
        with connect() as conn:
            conn.execute("UPDATE leads SET kind = ? WHERE id = ?", (kind, lead_id))


def delete_lead(lead_id):
    with connect() as conn:
        conn.execute("DELETE FROM leads WHERE id = ?", (lead_id,))


# ---------------------------------------------------------------- templates

def list_templates():
    with connect() as conn:
        return conn.execute("SELECT * FROM templates ORDER BY kind, id").fetchall()


def get_template(template_id):
    with connect() as conn:
        return conn.execute("SELECT * FROM templates WHERE id = ?", (template_id,)).fetchone()


def save_template(template_id, name, kind, body):
    with connect() as conn:
        if template_id:
            conn.execute(
                "UPDATE templates SET name = ?, kind = ?, body = ? WHERE id = ?", (name, kind, body, template_id)
            )
        else:
            conn.execute(
                "INSERT INTO templates (name, kind, body, created_at) VALUES (?, ?, ?, ?)", (name, kind, body, now())
            )


def delete_template(template_id):
    with connect() as conn:
        conn.execute("DELETE FROM templates WHERE id = ?", (template_id,))


# ---------------------------------------------------------------- messages

def queue_drafts(template_by_kind):
    """Create a queued message for every assigned lead that has none yet."""
    with connect() as conn:
        leads = conn.execute(
            """SELECT l.id, l.kind FROM leads l LEFT JOIN messages m ON m.lead_id = l.id
               WHERE m.id IS NULL AND l.sender_id IS NOT NULL AND l.on_hold = 0"""
        ).fetchall()
        count = 0
        for lead in leads:
            template_id = template_by_kind.get(lead["kind"])
            if not template_id:
                continue
            conn.execute(
                "INSERT INTO messages (lead_id, template_id, status, created_at) VALUES (?, ?, 'queued', ?)",
                (lead["id"], template_id, now()),
            )
            count += 1
        return count


def requeue_failed():
    with connect() as conn:
        return conn.execute("UPDATE messages SET status = 'queued', error = '' WHERE status = 'failed'").rowcount


def claim_next_queued():
    """Atomically pick one queued message for the generator."""
    with connect() as conn:
        row = conn.execute(
            """SELECT m.id AS message_id, m.template_id, l.*, t.body AS template_body
               FROM messages m JOIN leads l ON l.id = m.lead_id
               LEFT JOIN templates t ON t.id = m.template_id
               WHERE m.status = 'queued' ORDER BY m.id LIMIT 1"""
        ).fetchone()
        if row:
            conn.execute("UPDATE messages SET status = 'generating' WHERE id = ?", (row["message_id"],))
        return row


def finish_draft(message_id, custom_line, body):
    with connect() as conn:
        conn.execute(
            "UPDATE messages SET custom_line = ?, body = ?, status = 'draft', error = '' WHERE id = ?",
            (custom_line, body, message_id),
        )


def fail_draft(message_id, error):
    with connect() as conn:
        conn.execute("UPDATE messages SET status = 'failed', error = ? WHERE id = ?", (error[:500], message_id))


def status_counts():
    with connect() as conn:
        rows = conn.execute("SELECT status, COUNT(*) AS n FROM messages GROUP BY status").fetchall()
        counts = {r["status"]: r["n"] for r in rows}
        counts["leads"] = conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
        counts["unassigned"] = conn.execute("SELECT COUNT(*) FROM leads WHERE sender_id IS NULL").fetchone()[0]
        counts["no_message"] = conn.execute(
            "SELECT COUNT(*) FROM leads l LEFT JOIN messages m ON m.lead_id = l.id WHERE m.id IS NULL AND l.on_hold = 0"
        ).fetchone()[0]
        counts["on_hold"] = conn.execute("SELECT COUNT(*) FROM leads WHERE on_hold = 1").fetchone()[0]
        return counts


def failed_messages(limit=20):
    with connect() as conn:
        return conn.execute(
            """SELECT m.error, l.first_name, l.last_name FROM messages m JOIN leads l ON l.id = m.lead_id
               WHERE m.status = 'failed' ORDER BY m.id LIMIT ?""",
            (limit,),
        ).fetchall()


MESSAGE_SELECT = """
    SELECT m.*, l.first_name, l.last_name, l.company, l.role, l.profile_url, l.kind, l.sender_id, l.notes
    FROM messages m JOIN leads l ON l.id = m.lead_id
"""


def sent_today(sender_id):
    with connect() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM messages m JOIN leads l ON l.id = m.lead_id WHERE l.sender_id = ? AND m.sent_at >= ?",
            (sender_id, today_start()),
        ).fetchone()[0]


def sender_queue(sender_id):
    with connect() as conn:
        return conn.execute(
            MESSAGE_SELECT + " WHERE l.sender_id = ? AND m.status = 'draft' AND l.on_hold = 0 ORDER BY m.id", (sender_id,)
        ).fetchall()


def sender_awaiting_reply(sender_id, limit=50):
    with connect() as conn:
        return conn.execute(
            MESSAGE_SELECT + " WHERE l.sender_id = ? AND m.status = 'sent' ORDER BY m.sent_at DESC LIMIT ?",
            (sender_id, limit),
        ).fetchall()


def followups_due(followup_days, sender_id=None):
    cutoff = (datetime.now() - timedelta(days=followup_days)).isoformat(timespec="seconds")
    sql = MESSAGE_SELECT + " WHERE m.status = 'sent' AND m.followed_up_at IS NULL AND m.sent_at <= ?"
    args = [cutoff]
    if sender_id is not None:
        sql += " AND l.sender_id = ?"
        args.append(sender_id)
    with connect() as conn:
        return conn.execute(sql + " ORDER BY m.sent_at", args).fetchall()


def get_message_for_sender(message_id, sender_id):
    with connect() as conn:
        return conn.execute(MESSAGE_SELECT + " WHERE m.id = ? AND l.sender_id = ?", (message_id, sender_id)).fetchone()


def update_message(message_id, **fields):
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    with connect() as conn:
        conn.execute(f"UPDATE messages SET {cols} WHERE id = ?", (*fields.values(), message_id))


def export_rows():
    with connect() as conn:
        return conn.execute(
            """SELECT l.first_name, l.last_name, l.company, l.role, l.profile_url, l.kind,
                      s.name AS sender, m.status, m.body, m.sent_at, m.replied_at, m.followed_up_at
               FROM leads l LEFT JOIN senders s ON s.id = l.sender_id
               LEFT JOIN messages m ON m.lead_id = l.id ORDER BY l.id"""
        ).fetchall()
