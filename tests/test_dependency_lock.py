"""requirements.lock must match pyproject.toml and hold a hash for every package."""

import re
import tomllib
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
UPDATE = (
    "Kjør uv pip compile pyproject.toml requirements-build.in --universal "
    "--python-version 3.11 --generate-hashes -o requirements.lock"
)


def normal(name):
    return re.sub(r"[-_.]+", "-", name).lower()


class DependencyLockTests(unittest.TestCase):
    def setUp(self):
        text = (PROJECT_ROOT / "requirements.lock").read_text(encoding="utf-8")
        self.entries = re.findall(r"(?m)^([A-Za-z0-9._-]+)==(\S+)((?:.*\\\n)+.*)$", text)
        self.names = re.findall(r"(?m)^([A-Za-z0-9._-]+)", text)
        self.locked = {normal(name): version for name, version, _ in self.entries}

    def test_every_package_is_exact_and_has_a_hash(self):
        self.assertEqual(len(self.names), len(self.entries))
        for name, _version, rest in self.entries:
            with self.subTest(name=name):
                self.assertRegex(rest, r"--hash=sha256:[0-9a-f]{64}")

    def test_direct_dependencies_and_build_tool_have_the_declared_version(self):
        project = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        build = (PROJECT_ROOT / "requirements-build.in").read_text(encoding="utf-8").splitlines()
        declared = [*project["project"]["dependencies"], *build]
        for line in declared:
            if not line or line.startswith("#"):
                continue
            name, version = re.match(r"([A-Za-z0-9._-]+)(?:\[[^]]*\])?==([^;\s]+)", line).groups()
            with self.subTest(name=name):
                self.assertEqual(self.locked.get(normal(name)), version, UPDATE)
        self.assertIn("setuptools", self.locked)

    def test_both_setup_scripts_install_only_from_the_lock(self):
        for name in ("scripts/setup.py", "scripts/bootstrap-local-venv"):
            text = (PROJECT_ROOT / name).read_text(encoding="utf-8")
            with self.subTest(name=name):
                for option in ("--require-hashes", "--no-deps", "--no-build-isolation"):
                    self.assertIn(option, text)


if __name__ == "__main__":
    unittest.main()
