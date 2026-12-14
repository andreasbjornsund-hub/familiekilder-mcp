"""Flyt Foresatt live reads for the shared reader contract in `sources.py`."""

from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .core import FamiliekilderError
from .live_readers import checked_detail, fetch_attachment, identifier, ref_item
from .source_adapter import SourceUnavailable

_KINDS = frozenset({"announcement", "diary", "message", "event", "absence", "attendance"})
_URL_KEYS = frozenset(
    {"url", "media", "downloadUrl", "fileUrl", "imageUrl", "previewUrl", "thumbnailUrl"}
)


def reference(item):
    """Only IDs: kind, the provider ID, the placement and an event's occurrence."""
    kind, placement_id, raw_id = item["source_id"].split(":", 2)
    ref = {"kind": kind, "id": raw_id, "child_id": placement_id}
    if kind == "event":
        ref["id"], ref["occurrence_id"] = raw_id.rsplit(":", 1)
    return ref


def _checked(ref):
    if not isinstance(ref, dict) or ref.get("kind") not in _KINDS:
        raise FamiliekilderError("Ugyldig Flyt-referanse")
    expected = {"kind", "id", "child_id"} | ({"occurrence_id"} if ref["kind"] == "event" else set())
    if set(ref) != expected:
        raise FamiliekilderError("Ugyldig Flyt-referanse")
    for key in expected - {"kind"}:
        identifier(ref[key])
    return ref


@contextmanager
def connect(root):
    from . import flyt as m

    yield m, m.Client(root)


def list_items(root, m, c, since, *, include_detail_hash=False):
    items, complete = m.collect(c, datetime.fromisoformat(since))
    result = []
    for item in m.unique(items):
        item = ref_item(item, reference(item))
        # The detail getter normalizes the same row the same way.
        result.append(checked_detail(item, item, include_detail_hash))
    return result, complete


def get_item(root, m, c, ref):
    ref = _checked(ref)
    placement = m.placement_for(c, ref["child_id"])
    item = m.find(c, placement, ref["kind"], ref["id"], ref.get("occurrence_id"))
    return ref_item(item, reference(item))


def download(root, m, c, item, attachment_id, reference, directory):
    ref = _checked(reference)
    is_announcement = ref["kind"] == "announcement" or str(
        item.get("source_id", "")
    ).startswith("announcement:")
    if is_announcement:
        expected_source_id = f"announcement:{ref['child_id']}:{ref['id']}"
        if ref["kind"] != "announcement" or item.get("source_id") != expected_source_id:
            raise SourceUnavailable("Ugyldig beskjedreferanse for vedlegg i Flyt")
        for entry in item.get("attachments", []):
            if entry.get("attachment_id") == attachment_id and (_URL_KEYS & set(entry)):
                raise SourceUnavailable(
                    "Vedlegget på beskjeden kan ikke bruke en medsendt adresse"
                )

    def fetch(spec, target):
        safe_target = Path(directory) / m.safe_attachment_filename(target.name)
        if is_announcement:
            if not isinstance(spec, dict) or (_URL_KEYS & set(spec)):
                raise SourceUnavailable(
                    "Vedlegget på beskjeden kan ikke bruke en medsendt adresse"
                )
            if spec.get("unverifiable"):
                raise SourceUnavailable(
                    "Vedlegget på beskjeden mangler bekreftet ID eller filnavn og kan ikke lastes ned"
                )
            placement_id = spec.get("placement_id")
            announcement_id = spec.get("announcement_id")
            source_attachment_id = spec.get("id")
            file_name = spec.get("fileName")
            if (
                placement_id != ref["child_id"]
                or announcement_id != ref["id"]
                or not isinstance(source_attachment_id, str)
                or not isinstance(file_name, str)
            ):
                raise SourceUnavailable("Vedlegget på beskjeden mangler gyldig referanse")
            url = m.resolve_announcement_attachment_url(
                c,
                m.Placement(placement_id, None, None),
                announcement_id,
                source_attachment_id,
                file_name,
            )
            c.download(
                url,
                safe_target,
                m.DownloadBudget(),
                guard=m.guard_announcement_attachment,
            )
            # Do not trust the media host's Content-Type header (observed as an
            # invalid value such as ``image/[object Object]``).
            return safe_target, None
        url = spec.get("url") if isinstance(spec, dict) else None
        if not isinstance(url, str):
            raise SourceUnavailable("Vedlegget i Flyt mangler nedlastingsadresse")
        c.download(url, safe_target, m.DownloadBudget())
        return safe_target, None

    return fetch_attachment(item, attachment_id, directory, fetch)
