"""Attachments from others must not reach unused decoders or fill the memory."""

import io
import struct
import tempfile
import time
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from familiekilder import live_attachments
from familiekilder.core import MAX_DOCX_XML, FamiliekilderError, extract_text
from familiekilder.live_attachments import render

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def picture(format, size=(64, 48), mode="RGB", **options):
    buffer = io.BytesIO()
    Image.new(mode, size).save(buffer, format, **options)
    return buffer.getvalue()


def blank_png(width, height, color_type=2):
    """A valid, tiny PNG of any size, made without holding its pixels."""

    def chunk(kind, data):
        checksum = zlib.crc32(kind + data)
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", checksum)

    channels = {0: 1, 2: 3, 6: 4}[color_type]
    pack = zlib.compressobj(9)
    row = b"\0" * (width * channels + 1)
    data = b"".join(pack.compress(row) for _ in range(height)) + pack.flush()
    header = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", data) + chunk(b"IEND", b"")
    )


def docx(xml):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)
    return buffer.getvalue()


class AttachmentLimitTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def read(self, data, name="bilde.jpg", mime="image/jpeg"):
        source = self.root / name
        source.write_bytes(data)
        return render(source, mime, self.root / ".private/work")

    def test_expected_image_formats_are_read_whatever_the_name(self):
        for format in ("JPEG", "PNG", "GIF", "WEBP"):
            with self.subTest(format=format):
                self.assertEqual(len(self.read(picture(format))), 1)

    def test_only_the_first_picture_of_a_phone_photo_is_read(self):
        data = picture("MPO", save_all=True, append_images=[Image.new("RGB", (64, 48), "blue")])
        self.assertEqual(len(self.read(data)), 1)

    def test_other_image_formats_are_refused_under_a_photo_name(self):
        for format in ("BMP", "TIFF", "JPEG2000", "PPM", "PCX", "ICO", "SGI", "TGA", "DDS"):
            with self.subTest(format=format):
                with self.assertRaisesRegex(FamiliekilderError, "Bildet kunne ikke leses"):
                    self.read(picture(format))

    def test_large_picture_is_refused_before_its_pixels_are_decoded(self):
        for width, height, color_type in ((9000, 9000, 2), (5000, 4000, 6), (13300, 13300, 2)):
            with self.subTest(width=width, color_type=color_type):
                data = blank_png(width, height, color_type)
                with patch("PIL.ImageFile.ImageFile.load") as load:
                    with self.assertRaisesRegex(FamiliekilderError, "for mange piksler"):
                        self.read(data, "bilde.png", "image/png")
                load.assert_not_called()

    def test_24_megapixel_photo_is_read_and_scaled_down(self):
        page = self.read(blank_png(5712, 4284), "bilde.png", "image/png")[0]
        with Image.open(page["image_path"]) as result:
            self.assertEqual((result.size, result.mode), ((1800, 1350), "RGB"))

    def test_later_frame_is_checked_too(self):
        data = picture("GIF", save_all=True, append_images=[Image.new("RGB", (64, 48), "blue")])
        check = live_attachments._check_image_memory
        seen = []

        def grows(img):
            seen.append(img.tell())
            if img.tell() == 1:
                img._size = (20000, 20000)
            check(img)

        with patch.object(live_attachments, "_check_image_memory", side_effect=grows):
            with self.assertRaisesRegex(FamiliekilderError, "for mange piksler"):
                self.read(data, "bilde.gif", "image/gif")
        self.assertEqual(seen, [0, 0, 1])

    def test_total_time_and_total_output_are_bounded(self):
        data = picture("GIF", save_all=True, append_images=[Image.new("RGB", (64, 48), "blue")])
        for name in ("MAX_IMAGE_SECONDS", "MAX_IMAGE_OUTPUT"):
            with self.subTest(name=name), patch.object(live_attachments, name, -1):
                with self.assertRaises(FamiliekilderError):
                    self.read(data, "bilde.gif", "image/gif")

    def test_scaling_never_asks_the_jpeg_decoder_for_a_smaller_picture(self):
        data = picture("JPEG", (4000, 3000))
        with patch("PIL.JpegImagePlugin.JpegImageFile.draft") as draft:
            page = self.read(data)[0]
        draft.assert_not_called()
        with Image.open(page["image_path"]) as result:
            self.assertEqual(result.size, (1800, 1350))

    def test_word_text_that_unpacks_too_large_is_refused(self):
        data = docx(b"<w:p>" + b" " * (MAX_DOCX_XML + 1))
        self.assertLess(len(data), 100_000)
        with patch("familiekilder.core.re.sub") as substitute:
            with self.assertRaisesRegex(FamiliekilderError, "kunne ikke leses som tekst"):
                self.read(data, "skriv", DOCX_MIME)
        substitute.assert_not_called()

    def test_word_text_below_the_limit_is_unchanged(self):
        xml = (
            '<?xml version="1.0"?><w:document xmlns:w="urn:w"><w:body><w:p w:a="1 &gt; 0">'
            "<w:r><w:t>Tur på fredag &amp; lørdag</w:t></w:r></w:p>\n"
            "<w:p><w:r><w:t>5 &lt; 6 > 4</w:t></w:r></w:p></w:body></w:document>"
        )
        pages = self.read(docx(xml), "skriv", DOCX_MIME)
        self.assertEqual(pages[0]["text"], "Tur på fredag & lørdag\n\n5 < 6 > 4")

    def test_word_markup_without_end_is_read_in_linear_time(self):
        source = self.root / "skriv.docx"
        source.write_bytes(docx(b"<" * (MAX_DOCX_XML // 2)))
        started = time.monotonic()
        extract_text(source, DOCX_MIME)
        self.assertLess(time.monotonic() - started, 10)

    def test_damaged_word_file_gives_a_normal_error(self):
        data = bytearray(docx(b"<w:p>" + bytes(range(256)) * 40))
        data[60:90] = b"\xff" * 30
        with self.assertRaises(FamiliekilderError):
            self.read(bytes(data), "skriv", DOCX_MIME)


if __name__ == "__main__":
    unittest.main()
