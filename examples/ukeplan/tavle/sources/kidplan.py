"""KidPlan: the weekly agenda per child, read from the same web pages a parent
sees at app.kidplan.com (there is no API and no calendar link).

Sign-in is the page's own form with a cookie session, started from the
dashboard ("Koble til KidPlan"). Only the session cookies are kept, in the data
folder; the password is not stored. (Env KIDPLAN_USER + KIDPLAN_PASSWORD also work.) Read-only: only GET requests after sign-in.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

from .. import classify, config, files

BASE = "https://app.kidplan.com"
WEEKS_AHEAD = 4
WEEKDAYS = {"mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"}
NOISE = re.compile(r"^ny tavlepost opprettet", re.I)


def _cookie_file():
    return config.data_dir() / "kidplan_cookies.json"


def _session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = "Mozilla/5.0 (ukeplan; private family dashboard)"
    path = _cookie_file()
    if path.exists():
        s.cookies.update(json.loads(path.read_text(encoding="utf-8")))
    return s


def connected() -> bool:
    return _cookie_file().exists() or bool(
        os.environ.get("KIDPLAN_USER") and os.environ.get("KIDPLAN_PASSWORD")
    )


def connect(user: str, password: str) -> None:
    """Sign in from the page's "Koble til KidPlan" box. Only the session cookies are kept."""
    _login(_session(), user, password)


def _login(s: requests.Session, user: str | None = None, password: str | None = None) -> None:
    user = user or os.environ.get("KIDPLAN_USER")
    password = password or os.environ.get("KIDPLAN_PASSWORD")
    if not user or not password:
        _cookie_file().unlink(missing_ok=True)  # the page then offers "Koble til KidPlan" again
        raise RuntimeError("KidPlan-innloggingen er utløpt. Koble til på nytt.")
    s.cookies.clear()
    s.get(f"{BASE}/LogOn", timeout=30)
    # Same two steps as KidPlan's own sign-in page: first ask which barnehage
    # the login belongs to, then post the form for that barnehage.
    resp = s.post(
        f"{BASE}/Account/GetKinderGartenIds",
        timeout=30,
        data={"username": user, "password": password},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    try:
        found = resp.json()
    except ValueError:
        raise RuntimeError(f"KidPlan svarte ikke som ventet ({resp.status_code})")
    if isinstance(found, dict) and found.get("LockedOutMessage"):
        raise RuntimeError("KidPlan: " + str(found["LockedOutMessage"])[:200])
    if not isinstance(found, list) or not found:
        odd = " Passordet har mellomrom først eller sist." if password != password.strip() else ""
        raise RuntimeError(
            f"KidPlan godtok ikke brukernavn og passord. Sendt: brukernavn på {len(user)} tegn, "
            f"passord på {len(password)} tegn.{odd}"
        )
    active = [k for k in found if k.get("UserIsActive", True)] or found
    resp = s.post(
        f"{BASE}/LogOn",
        params={"kid": active[0]["Id"]},
        timeout=30,
        data={"UserName": user, "Password": password, "RememberMe": "true"},
    )
    if not resp.ok or "/logon" in resp.url.lower():
        raise RuntimeError("KidPlan godtok innloggingen, men åpnet ikke barnehagen")
    path = _cookie_file()
    path.write_text(json.dumps(s.cookies.get_dict()), encoding="utf-8")
    path.chmod(0o600)


def _get(s: requests.Session, path: str, params: dict | None = None) -> BeautifulSoup:
    """GET a page, signing in once if the session has run out."""
    for attempt in (1, 2):
        resp = s.get(f"{BASE}{path}", params=params, timeout=30)
        if resp.ok and "/logon" not in resp.url.lower():
            return BeautifulSoup(resp.text, "html.parser")
        if attempt == 1:
            _login(s)
    raise RuntimeError(f"KidPlan svarte ikke som ventet ({resp.status_code})")


def children_on_page(soup: BeautifulSoup) -> dict[str, str]:
    """{'Emma Hansen': '123456'} from the child picker on the agenda page."""
    found = {}
    for a in soup.select('a[href*="childId="]'):
        m = re.search(r"/kalender\?childId=(\d+)$", a.get("href", ""))
        name = a.get_text(" ", strip=True)
        if m and name:
            found[name] = m.group(1)
    return found


def _lines(event, menu: list[str] | None = None) -> list[str]:
    out = []
    content = event.select_one(".agendaDayEventContent")
    if not content:
        return out
    for br in content.find_all("br"):
        br.replace_with("\n")
    for p in content.find_all("p") or [content]:
        for line in p.get_text().split("\n"):
            line = line.replace("\xa0", " ").strip()
            if not line:
                continue
            food = re.match(r"^matglede\s*:\s*(.*)$", line, re.I)
            if food:
                if (
                    menu is not None
                    and food.group(1).strip()
                    and not re.search(r"husk|matpakke|ta med", food.group(1), re.I)
                ):
                    menu.append(food.group(1).strip())
                # the menu is not a reminder, unless it hides one ("HUSK 2 matpakker")
                if not re.search(r"husk|matpakke|ta med", food.group(1), re.I):
                    continue
                line = food.group(1).strip()
            out.append(line)
    return out


def parse_week(soup: BeautifulSoup, monday) -> list[dict]:
    """[{'date': '2026-12-15', 'time': '', 'lines': ['Husk 2 matpakker', ...]}]"""
    days = []
    for index, day in enumerate(soup.select(".agendaDayList .agendaDay")):
        date = (monday + timedelta(days=index)).isoformat()
        for ev in day.select(".agendaDayEvent"):
            title_el = ev.select_one(".agendaDayTitle")
            title = title_el.get_text(" ", strip=True) if title_el else ""
            if NOISE.match(title):
                continue
            menu: list[str] = []
            lines = _lines(ev, menu)
            if title and title.lower() not in WEEKDAYS:
                lines.insert(0, title)
            time_el = ev.select_one(".agendaDayEventTime")
            if lines:
                days.append(
                    {
                        "date": date,
                        "lines": lines,
                        "menu": menu,
                        "time": time_el.get_text(strip=True) if time_el else "",
                    }
                )
    return days


def fetch(cfg: dict) -> list[dict]:
    tz = ZoneInfo(cfg["timezone"])
    today = datetime.now(tz).date()
    monday = today - timedelta(days=today.weekday())
    s = _session()
    picker = children_on_page(_get(s, "/kalender"))
    wanted = {}
    for child in cfg.get("children", []):
        for full_name, child_id in picker.items():
            if full_name.split()[0].lower() == child["name"].lower():
                wanted[child["name"]] = child_id
    if not wanted:
        raise RuntimeError("Fant ingen av barna i KidPlan")
    per_day: dict[tuple, dict[str, list[str]]] = {}
    plan: dict[str, list[dict]] = {name: [] for name in wanted}
    for name, child_id in wanted.items():
        for week in range(WEEKS_AHEAD):
            start = monday + timedelta(weeks=week)
            soup = _get(
                s,
                "/kalender",
                {"date": start.isoformat(), "unitId": 0, "childId": child_id, "groupId": 0},
            )
            for entry in parse_week(soup, start):
                plan[name].append(
                    {"date": entry["date"], "lines": entry["lines"], "menu": entry["menu"]}
                )
                if entry["date"] >= today.isoformat():
                    per_day.setdefault((entry["date"], entry["time"]), {}).setdefault(
                        name, []
                    ).extend(entry["lines"])
    items = []
    for (date, time_text), by_child in sorted(per_day.items()):
        texts = {name: " · ".join(lines) for name, lines in by_child.items()}
        full = {" · ".join(lines): "\n".join(lines) for lines in by_child.values()}
        same = len(set(texts.values())) == 1 and len(texts) == len(wanted)
        groups = [(None, next(iter(texts.values())))] if same else list(texts.items())
        for name, text in groups:
            start = date
            m = re.match(r"^(\d{1,2})[:.](\d{2})", time_text or "")
            if m:
                start = f"{date}T{int(m.group(1)):02d}:{m.group(2)}"
            item = {
                "id": f"{date}:{time_text}:{name or 'alle'}",
                "title": text[:200],
                "start": start,
                "all_day": "T" not in start,
                "child": name,
                "note": full[text][:800],
                "url": f"{BASE}/kalender",
            }
            items.append(classify.finish(item, cfg, name))
    week = {"fetched": datetime.now(tz).isoformat(timespec="minutes"), "children": plan}
    (config.data_dir() / "kidplan_week.json").write_text(
        json.dumps(week, ensure_ascii=False), encoding="utf-8"
    )
    return items


def week_plan() -> dict:
    path = config.data_dir() / "kidplan_week.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"children": {}}


def _text(html: str, extra: dict | None = None) -> str:
    """Board post HTML -> plain text with line breaks; links keep their address."""
    soup = BeautifulSoup(html or "", "html.parser")
    for a in soup.find_all("a"):
        href, label = a.get("href", ""), a.get_text(" ", strip=True)
        if extra is not None and href.startswith("https://"):
            if files.wanted(href):
                extra["files"].append({"url": href, "name": label})
            else:
                extra["links"].append(
                    {"url": href, "label": label if label and label != href else ""}
                )
            a.replace_with(label if label != href else "")
            continue
        a.replace_with(
            label if not href.startswith("http") or href in label else f"{label} ({href})"
        )
    for br in soup.find_all("br"):
        br.replace_with("\n")
    blocks = [
        p.get_text().replace("\xa0", " ").strip() for p in soup.find_all(["p", "li", "div"])
    ] or [soup.get_text()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(b for b in blocks if b)).strip()


def _when(value: str, tz) -> str | None:
    m = re.search(r"/Date\((-?\d+)\)/", value or "")
    if not m or int(m.group(1)) < 0:
        return None
    return datetime.fromtimestamp(int(m.group(1)) / 1000, tz).isoformat(timespec="minutes")


def _json(s: requests.Session, method: str, path: str, **kw):
    """A JSON read from KidPlan, signing in once if the session has run out."""
    for attempt in (1, 2):
        resp = s.request(method, f"{BASE}{path}", timeout=30, **kw)
        if resp.ok and "/logon" not in resp.url.lower():
            try:
                return resp.json()
            except ValueError:
                pass
        if attempt == 1:
            _login(s)
    raise RuntimeError(f"KidPlan svarte ikke som ventet ({resp.status_code})")


def _keep(ref: dict) -> dict | None:
    try:
        return files.ensure(ref["url"], ref.get("name", ""))
    except Exception:
        return None


def fetch_messages(cfg: dict) -> list[dict]:
    """Tavla posts and the latest line of each conversation. Reads only: nothing is marked as read."""
    tz = ZoneInfo(cfg["timezone"])
    names = {c["name"].lower(): c["name"] for c in cfg.get("children", [])}
    s = _session()
    rows = []
    board = _json(s, "POST", "/Board/GetBoardPosts/", json={"groupId": -1})
    for post in board.get("BoardPosts", []):
        extra = {"files": [], "links": []}
        body = _text(post.get("Content"), extra)
        extra["files"] = [files.public(f) for f in (_keep(x) for x in extra["files"]) if f]
        at = _when(post.get("Created"), tz)
        if not body or not at or post.get("IsDraft"):
            continue
        kids = [
            names[c.get("Firstname", "").lower()]
            for c in post.get("VisibleForChildren", [])
            if c.get("Firstname", "").lower() in names
        ]
        units = sorted(
            {c.get("UnitName") for c in post.get("VisibleForChildren", []) if c.get("UnitName")}
        )
        title = (post.get("Title") or "").strip() or body.split("\n")[0][:90]
        rows.append(
            {
                "id": f"tavla-{at}-{len(body)}",
                "kind": "Tavla",
                "title": title,
                "body": body[:6000],
                "sender": (post.get("CreatedByName") or "").strip() or None,
                "grp": ", ".join(units) or board.get("KindergartenName"),
                "child": kids[0] if len(set(kids)) == 1 else None,
                "at": at,
                "url": f"{BASE}/Tavla",
                "pinned": bool(post.get("Pinned")),
                "extra": extra,
            }
        )
    return rows


def _name(value) -> str | None:
    """KidPlan gives the author as text or as a small record, depending on who wrote."""
    if isinstance(value, dict):
        value = (
            value.get("DisplayName")
            or value.get("Name")
            or " ".join(x for x in (value.get("Firstname"), value.get("Lastname")) if x)
        )
    return (str(value).strip() or None) if value else None


def _thread_rows(body: dict, tz) -> list[dict]:
    rows = []
    for m in body.get("Messages", []):
        rows.append(
            {
                "num": m["MessageId"],
                "at": _when(m.get("Created"), tz),
                "sender": _name(m.get("AuthorAlias")) or _name(m.get("Author")),
                "mine": bool(m.get("WrittenByMe")),
                "text": (m.get("Message") or m.get("MessageText") or "").strip(),
            }
        )
    return rows


def fetch_chats(cfg: dict) -> None:
    """Conversations with the barnehage, with their latest messages. Reads only:
    KidPlan's own "read by" mark is a separate call that is never made here."""
    from .. import store

    tz = ZoneInfo(cfg["timezone"])
    s = _session()
    listing = []
    for conv in _json(s, "GET", "/Conversation/GetConversations/", params={"take": 15, "skip": 0}):
        at = _when(conv.get("LastMessageDate"), tz)
        if not at:
            continue
        people = conv.get("Participants") or []
        others = [
            p.get("DisplayName") or p.get("Name")
            for p in people
            if p.get("ParticipantModelId")
            != (conv.get("CurrentParticipant") or {}).get("ParticipantModelId")
        ]
        listing.append(
            {
                "id": str(conv["ConversationId"]),
                "kind": "Samtale",
                "title": ", ".join(n for n in others if n)
                or conv.get("ParticipantsAsString")
                or "Samtale",
                "at": at,
                "last": (conv.get("LastMessage") or "")[:500],
                "people": len(people),
                "total": conv.get("MessageCount") or 0,
                "can_reply": True,
            }
        )
    for row in listing:
        chat_id = f"kidplan:{row['id']}"
        if store.thread_newest(chat_id) != row["at"]:
            body = _json(
                s,
                "GET",
                "/Conversation/GetMessages/",
                params={"conversationId": row["id"], "take": 40, "skip": 0},
            )
            thread = _thread_rows(body, tz)
            store.save_thread(chat_id, thread)
            if thread:
                newest = max(thread, key=lambda m: m["num"])
                row["last_mine"] = newest["mine"]
    known = {c["id"]: c for c in store.chats("kidplan")}
    for row in listing:
        if "last_mine" not in row:
            row["last_mine"] = (known.get(f"kidplan:{row['id']}") or {}).get("last_mine", 0)
    store.save_chats("kidplan", listing)


def send(conversation_id: str, text: str, cfg: dict) -> None:
    """Reply in an existing conversation, the way KidPlan's own page does it.
    Built from the page's script; NOT yet tried against the real service."""
    from .. import store

    tz = ZoneInfo(cfg["timezone"])
    s = _session()
    page = _get(s, "/Conversation")
    field = page.select_one('input[name="__RequestVerificationToken"]')
    if not field or not field.get("value"):
        raise RuntimeError("Fant ikke sikkerhetsnøkkelen på KidPlan-siden")
    current = _json(
        s,
        "GET",
        "/Conversation/GetMessages/",
        params={"conversationId": conversation_id, "take": 40, "skip": 0},
    )
    loaded = current.get("Messages", [])
    newest = max(loaded, key=lambda m: m["MessageId"]) if loaded else None
    last_date = None
    if newest:
        ms = int(re.search(r"\((-?\d+)\)", newest["Created"]).group(1))
        last_date = (
            datetime.utcfromtimestamp(ms / 1000).strftime("%Y-%m-%dT%H:%M:%S.")
            + f"{ms % 1000:03d}Z"
        )
    payload = {
        "ConversationId": int(conversation_id),
        "Message": text,
        "Receivers": [None],
        "LastMessageDate": last_date,
        "LastMessageId": newest["MessageId"] if newest else None,
        "LoadedMessagesIds": [m["MessageId"] for m in loaded],
    }
    resp = s.post(
        f"{BASE}/Conversation/SendMessage/",
        json=payload,
        timeout=30,
        headers={"X-XSRF-TOKEN": field["value"], "X-Requested-With": "XMLHttpRequest"},
    )
    if not resp.ok or "/logon" in resp.url.lower():
        raise RuntimeError(f"KidPlan tok ikke imot meldingen ({resp.status_code})")
    body = _json(
        s,
        "GET",
        "/Conversation/GetMessages/",
        params={"conversationId": conversation_id, "take": 40, "skip": 0},
    )
    store.save_thread(f"kidplan:{conversation_id}", _thread_rows(body, tz))
