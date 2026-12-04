"""Exercise applicable package policy from a wheel in an isolated directory."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import skills_sdk
from skills_sdk.validation import SkillValidationPolicy, validate_skill_package

REVISION = "1" * 40
REFERENCE = "references/README.md"
SKILL = b"---\nname: quality-fixture\ndescription: Inspect examples.\n---\n# Example\n"
REQUIRED_CASES = (
    (None, "blocked"),
    (b" \n", "blocked"),
    (b"\xef\xbb\xbf \n", "blocked"),
    (b"\xef\xbb\xbf# Routing\n", "pass"),
)
MARKDOWN_CASES = (
    (b"\xff", "blocked"),
    (b" \n", "blocked"),
    (b"# Example\n", "pass"),
)
JSON_MAX_BYTES = 8_388_608
LONG_INTEGER = b"9" * 4301
TAGGED_YAML = (
    b"resource: !Ref Example\n",
    b"---\nfirst: true\n---\nsecond: false\n",
)
YAML_NESTING_CASES = ((10_000, "blocked"), (128, "pass"))


def _check_routes(root: Path, expected: str) -> None:
    """Check installed validation and build agree on the expected policy decision."""
    for route in ("validate", "build"):
        invocation = _quality_command(root, route)
        completed = subprocess.run(invocation, cwd=root.parent, capture_output=True, text=True, check=False)
        _check_route_result(completed, route, expected)


def _quality_command(root: Path, route: str) -> list[str]:
    """Build the installed command with the same required reference as the API."""
    invocation = [sys.executable, "-m", "skills_sdk.cli.main", route, str(root)]
    return [
        *invocation,
        "--source-revision",
        REVISION,
        "--require-file",
        REFERENCE,
        "--check-reference-content",
        "--json",
    ]


def _check_route_result(completed: subprocess.CompletedProcess[str], route: str, expected: str) -> None:
    """Verify exit status and the successful build route's distinct receipt status."""
    assert completed.returncode == (0 if expected == "pass" else 2), completed.stderr
    status = "built" if route == "build" and expected == "pass" else expected
    assert json.loads(completed.stdout)["status"] == status


def _check_package(root: Path, policy: SkillValidationPolicy, expected: str) -> None:
    """Require the same decision through the installed API, validate CLI and build CLI."""
    result = validate_skill_package(root, source_revision=REVISION, policy=policy)
    assert result.status == expected, result.model_dump(mode="json")
    _check_routes(root, expected)


def _check_required_reference(root: Path, policy: SkillValidationPolicy) -> None:
    """Reject absent, blank and BOM-only references, then accept a recovered reference."""
    reference = root / REFERENCE
    for content, expected in REQUIRED_CASES:
        if content is not None:
            reference.write_bytes(content)
        _check_package(root, policy, expected)
        assert (root / "SKILL.md").read_bytes() == SKILL


def _check_reference_content(
    root: Path, policy: SkillValidationPolicy, relative_path: str, cases: tuple[tuple[bytes, str], ...]
) -> None:
    """Exercise each content case and prove validation and build leave its bytes intact."""
    reference = root / "references" / relative_path
    for content, expected in cases:
        reference.write_bytes(content)
        _check_package(root, policy, expected)
        assert reference.read_bytes() == content


def _check_markdown(root: Path, policy: SkillValidationPolicy) -> None:
    """Exercise decoding and nonblank content limits for Markdown references."""
    name = "example.markdown"
    _check_reference_content(root, policy, name, MARKDOWN_CASES)
    (root / "references" / name).unlink()


def _json_cases() -> tuple[tuple[bytes, str], ...]:
    """Provide canonical, malformed, large-integer and exact-size JSON references."""
    return (
        (b'{"score": NaN}', "blocked"),
        (b'{"score": 0}', "pass"),
        (b"[" + LONG_INTEGER + b",]", "blocked"),
        (b"[" + LONG_INTEGER + b"]", "pass"),
        (b"-" + LONG_INTEGER, "pass"),
        (b'"' + b"a" * (JSON_MAX_BYTES - 1) + b'"', "blocked"),
        (b'"' + b"a" * (JSON_MAX_BYTES - 2) + b'"', "pass"),
    )


def _check_json(root: Path, policy: SkillValidationPolicy) -> None:
    """Exercise strict JSON syntax and resource boundaries before removing the probe."""
    name = "example.json"
    _check_reference_content(root, policy, name, _json_cases())
    (root / "references" / name).unlink()


def _check_yaml(root: Path, policy: SkillValidationPolicy) -> None:
    """Accept tags and streams, reject excessive nesting, and recover."""
    name = "example.yaml"
    accepted = tuple((content, "pass") for content in TAGGED_YAML)
    _check_reference_content(root, policy, name, accepted)
    nesting = tuple((b"[" * depth + b"0" + b"]" * depth, expected) for depth, expected in YAML_NESTING_CASES)
    _check_reference_content(root, policy, name, nesting)


def _write_skill_fixture(root: Path) -> None:
    """Create the skill and a references directory with no README yet."""
    root.mkdir()
    (root / "SKILL.md").write_bytes(SKILL)
    (root / "references").mkdir()


def main() -> int:
    """Run the package policy smoke tests through an installed wheel."""
    assert "site-packages" in str(Path(skills_sdk.__file__).resolve())
    with TemporaryDirectory(prefix="sdk-package-quality-") as directory:
        root = Path(directory).resolve() / "quality-fixture"
        _write_skill_fixture(root)
        policy = SkillValidationPolicy(required_files=(REFERENCE,), check_reference_content=True)
        _check_required_reference(root, policy)
        _check_markdown(root, policy)
        _check_json(root, policy)
        _check_yaml(root, policy)
        assert (root / "SKILL.md").read_bytes() == SKILL
    print("installed package-quality API and CLI: pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
