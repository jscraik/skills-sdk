"""Translate one host-neutral invocation field into the Claude and Codex settings.

A skill declares `metadata.invocation: explicit` (or `implicit`, the default) in its
`SKILL.md`. This host-layer module reads that one field, returns the two host settings it
implies, reports where the files disagree, and, only when asked, writes them. Reading never
writes. The portable core knows nothing of either host's setting.
"""

from __future__ import annotations

import os
import re
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import yaml

from skills_sdk.validation.skill_ir import read_frontmatter

FIELD: Final = "invocation"
MODES: Final = ("implicit", "explicit")
CLAUDE_KEY: Final = "disable-model-invocation"
CODEX_KEY: Final = "allow_implicit_invocation"
SKILL_FILE: Final = "SKILL.md"
CODEX_FILE: Final = "agents/openai.yaml"
_READ_ERRORS: Final = (OSError, ValueError, yaml.YAMLError)
_CLAUDE_LINE: Final = re.compile(rf"^{re.escape(CLAUDE_KEY)}\s*:")


class InvocationError(ValueError):
    """A typed, located reason the invocation settings cannot be read or written."""

    def __init__(self, code: str, path: str) -> None:
        super().__init__(f"{code}: {path}")
        self.code = code
        self.path = path


@dataclass(frozen=True, slots=True)
class HostSettings:
    """The two host settings one invocation mode implies."""

    claude_disable_model_invocation: bool
    codex_allow_implicit_invocation: bool


@dataclass(frozen=True, slots=True)
class InvocationFinding:
    """One located disagreement or malformed input."""

    code: str
    path: str


@dataclass(frozen=True, slots=True)
class PreparationResult:
    """The files a preparation changed, or would change when it was a preview."""

    mode: str
    changed: tuple[str, ...]
    applied: bool


def settings_for(mode: str) -> HostSettings:
    """Return the host settings for `implicit` or `explicit`."""
    if mode not in MODES:
        raise InvocationError("invocation_field_invalid", SKILL_FILE)
    explicit = mode == "explicit"
    return HostSettings(claude_disable_model_invocation=explicit, codex_allow_implicit_invocation=not explicit)


def _frontmatter(skill: Path) -> dict[str, object]:
    try:
        loaded, _, closed = read_frontmatter((skill / SKILL_FILE).read_text(encoding="utf-8"))
    except _READ_ERRORS as error:
        raise InvocationError("skill_frontmatter_invalid", SKILL_FILE) from error
    if not closed:
        raise InvocationError("skill_frontmatter_invalid", SKILL_FILE)
    return loaded


def declared_mode(skill: Path) -> str:
    """Return the declared mode; a skill without the field is implicit."""
    metadata = _frontmatter(skill).get("metadata", {})
    mode = metadata.get(FIELD, "implicit") if isinstance(metadata, dict) else None
    if mode not in MODES:
        raise InvocationError("invocation_field_invalid", SKILL_FILE)
    return str(mode)


def translate_invocation(skill: Path) -> HostSettings:
    """Skill folder in, the two host settings out; reads only."""
    return settings_for(declared_mode(skill))


def _claude_setting(skill: Path) -> bool:
    value = _frontmatter(skill).get(CLAUDE_KEY, False)
    if not isinstance(value, bool):
        raise InvocationError("invocation_claude_invalid", SKILL_FILE)
    return value


def _load_codex(path: Path) -> object:
    """Parse the settings file; an empty or comment-only file is the default mapping."""
    try:
        text = path.read_text(encoding="utf-8")
        return {} if yaml.compose(text, Loader=yaml.SafeLoader) is None else yaml.safe_load(text)
    except _READ_ERRORS as error:
        raise InvocationError("invocation_settings_invalid", CODEX_FILE) from error


def _codex_document(skill: Path) -> dict[str, object]:
    """Return the settings mapping; any other root, or a policy that is not a mapping, is malformed."""
    path = skill / CODEX_FILE
    loaded = _load_codex(path) if path.is_file() else {}
    if not isinstance(loaded, dict) or not isinstance(loaded.get("policy", {}), dict):
        raise InvocationError("invocation_settings_invalid", CODEX_FILE)
    return loaded


def _codex_setting(skill: Path) -> bool:
    policy = _codex_document(skill).get("policy", {})
    allowed = policy.get(CODEX_KEY, True) if isinstance(policy, dict) else True
    if not isinstance(allowed, bool):
        raise InvocationError("invocation_settings_invalid", CODEX_FILE)
    return allowed


def read_host_settings(skill: Path) -> HostSettings:
    """Return what the two host files say today; a missing setting is that host's default."""
    return HostSettings(_claude_setting(skill), _codex_setting(skill))


def _disagreements(expected: HostSettings, actual: HostSettings) -> list[InvocationFinding]:
    findings: list[InvocationFinding] = []
    if actual.claude_disable_model_invocation != expected.claude_disable_model_invocation:
        findings.append(InvocationFinding("invocation_claude_disagrees", SKILL_FILE))
    if actual.codex_allow_implicit_invocation != expected.codex_allow_implicit_invocation:
        findings.append(InvocationFinding("invocation_codex_disagrees", CODEX_FILE))
    return findings


def invocation_findings(skill: Path) -> list[InvocationFinding]:
    """Compare each host setting with the single field; malformed input is a finding, not a traceback."""
    try:
        return _disagreements(translate_invocation(skill), read_host_settings(skill))
    except InvocationError as error:
        return [InvocationFinding(error.code, error.path)]


def _raw(path: Path) -> str:
    """Read without newline translation, so a CRLF file keeps its line endings."""
    return path.read_bytes().decode("utf-8")


def _frontmatter_span(lines: list[str]) -> int:
    """Return the index of the closing delimiter of the frontmatter block."""
    return next(index for index, line in enumerate(lines[1:], start=1) if line.strip() == "---")


def _claude_text(skill: Path, explicit: bool) -> str:
    """Return SKILL.md with the Claude key set (explicit) or absent (implicit), leaving the rest as it was."""
    lines = _raw(skill / SKILL_FILE).splitlines(keepends=True)
    closing = _frontmatter_span(lines)
    kept = [line for line in lines[1:closing] if not _CLAUDE_LINE.match(line)]
    newline = "\r\n" if lines[0].endswith("\r\n") else "\n"
    added = [f"{CLAUDE_KEY}: true{newline}"] if explicit else []
    return "".join([lines[0], *kept, *added, *lines[closing:]])


def _codex_text(skill: Path, allowed: bool) -> str | None:
    """Return agents/openai.yaml with the policy key set, other fields kept; None when nothing needs writing."""
    document = _codex_document(skill)
    policy = document.setdefault("policy", {})
    if not isinstance(policy, dict):
        raise InvocationError("invocation_settings_invalid", CODEX_FILE)
    if allowed and policy.get(CODEX_KEY, True) is True:
        return None
    policy[CODEX_KEY] = allowed
    return yaml.safe_dump(document, sort_keys=False, allow_unicode=True)


def _planned(skill: Path, settings: HostSettings) -> dict[str, str]:
    """Compute every new file text before any write, so a refusal leaves the skill untouched."""
    planned: dict[str, str] = {}
    claude = _claude_text(skill, settings.claude_disable_model_invocation)
    if claude != _raw(skill / SKILL_FILE):
        planned[SKILL_FILE] = claude
    codex = _codex_text(skill, settings.codex_allow_implicit_invocation)
    if codex is not None and codex != _current_codex_text(skill):
        planned[CODEX_FILE] = codex
    return planned


def _current_codex_text(skill: Path) -> str | None:
    path = skill / CODEX_FILE
    return _raw(path) if path.is_file() else None


def _refuse_links(skill: Path) -> None:
    for name in (SKILL_FILE, "agents", CODEX_FILE):
        if (skill / name).is_symlink():
            raise InvocationError("invocation_path_unsafe", name)


def _write(path: Path, text: str) -> None:
    """Replace one file through a sibling temporary file, so a failure never leaves a half-written file."""
    path.parent.mkdir(exist_ok=True)
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    replaced = False
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.chmod(name, mode)
        os.replace(name, path)
        replaced = True
    finally:
        if not replaced:
            Path(name).unlink(missing_ok=True)


def _verified(skill: Path, planned: dict[str, str], settings: HostSettings) -> None:
    """Re-read the planned SKILL.md text so a frontmatter shape the edit cannot handle is refused, not written."""
    if SKILL_FILE not in planned:
        return
    with tempfile.TemporaryDirectory() as scratch:
        probe = Path(scratch)
        (probe / SKILL_FILE).write_text(planned[SKILL_FILE], encoding="utf-8")
        if _claude_setting(probe) != settings.claude_disable_model_invocation:
            raise InvocationError("skill_frontmatter_invalid", SKILL_FILE)


def prepare_invocation(skill: Path, *, apply: bool = False) -> PreparationResult:
    """Write the two host settings the field implies; without `apply`, only report what would change.

    This is the only writing route. `validate_skill_package` and `build_skill_package` never call it.
    """
    _refuse_links(skill)
    settings = translate_invocation(skill)
    read_host_settings(skill)
    planned = _planned(skill, settings)
    _verified(skill, planned, settings)
    if apply:
        for name, text in planned.items():
            _write(skill / name, text)
    return PreparationResult(declared_mode(skill), tuple(sorted(planned)), apply)
