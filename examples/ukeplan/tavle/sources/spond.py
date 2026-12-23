"""Spond events through the app's own (unofficial) API.

Sign-in: env SPOND_EMAIL + SPOND_PASSWORD, started from the page ("Koble til
Spond"). Spond then sends a one-time code that the user types in. After that
the refresh token is kept in the data folder and rotated, so Spond sees one
long-lived session (repeated sign-ins lock the account). Requests follow
Spond's own web client; event field names follow the Olen/Spond library.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

from .. import classify, config, files

API = "https://api.spond.com/core/v1"
UA = "ukeplan/1.0"


def _token_file():
    return config.data_dir() / "spond_tokens.json"


def _save(body: dict) -> str:
    tokens = {
        "access": body["accessToken"]["token"],
        "access_exp": body["accessToken"].get("expiration"),
        "refresh": body["refreshToken"]["token"],
    }
    path = _token_file()
    path.write_text(json.dumps(tokens), encoding="utf-8")
    path.chmod(0o600)
    return tokens["access"]


def _challenge_file():
    return config.data_dir() / "spond_challenge.json"


def connected() -> bool:
    return _token_file().exists()


class NeedsCode(Exception):
    """Spond wants the code it just sent by email or SMS."""


def start_login() -> dict:
    """Sign in with the stored email and password. Spond then usually sends a
    one-time code; the challenge is kept until verify() gets that code.
    Never call this in a loop: every call sends a new code and repeats lock the account."""
    last = _challenge_file()
    if last.exists() and time.time() - last.stat().st_mtime < 120:
        info = json.loads(last.read_text(encoding="utf-8"))
        return {
            "state": "code",
            "channel": info.get("channel"),
            "to": info.get("to"),
            "reused": True,
        }
    email, password = os.environ.get("SPOND_EMAIL"), os.environ.get("SPOND_PASSWORD")
    if not email or not password:
        raise RuntimeError("SPOND_EMAIL / SPOND_PASSWORD er ikke satt")
    resp = requests.post(
        f"{API}/auth2/login",
        json={"email": email, "password": password},
        headers={"User-Agent": UA},
        timeout=30,
    )
    if not resp.ok:
        raise RuntimeError(f"Spond-innlogging feilet ({resp.status_code})")
    body = resp.json()
    if "accessToken" in body:
        _save(body)
        return {"state": "connected"}
    if "token" not in body:
        raise RuntimeError("Uventet svar fra Spond")
    info = {
        "token": body["token"],
        "phoneNumber": body.get("phoneNumber"),
        "channel": body.get("channel"),
        "to": body.get("email") or body.get("phoneNumber"),
    }
    last.write_text(json.dumps(info), encoding="utf-8")
    last.chmod(0o600)
    return {"state": "code", "channel": info["channel"], "to": info["to"]}


def verify(code: str) -> None:
    path = _challenge_file()
    if not path.exists():
        raise RuntimeError("Ingen innlogging venter på kode. Start på nytt.")
    info = json.loads(path.read_text(encoding="utf-8"))
    payload = {"token": info["token"], "code": code}
    if info.get("phoneNumber"):
        payload["phoneNumber"] = info["phoneNumber"]
    resp = requests.post(
        f"{API}/auth2/2fa/verify", json=payload, headers={"User-Agent": UA}, timeout=30
    )
    if not resp.ok or "accessToken" not in resp.json():
        key = ""
        try:
            key = resp.json().get("errorKey", "")
        except ValueError:
            pass
        if key == "invalidPromptToken":
            path.unlink()
            raise RuntimeError("Koden er utløpt. Start på nytt.")
        if key == "outOfLoginAttempts":
            raise RuntimeError("Spond har sperret flere forsøk en stund. Vent og prøv senere.")
        raise RuntimeError("Feil kode.")
    _save(resp.json())
    path.unlink()


def _access_token() -> str:
    path = _token_file()
    if not path.exists():
        raise NeedsCode("Spond er ikke koblet til")
    tokens = json.loads(path.read_text(encoding="utf-8"))
    try:
        exp = datetime.fromisoformat(str(tokens.get("access_exp")).replace("Z", "+00:00"))
        if exp - datetime.now(timezone.utc) > timedelta(minutes=10):
            return tokens["access"]
    except ValueError:
        pass
    resp = requests.post(
        f"{API}/auth2/login/refresh",
        json={"value": tokens["refresh"]},
        headers={"User-Agent": UA},
        timeout=30,
    )
    if resp.status_code == 401:
        path.unlink()  # the page then offers "Koble til Spond" again
        raise NeedsCode("Spond-innloggingen er utløpt. Koble til på nytt.")
    resp.raise_for_status()
    return _save(resp.json())


def _chat_session() -> tuple[str, dict]:
    resp = requests.post(
        f"{API}/chat",
        timeout=30,
        headers={"Authorization": f"Bearer {_access_token()}", "User-Agent": UA},
    )
    resp.raise_for_status()
    body = resp.json()
    return body["url"], {"auth": body["auth"], "User-Agent": UA}


def _people() -> tuple[dict, dict, set]:
    """Names for the ids Spond's chat uses: {profile id: name}, {group id: name}, and our own profile ids."""
    headers = {"Authorization": f"Bearer {_access_token()}", "User-Agent": UA}
    names, groups = {}, {}
    resp = requests.get(f"{API}/groups/", headers=headers, timeout=30)
    resp.raise_for_status()
    for g in resp.json():
        groups[g["id"]] = g.get("name")
        for m in g.get("members", []):
            full = " ".join(x for x in (m.get("firstName"), m.get("lastName")) if x)
            if (m.get("profile") or {}).get("id"):
                names[m["profile"]["id"]] = full
            for guardian in m.get("guardians", []):
                gname = " ".join(
                    x for x in (guardian.get("firstName"), guardian.get("lastName")) if x
                )
                if (guardian.get("profile") or {}).get("id"):
                    names[guardian["profile"]["id"]] = gname
    me = requests.get(f"{API}/profile", headers=headers, timeout=30)
    mine = {me.json().get("id")} if me.ok else set()
    return names, groups, mine


def _chat_rows(raw: list, names: dict, mine: set, tz) -> list[dict]:
    rows = []
    for m in raw:
        if m.get("type") not in (None, "TEXT") and not m.get("text"):
            continue
        at = datetime.fromisoformat(m["timestamp"].replace("Z", "+00:00")).astimezone(tz)
        rows.append(
            {
                "num": m["msgNum"],
                "at": at.isoformat(timespec="minutes"),
                "sender": names.get(m.get("user")),
                "mine": m.get("user") in mine,
                "text": (m.get("text") or "").strip(),
            }
        )
    return rows


def fetch_chats(cfg: dict) -> None:
    """Group chats and direct messages, with their latest messages. Reads only; nothing is marked as read."""
    from .. import store

    tz = ZoneInfo(cfg["timezone"])
    url, headers = _chat_session()
    names, groups, mine = _people()
    resp = requests.get(f"{url}/chats/", params={"max": 15}, headers=headers, timeout=30)
    resp.raise_for_status()
    listing = []
    for chat in resp.json():
        if chat.get("type") not in ("GROUP", "DM", "CLUB_MESSAGE"):
            continue
        last = chat.get("message") or {}
        at = datetime.fromisoformat(chat["newestTimestamp"].replace("Z", "+00:00")).astimezone(tz)
        people = chat.get("participants") or []
        if chat["type"] == "DM":
            others = [names.get(p) for p in people if p not in mine]
            title = ", ".join(n for n in others if n) or "Direktemelding"
        else:
            title = groups.get(chat.get("groupId")) or "Gruppe"
        listing.append(
            {
                "id": chat["id"],
                "title": title,
                "kind": {"GROUP": "Gruppechat", "DM": "Direkte", "CLUB_MESSAGE": "Fra klubben"}[
                    chat["type"]
                ],
                "at": at.isoformat(timespec="minutes"),
                "unread": bool(chat.get("unread")),
                "last": (last.get("text") or "")[:500],
                "last_mine": last.get("user") in mine,
                "people": len(people),
                "total": last.get("msgNum") or 0,
                "can_reply": chat["type"] in ("GROUP", "DM"),
            }
        )
    for row in listing:
        chat_id = f"spond:{row['id']}"
        if store.thread_newest(chat_id) != row["at"]:
            got = requests.get(
                f"{url}/chats/{row['id']}/messages", params={"max": 30}, headers=headers, timeout=30
            )
            if got.ok:
                store.save_thread(chat_id, _chat_rows(got.json(), names, mine, tz))
    store.save_chats("spond", listing)


def send(chat_id: str, text: str, cfg: dict) -> None:
    """Send one text message in an existing chat. Follows the Olen/Spond library;
    NOT yet tried against the real service from this app."""
    from .. import store

    tz = ZoneInfo(cfg["timezone"])
    url, headers = _chat_session()
    resp = requests.post(
        f"{url}/messages",
        json={"chatId": chat_id, "text": text, "type": "TEXT"},
        headers=headers,
        timeout=30,
    )
    if not resp.ok:
        raise RuntimeError(f"Spond tok ikke imot meldingen ({resp.status_code})")
    names, _groups, mine = _people()
    got = requests.get(
        f"{url}/chats/{chat_id}/messages", params={"max": 30}, headers=headers, timeout=30
    )
    if got.ok:
        store.save_thread(f"spond:{chat_id}", _chat_rows(got.json(), names, mine, tz))


def fetch_messages(cfg: dict) -> list[dict]:
    """The latest posts from the family's Spond groups. Reads only."""
    tz = ZoneInfo(cfg["timezone"])
    headers = {"Authorization": f"Bearer {_access_token()}", "User-Agent": UA}
    groups = requests.get(f"{API}/groups/", headers=headers, timeout=30)
    groups.raise_for_status()
    names = {g["id"]: g.get("name") for g in groups.json()}
    resp = requests.get(
        f"{API}/posts/",
        params={"type": "PLAIN", "max": 20, "includeComments": "false"},
        headers=headers,
        timeout=30,
    )
    resp.raise_for_status()
    rows = []
    for post in resp.json():
        at = datetime.fromisoformat(post["timestamp"].replace("Z", "+00:00")).astimezone(tz)
        body = (post.get("body") or "").strip()
        extra = {"files": [], "links": []}
        for media in post.get("media", []):
            if media.get("type") == "IMAGE" and media.get("url"):
                try:
                    kept = files.ensure(media["url"], "bilde")
                except Exception:
                    kept = None
                if kept:
                    extra["files"].append(files.public(kept))
        named = [a.get("title") or a.get("name") for a in post.get("attachments", [])]
        if any(named):
            body += "\n\nVedlegg i Spond: " + ", ".join(n for n in named if n)
        rows.append(
            {
                "id": post["id"],
                "kind": "Innlegg",
                "title": (post.get("title") or "").strip() or body[:90],
                "body": body[:6000],
                "grp": names.get(post.get("groupId")),
                "at": at.isoformat(timespec="minutes"),
                "url": f"https://spond.com/client/posts/{post['id']}",
                "extra": extra,
            }
        )
    return rows


def fetch(cfg: dict) -> list[dict]:
    tz = ZoneInfo(cfg["timezone"])
    now = datetime.now(timezone.utc)
    resp = requests.get(
        f"{API}/sponds/",
        params={
            "max": 100,
            "scheduled": "true",
            "order": "asc",
            "minEndTimestamp": now.strftime("%Y-%m-%dT00:00:00.000Z"),
        },
        headers={"Authorization": f"Bearer {_access_token()}", "User-Agent": UA},
        timeout=30,
    )
    resp.raise_for_status()
    names = {c["name"].lower(): c["name"] for c in cfg.get("children", [])}
    items = []
    for ev in resp.json():
        start = datetime.fromisoformat(ev["startTimestamp"].replace("Z", "+00:00")).astimezone(tz)
        end = ev.get("endTimestamp")
        end = datetime.fromisoformat(end.replace("Z", "+00:00")).astimezone(tz) if end else None
        group = (ev.get("recipients") or {}).get("group") or {}
        kids = {
            m["id"]: names[m.get("firstName", "").lower()]
            for m in group.get("members", [])
            if m.get("firstName", "").lower() in names
        }
        responses = ev.get("responses") or {}
        invited = [
            kids[i]
            for key in (
                "acceptedIds",
                "unansweredIds",
                "declinedIds",
                "waitinglistIds",
                "unconfirmedIds",
            )
            for i in responses.get(key, [])
            if i in kids
        ]
        unanswered = [kids[i] for i in responses.get("unansweredIds", []) if i in kids]
        declined = [kids[i] for i in responses.get("declinedIds", []) if i in kids]
        if invited and set(invited) == set(declined):
            continue  # everyone in the family said no
        title = ev.get("heading") or "Spond"
        words = [w for w in group.get("name", "").lower().split() if len(w) >= 4]
        if group.get("name") and not any(w in title.lower() for w in words):
            title = f"{title} ({group['name']})"
        item = {
            "id": ev["id"],
            "title": title,
            "start": start.isoformat(timespec="minutes"),
            "end": end.isoformat(timespec="minutes") if end else None,
            "all_day": False,
            "location": (
                (ev.get("location") or {}).get("feature")
                or (ev.get("location") or {}).get("address")
            ),
            "note": (ev.get("description") or "")[:600] or None,
            "url": f"https://spond.com/client/sponds/{ev['id']}",
            "cancelled": bool(ev.get("cancelled")),
            "recurring": bool(ev.get("seriesId")),
            "child": invited[0] if len(set(invited)) == 1 else None,
            "kind": "ma_svare" if unanswered and not ev.get("cancelled") else None,
        }
        items.append(classify.finish(item, cfg))
    return items
