"""SQLite store. One row per item; each source replaces its own rows on refresh."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone

from . import config

FIELDS = [
    "id",
    "source",
    "child",
    "title",
    "start",
    "end",
    "all_day",
    "kind",
    "location",
    "note",
    "url",
    "cancelled",
    "recurring",
    "first_seen",
]

_lock = threading.Lock()


def _db() -> sqlite3.Connection:
    con = sqlite3.connect(config.data_dir() / "tavle.db", timeout=20)
    con.row_factory = sqlite3.Row
    con.execute(
        """create table if not exists items (
            id text primary key, source text not null, child text, title text not null,
            start text not null, end text, all_day integer default 0, kind text,
            location text, note text, url text, cancelled integer default 0,
            recurring integer default 0, first_seen text not null)"""
    )
    con.execute(
        "create table if not exists members (email text primary key, added_by text, at text)"
    )
    con.execute("""create table if not exists messages (
        id text primary key, source text not null, kind text, title text, body text, sender text,
        grp text, child text, at text not null, url text, pinned integer default 0)""")
    con.execute("""create table if not exists extracted (
        msg_id text primary key, hash text, items text, origin text, title text, child text, at text)""")
    con.execute("""create table if not exists files (
        id text primary key, name text, url text, ctype text, size integer, host text, text text, at text)""")
    if "extra" not in [r[1] for r in con.execute("pragma table_info(messages)")]:
        con.execute("alter table messages add column extra text")
    con.execute("""create table if not exists chats (
        id text primary key, source text not null, title text, kind text, at text not null, unread integer default 0,
        last text, last_mine integer default 0, people integer default 0, total integer default 0, can_reply integer default 1)""")
    con.execute("""create table if not exists chat_messages (
        chat_id text not null, num integer not null, at text, sender text, mine integer default 0, text text,
        primary key (chat_id, num))""")
    con.execute(
        "create table if not exists digest (id integer primary key check (id = 1), day text, hash text, body text, at text)"
    )
    con.execute("create table if not exists sent_log (at text, chat_id text, by text)")
    con.execute(
        "create table if not exists dinners (day text primary key, text text, by text, source text, at text)"
    )
    con.execute("create table if not exists hidden (id text primary key, at text)")
    con.execute(
        "create table if not exists status (source text primary key, ok integer, "
        "message text, count integer, at text)"
    )
    return con


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def replace_source(source: str, items: list[dict], keep_missing: bool = False) -> int:
    """Write a source's items. Rows already known keep their first_seen date."""
    with _lock, _db() as con:
        seen = {
            r["id"]: r["first_seen"]
            for r in con.execute("select id, first_seen from items where source = ?", (source,))
        }
        if not keep_missing:
            con.execute("delete from items where source = ?", (source,))
        # The first load of a source is not "new"; only later additions are.
        first_load = (
            not seen
            and not con.execute("select 1 from status where source = ?", (source,)).fetchone()
        )
        stamp = "2000-01-01T00:00:00+00:00" if first_load else now_iso()
        for it in items:
            row = {f: it.get(f) for f in FIELDS}
            row["source"] = source
            row["id"] = f"{source}:{it['id']}"
            row["first_seen"] = seen.get(row["id"], stamp)
            for flag in ("all_day", "cancelled", "recurring"):
                row[flag] = 1 if row[flag] else 0
            con.execute(
                f"insert or replace into items ({','.join(FIELDS)}) values ({','.join('?' * len(FIELDS))})",
                [row[f] for f in FIELDS],
            )
        return len(items)


def delete_item(item_id: str) -> None:
    with _lock, _db() as con:
        con.execute("delete from items where id = ?", (item_id,))


MSG_FIELDS = [
    "id",
    "source",
    "kind",
    "title",
    "body",
    "sender",
    "grp",
    "child",
    "at",
    "url",
    "pinned",
    "extra",
]


def replace_messages(source: str, rows: list[dict]) -> None:
    with _lock, _db() as con:
        con.execute("delete from messages where source = ?", (source,))
        for r in rows:
            row = {f: r.get(f) for f in MSG_FIELDS}
            row["source"], row["id"], row["pinned"] = (
                source,
                f"{source}:{r['id']}",
                1 if r.get("pinned") else 0,
            )
            row["extra"] = json.dumps(r.get("extra") or {}, ensure_ascii=False)
            con.execute(
                f"insert or replace into messages ({','.join(MSG_FIELDS)}) values ({','.join('?' * len(MSG_FIELDS))})",
                [row[f] for f in MSG_FIELDS],
            )


def messages(limit: int = 80) -> list[dict]:
    with _db() as con:
        return [
            dict(r)
            for r in con.execute("select * from messages order by at desc limit ?", (limit,))
        ]


def extracted_hashes() -> dict[str, str]:
    with _db() as con:
        return {r["msg_id"]: r["hash"] for r in con.execute("select msg_id, hash from extracted")}


def save_extracted(msg_id: str, digest: str, items: list, msg: dict) -> None:
    origin = {"kidplan": "KidPlan", "spond": "Spond"}.get(msg["source"], msg["source"])
    with _lock, _db() as con:
        con.execute(
            "insert or replace into extracted values (?,?,?,?,?,?,?)",
            (
                msg_id,
                digest,
                json.dumps(items, ensure_ascii=False),
                origin,
                msg.get("title") or "",
                msg.get("child"),
                now_iso(),
            ),
        )


def extracted_rows() -> list[dict]:
    with _db() as con:
        rows = [dict(r) for r in con.execute("select * from extracted")]
    for r in rows:
        r["items"] = json.loads(r["items"] or "[]")
    return rows


def get_file(file_id: str) -> dict | None:
    with _db() as con:
        row = con.execute("select * from files where id = ?", (file_id,)).fetchone()
        return dict(row) if row else None


def save_file(rec: dict) -> None:
    with _lock, _db() as con:
        con.execute(
            "insert or replace into files values (?,?,?,?,?,?,?,?)",
            (
                rec["id"],
                rec["name"],
                rec["url"],
                rec["ctype"],
                rec["size"],
                rec["host"],
                rec["text"],
                now_iso(),
            ),
        )


CHAT_FIELDS = [
    "id",
    "source",
    "title",
    "kind",
    "at",
    "unread",
    "last",
    "last_mine",
    "people",
    "total",
    "can_reply",
]


def chats(source: str | None = None) -> list[dict]:
    with _db() as con:
        if source:
            return [
                dict(r)
                for r in con.execute(
                    "select * from chats where source = ? order by at desc", (source,)
                )
            ]
        return [dict(r) for r in con.execute("select * from chats order by at desc")]


def save_chats(source: str, rows: list[dict]) -> None:
    """Replace the chat list of one source. Threads of chats that are still listed are kept."""
    with _lock, _db() as con:
        keep = {f"{source}:{r['id']}" for r in rows}
        for (old,) in con.execute("select id from chats where source = ?", (source,)).fetchall():
            if old not in keep:
                con.execute("delete from chat_messages where chat_id = ?", (old,))
        con.execute("delete from chats where source = ?", (source,))
        for r in rows:
            row = {f: r.get(f) for f in CHAT_FIELDS}
            row["source"], row["id"] = source, f"{source}:{r['id']}"
            for flag in ("unread", "last_mine", "can_reply"):
                row[flag] = 1 if row[flag] else 0
            con.execute(
                f"insert or replace into chats ({','.join(CHAT_FIELDS)}) values ({','.join('?' * len(CHAT_FIELDS))})",
                [row[f] for f in CHAT_FIELDS],
            )


def save_thread(chat_id: str, rows: list[dict]) -> None:
    with _lock, _db() as con:
        for r in rows:
            con.execute(
                "insert or replace into chat_messages values (?,?,?,?,?,?)",
                (
                    chat_id,
                    r["num"],
                    r.get("at"),
                    r.get("sender"),
                    1 if r.get("mine") else 0,
                    r.get("text"),
                ),
            )
        # keep the newest 80 per chat
        con.execute(
            """delete from chat_messages where chat_id = ? and num not in
                       (select num from chat_messages where chat_id = ? order by num desc limit 80)""",
            (chat_id, chat_id),
        )


def thread(chat_id: str) -> list[dict]:
    with _db() as con:
        return [
            dict(r)
            for r in con.execute(
                "select num, at, sender, mine, text from chat_messages where chat_id = ? order by num",
                (chat_id,),
            )
        ]


def thread_newest(chat_id: str) -> str | None:
    with _db() as con:
        row = con.execute(
            "select max(at) from chat_messages where chat_id = ?", (chat_id,)
        ).fetchone()
        return row[0] if row else None


def log_sent(chat_id: str, by: str) -> int:
    """Record one sent message and return how many were sent in the last hour."""
    with _lock, _db() as con:
        con.execute("insert into sent_log values (?,?,?)", (now_iso(), chat_id, by))
        return con.execute(
            "select count(*) from sent_log where at > datetime('now', '-1 hour')"
        ).fetchone()[0]


def sent_last_hour() -> int:
    with _db() as con:
        return con.execute(
            "select count(*) from sent_log where replace(substr(at,1,19),'T',' ') > datetime('now', '-1 hour')"
        ).fetchone()[0]


def get_digest() -> dict | None:
    with _db() as con:
        row = con.execute("select * from digest where id = 1").fetchone()
        return dict(row) if row else None


def save_digest(day: str, digest: str, body: str, at: str) -> None:
    with _lock, _db() as con:
        con.execute("insert or replace into digest values (1,?,?,?,?)", (day, digest, body, at))


def dinners(from_day: str) -> dict[str, dict]:
    with _db() as con:
        return {
            r["day"]: dict(r)
            for r in con.execute("select * from dinners where day >= ? order by day", (from_day,))
        }


def set_dinner(day: str, text: str, by: str, source: str) -> None:
    """Empty text removes the day's dinner."""
    with _lock, _db() as con:
        if text:
            con.execute(
                "insert or replace into dinners values (?,?,?,?,?)",
                (day, text, by, source, now_iso()),
            )
        else:
            con.execute("delete from dinners where day = ?", (day,))


def sync_calendar_dinners(origin: str, found: dict[str, str]) -> None:
    """Dinners read from calendar events named "Middag: ...". What was typed in the app wins."""
    source = f"kalender:{origin}"
    with _lock, _db() as con:
        con.execute("delete from dinners where source = ?", (source,))
        for day, text in found.items():
            if not con.execute("select 1 from dinners where day = ?", (day,)).fetchone():
                con.execute(
                    "insert into dinners values (?,?,?,?,?)", (day, text, origin, source, now_iso())
                )


def members() -> list[dict]:
    with _db() as con:
        return [dict(r) for r in con.execute("select * from members order by at")]


def add_member(email: str, added_by: str) -> None:
    with _lock, _db() as con:
        con.execute("insert or ignore into members values (?,?,?)", (email, added_by, now_iso()))


def remove_member(email: str) -> None:
    with _lock, _db() as con:
        con.execute("delete from members where email = ?", (email,))


def set_hidden(item_id: str, hidden: bool) -> None:
    with _lock, _db() as con:
        if hidden:
            con.execute("insert or replace into hidden values (?, ?)", (item_id, now_iso()))
        else:
            con.execute("delete from hidden where id = ?", (item_id,))
        # forget marks for events that are long gone
        con.execute("delete from hidden where at < datetime('now', '-400 days')")


def hidden_ids() -> set[str]:
    with _db() as con:
        return {r["id"] for r in con.execute("select id from hidden")}


def all_items() -> list[dict]:
    with _db() as con:
        return [dict(r) for r in con.execute("select * from items order by start")]


def set_status(source: str, ok: bool, message: str, count: int = 0) -> None:
    with _lock, _db() as con:
        con.execute(
            "insert or replace into status values (?,?,?,?,?)",
            (source, 1 if ok else 0, message[:300], count, now_iso()),
        )


def statuses() -> list[dict]:
    with _db() as con:
        return [dict(r) for r in con.execute("select * from status order by source")]


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)
