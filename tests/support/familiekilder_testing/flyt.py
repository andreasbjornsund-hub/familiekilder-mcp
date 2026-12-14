"""Fake transports for Flyt municipality discovery and guardian API reads."""

from __future__ import annotations

import copy
import threading
import urllib.parse
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable

from familiekilder.api_transport import DownloadResult
from familiekilder.flyt_auth import API_BASE_URL, MUNICIPALITIES_ENDPOINT

# Invented municipalities; the last entry is invalid and must be skipped.
MUNICIPALITIES = [
    {
        "customerName": "fjordvik",
        "displayName": "Fjordvik kommune",
        "organizationNumber": "912345678",
        "vismaConnectClientContext": "Vismaconnect998877665",
    },
    {"customerName": "bergli", "displayName": "Bergli kommune", "organizationNumber": "923456789"},
    {
        "customerName": "aasby",
        "displayName": "Åsby kommune",
        "organizationNumber": "934567890",
    },
    {"displayName": "Mangler alt"},
]

# Invented guardian children payload for read-only tests.
DEFAULT_GUARDIAN_CHILDREN: list[dict[str, Any]] = [
    {
        "firstName": "Kasper",
        "lastName": "Kystvik",
        "birthDate": "2021-04-12T00:00:00Z",
        "hasPhoto": False,
        "kindergartenData": {
            "placementId": "plass-aktiv-1",
            "kindergartenId": "bhg-1",
            "childId": "barn-1",
            "kindergartenName": "Lyngstua barnehage",
            "unitName": "Røsslyng",
            "placements": [
                {"placementId": "plass-aktiv-1", "kindergartenName": "Lyngstua barnehage"},
                {"placementId": "plass-tidligere-0", "kindergartenName": "Tidligere barnehage"},
            ],
        },
    },
    {
        "firstName": "Linnea",
        "lastName": "Kystvik",
        "birthDate": "2017-09-03T00:00:00Z",
        "kindergartenData": None,
        "schoolData": {"pupilId": 42},
    },
]


class FakeGuardianTransport:
    """Read-only fake transport for Flyt's guardian API routes."""

    def __init__(self, routes: Mapping[str, Any] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.failures: dict[str, list[Exception]] = {}
        self.routes: dict[str, Any] = (
            dict(routes)
            if routes is not None
            else {"v1/children": copy.deepcopy(DEFAULT_GUARDIAN_CHILDREN)}
        )

    def _route_path(self, url: str) -> tuple[str, dict[str, list[str]]]:
        parsed = urllib.parse.urlsplit(url)
        prefix = f"{API_BASE_URL}/"
        base = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        if not base.startswith(prefix):
            raise AssertionError(f"unexpected URL: {url}")
        return base[len(prefix) :], urllib.parse.parse_qs(parsed.query)

    def _dispatch(
        self,
        method: str,
        url: str,
        *,
        payload: Any = None,
        bearer_token: str | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        path, query = self._route_path(url)
        self.calls.append(
            {
                "method": method,
                "path": path,
                "query": query,
                "payload": copy.deepcopy(payload),
                "bearer_token": bearer_token,
                "headers": dict(headers or {}),
            }
        )
        queue = self.failures.get(path)
        if queue:
            raise queue.pop(0)
        if path not in self.routes:
            raise AssertionError(f"unexpected {method} route: {path}")
        handler = self.routes[path]
        if callable(handler):
            return handler(payload) if method == "POST" else handler(query)
        return copy.deepcopy(handler)

    def get_json(
        self,
        url: str,
        *,
        bearer_token: str | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        return self._dispatch("GET", url, bearer_token=bearer_token, headers=headers)

    def post_json(
        self,
        url: str,
        payload: Mapping[str, Any],
        *,
        bearer_token: str | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        return self._dispatch(
            "POST", url, payload=payload, bearer_token=bearer_token, headers=headers
        )

    def download(
        self,
        url: str,
        target: Path | str,
        *,
        bearer_token: str | None = None,
        headers: Mapping[str, str] | None = None,
        max_bytes: int | None = None,
    ) -> DownloadResult:
        destination = Path(target)
        destination.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        payload = b"fixture"
        destination.write_bytes(payload)
        destination.chmod(0o600)
        return DownloadResult(len(payload), "0" * 64, "application/octet-stream")


class FakeMunicipalityTransport:
    """Answers only the public municipality list and records each call.

    ``on_call`` runs inside ``get_json``, so a test can see which thread made
    the request and what it held at the time.
    """

    def __init__(self, *, on_call: Callable[[], None] | None = None) -> None:
        self.calls: list[str] = []
        self.threads: list[threading.Thread] = []
        self.failures: list[Exception] = []
        self.on_call = on_call

    def get_json(self, url: str, **_kwargs: Any) -> Any:
        self.calls.append(url)
        self.threads.append(threading.current_thread())
        if url != MUNICIPALITIES_ENDPOINT:
            raise AssertionError("unexpected GET")
        if self.on_call is not None:
            self.on_call()
        if self.failures:
            raise self.failures.pop(0)
        return [dict(entry) for entry in MUNICIPALITIES]

    def post_json(self, url: str, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("unexpected POST")

    def post_form(self, url: str, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("unexpected POST")
