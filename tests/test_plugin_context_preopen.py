"""CLI file intake and JSON resource boundaries for plugin evidence."""

from __future__ import annotations

import importlib
import json
import os
import stat
import subprocess
import sys
from argparse import Namespace
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from skills_sdk.cli import plugin_quality as route
from skills_sdk.evaluation import plugin_quality as service
from skills_sdk.models.plugin import PLUGIN_SCHEMA_URI, PluginValidationPolicy
from skills_sdk.validation import validate_plugin_package

cli = importlib.import_module("skills_sdk.cli.main")
REVISION = "1" * 40


def _fixture(tmp_path: Path) -> tuple[Path, Path]:
    """Save ordinary valid plugin evidence outside the source tree."""
    root = tmp_path.resolve() / "plugin"
    root.mkdir()
    (root / "plugin.json").write_text(
        json.dumps({"$schema": PLUGIN_SCHEMA_URI, "name": "fixture", "version": "1.0.0"}), encoding="utf-8"
    )
    result = validate_plugin_package(
        root, source_revision=REVISION, policy=PluginValidationPolicy(require_version=True)
    )
    assert result.status == "pass"
    evidence = root.parent / "evidence.json"
    evidence.write_text(result.model_dump_json(), encoding="utf-8")
    return root, evidence


@pytest.mark.parametrize("mode", [stat.S_IFCHR, stat.S_IFBLK, stat.S_IFIFO, stat.S_IFSOCK, stat.S_IFLNK, stat.S_IFDIR])
def test_evidence_leaf_type_is_checked_before_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], mode: int
) -> None:
    """Prove no unsafe leaf opens, typed policy retention and corrected-input recovery."""
    root, evidence = _fixture(tmp_path)
    arguments = _verify_evidence_command(root, evidence)
    access = _EvidenceLeafAccess(evidence.name, mode)
    with monkeypatch.context() as patch:
        access.install(patch)
        assert cli.main(arguments) == 2
    result = json.loads(capsys.readouterr().out)
    assert access.opened == []
    _assert_invalid_leaf_receipt(result)
    assert cli.main(arguments) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "pass"


def _verify_evidence_command(root: Path, evidence: Path) -> list[str]:
    return [
        "validate-plugin",
        str(root),
        "--source-revision",
        REVISION,
        "--verify-evidence",
        str(evidence),
        "--require-version",
        "--json",
        "--robot",
    ]


def _assert_invalid_leaf_receipt(result: dict[str, Any]) -> None:
    assert result["findings"][0]["code"] == "plugin_evidence_invalid"
    assert result["policy"]["require_version"] is True
    assert not any(result[key] for key in ("mutation_performed", "execution_authorized", "release_ready"))


class _EvidenceLeafAccess:
    def __init__(self, name: str, mode: int) -> None:
        self.name = name
        self.mode = mode
        self.real_stat, self.real_open = os.stat, os.open
        self.opened: list[str] = []

    def stat(self, path: Any, *args: Any, **kwargs: Any) -> object:
        if path == self.name:
            assert kwargs["follow_symlinks"] is False and isinstance(kwargs["dir_fd"], int)
            return SimpleNamespace(st_mode=self.mode | 0o600)
        return self.real_stat(path, *args, **kwargs)

    def open(self, path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if path == self.name:
            self.opened.append(self.name)
        return self.real_open(path, flags, *args, **kwargs)

    def install(self, patch: pytest.MonkeyPatch) -> None:
        synthetic_stat, open_spy = self.stat, self.open
        patch.setattr(os, "stat", synthetic_stat)
        patch.setattr(os, "open", open_spy)
        patch.setattr(os, "supports_dir_fd", {*os.supports_dir_fd, synthetic_stat, open_spy})
        patch.setattr(os, "supports_follow_symlinks", {*os.supports_follow_symlinks, synthetic_stat})


def test_context_post_open_check_still_rejects_type_races(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject a nonregular descriptor before reading and always close it."""
    _, evidence = _fixture(tmp_path)
    access = _PostOpenTypeRace()
    with monkeypatch.context() as patch:
        patch.setattr(os, "fstat", access.fstat)
        patch.setattr(os, "read", access.read)
        patch.setattr(os, "close", access.close)
        with pytest.raises(ValueError, match="invalid intake context file"):
            cli._read_intake_context(evidence)
    assert len(access.rejected) == 1 and access.rejected[0] in access.closed
    assert cli._read_intake_context(evidence) == evidence.read_bytes()


class _PostOpenTypeRace:
    def __init__(self) -> None:
        self.real_fstat, self.real_read, self.real_close = os.fstat, os.read, os.close
        self.rejected: list[int] = []
        self.closed: list[int] = []

    def fstat(self, descriptor: int) -> object:
        value = self.real_fstat(descriptor)
        if stat.S_ISREG(value.st_mode):
            self.rejected.append(descriptor)
            return SimpleNamespace(st_mode=stat.S_IFCHR)
        return value

    def read(self, descriptor: int, size: int) -> bytes:
        assert descriptor not in self.rejected
        return self.real_read(descriptor, size)

    def close(self, descriptor: int) -> None:
        self.closed.append(descriptor)
        self.real_close(descriptor)


@pytest.mark.parametrize("capability", ["supports_dir_fd", "supports_follow_symlinks"])
def test_missing_safe_stat_support_blocks_before_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capability: str
) -> None:
    """Return the existing unsupported-host exception before opening any path."""
    _, evidence = _fixture(tmp_path)
    unexpected_open = Mock(side_effect=AssertionError("unsupported context read opened a path"))
    with monkeypatch.context() as patch:
        patch.setattr(os, "open", unexpected_open)
        patch.setattr(os, "supports_dir_fd", {*os.supports_dir_fd, unexpected_open})
        patch.setattr(os, capability, getattr(os, capability) - {os.stat})
        with pytest.raises(cli._UnsupportedContextRead):
            cli._read_intake_context(evidence)
    unexpected_open.assert_not_called()
    assert cli._read_intake_context(evidence) == evidence.read_bytes()


@pytest.mark.parametrize("name", ["request", "assessments", "presentation_request"])
@pytest.mark.parametrize(
    "payload", [b"[]", b'["fixture"]', b"null", b"true", b"false", b"42", b'"fixture"', b" \t\r\n", b"", b" \t\r\n []"]
)
def test_non_object_inputs_stop_before_decoder(
    tmp_path: Path, name: str, payload: bytes, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """All three file inputs reject impossible roots before allocating decoded values."""
    decode = json.loads
    calls = _observe_object_decodes(monkeypatch)
    _forbid_quality_service(monkeypatch)
    arguments = _quality_arguments(tmp_path, Path("request"), Path("assessments"), Path("presentation_request"))
    assert route.run(arguments, _read_selected_input(name, payload), cli._reject_duplicate_members) == 2
    assert len(calls) == ["request", "assessments", "presentation_request"].index(name)
    result = decode(capsys.readouterr().out)
    assert result["blocker"]["code"] == "plugin_quality_input_invalid"
    assert result["request"] is None and not result["children"]


def _read_selected_input(name: str, payload: bytes) -> Callable[..., bytes]:
    def read(path: Path, **limit: object) -> bytes:
        return payload if path.name == name else b"{}"

    return read


def _quality_arguments(root: Path, request: Path, assessments: Path | None, presentation: Path | None) -> Namespace:
    return Namespace(
        plugin_root=root, request=request, assessments=assessments, presentation_request=presentation, json_output=True
    )


def _observe_object_decodes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    decode = json.loads
    calls: list[str] = []

    def bounded_decode(text: str, **kwargs: Any) -> object:
        assert text == "{}", "non-object input reached decoder"
        calls.append(text)
        return decode(text, **kwargs)

    monkeypatch.setattr(route.json, "loads", bounded_decode)
    return calls


def _forbid_quality_service(monkeypatch: pytest.MonkeyPatch) -> None:
    unexpected = Mock(side_effect=AssertionError("invalid input reached the quality service"))
    monkeypatch.setattr(service, "check_plugin_quality", unexpected)


@pytest.mark.parametrize("prefix", ["", " ", "\t\r\n "])
def test_object_root_keeps_normal_decoder_checks(prefix: str) -> None:
    """Valid objects retain nested arrays and grammar/duplicate validation."""
    assert _decode_quality_fixture(prefix + '{"nested":[1,"fixture",null]}') == {"nested": [1, "fixture", None]}
    for malformed in ('{"a":1,"a":2}', '{"a":}', '{"a":1,}'):
        with pytest.raises(ValueError):
            _decode_quality_fixture(prefix + malformed)


def _decode_quality_fixture(wire: str) -> object:
    return route._load_json(lambda path, **limit: wire.encode(), Path("fixture"), cli._reject_duplicate_members, {})


@pytest.mark.parametrize("payload", [b'"\\q"', b"[tru]", b"[1,]", b'{"a":1,"a":2}'])
def test_bounded_malformed_json_is_rejected_before_service(
    tmp_path: Path, payload: bytes, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Real JSON grammar and duplicate-member rejection follow the resource scan."""
    _forbid_quality_service(monkeypatch)
    arguments = _quality_arguments(tmp_path, Path("r"), None, None)
    assert route.run(arguments, lambda path, **limit: payload, cli._reject_duplicate_members) == 2
    assert json.loads(capsys.readouterr().out)["blocker"]["code"] == "plugin_quality_input_invalid"


def test_long_json_string_scan_does_not_amplify_peak_memory() -> None:
    """A bounded subprocess exposes per-character regex allocations before JSON decoding."""
    result = subprocess.run(
        [sys.executable, "-c", _MEMORY_PROBE], check=True, capture_output=True, text=True, timeout=30
    )
    assert json.loads(result.stdout)["growth"] < 32 * 1_048_576


_MEMORY_PROBE = """
import json
import resource
import sys
from skills_sdk.cli.plugin_quality import _scan_json_structure
text = json.dumps({"evidence": "x" * 2_097_152})
before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
_scan_json_structure(text)
after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
unit = 1 if sys.platform == "darwin" else 1024
print(json.dumps({"growth": (after - before) * unit}))
"""
