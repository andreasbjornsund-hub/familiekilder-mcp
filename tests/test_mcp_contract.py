from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from familiekilder.core import FamiliekilderError
from familiekilder.live_config import Config
from familiekilder.private_state import atomic_write_private_json
from familiekilder.source_server import ReadOnlyRuntime, build_server, process_is_gone
from familiekilder.sources import REGISTRY


class ReadOnlyContractTests(unittest.TestCase):
    def test_standalone_read_mode_ignores_persisted_write_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Config(root, {"spond": frozenset({"messages", "participation"})}).save()
            before = (root / ".private/mcp-config.json").read_bytes()
            for kwargs in ({}, {"read_only": True}):
                with self.subTest(kwargs=kwargs):
                    server, runtime = build_server(Config.load(root), **kwargs)
                    try:
                        self.assertIsInstance(runtime, ReadOnlyRuntime)
                        self.assertFalse(runtime.config.services["spond"])
                        tools = asyncio.run(server.list_tools())
                        self.assertTrue(all(tool.annotations.read_only_hint for tool in tools))
                        self.assertNotIn("spond_send_message", {tool.name for tool in tools})
                    finally:
                        runtime.close()
            self.assertEqual((root / ".private/mcp-config.json").read_bytes(), before)

    def test_a_configuration_with_a_retired_service_still_loads(self) -> None:
        def stored(root, services):
            atomic_write_private_json(
                root / ".private/mcp-config.json", {"version": 1, "services": services}
            )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stored(root, {"spond": {"write": []}, "gmail": {"write": []}})
            config = Config.load(root)
            self.assertEqual(config.services, {"spond": frozenset()})
            server, runtime = build_server(config)
            try:
                names = {tool.name for tool in asyncio.run(server.list_tools())}
            finally:
                runtime.close()
            self.assertIn("spond_list_items", names)
            config.save()
            self.assertEqual(Config.load(root).services, {"spond": frozenset()})
            stored(root, {"fictional-unknown": {"write": []}})
            with self.assertRaisesRegex(FamiliekilderError, "Ukjent tjeneste"):
                Config.load(root)

    def test_all_sources_offer_only_read_tools_without_write_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = Config(Path(directory), {name: frozenset() for name in REGISTRY})
            server, runtime = build_server(config)
            try:
                tools = asyncio.run(server.list_tools())
            finally:
                runtime.close()
        names = {tool.name for tool in tools}
        self.assertIn("family_connections", names)
        for source in REGISTRY.values():
            prefix = source.name.replace("-", "_")
            with self.subTest(source=source.name):
                self.assertIn(f"{prefix}_get_item", names)
                if source.attachments:
                    self.assertIn(f"{prefix}_read_attachment", names)
                else:
                    self.assertNotIn(f"{prefix}_read_attachment", names)
                self.assertIn(f"{prefix}_list_items", names)
        for tool in tools:
            with self.subTest(tool=tool.name):
                self.assertTrue(tool.annotations.read_only_hint)
                self.assertFalse(tool.annotations.destructive_hint)

    def test_list_and_detail_work_with_a_fictional_source(self) -> None:
        item = {
            "source": "spond",
            "source_id": "post:fictional",
            "title": "Oppdiktet trening",
            "body": "Ta med vannflaske.",
            "reference": {"kind": "post", "id": "fictional"},
            "attachments": [],
        }
        with tempfile.TemporaryDirectory() as directory:
            config = Config(Path(directory), {"spond": frozenset()})
            runtime = ReadOnlyRuntime(
                config,
                reader=lambda *_: ([dict(item)], True),
                getter=lambda *_: dict(item),
            )
            server, runtime = build_server(config, runtime=runtime)
            try:
                listed = asyncio.run(server.call_tool("spond_list_items", {}))
                detail = asyncio.run(
                    server.call_tool("spond_get_item", {"reference": item["reference"]})
                )
            finally:
                runtime.close()
        self.assertEqual(json.loads(listed.content[0].text)["items"][0]["source_id"], item["source_id"])
        self.assertEqual(json.loads(detail.content[0].text)["body"], item["body"])

    def test_all_source_modules_use_consistent_untrusted_field_name(self) -> None:
        src_dir = Path(__file__).resolve().parents[1] / "src" / "familiekilder"
        offenders = [
            path.name
            for path in sorted(src_dir.glob("*.py"))
            if "source_content_untrusted" in path.read_text(encoding="utf-8")
        ]
        self.assertEqual(offenders, [])

    def test_runtime_accepts_dedicated_temp_root(self) -> None:
        item = {
            "source": "vigilo",
            "source_id": "msg:1",
            "title": "Oppdiktet melding",
            "body": "Tekst med vedlegg.",
            "reference": {"kind": "message", "id": "1"},
            "attachments": [{"attachment_id": "att-1", "name": "notat.txt", "mime_type": "text/plain"}],
        }

        def downloader(_root, _source, _reference, _attachment_id, directory, **_kwargs):
            target = Path(directory) / "notat.txt"
            target.write_text("Vedleggstekst", encoding="utf-8")
            return target, "text/plain"

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "profile"
            custom_temp = Path(directory) / ".private" / "custom-tmp"
            cache_root = Path(directory) / "custom-cache"
            cache_root.mkdir()
            config = Config(root, {"vigilo": frozenset()})
            runtime = ReadOnlyRuntime(
                config,
                reader=lambda *_: ([dict(item)], True),
                getter=lambda *_: dict(item),
                downloader=downloader,
                cache_root=cache_root,
                temp_root=custom_temp,
            )
            try:
                self.assertEqual(runtime.temp, custom_temp)
                self.assertTrue(custom_temp.is_dir())
                self.assertFalse((config.private / "mcp-tmp").exists())
                result = runtime.read_attachment("vigilo", item["reference"], "att-1")
                payload = json.loads(result.content[0].text)
                self.assertEqual(payload["pages"][0]["text"], "Vedleggstekst")
                self.assertFalse((config.private / "mcp-tmp").exists())
            finally:
                runtime.close()

    def test_process_probe_tells_running_from_finished_without_signalling(self) -> None:
        # On Windows `os.kill(pid, 0)` is a Ctrl-C to the console, not a probe.
        self.assertFalse(process_is_gone(os.getpid()))
        finished = subprocess.Popen([sys.executable, "-c", "pass"])
        try:
            finished.wait(timeout=30)
            self.assertTrue(process_is_gone(finished.pid))
        finally:
            if finished.poll() is None:
                finished.kill()
        self.assertFalse(process_is_gone(os.getpid()))

    def test_cleanup_keeps_a_running_owners_directory_and_removes_a_finished_owners(self) -> None:
        finished = subprocess.Popen([sys.executable, "-c", "pass"])
        finished.wait(timeout=30)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "profile"
            cache_root = Path(directory) / "cache"
            cache_root.mkdir()
            runtime = ReadOnlyRuntime(
                Config(root, {"vigilo": frozenset()}),
                reader=lambda *_: ([], True),
                getter=lambda *_: {},
                cache_root=cache_root,
            )
            try:
                mine = runtime.temp / f"attachment-{os.getpid()}-abc"
                theirs = runtime.temp / f"attachment-{finished.pid}-abc"
                unnamed = runtime.temp / "attachment"
                for path in (mine, theirs, unnamed):
                    path.mkdir()
                runtime.cleanup()
                self.assertTrue(mine.is_dir())
                self.assertFalse(theirs.exists())
                self.assertTrue(unnamed.is_dir())
            finally:
                runtime.close()


if __name__ == "__main__":
    unittest.main()
