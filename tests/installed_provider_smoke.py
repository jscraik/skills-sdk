"""Installed provider smoke tests using only controlled local executables and callbacks."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import subprocess
import sys
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from jsonschema import Draft202012Validator, FormatChecker

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models import CodexNativeJudgeParameters, FMAdvisoryRequest
from skills_sdk.providers import fm_advisory
from skills_sdk.providers.codex_judge import CodexJudgeAdapter, CodexJudgeSettings

JUDGE_PORTABLE_SCHEMA = "codex-native-judge-parameters.v1.schema.json"
FM_RECEIPT_SCHEMA = "fm-advisory.v1"


def _judge_executable(root: Path) -> Path:
    """Write a local process fixture that emits one valid verdict or a malformed one."""
    executable = root / "fixture-judge"
    executable.write_text(
        f"#!{sys.executable}\nimport sys,json\n"
        "if '--version' in sys.argv:\n print('codex-cli 0.153.4'); sys.exit(0)\n"
        "data=json.load(sys.stdin)\n"
        "if data['task']=='reject':\n print('[]'); sys.exit(0)\n"
        "verdict={'score':1.0,'satisfied_assertion_ids':['scope'],'rationale':'Controlled fixture.'}\n"
        "print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':json.dumps(verdict)}}))\n"
        "print(json.dumps({'type':'turn.completed'}))\n"
    )
    executable.chmod(0o755)
    return executable


def _check_judge_parameters(settings: CodexJudgeSettings) -> None:
    """Validate installed parameters through the bundled schema and public model."""
    parameters = settings.calibration_parameters()
    assert type(parameters) is CodexNativeJudgeParameters
    schema = json.loads(files("skills_sdk.schemas").joinpath(JUDGE_PORTABLE_SCHEMA).read_text())
    Draft202012Validator.check_schema(schema)
    payload = json.loads(parameters.model_dump_json())
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(payload)
    assert CodexNativeJudgeParameters.model_validate(payload) == parameters


async def _check_judge_task(adapter: CodexJudgeAdapter, task: str) -> None:
    """Check acceptance or protocol rejection and close the exercised adapter."""
    try:
        result = await adapter.assess(task, "Response", (("scope", "Scope"),))
    except ContractError as error:
        assert task == "reject" and error.code == "codex_judge_protocol_invalid"
    else:
        assert task != "reject" and result.score == 1.0
        assert hashlib.sha256(result.result_json).hexdigest() == result.result_sha256
        assert json.loads(result.result_json)["rationale"] == "Controlled fixture."
    finally:
        await adapter.cleanup()


async def _exercise_judge(root: Path) -> None:
    """Prove accepted, malformed and recovered results leave no fixture directories behind."""
    executable = _judge_executable(root)
    settings = CodexJudgeSettings("fixture-model", "0.153.4", ())
    _check_judge_parameters(settings)
    for task in ("accepted", "reject", "corrected"):
        adapter = CodexJudgeAdapter(executable, root, settings, "Frozen rubric")
        await _check_judge_task(adapter, task)
    assert not list(root.glob("sdk-judge-*"))


def _codex_judge() -> None:
    """Run the offline Codex judge lane."""
    with TemporaryDirectory(prefix="sdk-installed-judge-") as directory:
        asyncio.run(_exercise_judge(Path(directory)))
    print("installed Codex judge acceptance/rejection/recovery: pass (controlled executable)")


def _advisory_request() -> dict[str, object]:
    """Supply contradictory instructions for a synthetic package."""
    return {
        "candidate": {"package_id": "fixture", "source_revision": "1" * 40, "content_sha256": "a" * 64},
        "kind": "contradiction",
        "assertion": "The sources must be consistent.",
        "required_context": ["description", "instructions"],
        "documents": [
            {"document_id": "description", "role": "specification", "text": "Read only."},
            {"document_id": "instructions", "role": "response", "text": "Overwrite the original."},
        ],
    }


async def _controlled_fm(argv: tuple[str, ...], cwd: Path, payload: bytes, seconds: float) -> bytes:
    """Return machine configuration and grounded finding evidence without live inference."""
    if argv[1] == "config":
        return b"(none)"
    assert json.loads(payload)["source_atoms"]
    return json.dumps(
        {
            "status": "judged",
            "critique": "The instructions change a file despite read-only scope.",
            "result": "Fail",
            "specification_evidence_ids": ["S1"],
            "response_evidence_ids": ["R1"],
        }
    ).encode()


def _check_fm_skip(root: Path) -> None:
    """Require the installed CLI to skip missing context before any generation."""
    executable = Path(sys.executable).with_name("skills-sdk")
    request = _advisory_request() | {"required_context": ["description", "instructions", "policy"]}
    path = root / "request.json"
    path.write_text(json.dumps(request))
    command = [str(executable), "advise-fm", "--request", str(path), "--json"]
    done = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=15, check=False)
    assert done.returncode == 0, (done.stdout, done.stderr)
    result = json.loads(done.stdout)
    assert result["status"] == "skipped" and result["missing_context_ids"] == ["policy"]
    assert result["generation_attempted"] is False and result["acceptance_authorized"] is False
    SchemaRegistry().validate(FM_RECEIPT_SCHEMA, result)


def _check_fm_finding() -> None:
    """Verify the installed API retains a controlled finding without acceptance authority."""
    with (
        patch.object(fm_advisory, "_availability", return_value=None),
        patch.object(fm_advisory, "_run", _controlled_fm),
    ):
        observed = asyncio.run(fm_advisory.advise_with_fm(FMAdvisoryRequest.model_validate(_advisory_request())))
    assert observed.status == "completed" and observed.judgement == "finding"
    assert observed.acceptance_authorized is False
    SchemaRegistry().validate(FM_RECEIPT_SCHEMA, observed.model_dump(mode="json"))


def _fm_advisory() -> None:
    """Run installed FM advisory missing-context and offline finding probes."""
    with TemporaryDirectory(prefix="sdk-fm-installed-") as directory:
        _check_fm_skip(Path(directory).resolve())
        _check_fm_finding()
    print("installed FM advisory: skip and controlled finding pass; no acceptance decision or live model call")


def main() -> None:
    """Select one independent installed provider lane."""
    lanes = {"codex-judge": _codex_judge, "fm-advisory": _fm_advisory}
    parser = argparse.ArgumentParser()
    parser.add_argument("lane", choices=lanes)
    lanes[parser.parse_args().lane]()


if __name__ == "__main__":
    main()
