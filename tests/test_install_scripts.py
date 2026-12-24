"""Tests for the GitHub Pages one-line install scripts (install.sh and install.ps1)."""

from __future__ import annotations

import http.server
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
from typing import Callable
import unittest
import venv
import zipfile

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PAGES_DIR = PROJECT_ROOT / "pages"
INSTALL_SH = PAGES_DIR / "install.sh"
INSTALL_PS1 = PAGES_DIR / "install.ps1"


def _load_pin_installer():
    path = PROJECT_ROOT / "scripts" / "pin-installer"
    loader = importlib.machinery.SourceFileLoader("pin_installer", str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


PIN_INSTALLER = _load_pin_installer()

FAKE_PYPROJECT = b'[project]\nname = "familiekilder-mcp"\n'

FAKE_SETUP_PY = """from __future__ import annotations
import json
import os
from pathlib import Path
import sys

print("Lokal veiviser: http://127.0.0.1:28417", flush=True)
print("Oppsettsside: https://familiekilder.github.io/familiekilder-mcp/oppsett/", flush=True)
record = Path(__file__).resolve().parents[1] / "setup-called.json"
record.write_text(
    json.dumps({"argv": sys.argv[1:], "cwd": str(Path.cwd())}),
    encoding="utf-8",
)
code = int(os.environ.get("FAKE_SETUP_EXIT", "0"))
raise SystemExit(code)
"""


def _build_tar_gz(
    entries: list[tuple[str, bytes, int]],
    *,
    symlinks: list[tuple[str, str]] = (),
) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz", format=tarfile.PAX_FORMAT) as archive:
        archive.pax_headers["comment"] = "0123456789abcdef0123456789abcdef01234567"
        for name, content, mode in entries:
            info = tarfile.TarInfo(name=name)
            info.size = len(content)
            info.mode = mode
            archive.addfile(info, io.BytesIO(content))
        for name, linkname in symlinks:
            info = tarfile.TarInfo(name=name)
            info.type = tarfile.SYMTYPE
            info.linkname = linkname
            archive.addfile(info)
    return buffer.getvalue()


def _build_zip(
    entries: list[tuple[str, bytes]],
    *,
    symlinks: list[tuple[str, str]] = (),
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries:
            archive.writestr(name, content)
        for name, target in symlinks:
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o120777 << 16
            archive.writestr(info, target.encode("utf-8"))
    return buffer.getvalue()


class _ArchiveServer:
    def __init__(
        self,
        payloads: dict[str, bytes],
        *,
        on_request: Callable[[str], None] | None = None,
    ) -> None:
        self._payloads = payloads
        self._on_request = on_request
        self.requests: list[str] = []
        self._server: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def __enter__(self) -> _ArchiveServer:
        payloads = self._payloads
        on_request = self._on_request
        requests = self.requests

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                requests.append(self.path)
                if on_request is not None:
                    on_request(self.path)
                data = payloads.get(self.path)
                if data is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format: str, *args: object) -> None:
                return

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def url(self, path: str) -> str:
        assert self._server is not None
        host, port = self._server.server_address
        return f"http://{host}:{port}{path}"


class InstallScriptStaticTests(unittest.TestCase):
    def test_install_ps1_is_pure_ascii_for_powershell_51(self) -> None:
        raw = INSTALL_PS1.read_bytes()
        non_ascii = [byte for byte in raw if byte >= 0x80]
        self.assertEqual(non_ascii, [], "install.ps1 must stay pure ASCII for PowerShell 5.1")

    def test_install_scripts_reference_github_archive_urls_and_safe_discovery(self) -> None:
        sh_text = INSTALL_SH.read_text(encoding="utf-8")
        ps1_text = INSTALL_PS1.read_text(encoding="utf-8")
        self.assertIn("https://github.com/$REPOSITORY/archive/$SOURCE_COMMIT.tar.gz", sh_text)
        self.assertIn("https://github.com/$repository/archive/$sourceCommit.zip", ps1_text)
        for text in (sh_text, ps1_text):
            # A branch can change after the code was reviewed; a commit cannot.
            self.assertNotIn("refs/heads", text)
        self.assertIn("-0p", ps1_text)
        self.assertNotIn("'-3'", ps1_text)

    def test_both_scripts_install_the_same_pinned_source(self) -> None:
        first, second = PIN_INSTALLER.read_pins().values()
        self.assertEqual(first, second)
        self.assertRegex(first["commit"], r"^([0-9a-f]{40})?$")
        self.assertRegex(first["sha256"], r"^([0-9a-f]{64})?$")
        self.assertEqual(bool(first["commit"]), bool(first["sha256"]))

    def test_powershell_extraction_checks_the_same_listing(self) -> None:
        # The extraction code in install.ps1 is Python, so it can be run here too.
        ps1_text = INSTALL_PS1.read_text(encoding="utf-8")
        code = ps1_text.split("$extractCode = @'\n", 1)[1].split("\n'@", 1)[0]
        good = {"pyproject.toml": FAKE_PYPROJECT, "scripts/setup.py": b"", "src/a.py": b"a = 1\n"}
        changed = {**good, "src/a.py": b"a = 2\n"}
        expected = PIN_INSTALLER.source_sha256(good)
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            (base / "extract.py").write_text(code, encoding="utf-8")
            for number, (files, checksum, works) in enumerate(
                ((changed, expected, False), (good, expected, True), (changed, "none", True))
            ):
                with self.subTest(number=number):
                    archive = base / f"{number}.zip"
                    archive.write_bytes(
                        _build_zip([(f"repo-x/{name}", data) for name, data in files.items()])
                    )
                    target = base / f"target-{number}"
                    result = subprocess.run(
                        [
                            sys.executable,
                            "-I",
                            str(base / "extract.py"),
                            str(archive),
                            str(base / f"root-{number}"),
                            str(target),
                            checksum,
                        ],
                        capture_output=True,
                        encoding="utf-8",
                        timeout=30,
                    )
                    self.assertEqual(result.returncode == 0, works, result.stderr)
                    self.assertEqual(target.exists(), works)


@unittest.skipIf(os.name == "nt", "POSIX shell tests run on macOS and Linux")
class InstallShTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sh = shutil.which("sh")
        self.curl = shutil.which("curl")
        if not self.sh or not self.curl:
            self.skipTest("sh and curl are required")
        self.temp_dir = tempfile.TemporaryDirectory(prefix="familiekilder-install-sh-")
        self.addCleanup(self.temp_dir.cleanup)
        self.home_dir = Path(self.temp_dir.name) / "hjem"
        self.home_dir.mkdir()
        self.work_dir = Path(self.temp_dir.name) / "mappe med æøå"
        self.work_dir.mkdir()

    def _run_sh(
        self,
        *,
        args: list[str] = (),
        env_extra: dict[str, str] | None = None,
        via_sh_c: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["HOME"] = str(self.home_dir)
        env["XDG_DATA_HOME"] = str(self.home_dir / ".local" / "share")
        env.pop("FAMILIEKILDER_ARCHIVE_URL", None)
        env.pop("FAMILIEKILDER_ARCHIVE_SHA256", None)
        env.pop("FAMILIEKILDER_PYTHON", None)
        env.pop("FAMILIEKILDER_REUSE_EXISTING", None)
        env.pop("FAKE_SETUP_EXIT", None)
        if env_extra:
            env.update(env_extra)
        if via_sh_c:
            script_text = INSTALL_SH.read_text(encoding="utf-8")
            cmd = [self.sh, "-c", script_text, "sh", *args]
            return subprocess.run(
                cmd,
                cwd=self.work_dir,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                timeout=30,
                start_new_session=True,
            )
        return subprocess.run(
            [self.sh, str(INSTALL_SH), *args],
            cwd=self.work_dir,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=30,
            start_new_session=True,
        )

    def _existing_install_with_logging_venv(self) -> tuple[Path, Path]:
        """A valid-looking folder whose venv Python logs every call it gets."""
        target = self.work_dir / "familiekilder-mcp"
        (target / "scripts").mkdir(parents=True)
        (target / "pyproject.toml").write_bytes(FAKE_PYPROJECT)
        (target / "scripts" / "setup.py").write_text("raise SystemExit(99)\n", encoding="utf-8")
        venv_bin = target / ".private" / "venv" / "bin"
        venv_bin.mkdir(parents=True)
        called_log = target / "venv-called.txt"
        fake_venv_python = venv_bin / "python"
        fake_venv_python.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"$*\" >> '{called_log}'\n"
            "exit 0\n",
            encoding="utf-8",
        )
        fake_venv_python.chmod(0o755)
        return target, called_log

    def test_missing_python_exits_gracefully_without_creating_folder(self) -> None:
        fake_old_python = self.work_dir / "old-python"
        fake_old_python.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        fake_old_python.chmod(0o755)

        result = self._run_sh(env_extra={"FAMILIEKILDER_PYTHON": str(fake_old_python)})
        self.assertEqual(result.returncode, 1)
        self.assertIn("Python 3.11 eller nyere", result.stderr)
        self.assertFalse((self.work_dir / "familiekilder-mcp").exists())

    def test_fresh_install_uses_isolated_mode_and_ignores_cwd_shadow_modules(self) -> None:
        # Shadow modules in the launch directory must never execute during probes or setup.
        poison = 'raise SystemExit("POISON_MODULE_EXECUTED")\n'
        (self.work_dir / "venv.py").write_text(poison, encoding="utf-8")
        (self.work_dir / "ensurepip.py").write_text(poison, encoding="utf-8")

        archive_bytes = _build_tar_gz(
            [
                ("familiekilder-mcp-main/pyproject.toml", FAKE_PYPROJECT, 0o644),
                ("familiekilder-mcp-main/scripts/setup.py", FAKE_SETUP_PY.encode("utf-8"), 0o644),
                ("familiekilder-mcp-main/scripts/tool", b"#!/bin/sh\necho ok\n", 0o755),
                ("familiekilder-mcp-main/.github/check.yml", b"name: check\n", 0o644),
            ]
        )
        with _ArchiveServer({"/main.tar.gz": archive_bytes}) as server:
            result = self._run_sh(
                args=["--no-open", "--port", "0"],
                env_extra={
                    "FAMILIEKILDER_ARCHIVE_URL": server.url("/main.tar.gz"),
                    "FAMILIEKILDER_PYTHON": sys.executable,
                },
                via_sh_c=True,
            )

        self.assertEqual(
            result.returncode, 0, f"STDERR:\n{result.stderr}\nSTDOUT:\n{result.stdout}"
        )
        self.assertNotIn("POISON_MODULE_EXECUTED", result.stderr)
        self.assertIn("Lokal veiviser: http://127.0.0.1:28417", result.stdout)
        target = self.work_dir / "familiekilder-mcp"
        self.assertTrue((target / "scripts" / "setup.py").is_file())
        self.assertTrue((target / ".github" / "check.yml").is_file())
        tool_mode = stat.S_IMODE((target / "scripts" / "tool").stat().st_mode)
        self.assertEqual(tool_mode, 0o755)

        called = json.loads((target / "setup-called.json").read_text(encoding="utf-8"))
        self.assertEqual(called["argv"], ["--no-open", "--port", "0"])
        self.assertEqual(Path(called["cwd"]).resolve(), self.work_dir.resolve())

        leftover_stage = [
            p for p in self.work_dir.iterdir() if p.name.startswith(".familiekilder-install")
        ]
        self.assertEqual(leftover_stage, [])

    def test_fresh_install_then_rerun_starts_without_prompt_or_downloading(self) -> None:
        archive_bytes = _build_tar_gz(
            [
                ("familiekilder-mcp-main/pyproject.toml", FAKE_PYPROJECT, 0o644),
                ("familiekilder-mcp-main/scripts/setup.py", FAKE_SETUP_PY.encode("utf-8"), 0o644),
            ]
        )
        with _ArchiveServer({"/main.tar.gz": archive_bytes}) as server:
            first = self._run_sh(
                args=["--no-open"],
                env_extra={
                    "FAMILIEKILDER_ARCHIVE_URL": server.url("/main.tar.gz"),
                    "FAMILIEKILDER_PYTHON": sys.executable,
                },
                via_sh_c=True,
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(server.requests, ["/main.tar.gz"])

        target = self.work_dir / "familiekilder-mcp"
        id_file = target / ".private" / "install-id"
        self.assertTrue(id_file.is_file())
        self.assertEqual(stat.S_IMODE(id_file.stat().st_mode), 0o600)

        # Simulate a completed venv install; setup.py would fail loudly if invoked.
        (target / "scripts" / "setup.py").write_text("raise SystemExit(99)\n", encoding="utf-8")
        venv_bin = target / ".private" / "venv" / "bin"
        venv_bin.mkdir(parents=True)
        called_log = target / "venv-called.txt"
        fake_venv_python = venv_bin / "python"
        fake_venv_python.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"$*\" >> '{called_log}'\n"
            "exit 0\n",
            encoding="utf-8",
        )
        fake_venv_python.chmod(0o755)

        with _ArchiveServer({}) as server:
            second = self._run_sh(
                args=["--no-open"],
                env_extra={
                    "FAMILIEKILDER_ARCHIVE_URL": server.url("/main.tar.gz"),
                    "FAMILIEKILDER_PYTHON": sys.executable,
                },
                via_sh_c=True,
            )
            self.assertEqual(server.requests, [])

        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stderr, "")
        self.assertIn("Starter eksisterende oppsett", second.stdout)
        self.assertEqual(
            called_log.read_text(encoding="utf-8").splitlines(),
            ["-I -c import familiekilder.source_cli", "-I -m familiekilder setup --no-open"],
        )

        # Tampering with .private/install-id must fall back to requiring explicit consent.
        id_file.write_text("0" * 64 + "\n", encoding="utf-8")
        called_log.unlink()
        tampered = self._run_sh(
            args=["--no-open"],
            env_extra={"FAMILIEKILDER_PYTHON": sys.executable},
            via_sh_c=True,
        )
        self.assertEqual(tampered.returncode, 1)
        self.assertIn("Bruker ikke den eksisterende mappen", tampered.stderr)
        self.assertFalse(called_log.exists())

    def test_unverified_existing_folder_requires_opt_in_then_remembers_provenance(self) -> None:
        target, called_log = self._existing_install_with_logging_venv()

        refused = self._run_sh(
            env_extra={"FAMILIEKILDER_PYTHON": sys.executable},
            via_sh_c=True,
        )
        self.assertEqual(refused.returncode, 1)
        self.assertIn("Bruker ikke den eksisterende mappen", refused.stderr)
        self.assertIn("FAMILIEKILDER_REUSE_EXISTING=1", refused.stderr)
        self.assertFalse(called_log.exists())
        self.assertFalse((target / "setup-called.json").exists())

        with _ArchiveServer({}) as server:
            accepted = self._run_sh(
                args=["--no-open"],
                env_extra={
                    "FAMILIEKILDER_ARCHIVE_URL": server.url("/main.tar.gz"),
                    "FAMILIEKILDER_PYTHON": sys.executable,
                    "FAMILIEKILDER_REUSE_EXISTING": "1",
                },
                via_sh_c=True,
            )
            self.assertEqual(server.requests, [])

        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual(
            called_log.read_text(encoding="utf-8").splitlines(),
            ["-I -c import familiekilder.source_cli", "-I -m familiekilder setup --no-open"],
        )

        # Once accepted, subsequent reruns start without prompting or FAMILIEKILDER_REUSE_EXISTING.
        called_log.unlink()
        with _ArchiveServer({}) as server:
            subsequent = self._run_sh(
                args=["--no-open"],
                env_extra={
                    "FAMILIEKILDER_ARCHIVE_URL": server.url("/main.tar.gz"),
                    "FAMILIEKILDER_PYTHON": sys.executable,
                },
                via_sh_c=True,
            )
            self.assertEqual(server.requests, [])

        self.assertEqual(subsequent.returncode, 0, subsequent.stderr)
        self.assertEqual(subsequent.stderr, "")
        self.assertEqual(
            called_log.read_text(encoding="utf-8").splitlines(),
            ["-I -c import familiekilder.source_cli", "-I -m familiekilder setup --no-open"],
        )

    def test_finishes_verified_install_without_venv_without_prompt_or_downloading(self) -> None:
        archive_bytes = _build_tar_gz(
            [
                ("familiekilder-mcp-main/pyproject.toml", FAKE_PYPROJECT, 0o644),
                ("familiekilder-mcp-main/scripts/setup.py", FAKE_SETUP_PY.encode("utf-8"), 0o644),
            ]
        )
        with _ArchiveServer({"/main.tar.gz": archive_bytes}) as server:
            first = self._run_sh(
                args=["--no-open"],
                env_extra={
                    "FAMILIEKILDER_ARCHIVE_URL": server.url("/main.tar.gz"),
                    "FAMILIEKILDER_PYTHON": sys.executable,
                    "FAKE_SETUP_EXIT": "1",
                },
                via_sh_c=True,
            )
            self.assertEqual(first.returncode, 1)

        target = self.work_dir / "familiekilder-mcp"
        (target / "setup-called.json").unlink()
        with _ArchiveServer({}) as server:
            result = self._run_sh(
                args=["--no-open"],
                env_extra={
                    "FAMILIEKILDER_ARCHIVE_URL": server.url("/main.tar.gz"),
                    "FAMILIEKILDER_PYTHON": sys.executable,
                },
                via_sh_c=True,
            )
            self.assertEqual(server.requests, [])

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertIn("Fullfører oppsett", result.stdout)
        called = json.loads((target / "setup-called.json").read_text(encoding="utf-8"))
        self.assertEqual(called["argv"], ["--no-open"])

    def test_python_discovery_skips_a_python_without_venv_support(self) -> None:
        fake_bin = Path(self.temp_dir.name) / "fake-bin"
        fake_bin.mkdir()
        # The tools the script needs, and no other Python than the two fakes below.
        for tool in ("sh", "curl", "mktemp", "uname", "rm", "cat"):
            found = shutil.which(tool)
            if found is None:
                self.skipTest(f"{tool} is required")
            (fake_bin / tool).symlink_to(found)
        wrong_log = fake_bin / "python3-without-venv.txt"
        without_venv = fake_bin / "python3"
        without_venv.write_text(
            "#!/bin/sh\n"
            'case "$3" in\n'
            "  *version_info*) exit 0 ;;\n"
            "  *ensurepip*) exit 1 ;;\n"
            "esac\n"
            f"printf '%s\\n' \"$*\" >> '{wrong_log}'\n"
            "exit 1\n",
            encoding="utf-8",
        )
        without_venv.chmod(0o755)
        with_venv = fake_bin / "python3.12"
        with_venv.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
        with_venv.chmod(0o755)

        archive_bytes = _build_tar_gz(
            [
                ("familiekilder-mcp-main/pyproject.toml", FAKE_PYPROJECT, 0o644),
                ("familiekilder-mcp-main/scripts/setup.py", FAKE_SETUP_PY.encode("utf-8"), 0o644),
            ]
        )
        with _ArchiveServer({"/main.tar.gz": archive_bytes}) as server:
            result = self._run_sh(
                env_extra={
                    "FAMILIEKILDER_ARCHIVE_URL": server.url("/main.tar.gz"),
                    "PATH": str(fake_bin),
                }
            )

        self.assertEqual(
            result.returncode, 0, f"STDERR:\n{result.stderr}\nSTDOUT:\n{result.stdout}"
        )
        self.assertFalse(wrong_log.exists())
        self.assertTrue((self.work_dir / "familiekilder-mcp" / "setup-called.json").is_file())

    def test_refuses_unrelated_directory_wrong_project_and_symlinks(self) -> None:
        target = self.work_dir / "familiekilder-mcp"
        (target / "scripts").mkdir(parents=True)
        (target / "scripts" / "setup.py").write_text("raise SystemExit(99)\n", encoding="utf-8")
        (target / "pyproject.toml").write_text(
            '[project]\nname = "annet-prosjekt"\n', encoding="utf-8"
        )

        wrong_project = self._run_sh(env_extra={"FAMILIEKILDER_PYTHON": sys.executable})
        self.assertEqual(wrong_project.returncode, 1)
        self.assertIn("ser ikke ut som en familiekilder-mcp-installasjon", wrong_project.stderr)

        # Symlinked scripts/setup.py inside an otherwise valid-looking folder must be rejected.
        outside_script = self.work_dir / "outside.py"
        outside_script.write_text("raise SystemExit(99)\n", encoding="utf-8")
        (target / "pyproject.toml").write_bytes(FAKE_PYPROJECT)
        (target / "scripts" / "setup.py").unlink()
        (target / "scripts" / "setup.py").symlink_to(outside_script)

        linked_setup = self._run_sh(env_extra={"FAMILIEKILDER_PYTHON": sys.executable})
        self.assertEqual(linked_setup.returncode, 1)
        self.assertIn("symbolske lenker", linked_setup.stderr)

        # Top-level symlink must also be rejected.
        shutil.rmtree(target)
        elsewhere = self.work_dir / "elsewhere"
        elsewhere.mkdir()
        target.symlink_to(elsewhere)

        sym_result = self._run_sh(env_extra={"FAMILIEKILDER_PYTHON": sys.executable})
        self.assertEqual(sym_result.returncode, 1)
        self.assertIn("symbolsk lenke", sym_result.stderr)

    def test_atomic_move_fails_if_destination_appears_during_download(self) -> None:
        target = self.work_dir / "familiekilder-mcp"
        archive_bytes = _build_tar_gz(
            [
                ("familiekilder-mcp-main/pyproject.toml", FAKE_PYPROJECT, 0o644),
                ("familiekilder-mcp-main/scripts/setup.py", FAKE_SETUP_PY.encode("utf-8"), 0o644),
            ]
        )

        def create_race_dir(_path: str) -> None:
            target.mkdir(exist_ok=True)

        with _ArchiveServer({"/main.tar.gz": archive_bytes}, on_request=create_race_dir) as server:
            result = self._run_sh(
                env_extra={
                    "FAMILIEKILDER_ARCHIVE_URL": server.url("/main.tar.gz"),
                    "FAMILIEKILDER_PYTHON": sys.executable,
                }
            )

        self.assertEqual(result.returncode, 1)
        self.assertFalse((target / "root").exists())
        self.assertFalse((target / "setup-called.json").exists())
        leftovers = [
            p for p in self.work_dir.iterdir() if p.name.startswith(".familiekilder-install")
        ]
        self.assertEqual(leftovers, [])

    def test_documented_oneliner_exits_nonzero_when_download_fails(self) -> None:
        with _ArchiveServer({}) as server:
            url = server.url("/missing.sh")
            result = subprocess.run(
                [self.sh, "-c", f's=$(curl -fsSL "{url}") && sh -c "$s"'],
                cwd=self.work_dir,
                capture_output=True,
                encoding="utf-8",
                timeout=30,
            )
        self.assertNotEqual(result.returncode, 0)

    def test_checksum_is_verified_before_anything_is_installed(self) -> None:
        files = {
            "pyproject.toml": FAKE_PYPROJECT,
            "scripts/setup.py": FAKE_SETUP_PY.encode("utf-8"),
        }
        entries = [(f"familiekilder-mcp-main/{name}", data, 0o644) for name, data in files.items()]
        changed = [entries[0], (entries[1][0], entries[1][1] + b"# changed\n", 0o644)]
        payloads = {
            "/changed.tar.gz": _build_tar_gz(changed),
            "/extra.tar.gz": _build_tar_gz(
                [*entries, ("familiekilder-mcp-main/src/extra.py", b"", 0o644)]
            ),
            "/duplicate.tar.gz": _build_tar_gz([*entries, entries[1]]),
            "/good.tar.gz": _build_tar_gz(entries),
        }
        target = self.work_dir / "familiekilder-mcp"
        with _ArchiveServer(payloads) as server:
            for path in payloads:
                with self.subTest(path=path):
                    result = self._run_sh(
                        env_extra={
                            "FAMILIEKILDER_ARCHIVE_URL": server.url(path),
                            "FAMILIEKILDER_ARCHIVE_SHA256": PIN_INSTALLER.source_sha256(files),
                            "FAMILIEKILDER_PYTHON": sys.executable,
                        }
                    )
                    self.assertNotIn("Advarsel", result.stderr)
                    if path == "/good.tar.gz":
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertTrue((target / "setup-called.json").is_file())
                    else:
                        self.assertEqual(result.returncode, 1)
                        self.assertFalse(target.exists())

    def test_script_without_a_pin_installs_nothing(self) -> None:
        text = re.sub(
            r'(?m)^(SOURCE_COMMIT|SOURCE_SHA256)="[^"]*"$',
            r'\1=""',
            INSTALL_SH.read_text(encoding="utf-8"),
        )
        env = {**os.environ, "HOME": str(self.home_dir), "FAMILIEKILDER_PYTHON": sys.executable}
        env.pop("FAMILIEKILDER_ARCHIVE_URL", None)
        env.pop("FAMILIEKILDER_ARCHIVE_SHA256", None)
        result = subprocess.run(
            [self.sh, "-c", text],
            cwd=self.work_dir,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("ikke knyttet til en kontrollert versjon", result.stderr)
        self.assertEqual(list(self.work_dir.iterdir()), [])

    def test_rejects_archive_with_path_traversal_or_symlink(self) -> None:
        bad_traversal = _build_tar_gz(
            [
                ("familiekilder-mcp-main/scripts/setup.py", b"", 0o644),
                ("familiekilder-mcp-main/../../escape.txt", b"bad", 0o644),
            ]
        )
        bad_symlink = _build_tar_gz(
            [("familiekilder-mcp-main/scripts/setup.py", b"", 0o644)],
            symlinks=[("familiekilder-mcp-main/link", "/etc/passwd")],
        )
        with _ArchiveServer(
            {"/traversal.tar.gz": bad_traversal, "/sym.tar.gz": bad_symlink}
        ) as server:
            for path, expected_error in (
                ("/traversal.tar.gz", "Ugyldig sti i arkivet"),
                ("/sym.tar.gz", "Ustøttet filtype i arkivet"),
            ):
                with self.subTest(path=path):
                    result = self._run_sh(
                        env_extra={
                            "FAMILIEKILDER_ARCHIVE_URL": server.url(path),
                            "FAMILIEKILDER_PYTHON": sys.executable,
                        }
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(expected_error, result.stderr)
                    self.assertIn(path, server.requests)
                    self.assertFalse((self.work_dir / "familiekilder-mcp").exists())
                    leftovers = [
                        p
                        for p in self.work_dir.iterdir()
                        if p.name.startswith(".familiekilder-install")
                    ]
                    self.assertEqual(leftovers, [])


@unittest.skipUnless(os.name == "nt", "Windows PowerShell tests run on Windows")
class InstallPs1Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.powershell = str(
            Path(os.environ.get("SYSTEMROOT", "C:\\Windows"))
            / "System32/WindowsPowerShell/v1.0/powershell.exe"
        )
        if not Path(self.powershell).is_file():
            self.skipTest("Windows PowerShell 5.1 not found")
        self.temp_dir = tempfile.TemporaryDirectory(prefix="familiekilder-install-ps1-")
        self.addCleanup(self.temp_dir.cleanup)
        self.local_app_data = Path(self.temp_dir.name) / "LocalAppData"
        self.local_app_data.mkdir()
        self.work_dir = Path(self.temp_dir.name) / "mappe med æøå"
        self.work_dir.mkdir()

    def _clean_env(self, env_extra: dict[str, str] | None = None) -> dict[str, str]:
        env = dict(os.environ)
        env["LOCALAPPDATA"] = str(self.local_app_data)
        env.pop("FAMILIEKILDER_ARCHIVE_URL", None)
        env.pop("FAMILIEKILDER_ARCHIVE_SHA256", None)
        env.pop("FAMILIEKILDER_PYTHON", None)
        env.pop("FAMILIEKILDER_REUSE_EXISTING", None)
        env.pop("FAKE_SETUP_EXIT", None)
        if env_extra:
            env.update(env_extra)
        return env

    def _run_ps1(
        self,
        *,
        args: list[str] = (),
        env_extra: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                self.powershell,
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(INSTALL_PS1),
                *args,
            ],
            cwd=self.work_dir,
            env=self._clean_env(env_extra),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )

    def test_missing_python_exits_gracefully(self) -> None:
        result = self._run_ps1(
            env_extra={"FAMILIEKILDER_PYTHON": str(self.work_dir / "missing.exe")}
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("Python 3.11", result.stderr)
        self.assertFalse((self.work_dir / "familiekilder-mcp").exists())

    def test_py_launcher_discovery_uses_list_paths_only(self) -> None:
        # Keep the fake batch helper under an ASCII temp path for cmd.exe.
        fake_bin = Path(self.temp_dir.name) / "fake-bin"
        fake_bin.mkdir()
        py_log = fake_bin / "py-args.txt"
        py_cmd = fake_bin / "py.cmd"
        py_cmd.write_text(
            "@echo off\r\n"
            f'echo %*>> "{py_log}"\r\n'
            'if "%1"=="-0p" (\r\n'
            f"  echo  -V:3.14 *        {sys.executable}\r\n"
            "  exit /b 0\r\n"
            ")\r\n"
            "exit /b 99\r\n",
            encoding="utf-8",
        )
        archive_bytes = _build_zip(
            [
                ("familiekilder-mcp-main/pyproject.toml", FAKE_PYPROJECT),
                ("familiekilder-mcp-main/scripts/setup.py", FAKE_SETUP_PY.encode("utf-8")),
            ]
        )
        with _ArchiveServer({"/main.zip": archive_bytes}) as server:
            result = self._run_ps1(
                env_extra={
                    "FAMILIEKILDER_ARCHIVE_URL": server.url("/main.zip"),
                    "PATH": f"{fake_bin};{os.environ.get('PATH', '')}",
                }
            )
        self.assertEqual(
            result.returncode, 0, f"STDERR:\n{result.stderr}\nSTDOUT:\n{result.stdout}"
        )
        logged = [
            line.strip() for line in py_log.read_text(encoding="utf-8").splitlines() if line.strip()
        ]
        self.assertEqual(logged, ["-0p"])

    def test_fresh_install_streams_stdout_ignores_shadow_modules_and_preserves_exit_code(
        self,
    ) -> None:
        poison = 'raise SystemExit("POISON_MODULE_EXECUTED")\n'
        (self.work_dir / "venv.py").write_text(poison, encoding="utf-8")
        (self.work_dir / "ensurepip.py").write_text(poison, encoding="utf-8")

        archive_bytes = _build_zip(
            [
                ("familiekilder-mcp-main/pyproject.toml", FAKE_PYPROJECT),
                ("familiekilder-mcp-main/scripts/setup.py", FAKE_SETUP_PY.encode("utf-8")),
                ("familiekilder-mcp-main/.github/check.yml", b"name: check\n"),
            ]
        )
        with _ArchiveServer({"/main.zip": archive_bytes}) as server:
            result = self._run_ps1(
                args=["--no-open", "--port", "0"],
                env_extra={
                    "FAMILIEKILDER_ARCHIVE_URL": server.url("/main.zip"),
                    "FAMILIEKILDER_PYTHON": sys.executable,
                    "FAKE_SETUP_EXIT": "7",
                },
            )

        self.assertEqual(
            result.returncode, 7, f"STDERR:\n{result.stderr}\nSTDOUT:\n{result.stdout}"
        )
        self.assertNotIn("POISON_MODULE_EXECUTED", result.stderr)
        self.assertIn("Lokal veiviser: http://127.0.0.1:28417", result.stdout)
        target = self.work_dir / "familiekilder-mcp"
        self.assertTrue((target / "scripts" / "setup.py").is_file())
        self.assertTrue((target / ".github" / "check.yml").is_file())
        called = json.loads((target / "setup-called.json").read_text(encoding="utf-8"))
        self.assertEqual(called["argv"], ["--no-open", "--port", "0"])
        self.assertEqual(Path(called["cwd"]).resolve(), self.work_dir.resolve())

    def test_iex_mode_streams_stdout_and_does_not_exit_caller_shell(self) -> None:
        # Simulate `irm ... | iex`: failing on missing Python must not close the interactive shell.
        command = (
            "$ErrorActionPreference = 'Continue'; "
            f"$code = [IO.File]::ReadAllText('{INSTALL_PS1}'); "
            "try { Invoke-Expression $code } catch { Write-Output \"CAUGHT=$_\" }; "
            "Write-Output \"EAP=$ErrorActionPreference\"; "
            "Write-Output 'CALLER_STILL_ALIVE'"
        )
        result = subprocess.run(
            [
                self.powershell,
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                command,
            ],
            cwd=self.work_dir,
            env=self._clean_env({"FAMILIEKILDER_PYTHON": str(self.work_dir / "missing.exe")}),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        self.assertEqual(
            result.returncode, 0, f"STDERR:\n{result.stderr}\nSTDOUT:\n{result.stdout}"
        )
        self.assertIn("Python 3.11", result.stderr)
        self.assertIn("CAUGHT=familiekilder-mcp-oppsett avsluttet med kode 1.", result.stdout)
        self.assertIn("EAP=Continue", result.stdout)
        self.assertIn("CALLER_STILL_ALIVE", result.stdout)

    def test_refuses_unrelated_existing_directory_and_wrong_project(self) -> None:
        target = self.work_dir / "familiekilder-mcp"
        (target / "scripts").mkdir(parents=True)
        (target / "scripts" / "setup.py").write_text("raise SystemExit(99)\n", encoding="utf-8")
        (target / "pyproject.toml").write_text(
            '[project]\nname = "annet-prosjekt"\n', encoding="utf-8"
        )

        result = self._run_ps1(env_extra={"FAMILIEKILDER_PYTHON": sys.executable})
        self.assertEqual(result.returncode, 1)
        self.assertIn("ser ikke ut som en familiekilder-mcp-installasjon", result.stderr)

    def test_unverified_existing_folder_requires_opt_in_then_remembers_provenance(self) -> None:
        target = self.work_dir / "familiekilder-mcp"
        (target / "scripts").mkdir(parents=True)
        (target / "pyproject.toml").write_bytes(FAKE_PYPROJECT)
        (target / "scripts" / "setup.py").write_text(FAKE_SETUP_PY, encoding="utf-8")

        refused = self._run_ps1(env_extra={"FAMILIEKILDER_PYTHON": sys.executable})
        self.assertEqual(refused.returncode, 1)
        self.assertIn("FAMILIEKILDER_REUSE_EXISTING=1", refused.stderr)
        self.assertFalse((target / "setup-called.json").exists())

        accepted = self._run_ps1(
            args=["--no-open"],
            env_extra={
                "FAMILIEKILDER_PYTHON": sys.executable,
                "FAMILIEKILDER_REUSE_EXISTING": "1",
            },
        )
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertTrue((target / "setup-called.json").exists())

        (target / "setup-called.json").unlink()
        with _ArchiveServer({}) as server:
            subsequent = self._run_ps1(
                args=["--no-open"],
                env_extra={
                    "FAMILIEKILDER_ARCHIVE_URL": server.url("/main.zip"),
                    "FAMILIEKILDER_PYTHON": sys.executable,
                },
            )
            self.assertEqual(server.requests, [])

        self.assertEqual(subsequent.returncode, 0, subsequent.stderr)
        called = json.loads((target / "setup-called.json").read_text(encoding="utf-8"))
        self.assertEqual(called["argv"], ["--no-open"])

    def test_iex_rerun_launches_existing_venv_without_prompt_downloading_or_setup_py(self) -> None:
        archive_bytes = _build_zip(
            [
                ("familiekilder-mcp-main/pyproject.toml", FAKE_PYPROJECT),
                ("familiekilder-mcp-main/scripts/setup.py", FAKE_SETUP_PY.encode("utf-8")),
            ]
        )
        iex_command = (
            f"$code = [IO.File]::ReadAllText('{INSTALL_PS1}'); "
            "Invoke-Expression $code"
        )
        with _ArchiveServer({"/main.zip": archive_bytes}) as server:
            first = subprocess.run(
                [
                    self.powershell,
                    "-NoLogo",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    iex_command,
                ],
                cwd=self.work_dir,
                env=self._clean_env(
                    {
                        "FAMILIEKILDER_ARCHIVE_URL": server.url("/main.zip"),
                        "FAMILIEKILDER_PYTHON": sys.executable,
                    }
                ),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
            )
            self.assertEqual(
                first.returncode, 0, f"STDERR:\n{first.stderr}\nSTDOUT:\n{first.stdout}"
            )
            self.assertEqual(server.requests, ["/main.zip"])

        target = self.work_dir / "familiekilder-mcp"
        # Replace setup.py so any accidental fallback fails loudly, and install a real venv.
        (target / "scripts" / "setup.py").write_text("raise SystemExit(99)\n", encoding="utf-8")
        venv_dir = target / ".private" / "venv"
        venv.EnvBuilder(with_pip=False, symlinks=False).create(venv_dir)
        pkg_dir = venv_dir / "Lib" / "site-packages" / "familiekilder"
        pkg_dir.mkdir(parents=True, exist_ok=True)
        (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
        (pkg_dir / "source_cli.py").write_text("", encoding="utf-8")
        called_file = target / "venv-called.json"
        (pkg_dir / "__main__.py").write_text(
            "import json, pathlib, sys\n"
            f"pathlib.Path({str(called_file)!r}).write_text("
            "json.dumps({'argv': sys.argv[1:]}), encoding='utf-8')\n"
            "print('Lokal veiviser fra venv', flush=True)\n",
            encoding="utf-8",
        )

        with _ArchiveServer({}) as server:
            rerun = subprocess.run(
                [
                    self.powershell,
                    "-NoLogo",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    iex_command,
                ],
                cwd=self.work_dir,
                env=self._clean_env(
                    {
                        "FAMILIEKILDER_ARCHIVE_URL": server.url("/main.zip"),
                        "FAMILIEKILDER_PYTHON": sys.executable,
                    }
                ),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
            )
            self.assertEqual(server.requests, [])

        self.assertEqual(
            rerun.returncode, 0, f"STDERR:\n{rerun.stderr}\nSTDOUT:\n{rerun.stdout}"
        )
        self.assertIn("Starter eksisterende oppsett", rerun.stdout)
        self.assertIn("Lokal veiviser fra venv", rerun.stdout)
        called = json.loads(called_file.read_text(encoding="utf-8"))
        self.assertEqual(called["argv"], ["setup"])

        # Tampering with .private/install-id must require explicit consent again.
        (target / ".private" / "install-id").write_text("0" * 64 + "\n", encoding="utf-8")
        called_file.unlink()
        tampered = self._run_ps1(env_extra={"FAMILIEKILDER_PYTHON": sys.executable})
        self.assertEqual(tampered.returncode, 1)
        self.assertIn("FAMILIEKILDER_REUSE_EXISTING=1", tampered.stderr)
        self.assertFalse(called_file.exists())

    def test_atomic_move_fails_if_destination_appears_during_download(self) -> None:
        target = self.work_dir / "familiekilder-mcp"
        archive_bytes = _build_zip(
            [
                ("familiekilder-mcp-main/pyproject.toml", FAKE_PYPROJECT),
                ("familiekilder-mcp-main/scripts/setup.py", FAKE_SETUP_PY.encode("utf-8")),
            ]
        )

        def create_race_dir(_path: str) -> None:
            target.mkdir(exist_ok=True)

        with _ArchiveServer({"/main.zip": archive_bytes}, on_request=create_race_dir) as server:
            result = self._run_ps1(
                env_extra={
                    "FAMILIEKILDER_ARCHIVE_URL": server.url("/main.zip"),
                    "FAMILIEKILDER_PYTHON": sys.executable,
                }
            )

        self.assertEqual(result.returncode, 1)
        self.assertFalse((target / "root").exists())
        self.assertFalse((target / "setup-called.json").exists())

    def test_rejects_archive_with_traversal_or_symlink(self) -> None:
        bad_traversal = _build_zip(
            [
                ("familiekilder-mcp-main/scripts/setup.py", b""),
                ("familiekilder-mcp-main/../../escape.txt", b"bad"),
            ]
        )
        bad_symlink = _build_zip(
            [("familiekilder-mcp-main/scripts/setup.py", b"")],
            symlinks=[("familiekilder-mcp-main/link", "C:/Windows/win.ini")],
        )
        with _ArchiveServer({"/traversal.zip": bad_traversal, "/sym.zip": bad_symlink}) as server:
            for path, expected_error in (
                ("/traversal.zip", "Ugyldig sti i arkivet"),
                ("/sym.zip", "Symbolske lenker i arkivet"),
            ):
                with self.subTest(path=path):
                    result = self._run_ps1(
                        env_extra={
                            "FAMILIEKILDER_ARCHIVE_URL": server.url(path),
                            "FAMILIEKILDER_PYTHON": sys.executable,
                        }
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(expected_error, result.stderr)
                    self.assertIn(path, server.requests)
                    self.assertFalse((self.work_dir / "familiekilder-mcp").exists())


if __name__ == "__main__":
    unittest.main()
