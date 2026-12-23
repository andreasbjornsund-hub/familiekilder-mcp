"""Attachments from messages: downloaded once, kept in the data folder, shown in the app.

Only addresses of known shapes are fetched (the barnehage's own file links and
Spond's images), only over https, only a few file types, with a size limit.
The files are stored and served as they are; nothing in them is ever run.
"""

from __future__ import annotations

import hashlib
import io
import re
from urllib.parse import unquote, urlparse

import requests

from . import config, store

MAX_BYTES = 20 * 1024 * 1024
ALLOWED_URL = [
    re.compile(r"^https://[a-z0-9-]+\.barnehage\.no/File/Getfile/[0-9a-f-]{36}$", re.I),
    re.compile(r"^https://spond\.com/images/[0-9a-f]+/[0-9a-f]+\.(jpe?g|png|gif|webp)$", re.I),
]
TYPES = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
}


def wanted(url: str) -> bool:
    return any(p.match(url or "") for p in ALLOWED_URL)


def file_id(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:20]


def _folder():
    path = config.data_dir() / "files"
    path.mkdir(exist_ok=True)
    return path


def _text(ctype: str, data: bytes) -> str:
    if (
        len(data) > 3 * 1024 * 1024
    ):  # big files are picture-heavy; reading them costs more memory than it gives
        return ""
    try:
        if ctype == "application/pdf":
            from pypdf import PdfReader

            pages = [page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages[:30]]
            text = "\n\n".join(p.strip() for p in pages if p.strip())
        elif ctype.endswith("wordprocessingml.document"):
            import docx

            doc = docx.Document(io.BytesIO(data))
            parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
            for table in doc.tables:
                for row in table.rows:
                    cells = [c.text.strip() for c in row.cells if c.text.strip()]
                    if cells:
                        parts.append(" | ".join(cells))
            text = "\n".join(parts)
        else:
            return ""
    except Exception:
        return ""
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:40000]


def ensure(url: str, name: str = "") -> dict | None:
    """Download the file unless it is already stored. Returns its record, or None if it is not one we keep."""
    if not wanted(url):
        return None
    fid = file_id(url)
    known = store.get_file(fid)
    if known:
        return known
    resp = requests.get(
        url,
        timeout=60,
        stream=True,
        allow_redirects=False,
        headers={"User-Agent": "Mozilla/5.0 (ukeplan; private family dashboard)"},
    )
    if resp.status_code != 200:
        return None
    ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
    if ctype not in TYPES:
        return None
    data = b""
    for chunk in resp.iter_content(65536):
        data += chunk
        if len(data) > MAX_BYTES:
            return None
    disp = resp.headers.get("content-disposition", "")
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", disp)
    given = unquote(m.group(1)).strip() if m else ""
    if not given or re.fullmatch(r"[0-9a-f]{20,}\.\w+", given):
        given = (name or "vedlegg").strip()
    given = re.sub(r"[^\w .()æøåÆØÅ-]", "_", given)[:100]
    if not given.lower().endswith(TYPES[ctype]) and not (
        ctype == "image/jpeg" and given.lower().endswith(".jpeg")
    ):
        given += TYPES[ctype]
    (_folder() / (fid + TYPES[ctype])).write_bytes(data)
    record = {
        "id": fid,
        "name": given,
        "url": url,
        "ctype": ctype,
        "size": len(data),
        "host": urlparse(url).hostname,
        "text": _text(ctype, data),
    }
    store.save_file(record)
    return record


def path_for(record: dict):
    return _folder() / (record["id"] + TYPES[record["ctype"]])


def public(record: dict) -> dict:
    return {
        "id": record["id"],
        "name": record["name"],
        "ctype": record["ctype"],
        "size": record["size"],
        "has_text": bool(record.get("text")),
    }
