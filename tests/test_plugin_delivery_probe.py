"""Candidate-specific delivery is a capture check, independent of matched scoring."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest
from test_matched_plugin_context import _plugin, _prepared

from skills_sdk import evaluation
from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation import prepare_matched_plugin_context

_OLD = ("references/documentation-quality.md",)
_NEW = ("references/runbook-review.md",)
_SPLIT = ("references/a.md", "references/b.md")


def _variant(directory: Path, paths: tuple[str, ...]) -> tuple:
    directory.mkdir()
    root = _plugin(directory)
    for path in paths:
        (root / path).write_text(f"Guidance for {path}", encoding="utf-8")
    definition, context = _prepared(root, ("skills/alpha",))
    return definition, replace(context, reference_paths=paths)


def _probe(pair: tuple, name: str) -> object:
    definition, context = pair
    return evaluation.prepare_plugin_delivery_probe(
        definition, context, variant=name, expected_candidate=context.validation.candidate
    )


@pytest.mark.parametrize(("left", "right"), [(_OLD, _NEW), (_OLD, _SPLIT), (_SPLIT, _NEW)])
def test_independent_delivery(tmp_path: Path, left: tuple, right: tuple) -> None:
    baseline = _variant(tmp_path / "before", left)
    candidate = _variant(tmp_path / "after", right)
    first = _probe(baseline, "baseline")
    second = _probe(candidate, "candidate")
    assert first != second and first.input_sha256 != second.input_sha256
    assert first == _probe(baseline, "baseline")
    assert first.documents[1:] == tuple((p, sha256(f"Guidance for {p}".encode()).hexdigest()) for p in left)
    payload = prepare_matched_plugin_context(*candidate)
    assert second.input_sha256 == canonical_json_sha256(payload)
    assert tuple(path for path, _ in second.documents) == ("skills/alpha/SKILL.md", *right)
    assert first.check_contract_sha256 == second.check_contract_sha256
    _assert_delivery_binding(first, second, payload, baseline)


def _assert_delivery_binding(first: object, second: object, payload: object, baseline: tuple) -> None:
    with pytest.raises(ContractError, match="delivery"):
        first.verify_input("candidate", payload)
    second.verify_input("candidate", payload)
    with pytest.raises(ContractError, match="delivery"):
        second.verify_input("candidate", prepare_matched_plugin_context(*baseline))
    assert first.variant == "baseline" and second.variant == "candidate"


@pytest.mark.parametrize(
    "paths",
    [_NEW, ("../x.md",), ("references//shared.md",), ("references/hidden-evals.md",), _SPLIT[::-1], _OLD * 2, ()],
)
def test_wrong_variant_or_unsafe_selection(tmp_path: Path, paths: tuple) -> None:
    definition, context = _variant(tmp_path / "before", _OLD)
    with pytest.raises(ContractError):
        _probe((definition, replace(context, reference_paths=paths)), "baseline")


def test_swapped_identity_and_changed_capture(tmp_path: Path) -> None:
    _, baseline = _variant(tmp_path / "before", _OLD)
    definition, context = _variant(tmp_path / "after", _NEW)
    with pytest.raises(ContractError, match="delivery"):
        evaluation.prepare_plugin_delivery_probe(
            definition, context, variant="baseline", expected_candidate=baseline.validation.candidate
        )
    frozen = _probe((definition, context), "candidate")
    (context.root / _NEW[0]).write_text("changed", encoding="utf-8")
    with pytest.raises(ContractError):
        _probe((definition, context), "candidate")
    updated, fresh = _prepared(context.root, ("skills/alpha",))
    current = _probe((updated, replace(fresh, reference_paths=_NEW)), "candidate")
    assert frozen.candidate != current.candidate
    assert frozen.input_sha256 != current.input_sha256


def test_shared_capture_can_be_probed_with_different_selections(tmp_path: Path) -> None:
    definition, context = _variant(tmp_path / "before", _SPLIT)
    complete = _probe((definition, context), "baseline")
    partial_context = replace(context, reference_paths=_SPLIT[:1])
    partial = _probe((definition, partial_context), "baseline")
    assert complete.candidate == partial.candidate
    assert complete.input_sha256 != partial.input_sha256
    with pytest.raises(ContractError, match="delivery"):
        complete.verify_input("baseline", prepare_matched_plugin_context(definition, partial_context))


def test_variant_label_is_checked_even_for_identical_bytes(tmp_path: Path) -> None:
    pair = _variant(tmp_path / "before", _OLD)
    probe = _probe(pair, "baseline")
    observed = prepare_matched_plugin_context(*pair)
    probe.verify_input("baseline", observed)
    with pytest.raises(ContractError, match="delivery"):
        probe.verify_input("candidate", observed)


@pytest.mark.parametrize("variant", ["other", " candidate", "", None])
def test_unknown_variant_cannot_default_to_candidate(tmp_path: Path, variant: object) -> None:
    pair = _variant(tmp_path / "before", _OLD)
    with pytest.raises(ContractError, match="delivery"):
        _probe(pair, variant)


def test_hidden_material_is_absent_even_when_present_in_capture(tmp_path: Path) -> None:
    pair = _variant(tmp_path / "before", _OLD)
    probe = _probe(pair, "baseline")
    payload = prepare_matched_plugin_context(*pair)
    assert "secret label" not in str(payload)
    assert "Bound evidence." not in str(payload)
    assert "Guidance for" not in repr(probe)
    assert "hidden-evals" not in repr(probe)
    payload["plugin_context"]["documents"].append({"text": "secret label"})
    with pytest.raises(ContractError, match="delivery"):
        probe.verify_input("baseline", payload)


@pytest.mark.parametrize("field", ["text", "sha256", "path"])
def test_modified_observed_document_is_rejected(tmp_path: Path, field: str) -> None:
    pair = _variant(tmp_path / "after", _NEW)
    probe = _probe(pair, "candidate")
    observed = prepare_matched_plugin_context(*pair)
    observed["plugin_context"]["documents"][-1][field] = "changed"
    with pytest.raises(ContractError, match="delivery"):
        probe.verify_input("candidate", observed)


def test_driver_from_other_root_cannot_supply_the_probe(tmp_path: Path) -> None:
    old_definition, _ = _variant(tmp_path / "before", _OLD)
    _, new_context = _variant(tmp_path / "after", _NEW)
    with pytest.raises(ContractError, match="driver"):
        _probe((old_definition, new_context), "candidate")


def test_reordered_documents_break_the_input_binding(tmp_path: Path) -> None:
    pair = _variant(tmp_path / "after", _SPLIT)
    probe = _probe(pair, "candidate")
    payload = prepare_matched_plugin_context(*pair)
    payload["plugin_context"]["documents"].reverse()
    with pytest.raises(ContractError, match="delivery"):
        probe.verify_input("candidate", payload)
