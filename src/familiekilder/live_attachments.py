"""Disposable document rendering for MCP attachment requests."""

from pathlib import Path, PurePosixPath
import os
import re
import time
import shutil
import subprocess
import sys

MAX_PAGES = 100
TIMEOUT = 60
MAX_ARCHIVE_TEXT = 2 * 1024 * 1024
TEXT_PAGE_SIZE = 16000
# Pillow chooses a decoder from the content, not the file name. Only these are
# needed; the many others have had memory-safety bugs and stay unreachable. A
# multi-picture photo (MPO) is opened as JPEG and has no opener of its own.
IMAGE_FORMATS = ("JPEG", "PNG", "GIF", "WEBP")
IMAGE_SIZE = 1800
# Decoded pixels in memory for one frame, with its RGB copy when one is needed.
# 100 MiB holds a 24 megapixel photo.
MAX_IMAGE_MEMORY = 100 * 1024 * 1024
MAX_IMAGE_OUTPUT = 32 * 1024 * 1024
MAX_IMAGE_SECONDS = 60
# Rendered pages are durable cache data; changes to their contract need a new key.
# 7: a multi-picture JPEG (MPO) is one page, its primary picture.
LEGACY_RENDER_VERSION = 5
RENDER_VERSION = 7
from .core import FamiliekilderError, extract_text
from .private_state import ensure_private_directory, atomic_write_private_bytes


def _run(args, *, temp=None):
    """Run a converter; ``temp`` becomes its TMPDIR instead of the shared one."""
    env = {**os.environ, "LC_ALL": "C"}
    if temp is not None:
        env["TMPDIR"] = str(temp)
    try:
        posix_only = {"umask": 0o077} if sys.platform != "win32" else {}
        result = subprocess.run(
            args,
            capture_output=True,
            timeout=TIMEOUT,
            env=env,
            **posix_only,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FamiliekilderError(
            f"{Path(args[0]).name}: {type(exc).__name__}"
        ) from None
    if result.returncode:
        # Tool diagnostics may contain untrusted source content. Keep errors structural.
        raise FamiliekilderError(
            f"{Path(args[0]).name} avsluttet med {result.returncode}"
        )
    return result.stdout.decode("utf-8", errors="replace")


def _executable(name):
    found = shutil.which(name)
    if not found and name == "soffice":
        candidate = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")
        found = str(candidate) if candidate.is_file() else None
    if not found:
        raise FamiliekilderError(f"{name} er ikke installert")
    return found


def _append_text_pages(pages, text, *, label=''):
    """Keep every returned text page bounded, including archive member labels."""
    capacity = TEXT_PAGE_SIZE - len(label)
    if capacity <= 0:
        raise FamiliekilderError('Vedleggets tekst overskrider leserens grenser')
    total = sum(len(page['text'].encode('utf-8')) for page in pages)
    for offset in range(0, max(1, len(text)), capacity):
        content = label + text[offset:offset + capacity]
        total += len(content.encode('utf-8'))
        if len(pages) >= MAX_PAGES or total > MAX_ARCHIVE_TEXT:
            raise FamiliekilderError('Vedleggets tekst overskrider leserens grenser')
        pages.append({'page': len(pages) + 1, 'text': content, 'image_path': None})


def _bounded_text_bytes(source):
    with source.open('rb') as stream:
        data = stream.read(MAX_ARCHIVE_TEXT + 1)
    if len(data) > MAX_ARCHIVE_TEXT:
        raise FamiliekilderError('Vedleggets tekst overskrider leserens grenser')
    return data


def archive_text_pages(source):
    """Read bounded text/XML reports without extraction or interpreting XML.

    Unsupported members fail the whole read: a file listing is not evidence
    that attachment contents were read. No nested archives, passwords, external
    entities, filesystem paths, executable content or partial-success receipts.
    """
    import stat
    import zipfile
    try:
        with zipfile.ZipFile(source) as archive:
            members = archive.infolist()
            files = [member for member in members if not member.is_dir()]
            if (not files or len(members) > 20
                    or sum(member.file_size for member in files) > MAX_ARCHIVE_TEXT):
                raise ValueError()
            pages, total = [], 0
            for member in files:
                # Zip names always use /. On Windows zipfile turns a backslash into /,
                # so the original name is checked for it.
                path = PurePosixPath(member.filename)
                mode = member.external_attr >> 16
                if (path.is_absolute() or '..' in path.parts or '\\' in member.orig_filename
                        or stat.S_ISLNK(mode) or member.flag_bits & 1
                        or path.suffix.lower() not in {'.xml', '.txt', '.csv', '.json'}):
                    raise ValueError()
                with archive.open(member) as stream:
                    data = stream.read(MAX_ARCHIVE_TEXT - total + 1)
                total += len(data)
                if total > MAX_ARCHIVE_TEXT or len(data) != member.file_size:
                    raise ValueError()
                text = data.decode('utf-8-sig')
                if '\x00' in text:
                    raise ValueError()
                # Empty files are still read; the explicit label retains their
                # existence. Text is untrusted data, never parsed as XML/code.
                _append_text_pages(pages, text, label=f'Fil i ZIP: {path.name}\n')
            return pages
    except (OSError, ValueError, RuntimeError, NotImplementedError, zipfile.BadZipFile):
        raise FamiliekilderError('ZIP-vedlegget krever komplette tekst/XML-filer innenfor leserens grenser') from None


def _render_gzip(source):
    import gzip

    try:
        with gzip.open(source, "rb") as compressed:
            data = compressed.read(MAX_ARCHIVE_TEXT + 1)
        if len(data) > MAX_ARCHIVE_TEXT or b"\x00" in data:
            raise ValueError()
        text = data.decode("utf-8-sig")
    except (OSError, EOFError, ValueError):
        raise FamiliekilderError(
            "GZIP-vedlegget må inneholde komplett tekst innenfor leserens grenser"
        ) from None
    pages = []
    _append_text_pages(pages, text)
    return pages


def _detect_image_mime(source, mime):
    if mime not in {"application/png", "application/octet-stream"}:
        return mime
    # Some mail senders label inline pictures as applications and omit the
    # extension. Only recognized image signatures select an image decoder.
    with source.open("rb") as file:
        signature = file.read(12)
    if signature.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if signature.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if signature.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if signature.startswith(b"RIFF") and signature[8:12] == b"WEBP":
        return "image/webp"
    return mime


def _convert_office_to_pdf(source, work):
    profile = work / "profile"
    ensure_private_directory(profile / "user")
    atomic_write_private_bytes(
        profile / "user/registrymodifications.xcu",
        (
            b'<?xml version="1.0"?>\n'
            b'<oor:items xmlns:oor="http://openoffice.org/2001/registry">\n'
            b'  <item oor:path="/org.openoffice.Office.Common/Security/Scripting">\n'
            b'    <prop oor:name="MacroSecurityLevel" oor:op="fuse">\n'
            b"      <value>3</value>\n"
            b"    </prop>\n"
            b"  </item>\n"
            b'  <item oor:path="/org.openoffice.Office.Writer/Content/Update">\n'
            b'    <prop oor:name="Link" oor:op="fuse">\n'
            b"      <value>2</value>\n"
            b"    </prop>\n"
            b"  </item>\n"
            b"</oor:items>\n"
        ),
    )
    # LibreOffice writes temporary copies of the document to TMPDIR. Keep
    # them in the private, disposable work directory. Its single-instance
    # pipe ignores TMPDIR and still needs a writable /tmp or /var/tmp; a
    # read-only home directory only costs warnings.
    temp = work / "tmp"
    ensure_private_directory(temp)
    _run(
        [
            _executable("soffice"),
            f"-env:UserInstallation={profile.as_uri()}",
            "--headless",
            "--norestore",
            "--convert-to",
            "pdf:writer_pdf_Export",
            "--outdir",
            str(work),
            str(source),
        ],
        temp=temp,
    )
    document = work / (source.stem + ".pdf")
    if not document.is_file():
        raise FamiliekilderError("Dokumentkonvertering feilet")
    return document


def _render_pdf_pages(document, work, started):
    match = re.search(
        r"^Pages:\s+(\d+)", _run([_executable("pdfinfo"), str(document)]), re.M
    )
    if not match or not 1 <= int(match[1]) <= MAX_PAGES:
        raise FamiliekilderError("Ugyldig eller for stort sidetall")
    pages = []
    for n in range(1, int(match[1]) + 1):
        if time.monotonic() - started > 300:
            raise FamiliekilderError("Vedlegget overskred behandlingstiden")
        prefix = work / f"page-{n}"
        _run(
            [
                _executable("pdftoppm"),
                "-f",
                str(n),
                "-l",
                str(n),
                "-scale-to",
                "1800",
                "-singlefile",
                "-png",
                str(document),
                str(prefix),
            ]
        )
        text = _run(
            [
                _executable("pdftotext"),
                "-f",
                str(n),
                "-l",
                str(n),
                "-layout",
                str(document),
                "-",
            ]
        )
        pages.append({"page": n, "text": text, "image_path": str(prefix.with_suffix(".png"))})
    return pages


def _check_image_memory(img):
    """Refuse a frame before its pixels are decoded; ``seek`` can change its size."""

    pixels = img.width * img.height
    # Pillow stores one byte per pixel for these modes and at least four for others.
    needed = pixels * (1 if img.mode in {"1", "L", "P"} else 4)
    if img.mode != "RGB":
        needed += pixels * 4
    if needed > MAX_IMAGE_MEMORY:
        raise FamiliekilderError("Bildet har for mange piksler til å leses trygt")


def _image_page(img):
    # Not thumbnail(): on a JPEG it first asks the decoder for a scaled picture,
    # a path that has had a heap overflow (CVE-2026-112403). An RGB picture is
    # scaled directly, because a copy would double the memory.
    picture = img if img.mode == "RGB" else img.convert("RGB")
    scale = min(IMAGE_SIZE / picture.width, IMAGE_SIZE / picture.height)
    if scale >= 1:
        return picture
    size = (max(1, round(picture.width * scale)), max(1, round(picture.height * scale)))
    return picture.resize(size, reducing_gap=2.0)


def _render_image_pages(source, work):
    from PIL import Image

    pages = []
    written = 0
    started = time.monotonic()
    try:
        with Image.open(source, formats=IMAGE_FORMATS) as img:
            _check_image_memory(img)
            frames = getattr(img, "n_frames", 1)
            if img.format == "MPO":
                # Phone cameras store an HDR gain map, depth map or preview as
                # extra MPF pictures in an ordinary photo. Only the primary
                # picture is the page; the rest are not separate pages.
                frames = 1
            if not 1 <= frames <= MAX_PAGES:
                raise FamiliekilderError("Bildet har for mange animasjonsbilder")
            for frame in range(frames):
                if time.monotonic() - started > MAX_IMAGE_SECONDS:
                    raise FamiliekilderError("Vedlegget overskred behandlingstiden")
                img.seek(frame)
                _check_image_memory(img)
                target = work / f"image-{frame + 1}.png"
                _image_page(img).save(target)
                written += target.stat().st_size
                if written > MAX_IMAGE_OUTPUT:
                    raise FamiliekilderError("Bildet er for stort til å leses trygt")
                pages.append({"page": frame + 1, "text": "", "image_path": str(target)})
    except FamiliekilderError:
        raise
    except (OSError, SyntaxError, ValueError, EOFError, Image.DecompressionBombError):
        # Decoder messages can quote untrusted content. Keep the error structural.
        raise FamiliekilderError("Bildet kunne ikke leses") from None
    return pages


def render(source, mime, work):
    source = Path(source)
    ensure_private_directory(work)
    suffix = source.suffix.lower()
    if suffix == ".gz" or mime in {"application/gzip", "application/x-gzip"}:
        return _render_gzip(source)
    mime = _detect_image_mime(source, mime)
    if suffix == ".zip" or mime in {"application/zip", "application/x-zip-compressed"}:
        return archive_text_pages(source)
    document = source
    if suffix in {".doc", ".docx"}:
        document = _convert_office_to_pdf(source, work)
        mime = "application/pdf"
    pages = []
    started = time.monotonic()
    if mime == "application/pdf" or suffix == ".pdf":
        pages = _render_pdf_pages(document, work, started)
    elif mime in {"image/jpeg", "image/png", "image/gif", "image/webp"} or suffix in {
        ".jpg",
        ".jpeg",
        ".png",
        ".gif",
        ".webp",
    }:
        pages = _render_image_pages(source, work)
    elif mime in {
        "message/global-headers",
        "text/rfc822-headers",
        "message/delivery-status",
        "message/global-delivery-status",
    }:
        data = _bounded_text_bytes(source)
        try:
            text = data.decode("utf-8-sig")
        except UnicodeError:
            raise FamiliekilderError(
                "Meldingsvedlegget kunne ikke leses som komplett tekst"
            ) from None
        if "\x00" in text:
            raise FamiliekilderError("Meldingsvedlegget inneholder binærdata")
        _append_text_pages(pages, text)
    else:
        # Bound the source before extract_text reads TXT/HTML or another text
        # format in full. UTF-8 output and page count are checked separately.
        _bounded_text_bytes(source)
        text, error = extract_text(source, mime)
        if error or not text:
            raise FamiliekilderError("Vedlegget kunne ikke leses som tekst")
        _append_text_pages(pages, text)
    for directory, _, files in os.walk(work):
        Path(directory).chmod(0o700)
        for f in files:
            (Path(directory) / f).chmod(0o600)
    return pages
