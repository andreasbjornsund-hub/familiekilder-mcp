"""Example calendar, dated from today, so the page has content before real feeds are set."""

from datetime import date, timedelta


def ics(names: list[str]) -> bytes:
    a, b = (names + ["Barn 1", "Barn 2"])[:2]
    t = date.today()
    d = lambda n: (t + timedelta(days=n)).strftime("%Y%m%d")
    rows = [
        (0, None, 1, f"Ta med ekstra votter og ullsokker ({b})", ""),
        (0, "1500-1630", 0, "Julekaffe for foreldre i barnehagen", "Barnehagen"),
        (1, "1000-1045", 0, f"{a}: svømmekurs", "Svømmehallen"),
        (3, "0930-1400", 0, f"Turdag til skogen: ta med matpakke og drikkeflaske ({a})", ""),
        (4, None, 1, "Siste frist: meld fra om juleferie i barnehagen", ""),
        (5, "1700-1745", 0, f"{b}: barneturn", "Turnhallen"),
        (6, None, 9, "Juleferie – barnehagen stengt", ""),
        (17, None, 1, "Barnehagen åpner etter jul", ""),
        (20, "1800-1930", 0, "Foreldremøte", "Barnehagen"),
        (24, None, 1, f"Svar på invitasjon: bursdag i avdelingen ({a})", ""),
        (33, "1000-1045", 0, f"{a}: svømmekurs starter igjen", "Svømmehallen"),
        (45, None, 1, f"Påmelding skolestartergruppe innen fristen ({a})", ""),
    ]
    out = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//ukeplan//demo//NO"]
    for i, (n, hours, days, title, loc) in enumerate(rows):
        out += ["BEGIN:VEVENT", f"UID:demo-{i}", f"SUMMARY:{title}"]
        if hours:
            s, e = hours.split("-")
            out += [
                f"DTSTART;TZID=Europe/Oslo:{d(n)}T{s}00",
                f"DTEND;TZID=Europe/Oslo:{d(n)}T{e}00",
            ]
        else:
            out += [f"DTSTART;VALUE=DATE:{d(n)}", f"DTEND;VALUE=DATE:{d(n + days)}"]
        if loc:
            out.append(f"LOCATION:{loc}")
        out.append("END:VEVENT")
    out.append("END:VCALENDAR")
    return "\r\n".join(out).encode()
