"""Fake transports for Flyt municipality discovery and guardian API reads."""

from __future__ import annotations

import copy
import threading
import urllib.parse
from collections.abc import Mapping
from email.message import Message
from pathlib import Path
from typing import Any, Callable

from familiekilder.api_transport import (
    DEFAULT_MAX_DOWNLOAD_BYTES,
    ApiHTTPError,
    DownloadResult,
    save_download_response,
)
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


class FakeDownloadResponse:
    """Minimal HTTP-like response for testing download streaming and limits."""

    def __init__(
        self,
        body: bytes = b"",
        *,
        status: int = 200,
        headers: Mapping[str, str] | None = None,
        chunks: list[bytes] | None = None,
        error_after_chunks: Exception | None = None,
    ) -> None:
        self.status = status
        self.headers = Message()
        for key, value in (headers or {}).items():
            self.headers[key] = value
        self._chunks = list(chunks) if chunks is not None else ([body] if body else [])
        self._error_after_chunks = error_after_chunks
        self.closed = False

    def read(self, amount: int | None = None) -> bytes:
        if not self._chunks:
            if self._error_after_chunks is not None:
                error = self._error_after_chunks
                self._error_after_chunks = None
                raise error
            return b""
        chunk = self._chunks[0]
        if amount is not None and amount >= 0 and len(chunk) > amount:
            self._chunks[0] = chunk[amount:]
            return chunk[:amount]
        return self._chunks.pop(0)

    def close(self) -> None:
        self.closed = True


class FakeGuardianTransport:
    """Read-only fake transport for Flyt's guardian API routes."""

    def __init__(
        self,
        routes: Mapping[str, Any] | None = None,
        *,
        downloads: Mapping[str, Any] | None = None,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self.failures: dict[str, list[Exception]] = {}
        self.routes: dict[str, Any] = (
            dict(routes)
            if routes is not None
            else {"v1/children": copy.deepcopy(DEFAULT_GUARDIAN_CHILDREN)}
        )
        self.downloads: dict[str, Any] = dict(downloads or {})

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
        allowed_content_types: set[str] | frozenset[str] | None = None,
        require_complete_ok: bool = False,
    ) -> DownloadResult:
        parsed = urllib.parse.urlsplit(url)
        self.calls.append(
            {
                "method": "DOWNLOAD",
                "url": url,
                "host": parsed.hostname,
                "path": parsed.path,
                "query": parsed.query,
                "bearer_token": bearer_token,
                "headers": dict(headers or {}),
                "max_bytes": max_bytes,
                "require_complete_ok": require_complete_ok,
            }
        )
        for key in (url, parsed.path, parsed.hostname or ""):
            queue = self.failures.get(key)
            if queue:
                raise queue.pop(0)
        spec: Any = None
        for key in (url, parsed.path, parsed.hostname or ""):
            if key in self.downloads:
                spec = self.downloads[key]
                break
        if callable(spec):
            spec = spec(url)
        if isinstance(spec, FakeDownloadResponse):
            response = spec
        elif isinstance(spec, Mapping):
            body = spec.get("body", b"")
            response_headers = dict(spec.get("headers") or {})
            if "Content-Length" not in response_headers and spec.get("include_length", True):
                response_headers["Content-Length"] = str(len(body))
            response = FakeDownloadResponse(
                body,
                status=int(spec.get("status", 200)),
                headers=response_headers,
                chunks=spec.get("chunks"),
                error_after_chunks=spec.get("error_after_chunks"),
            )
        elif isinstance(spec, bytes):
            response = FakeDownloadResponse(
                spec,
                status=200,
                headers={
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(len(spec)),
                },
            )
        else:
            payload = b"fixture"
            response = FakeDownloadResponse(
                payload,
                status=200,
                headers={
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(len(payload)),
                },
            )
        if not 200 <= int(response.status) < 300:
            response.close()
            raise ApiHTTPError(int(response.status))
        limit = DEFAULT_MAX_DOWNLOAD_BYTES if max_bytes is None else max_bytes
        return save_download_response(
            response,
            target,
            max_bytes=limit,
            allowed_content_types=allowed_content_types,
            require_complete_ok=require_complete_ok,
        )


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
