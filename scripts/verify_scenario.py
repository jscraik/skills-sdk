"""Run synthetic package validation through the checkout CLI and retain local evidence."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

from skills_sdk.core.digests import candidate_content_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.validation import SkillPackageValidation

ROOT = Path(__file__).resolve().parents[1]
NAME = "synthetic-skill"
SOURCE = "---\nname: synthetic-skill\ndescription: Synthetic validation scenario.\n---\n\n# Fixture\n"


@dataclass(frozen=True)
class Case:
    name: str
    source: str = SOURCE
    finding: str = ""
    revision: str = "1" * 40


MISMATCH = SOURCE.replace(NAME, "other-skill")
MISSING = SOURCE.replace("description: Synthetic validation scenario.\n", "")
CASES = (
    Case("valid"),
    Case("missing-description", MISSING, "missing_description"),
    Case("invalid-revision", SOURCE, "invalid_source_revision", "BAD"),
    Case("name-mismatch", MISMATCH, "name_mismatch"),
    Case("corrected", MISMATCH.replace("other-skill", NAME), revision="2" * 40),
)


def _save(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _snapshot(package: Path) -> dict[str, str]:
    if package.is_symlink() or not package.is_dir():
        return {".": "missing or replaced"}
    return {item.name: _entry(item) for item in package.iterdir()}


def _entry(item: Path) -> str:
    if item.is_symlink() or not item.is_file():
        return "unexpected entry"
    return hashlib.sha256(item.read_bytes()).hexdigest()


def _candidate_matches(case: Case, result: SkillPackageValidation) -> bool:
    if case.finding == "invalid_source_revision":
        return result.candidate is None
    candidate = result.candidate
    return (
        candidate is not None
        and candidate.package_id == NAME
        and candidate.source_revision == case.revision
        and candidate.content_sha256 == candidate_content_sha256(result.files)
    )


def _unique_members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate validation result member")
    return fields


def _checks(case: Case, output: bytes) -> dict[str, bool]:
    try:
        payload = json.loads(output.decode("utf-8"), object_pairs_hook=_unique_members)
        SchemaRegistry().validate("skill-package-validation.v1", payload)
        result = SkillPackageValidation.model_validate_json(output)
    except (ContractError, ValueError):
        return {"schema": False}
    return {
        "schema": True,
        "status": result.status == ("blocked" if case.finding else "pass"),
        "findings": [item.code for item in result.findings] == ([case.finding] if case.finding else []),
        "read_only": result.mutation_performed is False,
        "manifest": _manifest_matches(case, result),
        "candidate": _candidate_matches(case, result),
    }


def _manifest_matches(case: Case, result: SkillPackageValidation) -> bool:
    data = case.source.encode()
    return [(item.path, item.sha256, item.size_bytes) for item in result.files] == [
        ("SKILL.md", hashlib.sha256(data).hexdigest(), len(data))
    ]


def _invoke(command: list[str], cwd: Path) -> subprocess.CompletedProcess[bytes]:
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    try:
        return subprocess.run(command, cwd=cwd, env=env, capture_output=True, timeout=30, check=False)
    except subprocess.TimeoutExpired as error:
        return subprocess.CompletedProcess(command, 124, error.stdout or b"", b"CLI timed out")
    except OSError:
        return subprocess.CompletedProcess(command, 1, b"", b"CLI launch failed")


def _run(case: Case, evidence: Path, package: Path) -> dict[str, bool]:
    evidence.mkdir()
    (package / "SKILL.md").write_bytes(case.source.encode())
    before = _snapshot(package)
    command = [sys.executable, "-B", "-m", "skills_sdk.cli.main", "validate", NAME]
    command.extend(["--source-revision", case.revision, "--json", "--robot"])
    process = _invoke(command, package.parent)
    after = _snapshot(package)
    _save(evidence / "input-manifest.json", before)
    _save(evidence / "filesystem-diff.json", {} if before == after else {"before": before, "after": after})
    checks = _record(case, evidence, process)
    checks["unchanged"] = before == after
    _save(evidence / "scenario.json", {"command": command, "expected_finding": case.finding, "checks": checks})
    return checks


def _record(case: Case, evidence: Path, process: subprocess.CompletedProcess[bytes]) -> dict[str, bool]:
    (evidence / "stdout.json").write_bytes(process.stdout)
    _save(evidence / "stderr.json", {"stderr": process.stderr.decode(errors="replace")})
    _save(evidence / "exit-status.json", {"exit": process.returncode})
    checks = _checks(case, process.stdout)
    checks["exit"] = process.returncode == (2 if case.finding else 0)
    checks["quiet"] = not process.stderr
    return checks


def _suite(output: Path) -> int:
    summary = {}
    for case in CASES:
        with TemporaryDirectory() as directory:
            package = Path(directory) / NAME
            package.mkdir()
            checks = _run(case, output / case.name, package)
        summary[case.name] = [key for key, passed in checks.items() if not passed]
    failed = any(summary.values())
    _save(output / "summary.json", {"status": "fail" if failed else "pass", "failed_checks": summary})
    print(output / "summary.json")
    return int(failed)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=["package-validation"])
    parser.add_argument("--output", type=Path, help="New directory for synthetic evidence")
    args = parser.parse_args()
    if args.output is not None:
        args.output.mkdir(mode=0o700)
        return _suite(args.output)
    parent = ROOT / ".tmp"
    parent.mkdir(exist_ok=True)
    return _suite(Path(mkdtemp(prefix="package-validation-", dir=parent)))


if __name__ == "__main__":
    raise SystemExit(main())
