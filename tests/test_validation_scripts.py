"""Regression checks for validation shell entrypoints."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(command: list[str], root: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=root, env=env, text=True, capture_output=True, check=False)


class AdoptionShellTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.assertEqual(_run(["git", "init", "-q"], self.root).returncode, 0)
        self.path = self.root / "tracked file"
        self.path.write_text("plain text\n")
        self.assertEqual(_run(["git", "add", "--", self.path.name], self.root).returncode, 0)

    def scan(self) -> subprocess.CompletedProcess[str]:
        return _run(["bash", str(ROOT / "scripts/adoption.sh"), "shell"], self.root)

    def test_missing_and_unreadable_files_fail(self) -> None:
        self.assertEqual(self.scan().returncode, 0)
        self.path.chmod(0)
        if not os.access(self.path, os.R_OK):
            self.assertNotEqual(self.scan().returncode, 0)
        self.path.unlink()
        result = self.scan()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("tracked file", result.stderr)

    def test_extension_and_shebang_still_check_syntax(self) -> None:
        self.path.write_text("#!/usr/bin/env bash\nif\n")
        self.assertNotEqual(self.scan().returncode, 0)
        self.path.write_text("plain text\n")
        shell = self.root / "bad.sh"
        shell.write_text("if\n")
        self.assertEqual(_run(["git", "add", "--", shell.name], self.root).returncode, 0)
        self.assertNotEqual(self.scan().returncode, 0)
        shell.write_text("echo ok\n")
        self.assertEqual(self.scan().returncode, 0)


class ValidationDispatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        mise = self.root / "mise"
        mise.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$CAPTURE"\nexit "${FAKE_STATUS:-0}"\n')
        mise.chmod(0o755)
        self.capture = self.root / "args"
        self.env = {**os.environ, "PATH": f"{self.root}{os.pathsep}{os.environ['PATH']}", "CAPTURE": str(self.capture)}
        self.env.pop("SKILLS_SDK_VALIDATION_DIR", None)

    def test_standalone_codestyle_initialises_external_outputs(self) -> None:
        command = ["bash", "scripts/validate-codestyle.sh"]
        for name in ("MYPY_CACHE_DIR", "RUFF_CACHE_DIR", "PYTHONDONTWRITEBYTECODE"):
            self.env.pop(name, None)
        self.env["SKILLS_SDK_VALIDATION_DIR"] = str(self.root)
        self.env["UV_PROJECT_ENVIRONMENT"] = str(self.root / "venv")
        (self.root / "mise").write_text(
            '#!/bin/sh\nset -eu\nbase=$(cd "$SKILLS_SDK_VALIDATION_DIR" && pwd -P)\n'
            '[ "$MYPY_CACHE_DIR" = "$base/mypy" ] && [ "$RUFF_CACHE_DIR" = "$base/ruff" ] || exit 1\n'
            '[ "$PYTHONDONTWRITEBYTECODE" = 1 ] && [ "$UV_PROJECT_ENVIRONMENT" = "$base/venv" ]\n'
        )
        self.assertEqual(_run(command, ROOT, self.env).returncode, 0)
        (self.root / "mypy").symlink_to(ROOT, target_is_directory=True)
        self.assertEqual(_run(command, ROOT, self.env).returncode, 2)

    def test_pytest_children_use_the_selected_sdk_after_changing_directory(self) -> None:
        self.env["SKILLS_SDK_VALIDATION_DIR"] = str(self.root)
        tools = self.root / "venv" / "bin"
        tools.mkdir(parents=True)
        for target, body in (
            (self.root / "skills-sdk", "exit 19"),
            (tools / "skills-sdk", "exit 0"),
            (tools / "pytest", 'cd "$SKILLS_SDK_VALIDATION_DIR" && skills-sdk'),
        ):
            target.write_text(f"#!/bin/sh\n{body}\n")
            target.chmod(0o755)
        command = ["bash", "scripts/foundation-tools.sh", "pytest"]
        self.assertEqual(_run(command, ROOT, self.env).returncode, 0)

    def test_sync_uses_managed_uv_and_propagates_failure(self) -> None:
        command = ["bash", "scripts/foundation-tools.sh", "sync"]
        self.assertEqual(_run(command, ROOT, self.env).returncode, 0)
        self.assertEqual(
            self.capture.read_text().splitlines(), ["exec", "--", "uv", "sync", "--locked", "--extra", "images"]
        )
        self.env["FAKE_STATUS"] = "7"
        self.assertEqual(_run(command, ROOT, self.env).returncode, 7)

    def test_docs_report_location_and_unsafe_workspace(self) -> None:
        command = ["bash", "scripts/validate-repository.sh", "docs-tests"]
        self.assertEqual(_run(command, ROOT, self.env).returncode, 0)
        self.assertIn("--junitxml=test-results/docs.xml", self.capture.read_text().splitlines())
        self.env["SKILLS_SDK_VALIDATION_DIR"] = str(self.root)
        self.assertEqual(_run(command, ROOT, self.env).returncode, 0)
        self.assertIn(f"--junitxml={self.root.resolve()}/results/docs.xml", self.capture.read_text().splitlines())
        (self.root / "results").symlink_to(ROOT, target_is_directory=True)
        self.assertEqual(_run(command, ROOT, self.env).returncode, 2)


if __name__ == "__main__":
    unittest.main()
