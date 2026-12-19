"""Translate one host-neutral invocation field into the Claude and Codex settings.

A skill declares `metadata.invocation: explicit` (or `implicit`, the default) in its
`SKILL.md`. This host-layer module reads that one field, returns the two host settings it
implies, reports where the files disagree, and, only when asked, writes them. Reading never
writes. The portable core knows nothing of either host's setting.
"""

from __future__ import annotations

import os
import re
import uuid
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import yaml

from skills_sdk.validation.safe_yaml import _ClosedLoader
from skills_sdk.validation.skill_ir import read_frontmatter

FIELD: Final = "invocation"
MODES: Final = ("implicit", "explicit")
CLAUDE_KEY: Final = "disable-model-invocation"
CODEX_KEY: Final = "allow_implicit_invocation"
SKILL_FILE: Final = "SKILL.md"
CODEX_FILE: Final = "agents/openai.yaml"
_READ_ERRORS: Final = (OSError, ValueError, yaml.YAMLError)
_CLAUDE_LINE: Final = re.compile(rf"^([\"']?){re.escape(CLAUDE_KEY)}\1\s*:")
_DIRECTORY: Final = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class InvocationError(ValueError):
    """A typed, located reason the invocation settings cannot be read or written."""

    def __init__(self, code: str, path: str, written: tuple[str, ...] = ()) -> None:
        super().__init__(f"{code}: {path}")
        self.code = code
        self.path = path
        self.written = written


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


def _skill_text(skill: Path) -> str:
    try:
        return _raw(skill / SKILL_FILE)
    except _READ_ERRORS as error:
        raise InvocationError("skill_frontmatter_invalid", SKILL_FILE) from error


def _frontmatter(text: str) -> dict[str, object]:
    try:
        loaded, _, closed = read_frontmatter(text)
    except _READ_ERRORS as error:
        raise InvocationError("skill_frontmatter_invalid", SKILL_FILE) from error
    if not closed:
        raise InvocationError("skill_frontmatter_invalid", SKILL_FILE)
    return loaded


def declared_mode(skill: Path) -> str:
    """Return the declared mode; a skill without the field is implicit."""
    return _declared_mode(_frontmatter(_skill_text(skill)))


def _declared_mode(frontmatter: dict[str, object]) -> str:
    metadata = frontmatter.get("metadata", {})
    mode = metadata.get(FIELD, "implicit") if isinstance(metadata, dict) else None
    if mode not in MODES:
        raise InvocationError("invocation_field_invalid", SKILL_FILE)
    return str(mode)


def translate_invocation(skill: Path) -> HostSettings:
    """Skill folder in, the two host settings out; reads only."""
    return settings_for(declared_mode(skill))


def _claude_setting(frontmatter: dict[str, object]) -> bool:
    value = frontmatter.get(CLAUDE_KEY, False)
    if not isinstance(value, bool):
        raise InvocationError("invocation_claude_invalid", SKILL_FILE)
    return value


def _load_codex(text: str | None) -> object:
    """Parse settings; missing, empty and comment-only files use the default mapping."""
    if text is None:
        return {}
    try:
        loader = _ClosedLoader(text)
        try:
            node = loader.get_single_node()
            return {} if node is None else loader.construct_document(node)
        finally:
            loader.dispose()
    except _READ_ERRORS as error:
        raise InvocationError("invocation_settings_invalid", CODEX_FILE) from error


def _codex_document(text: str | None) -> dict[str, object]:
    """Return the settings mapping; any other root, or a policy that is not a mapping, is malformed."""
    loaded = _load_codex(text)
    if not isinstance(loaded, dict) or not isinstance(loaded.get("policy", {}), dict):
        raise InvocationError("invocation_settings_invalid", CODEX_FILE)
    return loaded


def _codex_setting(document: dict[str, object]) -> bool:
    policy = document.get("policy", {})
    allowed = policy.get(CODEX_KEY, True) if isinstance(policy, dict) else True
    if not isinstance(allowed, bool):
        raise InvocationError("invocation_settings_invalid", CODEX_FILE)
    return allowed


def read_host_settings(skill: Path) -> HostSettings:
    """Return what the two host files say today; a missing setting is that host's default."""
    claude = _claude_setting(_frontmatter(_skill_text(skill)))
    codex = _codex_setting(_codex_document(_current_codex_text(skill)))
    return HostSettings(claude, codex)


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


def _without_claude_entry(block: list[str]) -> list[str]:
    """Drop each Claude key entry with the indented continuation lines that belong to it."""
    kept: list[str] = []
    inside = False
    for line in block:
        inside = bool(_CLAUDE_LINE.match(line)) or (inside and line[:1] in {" ", "\t"})
        if not inside:
            kept.append(line)
    return kept


def _claude_text(text: str, explicit: bool) -> str:
    """Return SKILL.md with the Claude key first (explicit) or absent (implicit), leaving the rest as it was.

    The key goes first so it never changes the trailing newline of a block scalar that ended the frontmatter."""
    lines = text.splitlines(keepends=True)
    closing = _frontmatter_span(lines)
    kept = _without_claude_entry(lines[1:closing])
    newline = "\r\n" if lines[0].endswith("\r\n") else "\n"
    added = [f"{CLAUDE_KEY}: true{newline}"] if explicit else []
    return "".join([lines[0], *added, *kept, *lines[closing:]])


def _expected_frontmatter(frontmatter: dict[str, object], explicit: bool) -> dict[str, object]:
    others = {key: value for key, value in frontmatter.items() if key != CLAUDE_KEY}
    return {**others, CLAUDE_KEY: True} if explicit else others


def _verified(frontmatter: dict[str, object], text: str, explicit: bool) -> None:
    """Refuse a frontmatter shape the edit cannot handle: only the Claude key may differ after the edit."""
    try:
        after, _, closed = read_frontmatter(text)
    except _READ_ERRORS as error:
        raise InvocationError("skill_frontmatter_unsupported", SKILL_FILE) from error
    if not closed or after != _expected_frontmatter(frontmatter, explicit):
        raise InvocationError("skill_frontmatter_unsupported", SKILL_FILE)


def _codex_text(document: dict[str, object], allowed: bool) -> str | None:
    """Return agents/openai.yaml with the policy key set, other fields kept; None when nothing needs writing."""
    policy = document.get("policy", {})
    if not isinstance(policy, dict):
        raise InvocationError("invocation_settings_invalid", CODEX_FILE)
    if allowed and policy.get(CODEX_KEY, True) is True:
        return None
    document["policy"] = {**policy, CODEX_KEY: allowed}
    return yaml.safe_dump(document, sort_keys=False, allow_unicode=True)


def _current_codex_text(skill: Path) -> str | None:
    path = skill / CODEX_FILE
    if not path.exists() and not path.is_symlink():
        return None
    try:
        return _raw(path) if path.is_file() else _wrong_kind()
    except _READ_ERRORS as error:
        raise InvocationError("invocation_settings_invalid", CODEX_FILE) from error


def _wrong_kind() -> str:
    raise ValueError("settings path is not a regular file")


type _Plan = dict[str, tuple[str | None, str]]


def _planned(skill: Path, old: str, frontmatter: dict[str, object], settings: HostSettings) -> _Plan:
    """Compute every new file text with the text it was computed from, before any write."""
    _claude_setting(frontmatter)
    current = _current_codex_text(skill)
    document = _codex_document(current)
    _codex_setting(document)
    planned: _Plan = {}
    claude = _claude_text(old, settings.claude_disable_model_invocation)
    _verified(frontmatter, claude, settings.claude_disable_model_invocation)
    if claude != old:
        planned[SKILL_FILE] = (old, claude)
    codex = _codex_text(document, settings.codex_allow_implicit_invocation)
    if codex is not None and codex != current:
        planned[CODEX_FILE] = (current, codex)
    return planned


def _refuse_unsafe_paths(skill: Path) -> None:
    """Block before planning on links and on a settings path that is not the expected kind."""
    agents = skill / "agents"
    for path, is_kind in (
        (skill / SKILL_FILE, Path.is_file),
        (agents, Path.is_dir),
        (skill / CODEX_FILE, Path.is_file),
    ):
        if path.is_symlink() or (path.exists() and not is_kind(path)):
            raise InvocationError("invocation_path_unsafe", path.relative_to(skill).as_posix())


def _read_at(directory: int, name: str) -> bytes | None:
    """Read one file relative to an already-open directory, never following a link."""
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
    except FileNotFoundError:
        return None
    with os.fdopen(descriptor, "rb") as handle:
        return handle.read()


def _stage(directory: int, name: str, text: str, mode: int) -> str:
    """Write the new content to a fresh sibling file and return its name."""
    temporary = f".{name}.{uuid.uuid4().hex}"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=directory)
    staged = False
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(text.encode("utf-8"))
            os.fchmod(handle.fileno(), mode)
        staged = True
    finally:
        if not staged:
            os.unlink(temporary, dir_fd=directory)
    return temporary


def _publish(directory: int, name: str, expected: str | None, text: str) -> None:
    """Replace one file inside an open directory, refusing when it changed since it was planned."""
    if _read_at(directory, name) != (None if expected is None else expected.encode("utf-8")):
        raise InvocationError("invocation_source_changed", name)
    mode = 0o644 if expected is None else os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode & 0o7777
    temporary = _stage(directory, name, text, mode)
    try:
        os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
    except OSError:
        os.unlink(temporary, dir_fd=directory)
        raise


def _directory_for(skill_fd: int, name: str) -> tuple[int, str]:
    """Return the open directory holding `name` and its leaf; the agents directory is created only on demand."""
    if "/" not in name:
        return skill_fd, name
    folder, leaf = name.split("/")
    with suppress(FileExistsError):
        os.mkdir(folder, 0o755, dir_fd=skill_fd)
    return os.open(folder, _DIRECTORY, dir_fd=skill_fd), leaf


def _publish_named(skill_fd: int, name: str, expected: str | None, text: str) -> None:
    directory, leaf = _directory_for(skill_fd, name)
    try:
        _publish(directory, leaf, expected, text)
    finally:
        if directory != skill_fd:
            os.close(directory)


def _write_error(error: OSError | InvocationError, name: str, written: list[str]) -> InvocationError:
    """Name the failing file and, when another file was already replaced, say so."""
    code = error.code if isinstance(error, InvocationError) else "invocation_write_failed"
    path = SKILL_FILE if isinstance(error, InvocationError) and error.path == SKILL_FILE else name
    return InvocationError("invocation_write_partial" if written else code, path, tuple(written))


def _recheck_declaration(skill_fd: int, snapshot: str) -> None:
    """Refuse to write any host file when SKILL.md no longer matches the text the plan was computed from."""
    if _read_at(skill_fd, SKILL_FILE) != snapshot.encode("utf-8"):
        raise InvocationError("invocation_source_changed", SKILL_FILE)


def _publish_all(skill_fd: int, planned: _Plan, snapshot: str) -> None:
    """Write the Codex file first, then SKILL.md, so a refusal on the first leaves SKILL.md untouched."""
    written: list[str] = []
    for name in (CODEX_FILE, SKILL_FILE):
        if name not in planned:
            continue
        try:
            _recheck_declaration(skill_fd, snapshot)
            _publish_named(skill_fd, name, *planned[name])
        except (OSError, InvocationError) as error:
            raise _write_error(error, name, written) from error
        written.append(name)


def _apply(skill: Path, planned: _Plan, snapshot: str) -> None:
    """Open the skill directory once and publish every planned file through it."""
    try:
        skill_fd = os.open(skill, _DIRECTORY)
    except OSError as error:
        raise InvocationError("invocation_write_failed", SKILL_FILE) from error
    try:
        _publish_all(skill_fd, planned, snapshot)
    finally:
        os.close(skill_fd)


def prepare_invocation(skill: Path, *, apply: bool = False) -> PreparationResult:
    """Write the two host settings the field implies; without `apply`, only report what would change.

    This is the only writing route. `validate_skill_package` and `build_skill_package` never call it.
    A write is refused when a file changed after it was planned, and a failure after the first file is
    reported as `invocation_write_partial` with the files already written.
    """
    _refuse_unsafe_paths(skill)
    old = _skill_text(skill)
    frontmatter = _frontmatter(old)
    mode = _declared_mode(frontmatter)
    planned = _planned(skill, old, frontmatter, settings_for(mode))
    if apply:
        _apply(skill, planned, old)
    return PreparationResult(mode, tuple(sorted(planned)), apply)
