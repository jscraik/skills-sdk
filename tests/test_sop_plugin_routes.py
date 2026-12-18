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
# A command invocation starts a code span, optionally after `skills-sdk`, with a verb route naming a plugin.
PLUGIN_INVOCATION = re.compile(
    r"^(?:skills-sdk\s+)?((?:validate|check|normalize|prepare|build|install|publish)-[a-z-]*plugin[a-z-]*)(?:\s|$)"
)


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
        (path.relative_to(ROOT).as_posix(), match.group(1))
        for path, text in _sop_text().items()
        for code in re.findall(r"`([^`\n]+)`", text)
        if (match := PLUGIN_INVOCATION.match(code.strip())) and match.group(1) not in known
    }
    assert not unknown, f"SOP pages name plugin commands the CLI does not implement: {sorted(unknown)}"
