"""Offline regressions for scoped evaluation, partial progress and source isolation."""
from copy import deepcopy
from dataclasses import replace
import inspect
import json
import socket

import pytest

from experiments.intent_loop.benchmark.dataset import (
    digest, json_digest, load_dataset, witness_scope,
)
from experiments.intent_loop.benchmark.grading import compare_grades, grade
from experiments.intent_loop.benchmark.live import (
    EVALUATOR_VERSION, _JUDGE_SYSTEM, _SOURCE_REVIEW, _SOURCE_REVISE,
    make_generate, make_judge,
)
from experiments.intent_loop.benchmark.runner import (
    CONDITIONS, Request, Response, Validation, run, summarize,
)
from experiments.intent_loop.benchmark.smoke import (
    BAD, GOOD, SOURCE, generate, judge, synthetic_item, validate,
)
from experiments.intent_loop.llm import Meter, MockChat


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("No live calls allowed")
    monkeypatch.setattr(socket.socket, "connect", forbidden)


def scoped_item():
    item = synthetic_item()
    row = item.annotation
    row["requirements"].append({
        "rid": "EVIDENCE", "kind": "interior", "priority": "must",
        "scope": "external", "text": "Real goods were inspected",
        "source_quote": "goods",
    })
    row["witnesses"].append({
        "wid": "FIN-N4", "expectation": "reject",
        "requirement_ids": ["EVIDENCE"],
        "description": "External inspection evidence is absent",
    })
    return replace(item, annotation_json=json.dumps(row))


@pytest.mark.parametrize("verdict", ["pass", "fail", "unknown", "external", "not_assessed", None])
def test_external_witness_visible_never_passed_or_in_protocol_gate(verdict):
    item = scoped_item()
    raw = judge(item, GOOD)
    if verdict is None:
        raw["witnesses"].pop()
    else:
        raw["witnesses"][-1]["verdict"] = verdict
    report = grade(item, GOOD, raw)
    assert report["faithful"]
    assert report["protocol_witnesses_pass"]
    external = report["external_witnesses"][0]
    assert external["wid"] == "FIN-N4"
    assert external["verdict"] == "not_assessed"
    assert external["reported_verdict"] == (verdict or "unknown")
    assert external in report["witnesses"]
    assert report["external_obligations"][0]["rid"] == "EVIDENCE"
    assert compare_grades(report, report) == "unchanged"


@pytest.mark.parametrize("explicit", [None, "mixed", "protocol"])
def test_mixed_witness_retains_protocol_obligation(explicit):
    item = scoped_item()
    row = item.annotation
    witness = row["witnesses"][-1]
    witness["requirement_ids"].append("ORDER")
    if explicit:
        witness["scope"] = explicit
    item = replace(item, annotation_json=json.dumps(row))
    raw = judge(item, GOOD)
    raw["witnesses"][-1]["verdict"] = "fail"
    report = grade(item, GOOD, raw)
    assert not report["faithful"]
    assert not report["external_witnesses"]
    mixed = report["witnesses"][-1]
    assert mixed["scope"] == "mixed"
    assert mixed["protocol_requirement_ids"] == ["ORDER"]
    assert mixed["external_assessment"] == "not_assessed"
    raw["witnesses"][-1]["verdict"] = "not_assessed"
    with pytest.raises(ValueError, match="Invalid witness verdict"):
        grade(item, GOOD, raw)


@pytest.mark.parametrize("refs, scope", [
    (["ORDER"], "external"), (["ORDER", "EVIDENCE"], "external"),
    (["EVIDENCE"], "protocol"), (["EVIDENCE"], "mixed"),
    (["ORDER"], "mixed"), (["ORDER"], "anything"),
])
def test_explicit_scope_cannot_discard_protocol_requirements(refs, scope):
    row = scoped_item().annotation
    witness = {**row["witnesses"][-1], "requirement_ids": refs, "scope": scope}
    with pytest.raises(ValueError, match="scope"):
        witness_scope(witness, row["requirements"])


def test_legacy_approval_hash_not_changed_by_scope_resolution(tmp_path):
    item = scoped_item()
    row = item.annotation
    source = tmp_path / "intent.txt"
    source.write_text(SOURCE, encoding="utf-8")
    row["source"] = {"path": source.name, "sha256": digest(source.read_bytes())}
    row["approval"] = {
        "status": "approved", "reviewer": "synthetic-test-only",
        "annotation_sha256": json_digest({k: v for k, v in row.items() if k != "approval"}),
    }
    original = deepcopy(row)
    path = tmp_path / "annotations.json"
    path.write_text(json.dumps({"schema_version": 1, "items": [row]}), encoding="utf-8")
    loaded = load_dataset(path, tmp_path)[0]
    grade(loaded, GOOD, judge(loaded, GOOD))
    assert loaded.annotation == original
    assert all("scope" not in w for w in loaded.annotation["witnesses"])
    assert loaded.annotation["approval"]["annotation_sha256"] == row["approval"]["annotation_sha256"]


def test_judge_prompt_orders_scope_and_guards_are_explicit():
    assert EVALUATOR_VERSION == "full-source-scoped-order-v4"
    assert "frozen annotation context (approval status as recorded)" in _JUDGE_SYSTEM
    assert "approved annotation" not in _JUDGE_SYSTEM
    for prompt in (_JUDGE_SYSTEM, _SOURCE_REVIEW, _SOURCE_REVISE):
        assert "the implementation may choose an order" in prompt
        assert "explicit concurrency or order-independence" in prompt
        assert "alternative branch" in prompt
        assert "does NOT permit invented guards" in prompt
        assert "thresholds" in prompt
    assert "if the sidecar is missing" in _JUDGE_SYSTEM
    item = scoped_item()
    llm = MockChat([json.dumps(judge(item, GOOD))])
    result = make_judge(llm, Meter(), "independent")(item, GOOD)
    assert not result.get("error")
    assert "[FIN-N4][scope=external]" in llm.calls[0][2]
    assert "protocol assessment IDs: none" in llm.calls[0][2]
    assert "Never\nmark them passed" in llm.calls[0][1]


@pytest.mark.parametrize("field", ["coverage", "witnesses"])
def test_protocol_unknown_still_fails_closed(field):
    item = scoped_item()
    raw = judge(item, GOOD)
    raw[field][0]["verdict"] = "unknown"
    report = grade(item, GOOD, raw)
    assert not report["faithful"]
    assert compare_grades(report, report) == "unknown"


def test_semantic_vector_detects_improvement_regression_and_tradeoff():
    item = synthetic_item()
    before = grade(item, BAD, judge(item, BAD))
    after = grade(item, GOOD, judge(item, GOOD))
    assert compare_grades(before, after) == "improved"
    assert compare_grades(after, before) == "worsened"
    assert compare_grades(after, deepcopy(after)) == "unchanged"
    after["ungrounded_additions"] = ["An invented authorization requirement"]
    assert compare_grades(before, after) == "mixed"
    before["contradictions"] = ["old fault 1", "old fault 2"]
    after = deepcopy(before)
    after["contradictions"] = ["a new fault"]
    assert compare_grades(before, after) == "mixed"
    after["contradictions"] = ["old fault 1"]
    assert compare_grades(before, after) == "improved"


def test_requirement_exchange_is_mixed_not_equal_recall():
    item = synthetic_item()
    row = item.annotation
    row["requirements"].append({**row["requirements"][0], "rid": "SECOND"})
    item = replace(item, annotation_json=json.dumps(row))
    raw = judge(item, GOOD)
    raw["coverage"].append({"rid": "SECOND", "verdict": "no", "evidence": "missing"})
    first = grade(item, GOOD, raw)
    raw["coverage"][0]["verdict"] = "no"
    raw["coverage"][1]["verdict"] = "yes"
    second = grade(item, GOOD, raw)
    assert first["coverage_recall"] == second["coverage_recall"]
    assert compare_grades(first, second) == "mixed"
    raw["coverage"][0]["verdict"] = "partial"
    assert compare_grades(second, grade(item, GOOD, raw)) == "improved"


@pytest.mark.parametrize("mutation", ["missing", "unknown", "ids", "annotation", "policy", "evaluator"])
def test_incomparable_grades_are_unknown(mutation):
    item = synthetic_item()
    before = grade(item, GOOD, judge(item, GOOD))
    after = deepcopy(before)
    if mutation == "missing":
        after = None
    elif mutation == "unknown":
        after["coverage"][0]["verdict"] = "unknown"
    elif mutation == "ids":
        after["coverage"][0]["rid"] = "OTHER"
    elif mutation == "annotation":
        after["annotation_sha256"] = "other"
    elif mutation == "policy":
        after["policy_version"] = "old"
    else:
        after["evaluator_version"] = "old"
    assert compare_grades(before, after) == "unknown"


def test_judge_cannot_hide_protocol_coverage_by_returning_scope_external():
    item = synthetic_item()
    raw = judge(item, GOOD)
    raw["coverage"][0]["scope"] = "external"
    with pytest.raises(ValueError, match="Coverage scope conflicts with annotation"):
        grade(item, GOOD, raw)


def _run(tmp_path, **overrides):
    options = dict(
        items=(synthetic_item(),), generate=generate, judge=judge,
        validate=validate, out=tmp_path / "run", fixture=True,
        generator_id="fixture", judge_id="synthetic-oracle-v1",
        validator_id="fixture", frozen_config={},
    )
    options.update(overrides)
    return run(**options)


def test_paired_partial_metrics_keep_full_yield_and_failures(tmp_path):
    def sometimes_failing(request):
        if request.stage == "generic_revision":
            return Response(error="timeout")
        return generate(request)
    summary = _run(tmp_path, generate=sometimes_failing)
    pair = summary["paired_vs_one_shot"]
    assert pair["faithfulness_repair"]["semantic_change"]["improved"] == 1
    assert pair["faithfulness_repair"]["wins"] == 1
    assert pair["faithfulness_repair"]["compiler_validity_change"]["unchanged"] == 1
    assert pair["generic_revision"]["semantic_change"]["unknown"] == 1
    for arm in CONDITIONS[1:]:
        assert pair[arm]["n"] == sum(pair[arm]["semantic_change"].values()) == 1
    assert summary["arms"]["generic_revision"]["attempted"] == 1


def test_grader_failure_does_not_hide_compiler_improvement(tmp_path):
    def unavailable(item, candidate):
        return {"judge": "synthetic-oracle-v1", "error": "offline failure"}
    summary = _run(tmp_path, judge=unavailable,
                   validate=lambda c, g: Validation(c == GOOD, True, "fixture"))
    result = summary["paired_vs_one_shot"]["faithfulness_repair"]
    assert result["semantic_change"]["unknown"] == 1
    assert result["compiler_validity_change"]["improved"] == 1
    assert result["wins"] == 0


def test_compiler_validity_tradeoff_is_separate(tmp_path):
    _run(tmp_path)
    cells = [json.loads(line) for line in (tmp_path / "run" / "cells.jsonl").read_text().splitlines()]
    initial = next(c for c in cells if c["condition"] == "one_shot")
    initial["validation"] = {"structure": True, "refinements": False}
    repaired = next(c for c in cells if c["condition"] == "faithfulness_repair")
    repaired["validation"] = {"structure": False, "refinements": True}
    report = summarize(cells)["paired_vs_one_shot"]["faithfulness_repair"]
    assert report["compiler_validity_change"]["mixed"] == 1
    assert report["semantic_change"]["improved"] == 1


def write_yaml_dataset(tmp_path, raw, source_format="yaml_intent"):
    source = tmp_path / "case.yaml"
    source.write_text(raw, encoding="utf-8")
    row = synthetic_item().annotation
    row["source"] = {"path": source.name, "sha256": digest(source.read_bytes())}
    if source_format is not None:
        row["source"]["format"] = source_format
    path = tmp_path / "annotations.json"
    path.write_text(json.dumps({"schema_version": 1, "items": [row]}), encoding="utf-8")
    return path


def test_yaml_intent_isolation_hashes_full_source_and_leaks_nothing(tmp_path):
    raw = (f"intent: {SOURCE}\ngoals: SECRET_GOAL\n"
           "role_descriptions: SECRET_DESCRIPTION\nprotocol: SECRET_PROTOCOL\n")
    path = write_yaml_dataset(tmp_path, raw)
    item = load_dataset(path, tmp_path, allow_draft=True)[0]
    assert item.intent == SOURCE
    assert item.annotation["source"]["sha256"] == digest((tmp_path / "case.yaml").read_bytes())
    llm = MockChat(lambda system, user: GOOD)
    adapter = make_generate(llm, Meter())
    for stage in ("draft", "faithfulness_feedback", "faithfulness_repair"):
        adapter(Request(item.intent, stage, 0, GOOD, "Review"))
    assert "SECRET_" not in json.dumps(llm.calls)
    data = json.loads(path.read_text())
    data["items"][0]["requirements"][0]["source_quote"] = "SECRET_GOAL"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="Unverifiable source quote"):
        load_dataset(path, tmp_path, allow_draft=True)
    path = write_yaml_dataset(tmp_path, raw)
    (tmp_path / "case.yaml").write_text(raw.replace("SECRET_GOAL", "changed"), encoding="utf-8")
    with pytest.raises(ValueError, match="Source hash changed"):
        load_dataset(path, tmp_path, allow_draft=True)


@pytest.mark.parametrize("raw", ["[]", "null", "intent: ''", "intent: 5", "goals: hello"])
def test_yaml_requires_mapping_and_nonempty_string_intent(tmp_path, raw):
    path = write_yaml_dataset(tmp_path, raw)
    with pytest.raises(ValueError, match="mapping|intent"):
        load_dataset(path, tmp_path, allow_draft=True)


@pytest.mark.parametrize("source_format", [None, "text"])
def test_legacy_raw_text_is_unchanged(tmp_path, source_format):
    raw = f"intent: {SOURCE}\ngoals: legacy-visible\n"
    path = write_yaml_dataset(tmp_path, raw, source_format)
    assert load_dataset(path, tmp_path, allow_draft=True)[0].intent == raw


def test_bad_format_and_scope_rejected_by_loader(tmp_path):
    path = write_yaml_dataset(tmp_path, SOURCE, "invented")
    with pytest.raises(ValueError, match="Unsupported source format"):
        load_dataset(path, tmp_path, allow_draft=True)
    path = write_yaml_dataset(tmp_path, SOURCE, None)
    data = json.loads(path.read_text())
    data["items"][0]["witnesses"][0]["scope"] = "external"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="scope"):
        load_dataset(path, tmp_path, allow_draft=True)


def test_existing_public_call_signatures_are_unchanged():
    assert list(inspect.signature(make_generate).parameters) == [
        "llm", "meter", "method", "training_pack"]
    assert list(inspect.signature(make_judge).parameters) == ["llm", "meter", "judge_id"]
    assert list(inspect.signature(grade).parameters) == ["item", "candidate", "judgment"]
    assert list(inspect.signature(load_dataset).parameters) == ["path", "repo_root", "allow_draft"]
    assert list(inspect.signature(Request).parameters) == [
        "intent", "stage", "round", "candidate", "feedback"]
