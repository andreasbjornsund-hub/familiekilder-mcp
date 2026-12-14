"""Flyt reads against an invented barnehage family; no network."""

from __future__ import annotations

import http.client
import io
import json
import tempfile
import unittest
import urllib.parse
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from familiekilder import flyt, flyt_auth, live_flyt_reader, live_readers
from familiekilder.api_transport import ApiHTTPError, ApiTransportError, DownloadResult
from familiekilder.core import FamiliekilderError, html_to_text
from familiekilder.flyt_auth import API_BASE_URL, TOKEN_ENDPOINT
from familiekilder.live_config import Config
from familiekilder.private_state import atomic_write_private_json
from familiekilder.source_adapter import SourceLoginRequired, SourceUnavailable
from familiekilder.source_server import ReadOnlyRuntime
from familiekilder.sync_snapshot import SyncSnapshot, snapshot_scope
from familiekilder_testing.flyt import FakeDownloadResponse, FakeGuardianTransport

PLACEMENT = "plass-1"
OLD_PLACEMENT = "plass-0"
MEDIA = f"https://{flyt.MEDIA_HOST}"
SINCE = datetime(2026, 11, 1, tzinfo=UTC)
TODAY = date(2026, 11, 13)


def photo(name: str) -> dict:
    """A diary photo as Flyt lists it: signed CloudFront links, no file name."""

    signed = "?d=150x150&Policy=oppdiktet&Signature=oppdiktet&Key-Pair-Id=oppdiktet"
    return {
        "id": f"bilde-{name}",
        "diaryPostId": "dagbok-1",
        "attachmentFileId": f"fil-{name}",
        "createdDate": "2026-11-12T13:00:00.123Z",
        "thumbnailUrl": f"{MEDIA}/barnehage-1/{name}{signed}",
        "previewUrl": f"{MEDIA}/barnehage-1/{name}{signed.replace('150x150', '1920x1920')}",
    }


def counts(payload: dict) -> dict:
    """Like Flyt: one key per day from ``from`` up to, not including, ``to``."""

    first = date.fromisoformat(payload["dateRange"]["from"][:10])
    end = date.fromisoformat(payload["dateRange"]["to"][:10])
    days = {}
    while first < end:
        days[first.isoformat()] = {"events": 1 if first in EVENT_DAYS else 0}
        first += timedelta(days=1)
    return {"counts": days}


EVENTS = {
    date(2026, 11, 20): {
        "id": "hendelse-1",
        "title": "Lysfest",
        "isAllDay": False,
        "attachmentCount": 1,
        "startDate": "2026-11-20T15:00:00Z",
        "endDate": "2026-11-20T16:30:00Z",
        "children": [{"id": "barn-1", "firstName": "Ola", "colorIndex": 3}],
    },
    # The last day of the first month-sized counts range (1 Nov - 1 Dec).
    date(2026, 12, 1): {
        "id": "hendelse-2",
        "title": "Juleverksted",
        "isAllDay": True,
        "attachmentCount": 0,
        "startDate": "2026-11-30T23:00:00Z",
        "endDate": "2026-12-01T23:00:00Z",
    },
}
EVENT_DAYS = set(EVENTS)


def events(payload: dict) -> list:
    day = date.fromisoformat(payload["statusDate"][:10])
    return [EVENTS[day], {"title": "Uten id"}] if day in EVENTS else []


def event_detail(payload: dict) -> dict:
    return {
        **EVENTS[date(2026, 11, 20)],
        "description": "Ta med lykt.",
        "attachments": [
            {
                "id": "fil-2",
                "fileName": "program.pdf",
                "url": f"{API_BASE_URL}/vfk/v1/files/fil-2",
            }
        ],
    }


def announcement(number: int, **extra) -> dict:
    return {
        "id": f"beskjed-{number}",
        "title": f"Beskjed {number}",
        "content": "<p>Husk <b>regntøy</b></p>",
        "startDate": "2026-11-10T08:00:00Z",
        "lastEditedDate": None,
        "stopDate": "2026-11-20T08:00:00Z",
        "hasAttachments": False,
        "attachments": [],
        **extra,
    }


class FakeGuardian:
    """Answers per path; records every call with its headers."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.failures: dict[str, list[Exception]] = {}
        self.routes = {
            "v1/children": [
                {
                    "firstName": "Ola",
                    "lastName": "Testesen",
                    "birthDate": "2021-05-01T00:00:00Z",
                    "hasPhoto": False,
                    "kindergartenData": {
                        "placementId": PLACEMENT,
                        "kindergartenId": "barnehage-1",
                        "childId": "barn-1",
                        "kindergartenName": "Eventyrskogen barnehage",
                        "unitName": "Bjørn",
                        "formsAvailable": True,
                        "guardianHasParentalResponsibility": True,
                        "hasPhoto": False,
                        "placements": [
                            {"placementId": PLACEMENT, "kindergartenName": "Eventyrskogen"},
                            {"placementId": OLD_PLACEMENT, "kindergartenName": "Gamle"},
                        ],
                    },
                },
                {"firstName": "Kari", "kindergartenData": None, "schoolData": {"pupilId": 7}},
            ],
            f"vfk/v1/children/{PLACEMENT}/announcements/search": {
                "resultList": [
                    announcement(
                        1,
                        hasAttachments=True,
                        attachments=[
                            {
                                "id": "fil-1",
                                "fileName": "plan.pdf",
                                "url": f"{API_BASE_URL}/vfk/v1/files/fil-1",
                            }
                        ],
                    )
                ],
                "totalCount": 0,
            },
            f"vfk/v1/children/{PLACEMENT}/announcements/beskjed-1": {
                "id": "beskjed-1",
                "title": "Beskjed 1",
                "content": "<p>Husk <b>regntøy</b></p>",
                "startDate": "2026-11-10T08:00:00Z",
                "stopDate": "2026-11-20T08:00:00Z",
                "isEdited": False,
                "isRead": False,
                "hasAttachments": True,
                "attachments": [
                    {
                        "id": "fil-1",
                        "fileName": "plan.pdf",
                        "url": (
                            f"{MEDIA}/barnehage-1/fil-1"
                            "?Key-Pair-Id=oppdiktet&Policy=oppdiktet"
                            "&Signature=oppdiktet-1&d=1&isMetadataRemoveEnabled=false"
                        ),
                    }
                ],
            },
            f"vfk/v1/children/{PLACEMENT}/diary-posts/search": {
                "resultList": [
                    {
                        "id": "dagbok-1",
                        "title": "",
                        "content": "Vi var i skogen.",
                        "createdDate": "2026-11-12T13:00:00Z",
                        "createdBy": {"firstName": "Pia", "lastName": "Pedagog"},
                        # The search shows only the first photo, and only its thumbnail.
                        "attachments": [
                            {
                                key: value
                                for key, value in photo("a").items()
                                if key != "previewUrl"
                            }
                        ],
                    }
                ],
                "totalCount": 1,
            },
            f"vfk/v1/children/{PLACEMENT}/diary-posts/dagbok-1": {
                "id": "dagbok-1",
                "title": "",
                "content": "Vi var i skogen.",
                "createdDate": "2026-11-12T13:00:00Z",
                "createdBy": {"firstName": "Pia", "lastName": "Pedagog"},
                "attachments": [photo("a"), photo("b"), photo("c")],
            },
            f"vfk/v1/children/{PLACEMENT}/attendances/search": {
                "resultList": [
                    {"id": "oppmote-2", "checkInDateTime": "2026-11-13T07:52:00.5Z"},
                    {
                        "id": "oppmote-1",
                        "checkInDateTime": "2026-11-12T07:37:09Z",
                        "checkOutDateTime": "2026-11-12T14:46:48.2Z",
                    },
                ],
                "totalCount": 2,
            },
            f"vfk/v1/children/{PLACEMENT}/messages": [
                {
                    "id": "melding-2",
                    "message": "Hentes 15",
                    "createdDate": "2026-11-12T07:00:00Z",
                    "sender": {"firstName": "Forelder", "lastName": "Testesen"},
                },
                {
                    "id": "melding-1",
                    "message": "Skjult",
                    "createdDate": "2026-11-11T07:00:00Z",
                    "isHidden": True,
                },
            ],
            f"vfk/v1/children/{PLACEMENT}/absences/search": {
                "resultList": [
                    {
                        "id": "fravaer-1",
                        "startDate": "2026-11-05T00:00:00Z",
                        "stopDate": "2026-11-06T00:00:00Z",
                        "comment": "Forkjølet",
                        "createdDate": "2026-11-04T18:00:00Z",
                        "modifiedBy": {"firstName": "Forelder"},
                    }
                ],
                "totalCount": 1,
            },
            f"vfk/v1/children/{PLACEMENT}/calendar/events/counts": counts,
            f"vfk/v1/children/{PLACEMENT}/calendar/events/search": events,
            f"vfk/v2/children/{PLACEMENT}/calendar/events/hendelse-1": event_detail,
            f"vfk/v2/children/{PLACEMENT}/calendar/events/hendelse-2": lambda payload: {
                **EVENTS[date(2026, 12, 1)],
                "description": None,
                "attachments": [],
            },
        }
        # The previous placement has nothing left to show.
        for path, value in list(self.routes.items()):
            if (
                PLACEMENT in path
                and "hendelse" not in path
                and "dagbok-1" not in path
                and "beskjed-1" not in path
            ):
                old = path.replace(PLACEMENT, OLD_PLACEMENT)
                if path.endswith("/messages"):
                    self.routes[old] = []
                elif callable(value):
                    self.routes[old] = (
                        (lambda payload: {"counts": {}}) if path.endswith("counts") else value
                    )
                else:
                    self.routes[old] = {"resultList": [], "totalCount": 0}

    def _answer(self, method, url, payload, bearer_token, headers):
        parsed = urllib.parse.urlsplit(url)
        path = parsed.path.lstrip("/")
        self.calls.append(
            {
                "method": method,
                "path": path,
                "query": parsed.query,
                "payload": payload,
                "token": bearer_token,
                "headers": dict(headers),
            }
        )
        failures = self.failures.get(path)
        if failures:
            raise failures.pop(0)
        if path not in self.routes:
            raise AssertionError(f"unexpected path {path}")
        value = self.routes[path]
        return value(payload) if callable(value) else value

    def get_json(self, url, *, bearer_token=None, headers=None):
        return self._answer("GET", url, None, bearer_token, headers)

    def post_json(self, url, payload, *, bearer_token=None, headers=None):
        return self._answer("POST", url, payload, bearer_token, headers)

    def download(
        self,
        url,
        target,
        *,
        bearer_token=None,
        headers=None,
        max_bytes=None,
        require_complete_ok=False,
    ):
        parsed = urllib.parse.urlsplit(url)
        self.calls.append(
            {
                "method": "DOWNLOAD",
                "host": parsed.hostname,
                "path": parsed.path,
                "query": parsed.query,
                "token": bearer_token,
                "headers": dict(headers or {}),
                "max_bytes": max_bytes,
                "require_complete_ok": require_complete_ok,
            }
        )
        failures = self.failures.get(parsed.hostname)
        if failures:
            raise failures.pop(0)
        if parsed.hostname == flyt.MEDIA_HOST:
            Path(target).write_bytes(b"\xff\xd8\xff oppdiktet")
            return DownloadResult(13, "0" * 64, "image/jpeg")
        Path(target).write_bytes(b"%PDF-1.4 oppdiktet")
        return DownloadResult(18, "0" * 64, "application/pdf")


class FakeAuth:
    def __init__(self) -> None:
        self.calls = 0

    def post_form(self, url, fields, **kwargs):
        assert url == TOKEN_ENDPOINT
        self.calls += 1
        return {
            "access_token": f"access-{self.calls + 1}",
            "refresh_token": f"refresh-{self.calls + 1}",
            "expires_in": 3600,
        }


class FlytReadTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        municipality = flyt_auth.parse_municipality(
            {
                "customerName": "fjordvik",
                "displayName": "Fjordvik kommune",
                "organizationNumber": "912345678",
            }
        )
        flyt_auth._store_client_config(self.root, flyt_auth.ClientConfig(municipality))
        flyt_auth.record_consent(self.root, at=1_800_000_000)
        atomic_write_private_json(flyt_auth.device_path(self.root), {"device_unique_id": "enhet-1"})
        atomic_write_private_json(
            flyt_auth.session_path(self.root),
            {
                "access_token": "access-1",
                "refresh_token": "refresh-1",
                "subject": "a" * 64,
                "device_unique_id": "enhet-1",
                "customer_key": "fjordvik",
                "updated_at": 1_800_000_000,
                "access_expires_at": 4_000_000_000,
            },
        )
        self.guardian = FakeGuardian()
        self.auth = FakeAuth()

    def client(self) -> flyt.Client:
        return flyt.Client(self.root, self.guardian, self.auth)

    def collect(self):
        return flyt.collect(self.client(), SINCE, today=TODAY)

    def test_only_listed_reads_pass_the_route_guard(self) -> None:
        self.assertEqual(flyt.guard_route("GET", "v1/children"), "v1/children")
        refused = [
            ("PUT", f"vfk/v1/children/{PLACEMENT}/announcements/a/seen"),
            ("GET", f"vfk/v1/children/{PLACEMENT}/announcements/a/seen"),
            ("POST", f"vfk/v1/children/{PLACEMENT}/messages/seen"),
            ("POST", f"vfk/v1/children/{PLACEMENT}/messages"),
            ("POST", f"vfk/v1/children/{PLACEMENT}/absences"),
            ("PUT", f"vfk/v1/children/{PLACEMENT}/absences/a"),
            ("DELETE", f"vfk/v1/children/{PLACEMENT}/absences/a"),
            ("POST", f"vfk/v1/children/{PLACEMENT}/consents/samtykke-1"),
            ("POST", "vfs/v1/notifications/register-device"),
            ("POST", "v2/session"),
            ("DELETE", "v2/session"),
            ("GET", "v1/children/../v2/session"),
            ("POST", "v1/children"),
        ]
        for method, path in refused:
            with self.subTest(method=method, path=path), self.assertRaises(SourceUnavailable):
                flyt.guard_route(method, path)
        with self.assertRaises(SourceUnavailable):
            flyt.guard_route("GET", f"vfk/v1/children/{PLACEMENT}/messages", {"Seen": "true"})
        for url in (
            "https://andre.example/fil",
            f"{API_BASE_URL}/vfk/v1/a/seen",
            f"http://{flyt_auth.API_HOST}/fil",
            f"{API_BASE_URL}/fil#x",
        ):
            with self.subTest(url=url), self.assertRaises(SourceUnavailable):
                flyt.guard_attachment(url)

    def test_refused_route_never_reaches_the_transport(self) -> None:
        client = self.client()
        with self.assertRaises(SourceUnavailable):
            client.read("PUT", f"vfk/v1/children/{PLACEMENT}/announcements/beskjed-1/seen")
        self.assertEqual(self.guardian.calls, [])

    def test_collect_normalizes_every_content_type(self) -> None:
        items, complete = self.collect()
        self.assertTrue(complete)
        by_type = {item["source_id"]: item for item in items}
        self.assertEqual(
            sorted(by_type),
            [
                f"absence:{PLACEMENT}:fravaer-1",
                f"announcement:{PLACEMENT}:beskjed-1",
                f"attendance:{PLACEMENT}:oppmote-1",
                f"attendance:{PLACEMENT}:oppmote-2",
                f"diary:{PLACEMENT}:dagbok-1",
                f"event:{PLACEMENT}:hendelse-1:20261120T150000Z",
                f"event:{PLACEMENT}:hendelse-2:20261130T230000Z",
                f"message:{PLACEMENT}:melding-2",
            ],
        )
        beskjed = by_type[f"announcement:{PLACEMENT}:beskjed-1"]
        self.assertEqual(
            (beskjed["type"], beskjed["child"], beskjed["published_at"]),
            ("announcement", "Ola Testesen", "2026-11-10T08:00:00+00:00"),
        )
        self.assertEqual(beskjed["body"].split(), ["Husk", "regntøy"])
        self.assertEqual(beskjed["attachments"][0]["filename"], "plan.pdf")
        self.assertEqual(beskjed["date_note"], "Vises til 2026-11-20")
        dagbok = by_type[f"diary:{PLACEMENT}:dagbok-1"]
        self.assertEqual(
            (dagbok["title"], dagbok["sender"], dagbok["topic"]),
            ("Dagbok", "Pia Pedagog", "Dagbok"),
        )
        # Every photo comes from the detail read, as the full-size preview.
        self.assertEqual(
            [(a["filename"], a["mime_type"]) for a in dagbok["attachments"]],
            [("bilde-1.jpg", "image/jpeg"), ("bilde-2.jpg", "image/jpeg"), ("bilde-3.jpg", "image/jpeg")],
        )
        self.assertIn("1920x1920", dagbok["attachments"][0]["_spec"]["url"])
        self.assertNotIn("content_complete", dagbok)
        melding = by_type[f"message:{PLACEMENT}:melding-2"]
        self.assertEqual(
            (melding["type"], melding["thread_id"], melding["title"]),
            ("message", f"messages:{PLACEMENT}", "Melding fra Forelder Testesen"),
        )
        hendelse = by_type[f"event:{PLACEMENT}:hendelse-1:20261120T150000Z"]
        self.assertEqual(
            (hendelse["type"], hendelse["event_start"], hendelse["event_end"]),
            ("event", "2026-11-20T15:00:00+00:00", "2026-11-20T16:30:00+00:00"),
        )
        self.assertEqual(hendelse["body"], "Ta med lykt.")
        self.assertIsNone(hendelse["location"])
        heldag = by_type[f"event:{PLACEMENT}:hendelse-2:20261130T230000Z"]
        self.assertEqual(heldag["date_note"], "Hele dagen")
        oppmote = by_type[f"attendance:{PLACEMENT}:oppmote-1"]
        self.assertEqual(
            (oppmote["type"], oppmote["topic"], oppmote["title"], oppmote["body"]),
            ("attendance", "Inn-/utsjekk", "Inn-/utsjekk 12.11.2026", "Sjekket inn 08:37. Sjekket ut 15:46."),
        )
        self.assertEqual(
            (oppmote["event_start"], oppmote["event_end"]),
            ("2026-11-12T07:37:09+00:00", "2026-11-12T14:46:48+00:00"),
        )
        self.assertEqual(
            by_type[f"attendance:{PLACEMENT}:oppmote-2"]["body"], "Sjekket inn 08:52."
        )
        fravaer = by_type[f"absence:{PLACEMENT}:fravaer-1"]
        self.assertEqual(
            (fravaer["type"], fravaer["title"], fravaer["body"]),
            ("absence", "Fravær 2026-11-05 – 2026-11-06", "Forkjølet"),
        )
        # Every request carries the app's headers and no Session-Id.
        for call in self.guardian.calls:
            self.assertEqual(call["token"], "access-1")
            self.assertEqual(
                call["headers"], {"Customer-Key": "fjordvik", "Accept-Language": "nb-NO"}
            )
        search = next(c for c in self.guardian.calls if c["path"].endswith("announcements/search"))
        self.assertEqual(
            search["payload"],
            {"sort": [{"orderBy": 1, "orderType": 1}], "paging": {"skip": 0, "take": 25}},
        )
        counts = [c for c in self.guardian.calls if c["path"].endswith(f"{PLACEMENT}/calendar/events/counts")]
        self.assertEqual(counts[0]["payload"]["childIds"], ["barn-1"])
        # ``to`` is midnight after the last day; Flyt leaves that day out.
        self.assertEqual(
            [c["payload"]["dateRange"] for c in counts],
            [
                {"from": "2026-11-01T00:00:00Z", "to": "2026-12-02T00:00:00Z"},
                {"from": "2026-12-02T00:00:00Z", "to": "2027-01-02T00:00:00Z"},
                {"from": "2027-01-02T00:00:00Z", "to": "2027-01-13T00:00:00Z"},
            ],
        )
        attendance = next(c for c in self.guardian.calls if c["path"].endswith("attendances/search"))
        self.assertEqual(attendance["payload"], {"paging": {"skip": 0, "take": 50}})
        # The previous placement is read too.
        self.assertTrue(any(OLD_PLACEMENT in c["path"] for c in self.guardian.calls))
        detail = next(c for c in self.guardian.calls if "/v2/" in "/" + c["path"])
        self.assertEqual(
            detail["payload"],
            {
                "occurrenceStartDate": "2026-11-20T15:00:00Z",
                "occurrenceEndDate": "2026-11-20T16:30:00Z",
            },
        )

    def test_old_items_are_left_out(self) -> None:
        self.guardian.routes[f"vfk/v1/children/{PLACEMENT}/announcements/search"] = {
            "resultList": [announcement(1, startDate="2026-01-01T08:00:00Z", stopDate=None)],
            "totalCount": 1,
        }
        items, _complete = self.collect()
        self.assertEqual([i for i in items if i["source_id"].startswith("announcement:")], [])

    def test_refreshes_once_on_401_and_uses_the_rotated_token(self) -> None:
        self.guardian.failures["v1/children"] = [ApiHTTPError(401)]
        flyt.placements(self.client())
        self.assertEqual(self.auth.calls, 1)
        self.assertEqual([c["token"] for c in self.guardian.calls], ["access-1", "access-2"])
        self.assertEqual(flyt_auth.local_session_for_use(self.root)["refresh_token"], "refresh-2")

    def test_second_401_needs_a_new_login(self) -> None:
        self.guardian.failures["v1/children"] = [ApiHTTPError(401), ApiHTTPError(401)]
        with self.assertRaises(SourceLoginRequired):
            flyt.placements(self.client())
        self.assertEqual(self.auth.calls, 1)

    def test_page_limit_marks_the_list_incomplete(self) -> None:
        full = {"resultList": [announcement(n) for n in range(25)], "totalCount": 10_000}
        self.guardian.routes[f"vfk/v1/children/{PLACEMENT}/announcements/search"] = full
        with patch.object(flyt, "MAX_PAGES", 3):
            items, complete = self.collect()
        self.assertFalse(complete)
        searches = [c for c in self.guardian.calls if c["path"].endswith(f"{PLACEMENT}/announcements/search")]
        self.assertEqual([c["payload"]["paging"]["skip"] for c in searches], [0, 25, 50])

    def test_newest_first_page_older_than_window_stops_paging(self) -> None:
        old = [
            announcement(n, startDate=f"2026-0{9 - n // 10}-{28 - n:02d}T08:00:00Z")
            for n in range(25)
        ]
        self.guardian.routes[f"vfk/v1/children/{PLACEMENT}/announcements/search"] = {
            "resultList": old,
            "totalCount": 10_000,
        }
        _items, complete = self.collect()
        self.assertTrue(complete)
        searches = [c for c in self.guardian.calls if c["path"].endswith(f"{PLACEMENT}/announcements/search")]
        self.assertEqual(len(searches), 1)

    def test_one_refused_stream_keeps_the_rest_but_is_incomplete(self) -> None:
        self.guardian.failures[f"vfk/v1/children/{PLACEMENT}/diary-posts/search"] = [
            ApiHTTPError(403)
        ]
        items, complete = self.collect()
        self.assertFalse(complete)
        self.assertFalse(any(item["source_id"].startswith("diary:") for item in items))
        self.assertTrue(any(item["source_id"].startswith("announcement:") for item in items))

    def test_reader_reference_get_item_and_download(self) -> None:
        client = self.client()
        items, complete = live_flyt_reader.list_items(self.root, flyt, client, SINCE.isoformat())
        self.assertTrue(complete)
        event = next(item for item in items if item["type"] == "event")
        self.assertEqual(
            event["reference"],
            {
                "kind": "event",
                "id": "hendelse-1",
                "child_id": PLACEMENT,
                "occurrence_id": "20261120T150000Z",
            },
        )
        again = live_flyt_reader.get_item(self.root, flyt, client, event["reference"])
        self.assertEqual(again["source_id"], event["source_id"])
        beskjed = next(item for item in items if item["type"] == "announcement")
        fetched = live_flyt_reader.get_item(self.root, flyt, client, beskjed["reference"])
        self.assertEqual(fetched["body"], beskjed["body"])
        with self.assertRaises(Exception):
            live_flyt_reader.get_item(self.root, flyt, client, {**beskjed["reference"], "url": "x"})
        directory = self.root / ".private" / "nedlasting"
        directory.mkdir(parents=True, mode=0o700)
        path, mime = live_flyt_reader.download(
            self.root,
            flyt,
            client,
            fetched,
            fetched["attachments"][0]["attachment_id"],
            beskjed["reference"],
            directory,
        )
        self.assertEqual((path.name, mime), ("plan.pdf", "application/pdf"))
        detail_call = self.guardian.calls[-2]
        self.assertEqual(
            (detail_call["method"], detail_call["path"], detail_call["token"]),
            ("GET", f"vfk/v1/children/{PLACEMENT}/announcements/beskjed-1", "access-1"),
        )
        self.assertEqual(
            detail_call["headers"], {"Customer-Key": "fjordvik", "Accept-Language": "nb-NO"}
        )
        download = self.guardian.calls[-1]
        self.assertEqual(
            (download["host"], download["token"], download["headers"], download["require_complete_ok"]),
            (flyt.MEDIA_HOST, None, {}, True),
        )

    def test_zero_total_next_to_rows_does_not_stop_paging(self) -> None:
        # Flyt's announcement search answers totalCount 0 next to real rows.
        def page(payload):
            skip = payload["paging"]["skip"]
            rows = [announcement(n) for n in range(skip, min(skip + 25, 30))]
            return {"resultList": rows, "totalCount": 0}

        self.guardian.routes[f"vfk/v1/children/{PLACEMENT}/announcements/search"] = page
        rows, complete = flyt.announcements(
            self.client(), flyt.Placement(PLACEMENT, "barn-1", "Ola")
        )
        self.assertTrue(complete)
        self.assertEqual(len(rows), 30)

    def test_diary_photos_come_from_the_photo_host_without_token(self) -> None:
        client = self.client()
        items, _complete = live_flyt_reader.list_items(self.root, flyt, client, SINCE.isoformat())
        dagbok = next(item for item in items if item["source_id"].startswith("diary:"))
        directory = self.root / ".private" / "nedlasting"
        directory.mkdir(parents=True, mode=0o700)
        path, mime = live_flyt_reader.download(
            self.root,
            flyt,
            client,
            dagbok,
            dagbok["attachments"][1]["attachment_id"],
            dagbok["reference"],
            directory,
        )
        self.assertEqual((path.name, mime), ("bilde-2.jpg", "image/jpeg"))
        download = self.guardian.calls[-1]
        self.assertEqual(
            (download["host"], download["token"], download["headers"]),
            (flyt.MEDIA_HOST, None, {}),
        )
        self.assertIn("1920x1920", download["query"])
        # An expired link is a source failure, never a reason to refresh tokens.
        self.guardian.failures[flyt.MEDIA_HOST] = [ApiHTTPError(403)]
        with self.assertRaises(SourceUnavailable):
            live_flyt_reader.download(
                self.root,
                flyt,
                client,
                dagbok,
                dagbok["attachments"][0]["attachment_id"],
                dagbok["reference"],
                directory,
            )
        self.assertEqual(self.auth.calls, 0)
        self.assertEqual(
            flyt.guard_attachment(f"{MEDIA}/barnehage-1/a?Signature=x"),
            f"{MEDIA}/barnehage-1/a?Signature=x",
        )
        for url in (f"http://{flyt.MEDIA_HOST}/a", "https://cdn.example/a"):
            with self.subTest(url=url), self.assertRaises(SourceUnavailable):
                flyt.guard_attachment(url)

    def test_diary_get_item_is_one_detail_read(self) -> None:
        client = self.client()
        reference = {"kind": "diary", "id": "dagbok-1", "child_id": PLACEMENT}
        before = len(self.guardian.calls)
        item = live_flyt_reader.get_item(self.root, flyt, client, reference)
        paths = [c["path"] for c in self.guardian.calls[before:]]
        self.assertEqual(paths, ["v1/children", f"vfk/v1/children/{PLACEMENT}/diary-posts/dagbok-1"])
        self.assertEqual(len(item["attachments"]), 3)
        self.assertEqual(flyt.guard_route("GET", paths[-1]), paths[-1])

    def test_every_listed_item_equals_its_get_item(self) -> None:
        # The list's detail hash is the hash get_item gives later, so both
        # paths must build the same item (docs/adding-a-service.md, «Listen og
        # `get_item` gir samme element»).
        without_photos = {
            "id": "dagbok-2",
            "title": "Tur",
            "content": "<p>Vi gikk til <b>bekken</b>.</p>",
            "createdDate": "2026-11-11T12:00:00Z",
            "createdBy": {"firstName": "Pia", "lastName": "Pedagog"},
            "attachments": [],
        }
        search = self.guardian.routes[f"vfk/v1/children/{PLACEMENT}/diary-posts/search"]
        search["resultList"].append(dict(without_photos))
        search["totalCount"] = 2
        # Even a detail that lacks a field the search row has gives the same
        # item both ways: the list does not fill it in from the search row.
        del self.guardian.routes[f"vfk/v1/children/{PLACEMENT}/diary-posts/dagbok-1"]["createdBy"]
        self.guardian.routes[f"vfk/v1/children/{PLACEMENT}/diary-posts/dagbok-2"] = dict(
            without_photos
        )
        client = self.client()
        items, complete = live_flyt_reader.list_items(
            self.root, flyt, client, SINCE.isoformat(), include_detail_hash=True
        )
        self.assertTrue(complete)
        kinds = {item["reference"]["kind"] for item in items}
        self.assertEqual(
            kinds, {"announcement", "diary", "message", "absence", "attendance", "event"}
        )
        diaries = {item["source_id"] for item in items if item["reference"]["kind"] == "diary"}
        self.assertEqual(diaries, {f"diary:{PLACEMENT}:dagbok-1", f"diary:{PLACEMENT}:dagbok-2"})
        for listed in items:
            with self.subTest(listed["source_id"]):
                fetched = live_flyt_reader.get_item(self.root, flyt, client, listed["reference"])
                self.assertEqual(listed.pop("_fresh_detail_hash"), live_readers.content_hash(fetched))
                self.assertEqual(listed, fetched)

    def test_refused_diary_detail_keeps_the_post_but_is_incomplete(self) -> None:
        self.guardian.failures[f"vfk/v1/children/{PLACEMENT}/diary-posts/dagbok-1"] = [
            ApiHTTPError(403)
        ]
        items, complete = self.collect()
        self.assertFalse(complete)
        dagbok = next(item for item in items if item["source_id"].startswith("diary:"))
        self.assertIs(dagbok["content_complete"], False)
        # Only the search's first photo remains, as a thumbnail.
        self.assertEqual(len(dagbok["attachments"]), 1)
        self.assertIn("150x150", dagbok["attachments"][0]["_spec"]["url"])

    def test_attendance_reference_reads_again(self) -> None:
        client = self.client()
        reference = {"kind": "attendance", "id": "oppmote-1", "child_id": PLACEMENT}
        item = live_flyt_reader.get_item(self.root, flyt, client, reference)
        self.assertEqual(item["source_id"], f"attendance:{PLACEMENT}:oppmote-1")

    def test_snapshot_reuses_reads_with_the_same_payload(self) -> None:
        atomic_write_private_json(
            flyt_auth.session_path(self.root), {**flyt_auth._read_session(self.root)}
        )
        client = self.client()
        with snapshot_scope(SyncSnapshot("oppdiktet-jobb"), self.root):
            flyt.placements(client)
            flyt.placements(client)
            flyt.announcements(client, flyt.Placement(PLACEMENT, "barn-1", "Ola"))
            flyt.announcements(client, flyt.Placement(PLACEMENT, "barn-1", "Ola"))
        self.assertEqual(len(self.guardian.calls), 2)

    def test_announcement_detail_route_and_reserved_ids_are_guarded(self) -> None:
        detail_path = f"vfk/v1/children/{PLACEMENT}/announcements/beskjed-1"
        self.assertEqual(flyt.guard_route("GET", detail_path), detail_path)
        with self.assertRaises(SourceUnavailable):
            flyt.guard_route("GET", detail_path, {"include": "all"})

        client = self.client()
        placement = flyt.Placement(PLACEMENT, "barn-1", "Ola")
        for reserved in ("search", "unread-count", "seen", "badges", "SEARCH", "Unread-Count"):
            path = f"vfk/v1/children/{PLACEMENT}/announcements/{reserved}"
            with self.subTest(reserved=reserved):
                with self.assertRaises(SourceUnavailable):
                    flyt.guard_route("GET", path)
                with self.assertRaises(SourceUnavailable):
                    client.read("GET", path)
                with self.assertRaises(SourceUnavailable):
                    flyt.announcement_detail(client, placement, reserved)
        self.assertEqual(self.guardian.calls, [])

        detail = flyt.announcement_detail(client, placement, "beskjed-1")
        self.assertEqual(detail["id"], "beskjed-1")
        self.assertEqual(detail["attachments"][0]["id"], "fil-1")
        self.assertEqual(len(self.guardian.calls), 1)
        self.assertEqual(self.guardian.calls[0]["path"], detail_path)

    def test_announcement_listing_uses_search_id_and_filename_without_detail_call(self) -> None:
        # Live search rows omit seenDate on unread announcements and omit url on attachments.
        unread_row = announcement(
            10,
            isRead=False,
            hasAttachments=True,
            attachments=[{"id": "fil-u1", "fileName": "ukeplan.txt"}],
        )
        read_row = announcement(
            11,
            isRead=True,
            seenDate="2026-11-10T09:00:00Z",
            hasAttachments=True,
            attachments=[{"id": "fil-l1", "fileName": "turinfo.pdf"}],
        )
        self.guardian.routes[f"vfk/v1/children/{PLACEMENT}/announcements/search"] = {
            "resultList": [unread_row, read_row],
            "totalCount": 0,
        }
        client = self.client()
        items, complete = live_flyt_reader.list_items(
            self.root, flyt, client, SINCE.isoformat(), include_detail_hash=True
        )
        self.assertTrue(complete)
        detail_calls = [
            call
            for call in self.guardian.calls
            if call["method"] == "GET" and "/announcements/" in call["path"]
        ]
        self.assertEqual(detail_calls, [])

        listed_unread = next(
            item for item in items if item["source_id"] == f"announcement:{PLACEMENT}:beskjed-10"
        )
        self.assertNotIn("content_complete", listed_unread)
        self.assertEqual(len(listed_unread["attachments"]), 1)
        public = live_readers.normalized_item(listed_unread)
        self.assertEqual(
            set(public["attachments"][0]),
            {"attachment_id", "filename", "mime_type"},
        )
        self.assertEqual(public["attachments"][0]["filename"], "ukeplan.txt")
        self.assertEqual(
            listed_unread["attachments"][0]["_spec"],
            {
                "kind": "announcement",
                "placement_id": PLACEMENT,
                "announcement_id": "beskjed-10",
                "id": "fil-u1",
                "fileName": "ukeplan.txt",
            },
        )
        self.assertNotIn("url", listed_unread["attachments"][0]["_spec"])

        fetched = live_flyt_reader.get_item(self.root, flyt, client, listed_unread["reference"])
        self.assertEqual(
            listed_unread["_fresh_detail_hash"],
            live_readers.content_hash(fetched),
        )
        detail_calls = [
            call
            for call in self.guardian.calls
            if call["method"] == "GET" and "/announcements/" in call["path"]
        ]
        self.assertEqual(detail_calls, [])

    def test_announcement_download_refuses_supplied_url_and_guards_exact_media_host(self) -> None:
        client = self.client()
        placement = flyt.Placement(PLACEMENT, "barn-1", "Ola")
        row = announcement(
            1,
            isRead=False,
            hasAttachments=True,
            attachments=[{"id": "fil-1", "fileName": "plan.pdf"}],
        )
        item = live_readers.ref_item(
            flyt.normalize_announcement(row, placement),
            {"kind": "announcement", "id": "beskjed-1", "child_id": PLACEMENT},
        )
        directory = self.root / ".private" / "nedlasting"
        directory.mkdir(parents=True, mode=0o700)
        attachment_id = item["attachments"][0]["attachment_id"]
        supplied = f"{MEDIA}/barnehage-1/forfalsket?Signature=abc"

        # Supplied URL in _spec is refused before any network call.
        tampered_spec = {
            **item,
            "attachments": [
                {
                    **item["attachments"][0],
                    "_spec": {**item["attachments"][0]["_spec"], "url": supplied},
                }
            ],
        }
        with self.assertRaises(SourceUnavailable):
            live_flyt_reader.download(
                self.root, flyt, client, tampered_spec, attachment_id, item["reference"], directory
            )

        # Supplied URL in public attachment metadata is refused before any network call.
        tampered_meta = {
            **item,
            "attachments": [{**item["attachments"][0], "url": supplied}],
        }
        with self.assertRaises(SourceUnavailable):
            live_flyt_reader.download(
                self.root, flyt, client, tampered_meta, attachment_id, item["reference"], directory
            )

        # Supplied URL in reference is refused before any network call.
        with self.assertRaises(FamiliekilderError):
            live_flyt_reader.download(
                self.root,
                flyt,
                client,
                item,
                attachment_id,
                {**item["reference"], "url": supplied},
                directory,
            )
        self.assertEqual(self.guardian.calls, [])

        # Strict guard accepts only exact MEDIA_HOST over HTTPS on default port or 443.
        self.assertEqual(
            flyt.guard_announcement_attachment(f"{MEDIA}/barnehage-1/fil-1?Signature=x"),
            f"{MEDIA}/barnehage-1/fil-1?Signature=x",
        )
        self.assertEqual(
            flyt.guard_announcement_attachment(f"https://{flyt.MEDIA_HOST}:443/barnehage-1/fil-1"),
            f"https://{flyt.MEDIA_HOST}:443/barnehage-1/fil-1",
        )
        for bad_url in (
            f"http://{flyt.MEDIA_HOST}/barnehage-1/fil-1",
            f"https://{flyt.MEDIA_HOST}:444/barnehage-1/fil-1",
            f"https://user@{flyt.MEDIA_HOST}/barnehage-1/fil-1",
            f"https://user:pass@{flyt.MEDIA_HOST}/barnehage-1/fil-1",
            f"{MEDIA}/barnehage-1/fil-1#fragment",
            f"{MEDIA}/barnehage-1/../fil-1",
            f"{MEDIA}/barnehage-1/seen",
            f"{API_BASE_URL}/vfk/v1/files/fil-1",
            "https://cdn.barnehage.visma.no/barnehage-1/fil-1",
            f"https://{flyt.MEDIA_HOST}.eksempel.invalid/barnehage-1/fil-1",
        ):
            with self.subTest(bad_url=bad_url), self.assertRaises(SourceUnavailable):
                flyt.guard_announcement_attachment(bad_url)

    def test_api_host_is_refused_for_all_attachment_downloads(self) -> None:
        api_urls = [
            f"{API_BASE_URL}/vfk/v1/children/{PLACEMENT}/announcements/beskjed-1",
            f"{API_BASE_URL}/v1/children/badges",
            f"{API_BASE_URL}/v2/session",
            f"{API_BASE_URL}/vfk/v1/children/{PLACEMENT}/announcements/search",
            f"{API_BASE_URL}/vfk/v1/files/fil-1",
        ]
        client = self.client()
        placement = flyt.Placement(PLACEMENT, "barn-1", "Ola")
        directory = self.root / ".private" / "nedlasting"
        directory.mkdir(parents=True, mode=0o700)

        for url in api_urls:
            with self.subTest(path="guards", url=url):
                with self.assertRaises(SourceUnavailable):
                    flyt.guard_attachment(url)
                with self.assertRaises(SourceUnavailable):
                    flyt.guard_announcement_attachment(url)
                with self.assertRaises(SourceUnavailable):
                    client.download(url, directory / "fil.pdf", flyt.DownloadBudget())

            # Announcement path: detail returns an API_HOST URL -> refused before download.
            self.guardian.routes[f"vfk/v1/children/{PLACEMENT}/announcements/beskjed-1"] = {
                "id": "beskjed-1",
                "title": "Beskjed 1",
                "content": "Tekst",
                "startDate": "2026-11-10T08:00:00Z",
                "stopDate": None,
                "isEdited": False,
                "isRead": False,
                "hasAttachments": True,
                "attachments": [{"id": "fil-1", "fileName": "plan.pdf", "url": url}],
            }
            ann_item = live_readers.ref_item(
                flyt.normalize_announcement(
                    announcement(
                        1,
                        hasAttachments=True,
                        attachments=[{"id": "fil-1", "fileName": "plan.pdf"}],
                    ),
                    placement,
                ),
                {"kind": "announcement", "id": "beskjed-1", "child_id": PLACEMENT},
            )
            with self.subTest(path="announcement", url=url):
                before_downloads = [c for c in self.guardian.calls if c["method"] == "DOWNLOAD"]
                with self.assertRaises(SourceUnavailable):
                    live_flyt_reader.download(
                        self.root,
                        flyt,
                        client,
                        ann_item,
                        ann_item["attachments"][0]["attachment_id"],
                        ann_item["reference"],
                        directory,
                    )
                after_downloads = [c for c in self.guardian.calls if c["method"] == "DOWNLOAD"]
                self.assertEqual(len(after_downloads), len(before_downloads))

            # General path (calendar event and diary post): API_HOST URL refused before transport.
            event_item = live_readers.ref_item(
                flyt.normalize_event(
                    {
                        **EVENTS[date(2026, 11, 20)],
                        "description": "Ta med lykt.",
                        "attachments": [{"id": "fil-2", "fileName": "program.pdf", "url": url}],
                    },
                    placement,
                ),
                {
                    "kind": "event",
                    "id": "hendelse-1",
                    "child_id": PLACEMENT,
                    "occurrence_id": "20261120T150000Z",
                },
            )
            diary_item = live_readers.ref_item(
                flyt.normalize_diary_post(
                    {
                        "id": "dagbok-1",
                        "title": "Dagbok",
                        "content": "Skogstur",
                        "createdDate": "2026-11-12T13:00:00Z",
                        "attachments": [{"id": "bilde-a", "previewUrl": url}],
                    },
                    placement,
                ),
                {"kind": "diary", "id": "dagbok-1", "child_id": PLACEMENT},
            )
            for label, target_item in (("event", event_item), ("diary", diary_item)):
                with self.subTest(path=label, url=url):
                    before = len(self.guardian.calls)
                    with self.assertRaises(SourceUnavailable):
                        live_flyt_reader.download(
                            self.root,
                            flyt,
                            client,
                            target_item,
                            target_item["attachments"][0]["attachment_id"],
                            target_item["reference"],
                            directory,
                        )
                    self.assertEqual(len(self.guardian.calls), before)

    def test_announcement_detail_verification_rejects_mismatches_without_leaking_url(self) -> None:
        client = self.client()
        placement = flyt.Placement(PLACEMENT, "barn-1", "Ola")
        directory = self.root / ".private" / "nedlasting"
        directory.mkdir(parents=True, mode=0o700)
        secret_url = f"{MEDIA}/barnehage-1/fil-1?Signature=hemmelig-signatur-xyz"
        listed_item = live_readers.ref_item(
            flyt.normalize_announcement(
                announcement(
                    1,
                    hasAttachments=True,
                    attachments=[{"id": "fil-1", "fileName": "plan.pdf"}],
                ),
                placement,
            ),
            {"kind": "announcement", "id": "beskjed-1", "child_id": PLACEMENT},
        )
        attachment_id = listed_item["attachments"][0]["attachment_id"]

        base_detail = {
            "id": "beskjed-1",
            "title": "Beskjed 1",
            "content": "Tekst",
            "startDate": "2026-11-10T08:00:00Z",
            "stopDate": None,
            "isEdited": False,
            "isRead": False,
            "hasAttachments": True,
        }
        cases = {
            "wrong_announcement_id": {
                **base_detail,
                "id": "beskjed-999",
                "attachments": [{"id": "fil-1", "fileName": "plan.pdf", "url": secret_url}],
            },
            "missing_attachment_row": {
                **base_detail,
                "attachments": [{"id": "fil-annen", "fileName": "plan.pdf", "url": secret_url}],
            },
            "duplicate_attachment_id": {
                **base_detail,
                "attachments": [
                    {"id": "fil-1", "fileName": "plan.pdf", "url": secret_url},
                    {"id": "fil-1", "fileName": "plan.pdf", "url": secret_url},
                ],
            },
            "duplicate_attachment_id_different_name": {
                **base_detail,
                "attachments": [
                    {"id": "fil-1", "fileName": "plan.pdf", "url": secret_url},
                    {"id": "fil-1", "fileName": "annet.pdf", "url": secret_url},
                ],
            },
            "changed_filename": {
                **base_detail,
                "attachments": [{"id": "fil-1", "fileName": "endret.pdf", "url": secret_url}],
            },
            "missing_url": {
                **base_detail,
                "attachments": [{"id": "fil-1", "fileName": "plan.pdf"}],
            },
            "empty_url": {
                **base_detail,
                "attachments": [{"id": "fil-1", "fileName": "plan.pdf", "url": ""}],
            },
            "wrong_host_url": {
                **base_detail,
                "attachments": [
                    {
                        "id": "fil-1",
                        "fileName": "plan.pdf",
                        "url": "https://fremmed.example/fil-1?Signature=hemmelig-signatur-xyz",
                    }
                ],
            },
        }
        for label, detail_reply in cases.items():
            self.guardian.routes[f"vfk/v1/children/{PLACEMENT}/announcements/beskjed-1"] = detail_reply
            before_downloads = [c for c in self.guardian.calls if c["method"] == "DOWNLOAD"]
            with self.subTest(case=label):
                with self.assertRaises(SourceUnavailable) as raised:
                    live_flyt_reader.download(
                        self.root,
                        flyt,
                        client,
                        listed_item,
                        attachment_id,
                        listed_item["reference"],
                        directory,
                    )
                message = str(raised.exception)
                self.assertNotIn("hemmelig-signatur-xyz", message)
                self.assertNotIn("https://", message)
                self.assertNotIn(flyt.MEDIA_HOST, message)
                after_downloads = [c for c in self.guardian.calls if c["method"] == "DOWNLOAD"]
                self.assertEqual(len(after_downloads), len(before_downloads))

    def test_snapshot_never_stores_announcement_detail_and_rotates_signatures(self) -> None:
        detail_calls = 0

        def rotating_detail(_query):
            nonlocal detail_calls
            detail_calls += 1
            return {
                "id": "beskjed-1",
                "title": "Beskjed 1",
                "content": "<p>Husk tursekk</p>",
                "startDate": "2026-11-10T08:00:00Z",
                "stopDate": "2026-11-20T08:00:00Z",
                "isEdited": False,
                "isRead": False,
                "hasAttachments": True,
                "attachments": [
                    {
                        "id": "fil-1",
                        "fileName": "ukeplan.txt",
                        "url": (
                            f"{MEDIA}/barnehage-1/fil-1"
                            f"?Key-Pair-Id=oppdiktet&Policy=oppdiktet"
                            f"&Signature=rotert-{detail_calls}&d=1&isMetadataRemoveEnabled=false"
                        ),
                    }
                ],
            }

        calendar_media_url = f"{MEDIA}/barnehage-1/program-2?Policy=oppdiktet&Signature=cal-1&Key-Pair-Id=k"
        routes = {
            "v1/children": self.guardian.routes["v1/children"],
            f"vfk/v1/children/{PLACEMENT}/announcements/search": {
                "resultList": [
                    announcement(
                        1,
                        isRead=False,
                        hasAttachments=True,
                        attachments=[
                            {
                                "id": "fil-1",
                                "fileName": "ukeplan.txt",
                                "url": f"{API_BASE_URL}/vfk/v1/files/legacy-url-in-search",
                            }
                        ],
                    )
                ],
                "totalCount": 0,
            },
            f"vfk/v1/children/{PLACEMENT}/announcements/beskjed-1": rotating_detail,
            f"vfk/v1/children/{PLACEMENT}/diary-posts/search": self.guardian.routes[
                f"vfk/v1/children/{PLACEMENT}/diary-posts/search"
            ],
            f"vfk/v1/children/{PLACEMENT}/diary-posts/dagbok-1": self.guardian.routes[
                f"vfk/v1/children/{PLACEMENT}/diary-posts/dagbok-1"
            ],
            f"vfk/v1/children/{PLACEMENT}/attendances/search": {"resultList": [], "totalCount": 0},
            f"vfk/v1/children/{PLACEMENT}/messages": [],
            f"vfk/v1/children/{PLACEMENT}/absences/search": {"resultList": [], "totalCount": 0},
            f"vfk/v1/children/{PLACEMENT}/calendar/events/counts": counts,
            f"vfk/v1/children/{PLACEMENT}/calendar/events/search": events,
            f"vfk/v2/children/{PLACEMENT}/calendar/events/hendelse-1": lambda _payload: {
                **EVENTS[date(2026, 11, 20)],
                "description": "Ta med lykt.",
                "attachments": [
                    {"id": "fil-2", "fileName": "program.txt", "url": calendar_media_url}
                ],
            },
            f"vfk/v2/children/{PLACEMENT}/calendar/events/hendelse-2": lambda _payload: {
                **EVENTS[date(2026, 12, 1)],
                "description": None,
                "attachments": [],
            },
        }
        for path, value in list(routes.items()):
            if (
                PLACEMENT in path
                and "hendelse" not in path
                and "dagbok-1" not in path
                and "beskjed-1" not in path
            ):
                old = path.replace(PLACEMENT, OLD_PLACEMENT)
                if path.endswith("/messages"):
                    routes[old] = []
                elif callable(value):
                    routes[old] = (
                        (lambda _p: {"counts": {}}) if path.endswith("counts") else value
                    )
                else:
                    routes[old] = {"resultList": [], "totalCount": 0}

        downloads = {
            "/barnehage-1/fil-1": {
                "status": 200,
                "body": "Ukeplan med turdag torsdag.".encode("utf-8"),
                "headers": {"Content-Type": "image/[object Object]"},
            },
            "/barnehage-1/a": {
                "status": 200,
                "body": b"\xff\xd8\xff oppdiktet bilde",
                "headers": {"Content-Type": "image/jpeg"},
            },
            "/barnehage-1/program-2": {
                "status": 200,
                "body": "Program for lysfest.".encode("utf-8"),
                "headers": {"Content-Type": "text/plain"},
            },
        }
        transport = FakeGuardianTransport(routes, downloads=downloads)
        client = flyt.Client(self.root, transport, self.auth)
        snapshot = SyncSnapshot("oppdiktet-snapshot-jobb")
        directory = self.root / ".private" / "nedlasting"
        directory.mkdir(parents=True, mode=0o700)

        with snapshot_scope(snapshot, self.root):
            items, complete = live_flyt_reader.list_items(
                self.root, flyt, client, SINCE.isoformat()
            )
            self.assertTrue(complete)
            beskjed = next(i for i in items if i["source_id"] == f"announcement:{PLACEMENT}:beskjed-1")
            dagbok = next(i for i in items if i["source_id"] == f"diary:{PLACEMENT}:dagbok-1")
            hendelse = next(
                i
                for i in items
                if i["source_id"] == f"event:{PLACEMENT}:hendelse-1:20261120T150000Z"
            )

            # (a) Two downloads of an announcement attachment rotate the detail signature.
            first_path, first_mime = live_flyt_reader.download(
                self.root,
                flyt,
                client,
                beskjed,
                beskjed["attachments"][0]["attachment_id"],
                beskjed["reference"],
                directory,
            )
            second_path, second_mime = live_flyt_reader.download(
                self.root,
                flyt,
                client,
                beskjed,
                beskjed["attachments"][0]["attachment_id"],
                beskjed["reference"],
                directory,
            )
            self.assertEqual((first_path.name, first_mime), ("ukeplan.txt", "text/plain"))
            self.assertEqual((second_path.name, second_mime), ("ukeplan.txt", "text/plain"))
            self.assertEqual(detail_calls, 2)
            ann_downloads = [
                c
                for c in transport.calls
                if c["method"] == "DOWNLOAD" and c["path"] == "/barnehage-1/fil-1"
            ]
            self.assertEqual(len(ann_downloads), 2)
            self.assertIn("Signature=rotert-1", ann_downloads[0]["query"])
            self.assertIn("Signature=rotert-2", ann_downloads[1]["query"])
            self.assertEqual(ann_downloads[0]["bearer_token"], None)
            self.assertEqual(ann_downloads[0]["headers"], {})

            # (c) Search responses with thumbnailUrl (diary) and url (announcement) are reused.
            search_calls_before = [
                c for c in transport.calls if c["path"].endswith(("/announcements/search", "/diary-posts/search"))
            ]
            flyt.announcements(client, flyt.Placement(PLACEMENT, "barn-1", "Ola"), SINCE)
            flyt.diary_posts(client, flyt.Placement(PLACEMENT, "barn-1", "Ola"), SINCE)
            search_calls_after = [
                c for c in transport.calls if c["path"].endswith(("/announcements/search", "/diary-posts/search"))
            ]
            self.assertEqual(len(search_calls_after), len(search_calls_before))

            # (d) Diary photo and calendar attachment downloads work as before on MEDIA_HOST.
            diary_path, diary_mime = live_flyt_reader.download(
                self.root,
                flyt,
                client,
                dagbok,
                dagbok["attachments"][0]["attachment_id"],
                dagbok["reference"],
                directory,
            )
            self.assertEqual((diary_path.name, diary_mime), ("bilde-1.jpg", "image/jpeg"))
            cal_path, cal_mime = live_flyt_reader.download(
                self.root,
                flyt,
                client,
                hendelse,
                hendelse["attachments"][0]["attachment_id"],
                hendelse["reference"],
                directory,
            )
            self.assertEqual((cal_path.name, cal_mime), ("program.txt", "text/plain"))

        # (b) Inspect snapshot contents: search replies are present, but no detail reply or URL.
        serialized = json.dumps(list(snapshot._entries.values()), ensure_ascii=False)
        self.assertIn("legacy-url-in-search", serialized)
        self.assertIn("thumbnailUrl", serialized)
        self.assertNotIn("rotert-1", serialized)
        self.assertNotIn("rotert-2", serialized)
        self.assertNotIn("isMetadataRemoveEnabled", serialized)

        # (e) Ordinary ReadOnlyRuntime without snapshot key works end-to-end.
        with patch.object(flyt, "default_transport", return_value=transport):
            runtime = ReadOnlyRuntime(Config(self.root, {"flyt": frozenset()}))
            try:
                self.assertIsNone(runtime.sync_snapshot())
                listed = runtime.list_items("flyt", SINCE.isoformat())
                ann_listed = next(
                    i
                    for i in listed["items"]
                    if i["source_id"] == f"announcement:{PLACEMENT}:beskjed-1"
                )
                result = runtime.read_attachment(
                    "flyt",
                    ann_listed["reference"],
                    ann_listed["attachments"][0]["attachment_id"],
                )
                payload = json.loads(result.content[0].text)
                self.assertIn("Ukeplan med turdag torsdag.", payload["pages"][0]["text"])
            finally:
                runtime.close()

    def test_content_hash_parity_with_legacy_normalization(self) -> None:
        # Pinned copy of the old announcement attachment normalization (as in test_html_to_text.py).
        def old_attachments(rows):
            result = []
            for row in rows if isinstance(rows, list) else []:
                if isinstance(row, Mapping) and isinstance(row.get("url"), str):
                    result.append(
                        live_readers.attachment_metadata(
                            {
                                "id": row.get("id"),
                                "fileName": row.get("fileName"),
                                "url": row["url"],
                            }
                        )
                    )
            return result

        def old_normalize_announcement(row, placement):
            item = flyt._base("announcement", placement, row["id"], topic="Beskjed")
            item.update(
                published_at=flyt._iso(row.get("startDate")),
                changed_at=flyt._iso(row.get("lastEditedDate")),
                title=(
                    row.get("title")
                    if isinstance(row.get("title"), str) and row["title"]
                    else "Beskjed"
                ),
                body=html_to_text(row.get("content")) or "",
                attachments=old_attachments(row.get("attachments")),
            )
            stop = flyt._iso(row.get("stopDate"))
            if stop:
                item["date_note"] = f"Vises til {stop[:10]}"
            if row.get("hasAttachments") is True and not item["attachments"]:
                item["content_complete"] = False
            return item

        placement = flyt.Placement(PLACEMENT, "barn-1", "Ola Testesen")

        # 1. Valid unique URL lists and legacy unverifiable URL rows keep byte-identical public
        #    metadata, content_hash and observation_content_hash.
        unchanged_cases = [
            (
                "valid_unique_url_list",
                announcement(
                    1,
                    hasAttachments=True,
                    attachments=[
                        {"id": "fil-1", "fileName": "plan.pdf", "url": f"{API_BASE_URL}/files/1"},
                        {"id": "fil-2", "fileName": "liste.txt", "url": f"{API_BASE_URL}/files/2"},
                    ],
                ),
            ),
            (
                "legacy_missing_id",
                announcement(
                    2,
                    hasAttachments=True,
                    attachments=[{"fileName": "plan.pdf", "url": f"{MEDIA}/bhg/plan.pdf"}],
                ),
            ),
            (
                "legacy_missing_filename",
                announcement(
                    3,
                    hasAttachments=True,
                    attachments=[{"id": "fil-3", "url": f"{MEDIA}/bhg/rapport.pdf"}],
                ),
            ),
            (
                "legacy_literal_vedlegg_filename",
                announcement(
                    4,
                    hasAttachments=True,
                    attachments=[
                        {"id": "fil-4", "fileName": "vedlegg", "url": f"{MEDIA}/bhg/ukeplan.pdf"}
                    ],
                ),
            ),
            (
                "legacy_missing_both",
                announcement(
                    5,
                    hasAttachments=True,
                    attachments=[{"url": f"{MEDIA}/bhg/skjema.pdf"}],
                ),
            ),
            (
                "no_attachments",
                announcement(6, hasAttachments=False, attachments=[]),
            ),
        ]
        for label, row in unchanged_cases:
            with self.subTest(case=label):
                old_item = old_normalize_announcement(row, placement)
                new_item = flyt.normalize_announcement(row, placement)
                self.assertEqual(
                    live_readers.normalized_item(new_item),
                    live_readers.normalized_item(old_item),
                )
                self.assertEqual(
                    live_readers.content_hash(new_item),
                    live_readers.content_hash(old_item),
                )
                self.assertEqual(
                    live_readers.observation_content_hash(new_item),
                    live_readers.observation_content_hash(old_item),
                )
                for att in new_item["attachments"]:
                    self.assertNotIn("url", att)
                    self.assertNotIn("url", att["_spec"])

        # Legacy unverifiable URL rows are refused for download before transport.
        client = self.client()
        directory = self.root / ".private" / "nedlasting"
        directory.mkdir(parents=True, mode=0o700)
        for label, row in unchanged_cases[1:5]:
            item = live_readers.ref_item(
                flyt.normalize_announcement(row, placement),
                {"kind": "announcement", "id": row["id"], "child_id": PLACEMENT},
            )
            with self.subTest(legacy_download_refused=label):
                with self.assertRaises(SourceUnavailable) as raised:
                    live_flyt_reader.download(
                        self.root,
                        flyt,
                        client,
                        item,
                        item["attachments"][0]["attachment_id"],
                        item["reference"],
                        directory,
                    )
                self.assertNotIn("https://", str(raised.exception))
        self.assertEqual(self.guardian.calls, [])

        # 2. Intentionally changed hash cases: previously empty/incomplete ID rows, mixed list,
        #    and ID rows where hasAttachments is missing or False.
        changed_cases = [
            (
                "previously_empty_incomplete",
                announcement(
                    10,
                    hasAttachments=True,
                    attachments=[{"id": "fil-10", "fileName": "plan.pdf"}],
                ),
            ),
            (
                "mixed_url_and_id_rows",
                announcement(
                    11,
                    hasAttachments=True,
                    attachments=[
                        {"id": "fil-11a", "fileName": "a.pdf", "url": f"{MEDIA}/bhg/a.pdf"},
                        {"id": "fil-11b", "fileName": "b.pdf"},
                    ],
                ),
            ),
            (
                "id_rows_has_attachments_false",
                announcement(
                    12,
                    hasAttachments=False,
                    attachments=[{"id": "fil-12", "fileName": "c.pdf"}],
                ),
            ),
            (
                "id_rows_has_attachments_missing",
                {
                    key: value
                    for key, value in announcement(
                        13,
                        attachments=[{"id": "fil-13", "fileName": "d.pdf"}],
                    ).items()
                    if key != "hasAttachments"
                },
            ),
        ]
        for label, row in changed_cases:
            with self.subTest(changed_case=label):
                old_item = old_normalize_announcement(row, placement)
                new_item = flyt.normalize_announcement(row, placement)
                self.assertNotEqual(
                    live_readers.content_hash(new_item),
                    live_readers.content_hash(old_item),
                )

        # 3. Other content types (diary, attendance, absence, message, calendar) keep identical
        #    public metadata and hashes compared to the previous normalization.
        diary_row = {
            "id": "dagbok-1",
            "title": "Skogstur",
            "content": "Fin tur",
            "createdDate": "2026-11-12T13:00:00Z",
            "createdBy": {"firstName": "Pia", "lastName": "Pedagog"},
            "attachments": [photo("a")],
        }
        diary_a = flyt.normalize_diary_post(diary_row, placement)
        diary_b = flyt.normalize_diary_post(
            {
                **diary_row,
                "attachments": [
                    {
                        **photo("a"),
                        "previewUrl": photo("a")["previewUrl"].replace("oppdiktet", "rotert"),
                    }
                ],
            },
            placement,
        )
        self.assertEqual(live_readers.content_hash(diary_a), live_readers.content_hash(diary_b))

        event_row = {
            **EVENTS[date(2026, 11, 20)],
            "description": "Ta med lykt.",
            "attachments": [
                {"id": "fil-2", "fileName": "program.pdf", "url": f"{MEDIA}/bhg/program.pdf"}
            ],
        }
        old_event = flyt._base("event", placement, "hendelse-1:20261120T150000Z", topic="Kalender")
        old_event.update(
            type="event",
            title="Lysfest",
            body="Ta med lykt.",
            event_start="2026-11-20T15:00:00+00:00",
            event_end="2026-11-20T16:30:00+00:00",
            date_note=None,
            attachments=old_attachments(event_row["attachments"]),
        )
        new_event = flyt.normalize_event(event_row, placement)
        self.assertEqual(
            live_readers.normalized_item(new_event),
            live_readers.normalized_item(old_event),
        )
        self.assertEqual(live_readers.content_hash(new_event), live_readers.content_hash(old_event))

        other_rows = (
            (
                "attendance",
                flyt.normalize_attendance(
                    {
                        "id": "oppmote-1",
                        "checkInDateTime": "2026-11-12T07:37:09Z",
                        "checkOutDateTime": "2026-11-12T14:46:48.2Z",
                    },
                    placement,
                ),
                {
                    **flyt._base("attendance", placement, "oppmote-1", topic="Inn-/utsjekk"),
                    "type": "attendance",
                    "published_at": "2026-11-12T07:37:09+00:00",
                    "changed_at": "2026-11-12T14:46:48+00:00",
                    "title": "Inn-/utsjekk 12.11.2026",
                    "body": "Sjekket inn 08:37. Sjekket ut 15:46.",
                    "event_start": "2026-11-12T07:37:09+00:00",
                    "event_end": "2026-11-12T14:46:48+00:00",
                },
            ),
            (
                "absence",
                flyt.normalize_absence(
                    {
                        "id": "fravaer-1",
                        "startDate": "2026-11-05T00:00:00Z",
                        "stopDate": "2026-11-06T00:00:00Z",
                        "comment": "Forkjølet",
                        "createdDate": "2026-11-04T18:00:00Z",
                        "modifiedBy": {"firstName": "Forelder"},
                    },
                    placement,
                ),
                {
                    **flyt._base("absence", placement, "fravaer-1", topic="Fravær"),
                    "type": "absence",
                    "sender": "Forelder",
                    "published_at": "2026-11-04T18:00:00+00:00",
                    "title": "Fravær 2026-11-05 – 2026-11-06",
                    "body": "Forkjølet",
                    "event_start": "2026-11-05T00:00:00+00:00",
                    "event_end": "2026-11-06T00:00:00+00:00",
                },
            ),
            (
                "message",
                flyt.normalize_message(
                    {
                        "id": "melding-2",
                        "message": "Hentes 15",
                        "createdDate": "2026-11-12T07:00:00Z",
                        "sender": {"firstName": "Forelder", "lastName": "Testesen"},
                    },
                    placement,
                ),
                {
                    **flyt._base("message", placement, "melding-2", topic="Melding"),
                    "thread_id": f"messages:{PLACEMENT}",
                    "type": "message",
                    "sender": "Forelder Testesen",
                    "published_at": "2026-11-12T07:00:00+00:00",
                    "title": "Melding fra Forelder Testesen",
                    "body": "Hentes 15",
                },
            ),
        )
        for label, actual, expected in other_rows:
            with self.subTest(other_kind=label):
                self.assertEqual(
                    live_readers.normalized_item(actual),
                    live_readers.normalized_item(expected),
                )
                self.assertEqual(
                    live_readers.content_hash(actual),
                    live_readers.content_hash(expected),
                )

        # 4. Signature rotation gives identical attachment_id, content_hash and
        #    observation_content_hash on announcements.
        sig_one = flyt.normalize_announcement(
            announcement(
                20,
                hasAttachments=True,
                attachments=[
                    {
                        "id": "fil-20",
                        "fileName": "plan.pdf",
                        "url": f"{MEDIA}/bhg/fil-20?Signature=sig-1",
                    }
                ],
            ),
            placement,
        )
        sig_two = flyt.normalize_announcement(
            announcement(
                20,
                hasAttachments=True,
                attachments=[
                    {
                        "id": "fil-20",
                        "fileName": "plan.pdf",
                        "url": f"{MEDIA}/bhg/fil-20?Signature=sig-2",
                    }
                ],
            ),
            placement,
        )
        sig_none = flyt.normalize_announcement(
            announcement(
                20,
                hasAttachments=True,
                attachments=[{"id": "fil-20", "fileName": "plan.pdf"}],
            ),
            placement,
        )
        for other in (sig_two, sig_none):
            self.assertEqual(
                sig_one["attachments"][0]["attachment_id"],
                other["attachments"][0]["attachment_id"],
            )
            self.assertEqual(live_readers.content_hash(sig_one), live_readers.content_hash(other))
            self.assertEqual(
                live_readers.observation_content_hash(sig_one),
                live_readers.observation_content_hash(other),
            )

        # 5. Changed ID or fileName rejects an old observation in download_live.
        old_item = live_readers.ref_item(
            sig_none, {"kind": "announcement", "id": "beskjed-20", "child_id": PLACEMENT}
        )
        old_hash = live_readers.observation_content_hash(old_item)
        old_att_id = old_item["attachments"][0]["attachment_id"]
        for mutation_label, mutated_att in (
            ("changed_id", {"id": "fil-20-ny", "fileName": "plan.pdf"}),
            ("changed_name", {"id": "fil-20", "fileName": "plan-v2.pdf"}),
        ):
            self.guardian.routes[f"vfk/v1/children/{PLACEMENT}/announcements/search"] = {
                "resultList": [
                    announcement(20, hasAttachments=True, attachments=[mutated_att])
                ],
                "totalCount": 0,
            }
            with (
                self.subTest(mutation=mutation_label),
                patch.object(flyt, "default_transport", return_value=self.guardian),
                self.assertRaisesRegex(FamiliekilderError, "endret"),
            ):
                live_readers.download_live(
                    self.root,
                    "flyt",
                    old_item["reference"],
                    old_att_id,
                    directory,
                    expected_content_hash=old_hash,
                )

    def test_incomplete_and_ambiguous_announcement_attachments(self) -> None:
        dup_row = announcement(
            30,
            hasAttachments=True,
            attachments=[
                {"id": "fil-dup", "fileName": "a.pdf"},
                {"id": "fil-dup", "fileName": "b.pdf"},
                {"id": "fil-ok", "fileName": "beholdes.pdf"},
            ],
        )
        mixed_invalid_row = announcement(
            31,
            hasAttachments=True,
            attachments=[
                {"id": "fil-gyldig", "fileName": "gyldig.pdf"},
                {"id": "fil-uten-navn"},
                "ikke-et-objekt",
            ],
        )
        empty_flagged_row = announcement(32, hasAttachments=True, attachments=[])
        complete_row = announcement(
            33,
            hasAttachments=True,
            attachments=[{"id": "fil-komplett", "fileName": "komplett.pdf"}],
        )
        self.guardian.routes[f"vfk/v1/children/{PLACEMENT}/announcements/search"] = {
            "resultList": [dup_row, mixed_invalid_row, empty_flagged_row, complete_row],
            "totalCount": 0,
        }
        items, _complete = live_flyt_reader.list_items(
            self.root, flyt, self.client(), SINCE.isoformat(), include_detail_hash=True
        )
        by_id = {item["source_id"]: item for item in items}

        dup_item = by_id[f"announcement:{PLACEMENT}:beskjed-30"]
        self.assertIs(dup_item["content_complete"], False)
        self.assertEqual([a["filename"] for a in dup_item["attachments"]], ["beholdes.pdf"])
        self.assertNotIn("_fresh_detail_hash", dup_item)

        invalid_item = by_id[f"announcement:{PLACEMENT}:beskjed-31"]
        self.assertIs(invalid_item["content_complete"], False)
        self.assertEqual([a["filename"] for a in invalid_item["attachments"]], ["gyldig.pdf"])
        self.assertNotIn("_fresh_detail_hash", invalid_item)

        empty_item = by_id[f"announcement:{PLACEMENT}:beskjed-32"]
        self.assertIs(empty_item["content_complete"], False)
        self.assertEqual(empty_item["attachments"], [])
        self.assertNotIn("_fresh_detail_hash", empty_item)

        ok_item = by_id[f"announcement:{PLACEMENT}:beskjed-33"]
        self.assertNotIn("content_complete", ok_item)
        self.assertIn("_fresh_detail_hash", ok_item)

    def test_real_api_transport_byte_limits_status_redirects_and_invalid_content_type(
        self,
    ) -> None:
        url = f"{MEDIA}/barnehage-1/fil-1?Key-Pair-Id=K&Policy=P&Signature=S"
        directory = self.root / ".private" / "ektesjekk"
        directory.mkdir(parents=True, mode=0o700)

        def download_through_pinned_transport(response_factory, target: Path):
            class FakeConnection:
                def __init__(self, _hostname: str, _address: str, *, timeout: float) -> None:
                    self.timeout = timeout
                    self.request_headers = None

                def connect(self) -> None:
                    return None

                def request(self, _method: str, _path: str, *, body=None, headers=None) -> None:
                    self.request_headers = dict(headers or {})
                    recorded_headers.append(self.request_headers)

                def getresponse(self):
                    return response_factory()

                def close(self) -> None:
                    return None

            recorded_headers: list[dict[str, str]] = []
            client = flyt.Client(self.root, flyt.default_transport(), self.auth)
            with (
                patch(
                    "familiekilder.api_transport.socket.getaddrinfo",
                    return_value=[(2, 1, 6, "", ("93.184.216.34", 443))],
                ),
                patch("familiekilder.api_transport._PinnedHTTPSConnection", FakeConnection),
            ):
                return client.download(url, target, flyt.DownloadBudget()), recorded_headers

        # 1. Declared > 20 MiB rejected before writing final file.
        over_declared = directory / "over-declared.bin"
        with self.assertRaises(SourceUnavailable):
            download_through_pinned_transport(
                lambda: FakeDownloadResponse(
                    b"x",
                    status=200,
                    headers={"Content-Length": str(flyt.MAX_ATTACHMENT_BYTES + 1)},
                ),
                over_declared,
            )
        self.assertFalse(over_declared.exists())
        self.assertEqual(list(directory.glob(f".{over_declared.name}.*")), [])

        # 2. Actual streamed > 20 MiB (no Content-Length) rejected with no final or temp file.
        over_actual = directory / "over-actual.bin"
        one_mib = b"a" * (1024 * 1024)
        with self.assertRaises(SourceUnavailable):
            download_through_pinned_transport(
                lambda: FakeDownloadResponse(
                    status=200,
                    chunks=[one_mib] * 21,
                    headers={"Content-Type": "application/octet-stream"},
                ),
                over_actual,
            )
        self.assertFalse(over_actual.exists())
        self.assertEqual(list(directory.glob(f".{over_actual.name}.*")), [])

        # 3. Aborted / truncated stream leaves no final or temp file.
        aborted = directory / "aborted.bin"
        with self.assertRaises(SourceUnavailable):
            download_through_pinned_transport(
                lambda: FakeDownloadResponse(
                    status=200,
                    chunks=[b"delvis"],
                    headers={"Content-Length": "1000"},
                    error_after_chunks=http.client.IncompleteRead(b"mer", 991),
                ),
                aborted,
            )
        self.assertFalse(aborted.exists())
        self.assertEqual(list(directory.glob(f".{aborted.name}.*")), [])

        # 4. 204, 206, 302 redirect, and empty 200 are all rejected without creating a file.
        for label, status, body, headers in (
            ("204", 204, b"", {}),
            ("206", 206, b"del", {"Content-Length": "3", "Content-Range": "bytes 0-2/10"}),
            ("302", 302, b"", {"Location": f"{MEDIA}/barnehage-1/annen"}),
            ("empty-declared", 200, b"", {"Content-Length": "0"}),
            ("empty-stream", 200, b"", {}),
        ):
            target = directory / f"rejected-{label}.txt"
            with self.subTest(rejected=label):
                with self.assertRaises(SourceUnavailable):
                    download_through_pinned_transport(
                        lambda s=status, b=body, h=headers: FakeDownloadResponse(
                            b, status=s, headers=h
                        ),
                        target,
                    )
                self.assertFalse(target.exists())
                self.assertEqual(list(directory.glob(f".{target.name}.*")), [])

        # 5. Valid 200 with invalid Content-Type ("image/[object Object]") succeeds and sends
        #    neither Authorization nor Customer-Key.
        ok_target = directory / "gyldig.txt"
        result, sent_headers = download_through_pinned_transport(
            lambda: FakeDownloadResponse(
                "Hei fra barnehagen".encode("utf-8"),
                status=200,
                headers={
                    "Content-Type": "image/[object Object]",
                    "Content-Length": str(len("Hei fra barnehagen".encode("utf-8"))),
                },
            ),
            ok_target,
        )
        self.assertTrue(ok_target.is_file())
        self.assertEqual(ok_target.read_text(encoding="utf-8"), "Hei fra barnehagen")
        self.assertEqual(result.byte_size, len("Hei fra barnehagen".encode("utf-8")))
        self.assertEqual(len(sent_headers), 1)
        lower_keys = {k.lower() for k in sent_headers[0]}
        self.assertNotIn("authorization", lower_keys)
        self.assertNotIn("customer-key", lower_keys)

        # 6. FakeGuardianTransport.download enforces max_bytes instead of bypassing it.
        fake_transport = FakeGuardianTransport(
            downloads={
                url: {
                    "status": 200,
                    "body": b"0123456789",
                    "headers": {"Content-Type": "text/plain"},
                }
            }
        )
        limited_target = directory / "fake-over-limit.txt"
        with self.assertRaises(ApiTransportError):
            fake_transport.download(url, limited_target, max_bytes=4, require_complete_ok=True)
        self.assertFalse(limited_target.exists())

    def test_full_read_only_runtime_chain_receipts_and_filenames(self) -> None:
        media_url = (
            f"{MEDIA}/barnehage-1/fil-tekst"
            "?Key-Pair-Id=K&Policy=P&Signature=S&d=1&isMetadataRemoveEnabled=false"
        )

        def build_transport(filename: str, download_spec: dict) -> FakeGuardianTransport:
            routes = {
                "v1/children": self.guardian.routes["v1/children"],
                f"vfk/v1/children/{PLACEMENT}/announcements/search": {
                    "resultList": [
                        announcement(
                            1,
                            isRead=False,
                            hasAttachments=True,
                            attachments=[{"id": "fil-tekst", "fileName": filename}],
                        )
                    ],
                    "totalCount": 0,
                },
                f"vfk/v1/children/{PLACEMENT}/announcements/beskjed-1": {
                    "id": "beskjed-1",
                    "title": "Beskjed 1",
                    "content": "<p>Se vedlegg</p>",
                    "startDate": "2026-11-10T08:00:00Z",
                    "stopDate": "2026-11-20T08:00:00Z",
                    "isEdited": False,
                    "isRead": False,
                    "hasAttachments": True,
                    "attachments": [
                        {"id": "fil-tekst", "fileName": filename, "url": media_url}
                    ],
                },
                f"vfk/v1/children/{PLACEMENT}/diary-posts/search": {"resultList": [], "totalCount": 0},
                f"vfk/v1/children/{PLACEMENT}/attendances/search": {"resultList": [], "totalCount": 0},
                f"vfk/v1/children/{PLACEMENT}/messages": [],
                f"vfk/v1/children/{PLACEMENT}/absences/search": {"resultList": [], "totalCount": 0},
                f"vfk/v1/children/{PLACEMENT}/calendar/events/counts": lambda _p: {"counts": {}},
                f"vfk/v1/children/{OLD_PLACEMENT}/announcements/search": {"resultList": [], "totalCount": 0},
                f"vfk/v1/children/{OLD_PLACEMENT}/diary-posts/search": {"resultList": [], "totalCount": 0},
                f"vfk/v1/children/{OLD_PLACEMENT}/attendances/search": {"resultList": [], "totalCount": 0},
                f"vfk/v1/children/{OLD_PLACEMENT}/messages": [],
                f"vfk/v1/children/{OLD_PLACEMENT}/absences/search": {"resultList": [], "totalCount": 0},
                f"vfk/v1/children/{OLD_PLACEMENT}/calendar/events/counts": lambda _p: {"counts": {}},
            }
            return FakeGuardianTransport(routes, downloads={media_url: download_spec})

        # 1. Full happy path with invalid Content-Type ("image/[object Object]") and UTF-8 text:
        #    read receipt is recorded after full delivery.
        body_text = "Ukeplan for Bjørn: tur i skogen med bål og pølser."
        ok_transport = build_transport(
            "ukeplan.txt",
            {
                "status": 200,
                "body": body_text.encode("utf-8"),
                "headers": {"Content-Type": "image/[object Object]"},
            },
        )
        with patch.object(flyt, "default_transport", return_value=ok_transport):
            runtime = ReadOnlyRuntime(Config(self.root, {"flyt": frozenset()}))
            try:
                listed = runtime.list_items("flyt", SINCE.isoformat())
                ann = listed["items"][0]
                detail = runtime.get_item("flyt", ann["reference"])
                token = detail["observation_token"]
                att_id = detail["attachments"][0]["attachment_id"]
                self.assertNotIn(att_id, runtime.observations[token]["read_attachments"])

                result = runtime.read_attachment("flyt", ann["reference"], att_id)
                payload = json.loads(result.content[0].text)
                self.assertEqual(payload["pages"][0]["text"], body_text)
                self.assertIn(att_id, runtime.observations[token]["read_attachments"])
            finally:
                runtime.close()

        # 1b. Extensionless PNG with invalid Content-Type ("image/[object Object]") still
        #     renders through magic-byte detection because the response header is not trusted.
        png_stream = io.BytesIO()
        Image.new("RGB", (2, 2), "navy").save(png_stream, format="PNG")
        png_transport = build_transport(
            "turfoto",
            {
                "status": 200,
                "body": png_stream.getvalue(),
                "headers": {"Content-Type": "image/[object Object]"},
            },
        )
        with patch.object(flyt, "default_transport", return_value=png_transport):
            runtime = ReadOnlyRuntime(Config(self.root, {"flyt": frozenset()}))
            try:
                listed = runtime.list_items("flyt", SINCE.isoformat(), refresh=True)
                ann = listed["items"][0]
                detail = runtime.get_item("flyt", ann["reference"], freshness="fresh")
                token = detail["observation_token"]
                att_id = detail["attachments"][0]["attachment_id"]
                result = runtime.read_attachment("flyt", ann["reference"], att_id, freshness="fresh")
                payload = json.loads(result.content[0].text)
                self.assertTrue(payload["pages"][0]["image_included"])
                self.assertIn(att_id, runtime.observations[token]["read_attachments"])
            finally:
                runtime.close()

        # 2. Failed downloads (204, 206, empty body) give no read receipt.
        for label, download_spec in (
            ("204", {"status": 204, "body": b"", "include_length": False}),
            ("206", {"status": 206, "body": b"delvis", "headers": {"Content-Type": "text/plain"}}),
            ("empty", {"status": 200, "body": b"", "headers": {"Content-Type": "text/plain"}}),
        ):
            fail_transport = build_transport("feil.txt", download_spec)
            with (
                self.subTest(failure=label),
                patch.object(flyt, "default_transport", return_value=fail_transport),
            ):
                runtime = ReadOnlyRuntime(Config(self.root, {"flyt": frozenset()}))
                try:
                    listed = runtime.list_items("flyt", SINCE.isoformat(), refresh=True)
                    ann = listed["items"][0]
                    detail = runtime.get_item("flyt", ann["reference"], freshness="fresh")
                    token = detail["observation_token"]
                    att_id = detail["attachments"][0]["attachment_id"]
                    with self.assertRaises(SourceUnavailable):
                        runtime.read_attachment(
                            "flyt", ann["reference"], att_id, freshness="fresh"
                        )
                    self.assertNotIn(att_id, runtime.observations[token]["read_attachments"])
                finally:
                    runtime.close()

        # 3. Dangerous filenames: Windows reserved names, path separators and long names.
        for reserved_bare in ("CON", "PRN", "AUX", "NUL", "COM1", "LPT9"):
            safe_bare = flyt.safe_attachment_filename(reserved_bare)
            self.assertNotIn(safe_bare.upper(), flyt._WINDOWS_RESERVED_NAMES)
        for filename in (
            "CON.txt",
            "PRN.txt",
            "AUX.txt",
            "NUL.txt",
            "COM1.txt",
            "LPT9.txt",
            "../../hemmelig/notat.txt",
            r"..\..\hemmelig\notat.txt",
            "mappe/under/notat.txt",
            "a" * 300 + ".txt",
            "ø" * 200 + ".txt",
        ):
            safe_name = flyt.safe_attachment_filename(filename)
            self.assertNotIn("/", safe_name)
            self.assertNotIn("\\", safe_name)
            self.assertLessEqual(len(safe_name.encode("utf-8")), 120)
            self.assertNotIn(safe_name.split(".", 1)[0].upper(), flyt._WINDOWS_RESERVED_NAMES)

            name_transport = build_transport(
                filename,
                {
                    "status": 200,
                    "body": f"Innhold for {safe_name}".encode("utf-8"),
                    "headers": {"Content-Type": "image/[object Object]"},
                },
            )
            with (
                self.subTest(filename=filename[:40]),
                patch.object(flyt, "default_transport", return_value=name_transport),
            ):
                runtime = ReadOnlyRuntime(Config(self.root, {"flyt": frozenset()}))
                try:
                    listed = runtime.list_items("flyt", SINCE.isoformat(), refresh=True)
                    ann = listed["items"][0]
                    detail = runtime.get_item("flyt", ann["reference"], freshness="fresh")
                    token = detail["observation_token"]
                    att_id = detail["attachments"][0]["attachment_id"]
                    result = runtime.read_attachment(
                        "flyt", ann["reference"], att_id, freshness="fresh"
                    )
                    payload = json.loads(result.content[0].text)
                    self.assertEqual(payload["pages"][0]["text"], f"Innhold for {safe_name}")
                    self.assertIn(att_id, runtime.observations[token]["read_attachments"])
                finally:
                    runtime.close()


class FlytEventAttachmentCountTests(unittest.TestCase):
    """An event that reports more attachments than the item lists is incomplete."""

    def setUp(self):
        self.placement = flyt.Placement(PLACEMENT, "barn-1", "Ola")
        self.row = {**EVENTS[date(2026, 11, 20)], "description": "Ta med lykt."}

    def test_listed_attachment_matches_count(self):
        item = flyt.normalize_event(
            {
                **self.row,
                "attachments": [
                    {"id": "fil-2", "fileName": "program.pdf", "url": f"{MEDIA}/bhg/program.pdf"}
                ],
            },
            self.placement,
        )
        self.assertEqual(len(item["attachments"]), 1)
        self.assertNotIn("content_complete", item)

    def test_attachment_row_without_url_marks_event_incomplete(self):
        item = flyt.normalize_event(
            {**self.row, "attachments": [{"id": "fil-2", "fileName": "program.pdf"}]},
            self.placement,
        )
        self.assertEqual(item["attachments"], [])
        self.assertIs(item["content_complete"], False)

    def test_count_without_attachment_rows_marks_event_incomplete(self):
        item = flyt.normalize_event({**self.row, "attachments": []}, self.placement)
        self.assertIs(item["content_complete"], False)

    def test_zero_missing_or_odd_count_changes_nothing(self):
        for count in (0, None, True, "1"):
            with self.subTest(count=count):
                row = {**self.row, "attachments": []}
                if count is None:
                    row.pop("attachmentCount")
                else:
                    row["attachmentCount"] = count
                item = flyt.normalize_event(row, self.placement)
                self.assertNotIn("content_complete", item)


if __name__ == "__main__":
    unittest.main()
