#!/usr/bin/env python3
"""Validate portable source, documentation, and repository standards."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterable, Sequence
from functools import partial
from html.parser import HTMLParser
from itertools import pairwise
from pathlib import Path
from unicodedata import category
from urllib.parse import unquote

from markdown_it import MarkdownIt
from markdown_it.rules_inline import StateInline, backtick, html_inline
from markdown_it.token import Token
from markdown_it.utils import EnvType

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.repository_config_standards import _config_findings
from scripts.repository_python_standards import Finding, _iter_files, _python_findings, _relative

INSTRUCTION_FILENAME = "AGENTS.md"
INSTRUCTION_SCOPES = ("docs", "scripts", "src/skills_sdk")
ROOT_ROUTES = (
    "ALGORITHM.md",
    "ARCHITECTURE.md",
    "CODESTYLE.md",
    "CONTRIBUTING.md",
    "GLOSSARY.md",
    "LICENSE",
    "README.md",
    "SECURITY.md",
    ".gitignore",
    "https://github.com/jscraik/.github/blob/main/CODE_OF_CONDUCT.md",
)
PYTHON_ROOTS = ("src", "scripts", "tests", "examples", ".github/scripts")
TEXT_ROOTS = ("src", "scripts", "tests", "examples", "docs", ".github")
PORTABLE_TEXT_FILES = (
    "AGENTS.md",
    "ARCHITECTURE.md",
    "CHANGELOG.md",
    "CODESTYLE.md",
    "CONTRIBUTING.md",
    "README.md",
    "SECURITY.md",
    "SUPPORT.md",
    "GLOSSARY.md",
    "pyproject.toml",
    ".mise.toml",
)
MACHINE_PATH_PATTERNS = (
    re.compile("/" + r"Users/[^/\s]+/"),
    re.compile("/" + r"home/[^/\s]+/"),
    re.compile(r"(?<![\w.])/" + r"(?:private|tmp|workspace|var/folders)(?:/[^/\s]+)+"),
    re.compile(r"[A-Za-z]:\\" + r"Users\\[^\\\s]+\\"),
)
MARKDOWN_FENCE_RE = re.compile(r"^[ \t]*(?P<fence>`{3,}|~{3,})[^\n]*$")


PROSE_SUFFIXES = (".md", ".mdx", ".adoc", ".rst")
INLINE_LINK_RE = re.compile(r"!?\[[^]]*]\(([^)]+)\)")
REFERENCE_LINK_RE = re.compile(r"!?\[(?P<text>[^]]*)]\[(?P<label>[^]]*)]")
SHORTCUT_REFERENCE_RE = re.compile(r"(?<![!\]])\[(?P<label>[^]\n]+)](?![([])")
REFERENCE_DEFINITION_RE = re.compile(r"^\s*\[(?P<label>[^]]+)]\s*:\s*(?P<destination>\S+)")


def _portable_text_findings(root: Path) -> list[Finding]:
    suffixes = (*PROSE_SUFFIXES, ".py", ".toml", ".yaml", ".yml", ".json")
    paths = set(_iter_files(root, TEXT_ROOTS, suffixes))
    paths.update(root / name for name in PORTABLE_TEXT_FILES if (root / name).is_file())
    return [finding for path in sorted(paths) for finding in _text_file_findings(root, path)]


def _text_file_findings(root: Path, path: Path) -> Iterable[Finding]:
    relative = _relative(root, path)
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if any(pattern.search(line) for pattern in MACHINE_PATH_PATTERNS):
            yield Finding(relative, line_number, "machine-path", "machine-specific path")
        if path.suffix in PROSE_SUFFIXES:
            yield from _prose_line_findings(relative, line_number, line)


def _prose_line_findings(relative: str, number: int, line: str) -> Iterable[Finding]:
    if re.search(r"<!--\s*vale\b", line, re.IGNORECASE):
        yield Finding(relative, number, "suppression", "Vale control comments are forbidden")
    if _unfrozen_uv(line):
        yield Finding(relative, number, "unfrozen-command", "use frozen uv commands or the locked images sync")
    if _unmanaged_uv(line):
        yield Finding(
            relative,
            number,
            "unmanaged-command",
            "documented uv commands must use the repository-pinned mise environment",
        )


SYNC_OPTIONS = r"(?:--frozen|--locked --extra images)(?=\s|`|$)"


def _unfrozen_uv(line: str) -> bool:
    return bool(re.search(rf"uv run (?!--frozen )|uv sync\b(?! {SYNC_OPTIONS})", line))


def _unmanaged_uv(line: str) -> bool:
    return bool(re.search(rf"(?<!mise exec -- )uv (?:run --frozen |sync {SYNC_OPTIONS})", line))


def _instruction_routes(path: Path) -> set[str]:
    tokens = MarkdownIt().parse(path.read_text(encoding="utf-8"))
    return {
        str(child.attrGet("href")).partition("#")[0].removeprefix("./")
        for token in tokens
        for child in (token.children or ())
        if child.type == "link_open"
    }


def _instruction_findings(root: Path) -> Iterable[Finding]:
    yield from _required_routes(root, INSTRUCTION_FILENAME, ROOT_ROUTES)
    for scope in INSTRUCTION_SCOPES:
        parent = os.path.relpath(INSTRUCTION_FILENAME, scope).replace(os.sep, "/")
        yield from _required_routes(root, f"{scope}/{INSTRUCTION_FILENAME}", (parent,))


def _required_routes(root: Path, relative: str, required: tuple[str, ...]) -> Iterable[Finding]:
    path = root / relative
    if not _local_file(root.resolve(), path) or path.is_symlink():
        yield Finding(relative, 1, "missing-instructions", "expected a repository instruction file")
        return
    routes = _instruction_routes(path)
    for destination in required:
        if destination not in routes:
            yield Finding(relative, 1, "missing-route", f"link to {destination}")


def _local_file(repository_root: Path, path: Path) -> bool:
    return path.is_file() and path.resolve().is_relative_to(repository_root)


def _local_link_findings(root: Path) -> list[Finding]:
    paths = set(_iter_files(root, ("docs",), (".md",)))
    paths.update(_root_markdown_files(root))
    repository_root = root.resolve()
    paths.update(_instruction_paths(root, repository_root))
    return [finding for path in sorted(paths) for finding in _markdown_file_findings(root, repository_root, path)]


def _instruction_paths(root: Path, repository_root: Path) -> Iterable[Path]:
    candidates: Iterable[Path]
    if (root / ".git").exists():
        candidates = _git_paths(root, "--cached", "--", f":(glob)**/{INSTRUCTION_FILENAME}")
    else:
        candidates = root.rglob(INSTRUCTION_FILENAME)
    declared = {root / scope / INSTRUCTION_FILENAME for scope in INSTRUCTION_SCOPES}
    return (path for path in declared.union(candidates) if _local_file(repository_root, path))


def _root_markdown_files(root: Path) -> Iterable[Path]:
    return (root / name for name in PORTABLE_TEXT_FILES if name.endswith(".md") and (root / name).is_file())


def _markdown_file_findings(root: Path, repository_root: Path, path: Path) -> Iterable[Finding]:
    source = path.read_text(encoding="utf-8")
    if path.name == INSTRUCTION_FILENAME:
        source = _mask_instruction_examples(source)
    lines = _visible_markdown_lines(source.splitlines())
    definitions = _reference_definitions(lines)
    for number, line in lines:
        if not REFERENCE_DEFINITION_RE.match(line):
            yield from _markdown_line_findings(root, repository_root, path, (number, line), definitions)


def _mask_instruction_examples(source: str) -> str:
    lines = source.splitlines(keepends=True)
    parser = MarkdownIt()
    environment: EnvType = {}
    tokens = parser.parse(source, environment)
    parser.inline.ruler.at("backticks", partial(_capture_inline_literal, backtick))
    parser.inline.ruler.at("html_inline", partial(_capture_inline_literal, html_inline))
    for token in tokens:
        _mask_instruction_block(parser, environment, token, lines)
    return "".join(lines)


def _mask_instruction_block(parser: MarkdownIt, environment: EnvType, token: Token, lines: list[str]) -> None:
    if token.map is None:
        return
    start, end = token.map
    if _literal_block(token):
        lines[start:end] = ["\n"] * (end - start)
    elif token.type == "inline":
        block = "".join(lines[start:end])
        lines[start:end] = _mask_inline_examples(parser, block, environment).splitlines(keepends=True)


def _literal_block(token: Token) -> bool:
    return token.type in {"fence", "code_block"} or (
        token.type == "html_block" and token.content.lstrip().startswith("<!--")
    )


def _mask_inline_examples(parser: MarkdownIt, block: str, environment: EnvType) -> str:
    spans: list[tuple[int, int]] = []
    environment["instruction_literals"] = (block, spans)
    parser.inline.parse(block, parser, environment, [])
    masked = list(block)
    for start, end in spans:
        # Hide delimiters without shifting any line or column positions.
        masked[start:end] = block[start:end].translate(str.maketrans("[]", "xx"))
    return "".join(masked)


def _capture_inline_literal(rule: Callable[[StateInline, bool], bool], state: StateInline, silent: bool) -> bool:
    start, count = state.pos, len(state.tokens)
    matched = rule(state, silent)
    if silent or len(state.tokens) == count:
        return matched
    source, spans = state.env["instruction_literals"]
    if state.src is source and _inline_literal(state.tokens[-1]):
        spans.append((start, state.pos))
    return matched


def _inline_literal(token: Token) -> bool:
    return token.type == "code_inline" or (token.type == "html_inline" and token.content.startswith("<!--"))


def _reference_definitions(lines: Sequence[tuple[int, str]]) -> dict[str, tuple[str, int]]:
    return {
        match.group("label").casefold(): (match.group("destination"), number)
        for number, line in lines
        if (match := REFERENCE_DEFINITION_RE.match(line))
    }


def _markdown_line_findings(
    root: Path,
    repository_root: Path,
    path: Path,
    numbered_line: tuple[int, str],
    definitions: dict[str, tuple[str, int]],
) -> Iterable[Finding]:
    number, line = numbered_line
    for match in INLINE_LINK_RE.finditer(line):
        yield from _link_destination_findings(root, repository_root, path, number, match.group(1))
    yield from _reference_link_findings(root, repository_root, path, numbered_line, definitions)
    for destination, definition_number in _shortcut_destinations(line, definitions):
        yield from _link_destination_findings(root, repository_root, path, definition_number, destination)


def _shortcut_destinations(line: str, definitions: dict[str, tuple[str, int]]) -> Iterable[tuple[str, int]]:
    for match in SHORTCUT_REFERENCE_RE.finditer(line):
        definition = definitions.get(match.group("label").casefold())
        if definition is not None:
            yield definition


def _reference_link_findings(
    root: Path,
    repository_root: Path,
    path: Path,
    numbered_line: tuple[int, str],
    definitions: dict[str, tuple[str, int]],
) -> Iterable[Finding]:
    number, line = numbered_line
    for label in _reference_labels(line):
        definition = definitions.get(label)
        if definition is None:
            yield Finding(_relative(root, path), number, "broken-link", f"missing reference {label!r}")
        else:
            destination, definition_number = definition
            yield from _link_destination_findings(root, repository_root, path, definition_number, destination)


def _reference_labels(line: str) -> Iterable[str]:
    for match in REFERENCE_LINK_RE.finditer(line):
        yield (match.group("label") or match.group("text")).casefold()


def _visible_markdown_lines(lines: Sequence[str]) -> list[tuple[int, str]]:
    visible: list[tuple[int, str]] = []
    fence = ""
    for line_number, line in enumerate(lines, start=1):
        if fence:
            fence = _remaining_fence(line, fence)
            continue
        opening = MARKDOWN_FENCE_RE.fullmatch(line)
        if opening is not None:
            fence = opening.group("fence")
        elif not line.startswith(("    ", "\t")):
            visible.append((line_number, line))
    return visible


def _remaining_fence(line: str, fence: str) -> str:
    closing = re.fullmatch(rf"[ \t]*{re.escape(fence[0])}{{{len(fence)},}}[ \t]*", line)
    return "" if closing else fence


def _link_destination_findings(
    root: Path, repository_root: Path, path: Path, line_number: int, raw_destination: str
) -> list[Finding]:
    instruction_link = path.name == INSTRUCTION_FILENAME
    destination = _local_destination(raw_destination, instruction_link)
    if not destination:
        return []
    filename, _, fragment = destination.partition("#")
    target = (path.parent / filename).resolve() if filename else path.resolve()
    if problem := _local_link_problem(repository_root, target, fragment if instruction_link else ""):
        return [Finding(_relative(root, path), line_number, "broken-link", f"{problem} {destination!r}")]
    return []


def _local_link_problem(repository_root: Path, target: Path, fragment: str) -> str | None:
    if not target.is_relative_to(repository_root):
        return "local target escapes repository root"
    if not target.exists():
        return "missing local target"
    if _missing_markdown_fragment(target, fragment):
        return "missing Markdown heading or HTML anchor in"
    return None


def _missing_markdown_fragment(target: Path, fragment: str) -> bool:
    return (
        bool(fragment)
        and target.suffix.lower() == ".md"
        and target.is_file()
        and unquote(fragment) not in _markdown_fragments(target)
    )


def _markdown_fragments(path: Path) -> set[str]:
    tokens = MarkdownIt().parse(path.read_text(encoding="utf-8"))
    anchors = _MarkdownAnchors()
    _feed_html_anchors(anchors, tokens)
    anchors.close()
    return _markdown_heading_slugs(tokens) | anchors.fragments


class _MarkdownAnchors(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.fragments: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self.fragments.update(value for name, value in attrs if name in {"id", "name"} and value)


def _feed_html_anchors(anchors: _MarkdownAnchors, tokens: Sequence[Token]) -> None:
    for token in tokens:
        if token.type in {"html_block", "html_inline"}:
            anchors.feed(token.content)
        elif token.type == "inline" and token.children:
            _feed_html_anchors(anchors, token.children)


def _markdown_heading_slugs(tokens: Sequence[Token]) -> set[str]:
    headings: set[str] = set()
    for heading, inline in pairwise(tokens):
        if heading.type == "heading_open":
            headings.add(_available_heading_slug(_heading_slug(inline.children or ()), headings))
    return headings


def _heading_slug(children: Sequence[Token]) -> str:
    text = "".join(child.content for child in children if child.type in {"text", "code_inline"})
    return "".join(character for character in text.strip().lower() if _heading_character(character)).replace(" ", "-")


def _heading_character(character: str) -> bool:
    kind = category(character)
    return kind[0] in "LMN" or kind == "Pc" or character in " -"


def _available_heading_slug(slug: str, headings: set[str]) -> str:
    candidate = slug
    suffix = 1
    while candidate in headings:
        candidate = f"{slug}-{suffix}"
        suffix += 1
    return candidate


def _local_destination(raw_destination: str, instruction_link: bool) -> str:
    tokens = raw_destination.strip().split()
    destination = tokens[0].strip("<>") if tokens else ""
    ignored = ("http://", "https://", "mailto:")
    if destination.startswith(ignored if instruction_link else (*ignored, "#")):
        return ""
    return destination


def check_repository(root: Path) -> list[Finding]:
    if not (root / ".git").exists() and (root / ".venv" / "pyvenv.cfg").is_file():
        message = "move the Python environment outside this source export and rerun validation"
        return [Finding(".venv", 1, "source-coverage", message)]
    findings: list[Finding] = []
    for path in _python_paths(root):
        if _physical_source(root, path):
            findings.extend(_python_findings(root, path))
        else:
            findings.append(Finding(_relative(root, path), 1, "source-coverage", "expected physical Python file"))
    findings.extend(_portable_text_findings(root))
    findings.extend(_instruction_findings(root))
    findings.extend(_local_link_findings(root))
    findings.extend(_config_findings(root))
    return sorted(findings, key=lambda finding: (finding.path, finding.line, finding.code))


def _physical_source(root: Path, path: Path) -> bool:
    cursor = root
    for part in path.relative_to(root).parts:
        cursor /= part
        if cursor.is_symlink():
            return False
    return path.is_file()


def _python_paths(root: Path) -> Iterable[Path]:
    if (root / ".git").exists():
        return sorted(_git_python_paths(root))
    return sorted(root.rglob("*.py"))


def _git_python_paths(root: Path) -> set[Path]:
    return _git_paths(root, "--cached", "--others", "--exclude-standard", "--", "*.py")


def _git_paths(root: Path, *arguments: str) -> set[Path]:
    command = ["git", "ls-files", "-z", *arguments]
    environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    paths = subprocess.check_output(command, cwd=root, env=environment)
    return {root / os.fsdecode(path) for path in paths.split(b"\0") if path}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    findings = check_repository(args.root.resolve())
    for finding in findings:
        print(finding.render())
    if findings:
        print(f"repository standards: fail ({len(findings)} findings)", file=sys.stderr)
        return 1
    print("repository standards: pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
