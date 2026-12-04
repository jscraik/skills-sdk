"""Check that a live Tessl loop and a committed manifest select the same project.

The Git revision supplies the desired project locator. Tessl supplies the IDs
to compare with the loop's actual workspace and project before a run starts.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from typing import TypedDict, cast


class _Manifest(TypedDict):
    name: str


class _Project(TypedDict):
    name: str
    workspaceId: str
    id: str


class _ProjectListing(TypedDict):
    projects: list[_Project]


class _Entity(TypedDict):
    id: str


class _NestedLoopAttributes(TypedDict):
    workspace: _Entity
    project: _Entity


class _FlatLoopAttributes(TypedDict):
    workspaceId: str
    projectId: str


class _LoopData(TypedDict):
    attributes: _NestedLoopAttributes | _FlatLoopAttributes


class _LoopEnvelope(TypedDict):
    data: _LoopData


@dataclass(frozen=True, slots=True)
class _ProjectLocator:
    """Bind the committed human-readable locator to its two lookup components."""

    full_name: str
    workspace: str
    project: str

    @classmethod
    def from_manifest(cls, manifest: _Manifest) -> _ProjectLocator:
        """Parse the workspace/project entry from the selected commit."""
        locator = manifest["name"]
        if not isinstance(locator, str):
            raise ValueError("expected a workspace/project name in tessl.json")
        workspace, project = _project_coordinates(locator)
        return cls(locator, workspace, project)


def _project_coordinates(locator: str) -> tuple[str, str]:
    workspace, separator, project = locator.partition("/")
    if not separator or not workspace or not project or "/" in project:
        raise ValueError("expected a workspace/project name in tessl.json")
    return workspace, project


type _ProjectIDs = tuple[str, str]


def _read_json(*command: str) -> object:
    return json.loads(subprocess.check_output(command, text=True))


def _committed_project(revision: str) -> _ProjectLocator:
    commit = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}"], text=True
    ).strip()
    manifest = cast(_Manifest, _read_json("git", "show", f"{commit}:tessl.json"))
    return _ProjectLocator.from_manifest(manifest)


def _declared_project_ids(locator: _ProjectLocator) -> _ProjectIDs:
    listing = cast(_ProjectListing, _read_json("tessl", "project", "list", "--workspace", locator.workspace, "--json"))
    project = _resolve_project(listing, locator)
    ids = project["workspaceId"], project["id"]
    if not all(isinstance(identifier, str) and identifier for identifier in ids):
        raise ValueError(f"Tessl project identifiers are missing for {locator.full_name}")
    return ids


def _resolve_project(listing: _ProjectListing, locator: _ProjectLocator) -> _Project:
    matches = [project for project in listing["projects"] if project["name"] == locator.project]
    if len(matches) != 1:
        raise ValueError(f"cannot resolve an unambiguous Tessl project for {locator.full_name}")
    return matches[0]


def _loop_project_ids(loop_id: str) -> _ProjectIDs:
    loop = cast(_LoopEnvelope, _read_json("tessl", "loop", "view", loop_id, "--json"))
    return _loop_attributes_ids(loop["data"]["attributes"])


def _loop_attributes_ids(attributes: _NestedLoopAttributes | _FlatLoopAttributes) -> _ProjectIDs:
    """Read both supported representations of the loop's parent project."""
    if "workspace" in attributes or "project" in attributes:
        nested = cast(_NestedLoopAttributes, attributes)
        return nested["workspace"]["id"], nested["project"]["id"]
    return attributes["workspaceId"], attributes["projectId"]


def check_loop_project(revision: str, loop_id: str) -> str:
    """Return the matching project locator or raise on an unverifiable binding."""
    locator = _committed_project(revision)
    expected = _declared_project_ids(locator)
    actual = _loop_project_ids(loop_id)
    if actual != expected:
        raise ValueError(
            f"loop {loop_id} belongs to workspace/project IDs {actual}, expected {expected} for {locator.full_name}"
        )
    return locator.full_name


def _options() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True, help="Git revision the loop will check out")
    parser.add_argument("--loop", required=True, help="Live Tessl loop ID")
    return parser.parse_args()


def main() -> int:
    """Read project identity without starting a Tessl run."""
    options = _options()
    try:
        locator = check_loop_project(options.revision, options.loop)
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError, TypeError) as error:
        print(f"Tessl loop preflight failed: {error}", file=sys.stderr)
        return 1
    print(f"Tessl loop {options.loop} matches {locator}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
