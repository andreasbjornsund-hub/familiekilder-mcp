"""Plain rules that turn a title into a child and a tag. No AI involved.

Tags (kind): frist, ma_svare, ta_med, husk, kamp, arrangement, til_info.
"""

from __future__ import annotations

import re

RULES = [
    (
        "frist",
        r"\bfrist\b|\binnen \d|meld (ut|på|av) innen|påmelding innen|siste dag for|\blever\b|\bleveres\b",
    ),
    ("ma_svare", r"\bsvar\b|\bsvare\b|påmelding|meld deg|rsvp"),
    (
        "ta_med",
        r"ta med|\bturdag\b|\btur\b|matpakke|niste|votter|ullsokker|skiftetøy|regntøy|gymtøy|svømm|badetøy|uteskole|ski(dag)?\b|akedag",
    ),
    ("kamp", r"\bkamp\b|\bcup\b|turnering|stevne|\bseriekamp\b"),
    ("husk", r"\bhusk\b|lekser|\bprøve\b|fotografering|\bvaksin"),
    (
        "arrangement",
        r"foreldremøte|foreldrekaf|avslutning|juleverksted|forestilling|konsert|dugnad|"
        r"utviklingssamtale|bursdag|17\. ?mai|sommerfest|julebord|lucia",
    ),
    (
        "til_info",
        r"planleggingsdag|\bstengt\b|\bfri\b|plandag|åpner|skolestart|ferie|starter igjen|loddsalg",
    ),
]
CANCEL = re.compile(r"\bavlyst\b|\bcancel+ed\b|\butgår\b", re.I)


def kind_for(title: str, note: str = "") -> str | None:
    text = f"{title} {note}".lower()
    for kind, pattern in RULES:
        if re.search(pattern, text):
            return kind
    return None


def is_cancelled(title: str) -> bool:
    return bool(CANCEL.search(title or ""))


def child_for(text: str, children: list[dict]) -> str | None:
    """First child whose name or alias appears as a whole word."""
    low = (text or "").lower()
    hits = []
    for child in children:
        names = [child["name"], *child.get("aliases", [])]
        if any(re.search(rf"(?<!\w){re.escape(n.lower())}(?!\w)", low) for n in names if n):
            hits.append(child["name"])
    return hits[0] if len(hits) == 1 else None


def finish(
    item: dict, cfg: dict, default_child: str | None = None, default_kind: str | None = None
) -> dict:
    """Fill in child, tag and cancelled where the source did not say."""
    title = item.get("title") or ""
    note = item.get("note") or ""
    if not item.get("child"):
        item["child"] = default_child or child_for(f"{title} {note}", cfg.get("children", []))
    if not item.get("kind"):
        item["kind"] = kind_for(title) or default_kind
    if is_cancelled(title):
        item["cancelled"] = True
    return item
