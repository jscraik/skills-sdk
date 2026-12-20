"""Cover command discovery, route capabilities and terminal output."""

from __future__ import annotations

import argparse
import json
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

import pytest

import skills_sdk.packaging
import skills_sdk.validation
from skills_sdk.cli import plugin as plugin_cli
from skills_sdk.cli.display import terminal_safe_text
from skills_sdk.cli.main import _print_result, build_parser, main
from skills_sdk.cli.routes import DISCOVERY_ONLY_EXIT, ROUTE_CAPABILITIES, RouteCapability
from skills_sdk.validation import runtime_copy

REVISION = "1" * 40


def _nested_choices(parser: argparse.ArgumentParser, dest: str) -> dict[str, argparse.ArgumentParser]:
    """Return subcommand parsers registered under the given argument destination."""
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction) and action.dest == dest:
            return dict(action.choices)
    return {}


def _parser_route_keys() -> set[str]:
    """Collect registry keys for every invokable route in the CLI parser."""
    keys: set[str] = set()
    for name, subparser in _nested_choices(build_parser(), "command").items():
        nested = _nested_routes(subparser)
        if nested:
            keys.update(f"{name}:{child}" for child in nested)
        else:
            keys.add(name)
    return keys


def _nested_routes(subparser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    return (
        _nested_choices(subparser, "eval_command")
        or _nested_choices(subparser, "verify_command")
        or _nested_choices(subparser, "tessl_command")
    )


def test_every_argparse_route_is_classified() -> None:
    """Fail when a new CLI route is added without a capability entry."""
    assert _parser_route_keys() == set(ROUTE_CAPABILITIES)


@pytest.mark.parametrize(
    "arguments",
    [
        ["inventory"],
        ["package"],
        ["project"],
        ["tessl", "prepare"],
        ["tessl", "verify"],
    ],
)
def test_discovery_only_routes_exit_loudly(
    arguments: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Discovery-only routes must not look like successful lifecycle work."""
    assert main(arguments) == DISCOVERY_ONLY_EXIT
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"discovery-only: `{' '.join(arguments)}`" in captured.err
    assert "ROUTE_CAPABILITIES" in captured.err


def test_command_reference_matches_parser_inventory() -> None:
    reference = Path(__file__).parents[1] / "docs" / "cli.md"
    section = reference.read_text(encoding="utf-8").split("## Command reference\n", 1)[1]
    listing = section.split("```text\n", 1)[1].split("```", 1)[0]
    assert set(listing.split()) == set(_nested_choices(build_parser(), "command"))


def test_only_explicit_apply_commands_are_write_gated() -> None:
    commands = _nested_choices(build_parser(), "command")
    gated = {key for key, value in ROUTE_CAPABILITIES.items() if value is RouteCapability.WRITE_GATED}
    assert gated == {"maintain-entrypoint", "prepare-invocation"}
    assert {key for key, parser in commands.items() if "--apply" in parser._option_string_actions} == gated
    assert ROUTE_CAPABILITIES["normalize-plugin"] is RouteCapability.IMPLEMENTED


@pytest.mark.parametrize("name", ["maintain-entrypoint", "prepare-invocation"])
def test_write_gated_commands_default_to_preview(name: str) -> None:
    commands = _nested_choices(build_parser(), "command")
    assert commands[name].get_default("apply") is False


def test_discovery_only_inventory_is_exact() -> None:
    reserved = {key for key, value in ROUTE_CAPABILITIES.items() if value is RouteCapability.DISCOVERY_ONLY}
    assert reserved == {"inventory", "package", "project", "tessl:prepare", "tessl:verify"}
    assert DISCOVERY_ONLY_EXIT == 3


@pytest.mark.parametrize("arguments", [[], ["tessl"], ["eval"], ["verify"]])
def test_incomplete_route_reports_usage(arguments: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(arguments)

    assert error.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "usage:" in captured.err
    assert "required" in captured.err
    assert "discovery-only:" not in captured.err


@pytest.mark.parametrize("arguments", [["--help"], ["tessl", "--help"], ["tessl", "prepare", "--help"]])
def test_discovery_help_remains_successful(arguments: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(arguments)

    assert error.value.code == 0
    captured = capsys.readouterr()
    assert "usage:" in captured.out
    assert captured.err == ""


@pytest.mark.parametrize("arguments", [["--help"], ["--version"], ["validate", "--help"], ["build", "--help"]])
def test_discovery_does_not_invoke_package_services(monkeypatch: pytest.MonkeyPatch, arguments: list[str]) -> None:
    """Keep help and version discovery independent of package services."""

    def unexpected_service_call(*args: object, **kwargs: object) -> None:
        """Fail discovery immediately if it invokes a package service."""
        pytest.fail("CLI discovery invoked a package service")

    monkeypatch.setattr(skills_sdk.validation, "validate_skill_package", unexpected_service_call)
    monkeypatch.setattr(skills_sdk.packaging, "build_skill_package", unexpected_service_call)

    with pytest.raises(SystemExit) as exc_info:
        main(arguments)

    assert exc_info.value.code == 0


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("\x1b[31m", r"\x1b[31m"),
        ("\x9b31m", r"\x9b31m"),
        ("\x9c", r"\x9c"),
        ("\x1b]52;c;payload\x07", r"\x1b]52;c;payload\x07"),
        ("\x1b]8;;target\x1b\\label", r"\x1b]8;;target\x1b\label"),
        ("column\tvalue", r"column\x09value"),
        ("left\u202eright", r"left\u202eright"),
        ("left\u2066right", r"left\u2066right"),
        ("line\u2028break", r"line\u2028break"),
    ],
)
def test_terminal_safe_text_uses_visible_escapes(value: str, expected: str) -> None:
    assert terminal_safe_text(value) == expected


def test_terminal_safe_text_preserves_printable_unicode() -> None:
    value = "résumé/指南-🙂.md"

    assert terminal_safe_text(value) == value


def test_finding_human_output_escapes_message_and_evidence(capsys: pytest.CaptureFixture[str]) -> None:
    finding = SimpleNamespace(
        code="unsafe_path",
        message="crafted\x1b]52;c;payload\x07",
        evidence_refs=("assets/\u202eicon.txt",),
    )
    result = SimpleNamespace(candidate=None, status="blocked", findings=(finding,))

    _print_result("validate", result, json_output=False)

    output = capsys.readouterr().out
    assert "\x1b" not in output and "\x07" not in output and "\u202e" not in output
    assert r"crafted\x1b]52;c;payload\x07" in output
    assert r"assets/\u202eicon.txt" in output


def test_json_output_preserves_original_strings(capsys: pytest.CaptureFixture[str]) -> None:
    payload = {"message": "crafted\x1b]52;c;payload\x07", "path": "assets/\u202eicon.txt"}
    result = SimpleNamespace(model_dump=lambda *, mode: payload)

    _print_result("validate", result, json_output=True)

    output = capsys.readouterr().out
    assert "\x1b" not in output and "\x07" not in output and "\u202e" not in output
    assert "\\u001b" in output and "\\u0007" in output and "\\u202e" in output
    assert json.loads(output) == payload


def test_compare_copy_human_output_escapes_paths(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    comparison = _drifted_comparison()
    monkeypatch.setattr(runtime_copy, "compare_runtime_copy", lambda *_args: comparison)

    assert main(["compare-copy", "source", "runtime", "--source-revision", REVISION]) == 2

    output = capsys.readouterr().out
    assert "\x1b" not in output
    assert r"different: assets/\x1b[31micon.txt" in output


def _drifted_comparison() -> SimpleNamespace:
    validation = SimpleNamespace(findings=())
    return SimpleNamespace(
        status="drift",
        source=validation,
        runtime=validation,
        different_paths=("assets/\x1b[31micon.txt",),
    )


def test_plugin_human_output_escapes_child_paths(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    result = _blocked_plugin_with_child()
    monkeypatch.setattr(plugin_cli, "_validation_result", lambda *_args: result)

    status = plugin_cli.run_plugin_validation(Namespace(json_output=False), lambda _path: b"", dict)

    output = capsys.readouterr().out
    assert status == 2
    assert "\u202e" not in output
    assert r"skills/child\u202e: blocked" in output


def _blocked_plugin_with_child() -> SimpleNamespace:
    child_validation = SimpleNamespace(status="blocked", findings=())
    return SimpleNamespace(
        status="blocked",
        findings=(),
        skills=(SimpleNamespace(path="skills/child\u202e", validation=child_validation),),
    )
