"""The public calendar of an Oslo school (…osloskolen.no/kalender/): holidays,
first and last school day, planning days, school events. No login.

The page lists events with a small calendar file each; there is no single feed.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from urllib.parse import urljoin, urlparse

import icalendar
import requests

from .. import classify

UA = "Mozilla/5.0 (ukeplan; private family dashboard)"


def fetch(school: dict, cfg: dict) -> list[dict]:
    base = school["url"]
    if not re.match(r"^https://[a-z0-9-]+\.osloskolen\.no/kalender/?$", base):
        raise RuntimeError("Skolekalenderen må være en adresse på osloskolen.no/kalender/")
    start_from = school.get("from") or date.today().isoformat()
    ids: list[str] = []
    for page in range(1, 7):
        resp = requests.get(
            base,
            params={"page": page} if page > 1 else None,
            timeout=30,
            headers={"User-Agent": UA},
        )
        if not resp.ok:
            break
        found = [i for i in re.findall(r"/api/calendar\?id=(\d+)", resp.text) if i not in ids]
        if not found:
            break
        ids += found
    items = []
    origin = f"{urlparse(base).scheme}://{urlparse(base).hostname}"
    for event_id in ids[:120]:
        resp = requests.get(
            urljoin(origin, "/api/calendar"),
            params={"id": event_id},
            timeout=30,
            headers={"User-Agent": UA},
        )
        if not resp.ok:
            continue
        try:
            cal = icalendar.Calendar.from_ical(resp.content)
        except ValueError:
            continue
        for ev in cal.walk("VEVENT"):
            title = str(ev.get("SUMMARY", "")).strip()
            start = ev["DTSTART"].dt
            end = ev["DTEND"].dt if ev.get("DTEND") else None
            first = start.date() if isinstance(start, datetime) else start
            last = (end.date() if isinstance(end, datetime) else end) or first
            timed = isinstance(start, datetime) and (start.hour or start.minute)
            if not title or last.isoformat() < start_from:
                continue
            item = {
                "id": event_id,
                "title": f"{title} ({school['name']})" if school.get("name") else title,
                "start": start.strftime("%Y-%m-%dT%H:%M") if timed else first.isoformat(),
                "end": last.isoformat() if last > first else None,
                "all_day": not timed,
                "url": base,
                "note": (str(ev.get("DESCRIPTION", "")).strip() or None)
                if str(ev.get("DESCRIPTION", "")).strip() != title
                else None,
            }
            items.append(classify.finish(item, cfg, school.get("child"), "til_info"))
    return items
