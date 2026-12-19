"""Installed safety API/CLI proof using explicitly synthetic offline evidence."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path

from installed_observed_calibration_smoke import _fixture_list, _fixture_mapping
from jsonschema import Draft202012Validator, FormatChecker

import skills_sdk
from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import SuppliedTextProviderAdapter, execute_selected_case, load_selected_case
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
from skills_sdk.models.pre_execution_safety import PreExecutionSafetyEvidence
from skills_sdk.models.provider_call import TextProviderAdapterDescriptor
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.selected_case import SelectedCaseJudgeEvidence
from skills_sdk.providers import JsonValue, ProviderAdapterComplete


def prepare(root: Path) -> None:
    """Prepare disposable input before entering the installed-only environment."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    root.mkdir()
    context = _host_context(root)
    (root / "host-input.json").write_text(json.dumps(context), encoding="utf-8")


def _host_context(root: Path) -> dict[str, object]:
    """Bind supplied provider inputs, safety and assertions to the captured source."""
    from test_selected_case_evaluation import REVISION, _evidence, _prepared_request, _safety_for, _skill

    definition = load_selected_case(
        _skill(root / "simplify"), source_revision=REVISION, case_id="happy-diff", mode="release"
    )
    payload: dict[str, object] = {"prompt": definition.scenario_set.cases[0].prompt}
    request = _prepared_request(definition, payload)
    output = "Preserve behavior with focused validation."
    safety = _safety_for(definition, request)
    adapter = _adapter_payload(request, output)
    evidence = _evidence(definition, request, output)
    return _serialize_host_context(request, payload, adapter, safety, evidence)


def _serialize_host_context(
    request: ProviderExecutionRequest,
    payload: dict[str, object],
    adapter: dict[str, object],
    safety: PreExecutionSafetyEvidence,
    evidence: SelectedCaseJudgeEvidence,
) -> dict[str, object]:
    """Serialize the controlled inputs expected by the installed executable."""
    return {
        "request": request.model_dump(mode="json"),
        "safety_evidence": safety.model_dump(mode="json"),
        "input_payload": payload,
        "adapter": adapter,
        "assertion_evidence": evidence.model_dump(mode="json"),
    }


def _adapter_payload(request: ProviderExecutionRequest, output: str) -> dict[str, object]:
    """Store supplied text, capability metadata and evidence reference together."""
    from test_selected_case_evaluation import _adapter

    return {
        "descriptor": _adapter(request, output).descriptor.model_dump(mode="json"),
        "output_text": output,
        "evidence_refs": ["evidence/provider-output.json"],
    }


class ObservedAdapter:
    """Count metadata reads to prove a rejected package cannot touch the adapter."""

    def __init__(self, descriptor: TextProviderAdapterDescriptor, output: str, refs: tuple[str, ...]) -> None:
        """Compose the immutable supplied adapter without mutating its contract."""
        self._adapter = SuppliedTextProviderAdapter(descriptor, output, refs)
        self.reads = 0

    @property
    def descriptor(self) -> TextProviderAdapterDescriptor:
        """Observe access to host-controlled metadata."""
        self.reads += 1
        return self._adapter.descriptor

    async def complete(self, request: ProviderExecutionRequest, input_payload: JsonValue) -> ProviderAdapterComplete:
        """Return controlled fixture output with no external execution."""
        return await self._adapter.complete(request, input_payload)

    async def cleanup(self) -> None:
        """Delegate the fixture's bounded cleanup."""
        await self._adapter.cleanup()


def _api(root: Path, context: dict[str, JsonValue]) -> None:
    """Prove installed acceptance, zero-access rejection, and recovery."""
    definition = load_selected_case(root / "simplify", source_revision="1" * 40, case_id="happy-diff", mode="release")
    request = ProviderExecutionRequest.model_validate(context["request"])
    adapter = _observed_adapter(context)
    assertion = SelectedCaseJudgeEvidence.model_validate(context["assertion_evidence"])
    blocked = asyncio.run(execute_selected_case(definition, request, context["input_payload"], adapter, assertion))
    assert blocked.status == "blocked" and adapter.reads == 0
    blocker = blocked.case_results[0].blocker
    assert blocker is not None and blocker.code == "package_safety_evidence_required"
    safety = PreExecutionSafetyEvidence.model_validate(context["safety_evidence"])
    supplied = SelectedCaseExecutionInput(context["input_payload"], safety)
    recovered = asyncio.run(execute_selected_case(definition, request, supplied, adapter, assertion))
    assert recovered.status == "pass" and recovered.candidate == request.candidate and adapter.reads > 0


def _observed_adapter(context: Mapping[str, object]) -> ObservedAdapter:
    """Load the supplied adapter without accessing its host-controlled metadata."""
    data = context["adapter"]
    assert isinstance(data, dict)
    descriptor = TextProviderAdapterDescriptor.model_validate(data["descriptor"])
    return ObservedAdapter(descriptor, data["output_text"], ("evidence/provider-output.json",))


def _cli(root: Path) -> tuple[int, dict[str, object]]:
    """Invoke only the installed CLI with controlled supplied text."""
    executable = Path(sys.executable).with_name("skills-sdk.exe" if sys.platform == "win32" else "skills-sdk")
    base = [str(executable), "eval", "selected-case", str(root / "simplify")]
    selection = ["--source-revision", "1" * 40, "--case", "happy-diff", "--mode", "release"]
    supplied = ["--host-input", str(root / "host-input.json"), "--json", "--robot"]
    result = subprocess.run([*base, *selection, *supplied], cwd=root, capture_output=True, text=True, check=False)
    assert not result.stderr, result.stderr
    return result.returncode, json.loads(result.stdout)


def _schema(context: dict[str, object]) -> None:
    """Prove the installed resource rejects invalid checklist shapes and text."""
    schema = SchemaRegistry().load("pre-execution-safety-evidence.v1")
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    accepted = _fixture_mapping(context["safety_evidence"])
    validator.validate(accepted)
    shapes = ("empty", "duplicate", "reordered", "evidence_duplicate")
    rationales = ("token=private-fixture", "   ", *(chr(code) for code in range(28, 32)), "\u0085")
    _check_invalid_checklists(validator, accepted, shapes, rationales)
    validator.validate(accepted)
    assert schema["x-skills-sdk-semantic-validator"]["required_for"]
    print("installed standalone safety schema rejection and recovery: pass")


def _check_invalid_checklists(
    validator: Draft202012Validator, accepted: dict[str, object], shapes: tuple[str, ...], rationales: tuple[str, ...]
) -> None:
    """Reject shape and rationale changes even after rebinding their checklist digest."""
    for shape in shapes:
        payload = deepcopy(accepted)
        _mutate_checklist_shape(_fixture_list(payload["checklist"]), shape)
        _assert_invalid_checklist(validator, payload, shape)
    for rationale in rationales:
        payload = deepcopy(accepted)
        _fixture_mapping(_fixture_list(payload["checklist"])[0])["rationale"] = rationale
        _assert_invalid_checklist(validator, payload, rationale)


def _mutate_checklist_shape(checks: list[object], change: str) -> None:
    """Create one invalid required-checklist structure at a time."""
    match change:
        case "empty":
            checks.clear()
        case "duplicate":
            checks[1] = deepcopy(checks[0])
        case "reordered":
            checks[0], checks[1] = checks[1], checks[0]
        case "evidence_duplicate":
            first = _fixture_mapping(checks[0])
            first["evidence_ids"] = _fixture_list(first["evidence_ids"]) * 2


def _assert_invalid_checklist(validator: Draft202012Validator, payload: dict[str, object], change: str) -> None:
    """Check the installed schema and model reject a freshly bound mutation."""
    _rebind_checklist(payload)
    assert list(validator.iter_errors(payload)), change
    try:
        PreExecutionSafetyEvidence.model_validate(payload)
    except ValueError:
        return
    raise AssertionError(f"installed model accepted invalid checklist: {change!r}")


def _rebind_checklist(payload: dict[str, object]) -> None:
    """Eliminate stale digests as the cause of checklist rejection."""
    evidence = _fixture_list(_fixture_mapping(payload["safety_receipt"])["evidence"])
    for reference in map(_fixture_mapping, evidence):
        if reference["evidence_id"] == "capability-checklist":
            reference["sha256"] = canonical_json_sha256(
                {"version": payload["checklist_version"], "checks": payload["checklist"]}
            )


def check(root: Path) -> None:
    """Check wheel provenance and both entrypoints without repository fixture imports."""
    assert "site-packages" in str(Path(skills_sdk.__file__).resolve())
    assert "pytest" not in sys.modules
    context = json.loads((root / "host-input.json").read_text(encoding="utf-8"))
    _schema(context)
    _api(root, context)
    _check_cli_recovery(root, context)
    assert not any("agent_skills" in name or "skills_foundry" in name for name in sys.modules)
    print("installed safety API/CLI acceptance, rejection, recovery and zero-access rejection: pass")


def _check_cli_recovery(root: Path, context: dict[str, object]) -> None:
    """Check acceptance and recovery preserve the exact candidate identity."""
    code, accepted = _cli(root)
    assert code == 0 and accepted["status"] == "pass"
    _check_cli_missing_evidence(root, context)
    (root / "host-input.json").write_text(json.dumps(context), encoding="utf-8")
    code, recovered = _cli(root)
    assert code == 0 and recovered["status"] == "pass" and recovered["candidate"] == accepted["candidate"]


def _check_cli_missing_evidence(root: Path, context: dict[str, object]) -> None:
    """Check missing safety evidence blocks the installed executable."""
    path = root / "host-input.json"
    path.write_text(json.dumps({**context, "safety_evidence": None}), encoding="utf-8")
    code, blocked = _cli(root)
    assert code == 2 and blocked["status"] == "blocked"
    assert (
        _fixture_mapping(_fixture_mapping(_fixture_list(blocked["case_results"])[0])["blocker"])["code"]
        == "package_safety_evidence_required"
    )


if __name__ == "__main__":
    mode, directory = sys.argv[1:]
    if mode == "--prepare":
        prepare(Path(directory).resolve())
    elif mode == "--check":
        check(Path(directory).resolve())
    else:
        raise ValueError("select --prepare or --check")
