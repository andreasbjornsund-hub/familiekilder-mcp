"""Tests with invented data only. Nothing here contacts a service."""

from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CONFIG = {
    "children": [{"name": "Emma", "aliases": ["J2017"]}, {"name": "Noah"}],
    "admins": ["admin@example.com"],
    "allowed_emails": ["admin@example.com", "family@example.com"],
}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVLE_DATA", str(tmp_path))
    monkeypatch.setenv("TAVLE_CONFIG_JSON", json.dumps(CONFIG))
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-secret")
    for name in ("ANTHROPIC_API_KEY", "TAVLE_PASSWORD"):
        monkeypatch.delenv(name, raising=False)


def test_classify_picks_child_and_tag():
    from tavle import classify

    item = classify.finish({"title": "Turdag: ta med matpakke (Emma)"}, CONFIG)
    assert item["child"] == "Emma"
    assert item["kind"] == "ta_med"
    assert classify.child_for("Emma og Noah på tur", CONFIG["children"]) is None
    assert classify.finish({"title": "AVLYST: trening J2017"}, CONFIG)["cancelled"] is True


def test_kidplan_week_keeps_reminders_and_drops_the_menu():
    from tavle.sources import kidplan

    html = """
    <div class="agendaDayList">
      <div class="agendaDay"><div class="agendaDayEvent">
        <span class="agendaDayEventTime"></span><span class="agendaDayTitle">Mandag</span>
        <div class="agendaDayEventContent"><p>Samling</p><p>Verksted<br><br>Matglede: Brød</p></div>
      </div></div>
      <div class="agendaDay"><div class="agendaDayEvent">
        <span class="agendaDayEventTime"></span><span class="agendaDayTitle">Tirsdag</span>
        <div class="agendaDayEventContent"><p>Matglede: HUSK 2 matpakker</p></div>
      </div>
      <div class="agendaDayEvent"><span class="agendaDayTitle">Ny tavlepost opprettet</span></div></div>
    </div>"""
    days = kidplan.parse_week(BeautifulSoup(html, "html.parser"), date(2030, 1, 7))
    assert days[0] == {
        "date": "2030-01-07",
        "lines": ["Samling", "Verksted"],
        "menu": ["Brød"],
        "time": "",
    }
    assert days[1]["date"] == "2030-01-08"
    assert days[1]["lines"] == ["HUSK 2 matpakker"]
    assert days[1]["menu"] == []
    assert len(days) == 2


def test_attachments_are_fetched_only_from_known_addresses():
    from tavle import files

    assert files.wanted(
        "https://eksempel.barnehage.no/File/Getfile/11111111-2222-4333-8444-555555555555"
    )
    assert not files.wanted(
        "http://eksempel.barnehage.no/File/Getfile/11111111-2222-4333-8444-555555555555"
    )
    assert not files.wanted(
        "https://eksempel.barnehage.no.example.com/File/Getfile/11111111-2222-4333-8444-555555555555"
    )
    assert files.ensure("https://example.com/file.pdf") is None


def test_roles_and_reply_switch():
    import app as ukeplan

    def client(email):
        c = ukeplan.app.test_client()
        with c.session_transaction() as s:
            s["email"] = email
        return c

    admin, family, guest = (
        client("admin@example.com"),
        client("family@example.com"),
        client("guest@example.com"),
    )
    assert guest.get("/api/board").status_code == 401
    assert family.post("/api/members", json={"email": "guest@example.com"}).status_code == 403
    assert admin.post("/api/members", json={"email": "guest@example.com"}).status_code == 200
    board = guest.get("/api/board")
    assert board.status_code == 200
    assert board.json["role"] == "guest"
    assert guest.post("/api/hide", json={"id": "x"}).status_code == 403
    assert family.post("/api/hide", json={"id": "x"}).status_code == 200
    # replying is off unless the config turns it on
    assert family.post("/api/chats/send", json={"id": "spond:1", "text": "hei"}).status_code == 403
    assert admin.delete("/api/members/guest@example.com").status_code == 200
    assert guest.get("/api/board").status_code == 401


def test_dinner_from_app_wins_over_calendar():
    from tavle import store

    store.set_dinner("2030-01-08", "Fiskekaker", "family@example.com", "app")
    store.sync_calendar_dinners("mor", {"2030-01-08": "Pizza", "2030-01-09": "Taco"})
    plans = store.dinners("2030-01-01")
    assert plans["2030-01-08"]["text"] == "Fiskekaker"
    assert plans["2030-01-09"]["text"] == "Taco"
    store.sync_calendar_dinners("mor", {})
    assert list(store.dinners("2030-01-01")) == ["2030-01-08"]


def test_message_reader_turns_a_message_into_board_items(monkeypatch):
    from tavle import config, extract, store

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    store.replace_messages(
        "kidplan",
        [
            {
                "id": "a",
                "kind": "Tavla",
                "title": "Informasjon",
                "body": "Barnehagen stenger tidlig på fredag. Husk å ta med alt yttertøy hjem.",
                "at": "2030-01-07T08:00+01:00",
            }
        ],
    )

    class Block:
        type = "text"
        text = json.dumps(
            {
                "items": [
                    {
                        "title": "Barnehagen stenger kl. 16.00",
                        "date": "2030-01-11",
                        "time": "16:00",
                        "end_date": "",
                        "kind": "til_info",
                        "child": "",
                        "note": "",
                    },
                    {
                        "title": "Uten dato",
                        "date": "snart",
                        "time": "",
                        "end_date": "",
                        "kind": "husk",
                        "child": "",
                        "note": "",
                    },
                ]
            }
        )

    class Response:
        stop_reason = "end_turn"
        content = [Block()]

    calls = []

    class Messages:
        def create(self, **kwargs):
            calls.append(kwargs)
            return Response()

    class Client:
        messages = Messages()

    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2030, 1, 7, 9, 0, tzinfo=tz)

    monkeypatch.setattr(extract.anthropic, "Anthropic", lambda: Client())
    monkeypatch.setattr(extract, "datetime", Now)
    cfg = config.load()
    assert extract.run(cfg) == 1
    items = [i for i in store.all_items() if i["source"] == "melding"]
    assert [(i["start"], i["title"]) for i in items] == [
        ("2030-01-11T16:00", "Barnehagen stenger kl. 16.00")
    ]
    assert items[0]["url"] == "msg:kidplan:a"
    assert "<message>" in calls[0]["messages"][0]["content"]
    assert extract.run(cfg) == 0
    assert len(calls) == 1
    assert os.environ["TAVLE_DATA"]
