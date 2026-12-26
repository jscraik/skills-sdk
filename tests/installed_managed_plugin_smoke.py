"""Exercise the base wheel's managed plugin command outside the source checkout."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from skills_sdk.core.schema_registry import SchemaRegistry

SOURCE = Path(__file__).resolve().parents[1] / "plugins" / "skills-sdk-authoring"
CLI = Path(sys.executable).with_name("skills-sdk.exe" if sys.platform == "win32" else "skills-sdk")
REVISION = "1" * 40


def _run(work: Path, expected: int) -> dict[str, Any]:
    command = [str(CLI), "check-managed-plugin", "candidate", "--delivered-root", "copy"]
    command.extend(["--source-revision", REVISION, "--author", "Jamie Scott Craik"])
    command.extend(["--email", "jscraik@brainwav.io", "--url", "https://jscraik.com"])
    command.extend(["--category", "Developer Tools", "--json", "--robot"])
    run = subprocess.run(command, cwd=work, text=True, capture_output=True, timeout=30, check=False)
    assert run.returncode == expected and not run.stderr, (run.returncode, run.stderr)
    report: dict[str, Any] = json.loads(run.stdout)
    SchemaRegistry().validate("managed-plugin-report.v1", report)
    assert report["format_version"] == 1 and report["staging_ready"] is False
    assert report["candidate"]["source_revision"] == REVISION
    return report


def _check_admission_imports() -> None:
    from skills_sdk.host.managed_admission import admit_managed_plugin
    from skills_sdk.host.skillspector import SkillSpector

    assert callable(admit_managed_plugin) and callable(SkillSpector)


def main() -> None:
    _check_admission_imports()
    with TemporaryDirectory() as directory:
        work = Path(directory).resolve()
        root = shutil.copytree(SOURCE, work / "candidate")
        copy = shutil.copytree(root, work / "copy")
        clean = _run(work, 0)
        assert clean["status"] == "pass" and clean["delivery"]["matches"]
        assert set(clean["mechanical"]) == {"1", "2", "3", "4", "8", "9", "10", "11"}
        assert set(clean["outstanding"]) == {"5", "6", "7", "8", "9", "11"}
        (copy / "plugin.json").write_text("{}", encoding="utf-8")
        blocked = _run(work, 2)
        assert blocked["status"] == "blocked" and blocked["delivery"]["changed"] == ["plugin.json"]
        shutil.copy2(root / "plugin.json", copy / "plugin.json")
        assert _run(work, 0) == clean


if __name__ == "__main__":
    main()
