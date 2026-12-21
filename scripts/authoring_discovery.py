"""Prepare blind offline prompts and classify supplied routing observations. No model or host access."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from skills_sdk.host.invocation import read_host_settings
from skills_sdk.validation.skill_ir import build_skill_ir

ROOT = Path(__file__).resolve().parents[1] / "plugins" / "skills-sdk-authoring"
TARGET = "skills-sdk-authoring:author-managed-plugin"
LOCATION = "skills/author-managed-plugin/SKILL.md"
CASES = {
    "create": ("Create a Jamie-owned managed plugin from my brief.", TARGET),
    "update": ("Update just the second skill in this Jamie-owned managed plugin.", TARGET),
    "check": ("Can this Jamie-owned managed plugin go to staging? Inspect only.", TARGET),
    "ambiguous": ("Check this plugin. I have no ownership information.", "clarify"),
    "external": ("Review a third-party extension for compatibility.", "skip"),
    "publish": ("Publish the checked package to the registry.", "skip"),
    "unrelated": ("Write a meeting agenda.", "skip"),
}


@dataclass(frozen=True)
class Entry:
    selector: str
    path: str
    description: str
    implicit: bool = True

    def render(self, descriptions: bool) -> str:
        line = f"{self.selector} ({self.path})"
        return f"{line} {self.description}" if descriptions else line


def authoring_entry() -> Entry:
    skill = ROOT / LOCATION
    ir = build_skill_ir(skill, text=skill.read_text(encoding="utf-8"))
    implicit = read_host_settings(skill.parent).codex_allow_implicit_invocation
    return Entry(f"{ROOT.name}:{ir.name}", f"{ROOT.name}/{LOCATION}", ir.description, implicit)


def _eligible(entries: list[Entry]) -> list[Entry]:
    return [entry for entry in entries if entry.implicit]


def catalogue(entries: list[Entry], budget: int, descriptions: bool) -> list[str]:
    """Use a fixed character budget for controlled comparisons, without emulating a Codex tokenizer."""
    eligible = _eligible(entries)
    lines = [entry.render(descriptions) for entry in eligible]
    if len("\n".join(lines)) > budget:
        lines = [entry.render(False) for entry in eligible]
    return _fit(lines, budget)


def _fit(lines: list[str], budget: int) -> list[str]:
    used = 0
    for index, line in enumerate(lines):
        used += len(line) + int(index > 0)
        if used > budget:
            return lines[:index]
    return lines


def _target_visible(visible: list[str], prompt: str) -> bool:
    if prompt.startswith(f"${TARGET} "):
        return True
    return any(entry == TARGET or entry.partition(" (")[0] == TARGET for entry in visible)


def classify(case: str, visible: list[str], selected: str, *, prompt: str = "") -> str:
    """Classify an observed selector, skip or clarification independently from task execution."""
    expected = CASES[case][1]
    if expected == TARGET and not _target_visible(visible, prompt):
        return "not_visible"
    if selected == expected:
        return "correct"
    if selected == TARGET:
        return "false_activation"
    return "wrong_route"


class PreparedPrompt(TypedDict):
    """Prompt and catalogue sent to one offline routing probe."""

    prompt: str
    catalogue: list[str]
    characters: int


def prepare(case: str, mode: str, entries: list[Entry], budget: int) -> PreparedPrompt:
    prompt, expected = CASES[case]
    if mode == "explicit" and expected != TARGET:
        raise ValueError("explicit mode needs a positive case")
    lines = catalogue(entries, budget, mode == "descriptions")
    if mode == "explicit":
        prompt = f"${TARGET} {prompt}"
    return {"prompt": prompt, "catalogue": lines, "characters": len("\n".join(lines))}


def collisions(entries: list[Entry]) -> list[str]:
    counts = Counter(entry.selector.rsplit(":", 1)[-1] for entry in entries if entry.implicit)
    return sorted(name for name, count in counts.items() if count > 1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=CASES)
    parser.add_argument("--mode", choices=["names", "descriptions", "explicit"], default="names")
    parser.add_argument("--characters", type=int, default=8000)
    args = parser.parse_args()
    entries = [Entry("creator:create-plugin", "creator/skills/create-plugin/SKILL.md", "Create personal plugins.")]
    entries.append(authoring_entry())
    if args.characters < 0 or (args.mode == "explicit" and CASES[args.case][1] != TARGET):
        parser.error("use a nonnegative budget and reserve explicit mode for positive cases")
    print(json.dumps(prepare(args.case, args.mode, entries, args.characters)))


if __name__ == "__main__":
    main()
