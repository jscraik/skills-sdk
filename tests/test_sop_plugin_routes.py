"""Keep the GitBook SOP library linked to the plugin commands the CLI implements."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from skills_sdk.cli.routes import ROUTE_CAPABILITIES, RouteCapability

ROOT = Path(__file__).resolve().parents[1]
SOP_LIBRARY = ROOT / "gitbook" / "skills-sdk-sop-library"
# Historical records mention commands without routing readers to them.
HISTORY_PAGES = {SOP_LIBRARY / "reference" / "governance.md", SOP_LIBRARY / "reference" / "changelog.md"}
# A command invocation is a verb route naming a plugin, at the start of a code line or after `skills-sdk`,
# so wrapped forms such as `mise exec -- uv run --frozen skills-sdk validate-plugin` count too. A route
# that appears mid-span without `skills-sdk` before it, as in `ROOT && validate-plugin`, is not checked.
VERB_ROUTE = r"(?:validate|check|normalize|prepare|build|install|publish)-[a-z-]*plugin[a-z-]*|check-developer-[a-z-]+"
PLUGIN_INVOCATION = re.compile(rf"(?:^\s*|\bskills-sdk\s+)({VERB_ROUTE})(?![\w-])", re.M)
FENCED_BLOCK = re.compile(r"^```[^\n]*\n(.*?)^```", re.M | re.S)


def _is_plugin_command(name: str, capability: RouteCapability) -> bool:
    if capability is not RouteCapability.IMPLEMENTED or ":" in name:
        return False
    return "plugin" in name or name == "check-developer-metadata"


def _plugin_commands() -> set[str]:
    """Return implemented top-level routes that act on plugins or their metadata."""
    return {name for name, capability in ROUTE_CAPABILITIES.items() if _is_plugin_command(name, capability)}


def _sop_text() -> dict[Path, str]:
    pages = sorted(path for path in SOP_LIBRARY.rglob("*.md") if path not in HISTORY_PAGES)
    assert pages, "the SOP library must be present"
    return {path: path.read_text(encoding="utf-8") for path in pages}


def _code(text: str) -> list[str]:
    """Return inline code spans and fenced code blocks, the two places a page shows a runnable command."""
    return [*FENCED_BLOCK.findall(text), *re.findall(r"`([^`\n]+)`", FENCED_BLOCK.sub("", text))]


def _named_commands(text: str) -> set[str]:
    return {match.group(1) for code in _code(text) for match in PLUGIN_INVOCATION.finditer(code)}


def test_plugin_command_set_is_not_empty() -> None:
    assert {"validate-plugin", "check-plugin-quality"} <= _plugin_commands()


@pytest.mark.parametrize("command", sorted(_plugin_commands()))
def test_every_implemented_plugin_command_is_routed_from_an_sop(command: str) -> None:
    pattern = re.compile(rf"(?<![\w-]){re.escape(command)}(?![\w-])")
    routed = [path for path, text in _sop_text().items() if pattern.search(text)]
    assert routed, f"{command} is implemented but no current SOP page routes readers to it"


def test_sop_pages_name_only_implemented_plugin_commands() -> None:
    known = _plugin_commands()
    unknown = {
        (path.relative_to(ROOT).as_posix(), command)
        for path, text in _sop_text().items()
        for command in _named_commands(text) - known
    }
    assert not unknown, f"SOP pages name plugin commands the CLI does not implement: {sorted(unknown)}"


def test_wrapped_and_fenced_commands_are_checked() -> None:
    fenced = "```bash\nmise exec -- uv run --frozen skills-sdk publish-plugin \\\n  ROOT\n```\n"
    page = f"Run `check-plugin-quality ROOT`.\n\n{fenced}"
    assert _named_commands(page) == {"check-plugin-quality", "publish-plugin"}
    assert _named_commands("`check-developer-metadata-foo ROOT`") == {"check-developer-metadata-foo"}
