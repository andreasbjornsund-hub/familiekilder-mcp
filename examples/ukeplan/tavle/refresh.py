"""Fetch every configured source and write it to the store."""

from __future__ import annotations

import threading
import time
import traceback

from . import config, digest, extract, store
from .sources import gcal, ics, kidplan, osloskole, spond

_state = {"last": 0.0, "running": False}
_lock = threading.Lock()


def _run_one(name: str, fn) -> None:
    try:
        items = fn()
        store.replace_source(name, items)
        store.set_status(name, True, "ok", len(items))
    except Exception as exc:  # one broken source must not stop the others
        traceback.print_exc()
        store.set_status(name, False, f"{type(exc).__name__}: {exc}")


def _run_messages(name: str, fn) -> None:
    try:
        store.replace_messages(name, fn())
    except Exception:  # messages are an extra; the calendar status stays as it is
        traceback.print_exc()


def _quiet(fn) -> None:
    try:
        fn()
    except Exception:  # an extra; never stops the rest of the refresh
        traceback.print_exc()


def _older_than(source: str, hours: float) -> bool:
    """KidPlan is read from web pages, so it is fetched a few times a day, not every half hour."""
    from datetime import datetime, timezone

    for row in store.statuses():
        if row["source"] == source and row["ok"]:
            age = datetime.now(timezone.utc) - datetime.fromisoformat(row["at"])
            return age.total_seconds() > hours * 3600
    return True


def refresh_all() -> None:
    with _lock:
        if _state["running"]:
            return
        _state["running"] = True
    try:
        cfg = config.load()
        for feed in cfg.get("feeds", []):
            if feed.get("url"):
                _run_one(feed["name"], lambda feed=feed: ics.fetch(feed, cfg))
        if gcal.configured() and gcal.connected():
            taken: set = set()
            for cal in cfg.get("google_calendars", []):
                _run_one(cal["name"], lambda cal=cal: gcal.fetch_calendar(cal, cfg, taken))
        for school in cfg.get("school_calendars", []):
            if school.get("url") and _older_than(school["key"], hours=24):
                _run_one(school["key"], lambda school=school: osloskole.fetch(school, cfg))
        if (
            cfg.get("spond", {}).get("enabled")
            and spond.connected()
            and _older_than("spond", hours=1)
        ):
            _run_one("spond", lambda: spond.fetch(cfg))
            _run_messages("spond", lambda: spond.fetch_messages(cfg))
            _quiet(lambda: spond.fetch_chats(cfg))
        if (
            cfg.get("kidplan", {}).get("enabled")
            and kidplan.connected()
            and _older_than("kidplan", hours=3)
        ):
            _run_one("kidplan", lambda: kidplan.fetch(cfg))
            _run_messages("kidplan", lambda: kidplan.fetch_messages(cfg))
            _quiet(lambda: kidplan.fetch_chats(cfg))
        try:
            extract.run(cfg)
        except Exception as exc:
            traceback.print_exc()
            store.set_status("melding", False, f"{type(exc).__name__}: {exc}")
        _quiet(lambda: digest.run(cfg))
    finally:
        _state["last"] = time.time()
        _state["running"] = False


def refresh_if_stale(force: bool = False) -> bool:
    """Start a background refresh when the data is old. Returns True if started."""
    cfg = config.load()
    stale = time.time() - _state["last"] > cfg.get("refresh_minutes", 30) * 60
    if (force or stale) and not _state["running"]:
        threading.Thread(target=refresh_all, daemon=True).start()
        return True
    return False


def state() -> dict:
    return dict(_state)
