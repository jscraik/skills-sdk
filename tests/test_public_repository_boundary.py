"""Cover public repository surfaces, portable prose and the release boundary."""

from __future__ import annotations

import subprocess
from pathlib import Path

from scripts.check_repository_standards import _portable_text_findings

REPO_ROOT = Path(__file__).resolve().parents[1]
BANNED_PATH_PARTS = {".agents", ".codex", ".harness", "packages"}
BANNED_TEXT = (
    "/" + "Users" + "/",
    "BEGIN " + "OPENSSH PRIVATE KEY",
    "BEGIN " + "PRIVATE KEY",
    "tessl" + "_api_key",
)

PUBLIC_SURFACES = (
    "CHANGELOG.md",
    "SUPPORT.md",
    "docs/api.md",
    "docs/cli.md",
    "docs/compatibility.md",
    "docs/agent-entrypoint.md",
    "examples/inventory_contract.py",
)


def _source_files() -> list[Path]:
    result = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return [REPO_ROOT / value for value in result.stdout.splitlines() if value]


def test_seed_has_no_private_package_or_runtime_roots() -> None:
    offending = [
        path.relative_to(REPO_ROOT).as_posix()
        for path in _source_files()
        if BANNED_PATH_PARTS.intersection(path.relative_to(REPO_ROOT).parts)
    ]
    assert offending == []


def test_public_repository_surfaces_are_present_and_linked() -> None:
    missing = [path for path in PUBLIC_SURFACES if not (REPO_ROOT / path).is_file()]
    assert missing == []

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    for path in PUBLIC_SURFACES:
        assert f"{path}]" in readme or f"{path})" in readme


def test_public_docs_preserve_portable_and_no_waiver_boundaries() -> None:
    docs = "\n".join((REPO_ROOT / path).read_text(encoding="utf-8") for path in PUBLIC_SURFACES)
    assert "portable" in docs.casefold()
    assert "waiver" in docs.casefold()
    assert "provider" in docs.casefold()


def test_public_docs_distinguish_wire_shapes_from_semantic_registry_checks() -> None:
    api = (REPO_ROOT / "docs/api.md").read_text(encoding="utf-8")
    api_compact = " ".join(api.split())
    assert 'exclude={"schema_version"}' in api
    assert "model-level semantic invariants" in api
    assert "PackageInventoryRecord.model_validate(payload)" in api
    assert "family-specific contracts such as" in api
    assert "`package-identity.v1` and inventory schemas receive structural validation only" in api_compact
    assert (
        "packaged candidate, skill-identity, plugin-identity, source, owner, "
        "normalized-package, and legacy `intake-decision.v1` schemas are not registered with"
    ) in api_compact


def test_compatibility_docs_explain_wire_shape_scope() -> None:
    compatibility = (REPO_ROOT / "docs/compatibility.md").read_text(encoding="utf-8")
    assert (
        "`package-identity.v1`, `package-source.v1`, and\n`package-owner.v1` JSON schemas intentionally accept"
    ) in compatibility
    assert "bare wire shape" in compatibility
    assert "`receipt-base.v1` requires `schema_version`" in compatibility


def test_seed_has_no_machine_paths_keys_or_provider_secrets() -> None:
    offending: list[str] = []
    for path in _source_files():
        try:
            text = path.read_text(encoding="utf-8")
        except (FileNotFoundError, UnicodeDecodeError):
            continue
        if any(marker.casefold() in text.casefold() for marker in BANNED_TEXT):
            offending.append(path.relative_to(REPO_ROOT).as_posix())
    assert offending == []


def test_portable_text_rejects_checkout_and_temp_paths(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "paths.md").write_text(
        "Checkout: /" + "workspace/skills-sdk/source.py\nTemp: /" + "tmp/skills-sdk/result.json\n",
        encoding="utf-8",
    )

    findings = _portable_text_findings(tmp_path)

    assert [(finding.code, finding.line) for finding in findings] == [("machine-path", 1), ("machine-path", 2)]


def test_portable_text_includes_github_metadata(tmp_path: Path) -> None:
    workflow = tmp_path / ".github" / "workflows" / "fixture.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text("evidence: /" + "workspace/sdk/result.json\n", encoding="utf-8")

    findings = _portable_text_findings(tmp_path)

    assert [(finding.code, finding.path) for finding in findings] == [("machine-path", ".github/workflows/fixture.yml")]


def test_portable_text_includes_examples_and_support(tmp_path: Path) -> None:
    example = tmp_path / "examples" / "reader.py"
    example.parent.mkdir()
    example.write_text('PATH = "/' + 'workspace/sdk/example"\n', encoding="utf-8")
    (tmp_path / "SUPPORT.md").write_text("See /" + "workspace/sdk/support\n", encoding="utf-8")

    findings = _portable_text_findings(tmp_path)

    assert [(finding.code, finding.path) for finding in findings] == [
        ("machine-path", "SUPPORT.md"),
        ("machine-path", "examples/reader.py"),
    ]


def test_portable_text_rejects_vale_control_comments(tmp_path: Path) -> None:
    source = tmp_path / "docs" / "fixture.md"
    source.parent.mkdir()
    source.write_text("<!-- " + "vale off -->\nUnchecked claim.\n", encoding="utf-8")

    findings = _portable_text_findings(tmp_path)

    assert [(finding.code, finding.line) for finding in findings] == [("suppression", 1)]


def test_portable_text_rejects_unfrozen_documented_uv_command(tmp_path: Path) -> None:
    source = tmp_path / "docs" / "fixture.md"
    source.parent.mkdir()
    source.write_text("Run `uv " + "run pytest`.\n", encoding="utf-8")

    findings = _portable_text_findings(tmp_path)

    assert [(finding.code, finding.line) for finding in findings] == [("unfrozen-command", 1)]


def test_shared_sync_requires_managed_tools_and_images(tmp_path: Path) -> None:
    source = tmp_path / "CODESTYLE.md"
    sync = "uv sync --locked --extra images"
    source.write_text(
        f"mise exec -- {sync}\n{sync}\nmise exec -- uv sync --locked\nmise exec -- {sync}x\n", encoding="utf-8"
    )
    assert [(finding.code, finding.line) for finding in _portable_text_findings(tmp_path)] == [
        ("unmanaged-command", 2),
        ("unfrozen-command", 3),
        ("unfrozen-command", 4),
    ]


def test_portable_text_rejects_uv_command_outside_managed_mise(tmp_path: Path) -> None:
    source = tmp_path / "docs" / "fixture.md"
    source.parent.mkdir()
    source.write_text("Run `uv " + "run --frozen pytest`.\n", encoding="utf-8")

    findings = _portable_text_findings(tmp_path)

    assert [(finding.code, finding.line) for finding in findings] == [("unmanaged-command", 1)]
