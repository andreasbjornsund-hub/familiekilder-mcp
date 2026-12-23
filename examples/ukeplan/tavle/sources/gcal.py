"""Google sign-in and Google Calendar (read-only) through Google's own API.

Env: GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, TAVLE_BASE_URL.
One account (config "calendar_account") connects its calendar access once;
the refresh token is kept in the data folder and used to read every calendar
listed in config "google_calendars".
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests

from .. import classify, config, store

DINNER = re.compile(r"^\s*middag\s*[:\-–]\s*(.+)$", re.I)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/{}/events"
CAL_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
_access = {"token": None, "exp": 0.0}


def client() -> tuple[str, str]:
    return os.environ.get("GOOGLE_CLIENT_ID", ""), os.environ.get("GOOGLE_CLIENT_SECRET", "")


def configured() -> bool:
    return all(client())


def redirect_uri() -> str:
    return os.environ.get("TAVLE_BASE_URL", "http://localhost:8765").rstrip("/") + "/auth/callback"


def auth_url(state: str, calendar: bool, hint: str | None = None) -> str:
    params = {
        "client_id": client()[0],
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": "openid email" + (f" {CAL_SCOPE}" if calendar else ""),
        "state": state,
    }
    if calendar:
        params.update(access_type="offline", prompt="consent")
    else:
        params["prompt"] = "select_account"
    if hint:
        params["login_hint"] = hint
    return f"{AUTH_URL}?{urlencode(params)}"


def exchange(code: str) -> dict:
    """Code -> {'email', 'verified', 'refresh_token', 'scope'}; talks to Google directly."""
    cid, secret = client()
    resp = requests.post(
        TOKEN_URL,
        timeout=20,
        data={
            "code": code,
            "client_id": cid,
            "client_secret": secret,
            "redirect_uri": redirect_uri(),
            "grant_type": "authorization_code",
        },
    )
    resp.raise_for_status()
    tok = resp.json()
    info = requests.get(
        USERINFO_URL, timeout=20, headers={"Authorization": f"Bearer {tok['access_token']}"}
    )
    info.raise_for_status()
    who = info.json()
    return {
        "email": str(who.get("email", "")).lower(),
        "verified": who.get("email_verified") is True,
        "refresh_token": tok.get("refresh_token"),
        "scope": tok.get("scope", ""),
    }


def _token_file():
    return config.data_dir() / "google_token.json"


def save_refresh_token(token: str, email: str) -> None:
    path = _token_file()
    path.write_text(json.dumps({"refresh_token": token, "email": email}), encoding="utf-8")
    path.chmod(0o600)
    _access.update(token=None, exp=0.0)


def connected() -> bool:
    return _token_file().exists()


def _access_token() -> str:
    if _access["token"] and time.time() < _access["exp"] - 60:
        return _access["token"]
    cid, secret = client()
    stored = json.loads(_token_file().read_text(encoding="utf-8"))
    resp = requests.post(
        TOKEN_URL,
        timeout=20,
        data={
            "client_id": cid,
            "client_secret": secret,
            "grant_type": "refresh_token",
            "refresh_token": stored["refresh_token"],
        },
    )
    if resp.status_code in (400, 401):
        raise RuntimeError("Google-tilgangen er trukket tilbake. Koble til kalender på nytt.")
    resp.raise_for_status()
    body = resp.json()
    _access.update(token=body["access_token"], exp=time.time() + body.get("expires_in", 3000))
    return _access["token"]


def _norm(title: str) -> str:
    return re.sub(r"\W+", " ", title.lower()).strip()


def fetch_calendar(cal: dict, cfg: dict, taken: set, days_ahead: int = 180) -> list[dict]:
    """One calendar. `taken` holds (day, title) pairs already shown from earlier calendars."""
    tz = ZoneInfo(cfg["timezone"])
    now = datetime.now(timezone.utc)
    params = {
        "singleEvents": "true",
        "orderBy": "startTime",
        "maxResults": 250,
        "timeMin": (now - timedelta(days=1)).isoformat(),
        "timeMax": (now + timedelta(days=days_ahead)).isoformat(),
    }
    routine = re.compile(cal["routine"], re.I) if cal.get("routine") else None
    skip = [s.lower() for s in cal.get("skip_titles", []) + cfg.get("ignore_titles", [])]
    items, page = [], None
    dinners: dict[str, str] = {}
    for _ in range(10):
        if page:
            params["pageToken"] = page
        resp = requests.get(
            EVENTS_URL.format(requests.utils.quote(cal["id"], safe="")),
            params=params,
            timeout=30,
            headers={"Authorization": f"Bearer {_access_token()}"},
        )
        resp.raise_for_status()
        body = resp.json()
        for ev in body.get("items", []):
            title = (ev.get("summary") or "").strip()
            if not title or ev.get("status") == "cancelled":
                continue
            if any(s in title.lower() for s in skip):
                continue
            all_day = "date" in ev["start"]
            if all_day:
                start = ev["start"]["date"]
                last = date.fromisoformat(ev["end"]["date"]) - timedelta(days=1)
                end = last.isoformat() if last.isoformat() > start else None
            else:
                start = (
                    datetime.fromisoformat(ev["start"]["dateTime"])
                    .astimezone(tz)
                    .isoformat(timespec="minutes")
                )
                end = (
                    datetime.fromisoformat(ev["end"]["dateTime"])
                    .astimezone(tz)
                    .isoformat(timespec="minutes")
                )
            key = (start[:10], _norm(title))
            if key in taken:
                continue
            taken.add(key)
            item = {
                "id": ev["id"],
                "title": title,
                "start": start,
                "end": end,
                "all_day": all_day,
                "location": (ev.get("location") or "")[:200] or None,
                "note": re.sub(
                    r"\n{3,}",
                    "\n\n",
                    re.sub(r"<[^>]+>", "", (ev.get("description") or "").replace("<br>", "\n")),
                ).strip()[:800]
                or None,
                "recurring": bool(ev.get("recurringEventId"))
                or bool(routine and routine.search(title)),
            }
            dinner = DINNER.match(title)
            if dinner:
                dinners[start[:10]] = dinner.group(1).strip()[:80]
                continue
            items.append(classify.finish(item, cfg, cal.get("child")))
        page = body.get("nextPageToken")
        if not page:
            break
    store.sync_calendar_dinners(cal["name"], dinners)
    return items
