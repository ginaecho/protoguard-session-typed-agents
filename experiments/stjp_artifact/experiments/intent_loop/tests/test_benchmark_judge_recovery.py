"""Offline replay of captured final judgments; never modifies the campaign."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import socket
from types import SimpleNamespace

import pytest

from experiments.intent_loop.benchmark.dataset import Item, digest, json_digest, witness_scope
from experiments.intent_loop.benchmark.grading import compare_grades, grade, normalize_judgment
from experiments.intent_loop.benchmark.live import (
    EVALUATOR_VERSION, REPLAY_EVALUATOR_VERSION, make_judge, replay_judgment,
    make_continuation_judge,
)
from experiments.intent_loop.benchmark.smoke import GOOD, judge
from experiments.intent_loop.llm import Meter, MockChat
from experiments.intent_loop.tests.test_benchmark_scoped import scoped_item


ROOT = Path(__file__).resolve().parents[3]
CAPTURE = ROOT / ".copilot" / "faithfulness_all_cases_20_20260915"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Captured judgment replay must never call a model")
    monkeypatch.setattr(socket.socket, "connect", forbidden)


def captured_records(campaign=CAPTURE):
    """Read hash-bound frozen annotations, original sources and candidates."""
    import yaml

    manifest = json.loads((campaign / "campaign.json").read_text(encoding="utf-8"))
    items = {}
    for annotation in manifest["identity"]["annotations"]:
        raw = (ROOT / annotation["source"]["path"]).read_bytes()
        assert digest(raw) == annotation["source"]["sha256"]
        intent = raw.decode("utf-8-sig").replace("\r\n", "\n")
        if annotation["source"].get("format") == "yaml_intent":
            intent = yaml.safe_load(intent)["intent"]
        items[annotation["item_id"]] = Item(
            annotation["item_id"], annotation["family"], annotation["split"],
            intent, json.dumps(annotation),
        )
    candidates = {}
    for path in campaign.glob("jobs/*/*/*/attempts.jsonl"):
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            candidate = row["candidate"]
            candidates[digest(candidate.encode())] = candidate
    for path in sorted(campaign.glob("cache/judging/*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        if "value" not in entry:
            continue
        old = entry["value"]
        item = items[old["item_id"]]
        assert old["annotation_sha256"] == json_digest(item.annotation)
        candidate = candidates[old["candidate_sha256"]]
        yield path, item, candidate, old


def replay(item, candidate, raw_reply):
    return make_judge(MockChat([raw_reply]), Meter(), "offline-captured-judge")(
        item, candidate)


def test_real_captured_external_coverage_replays_without_grading_error():
    if not CAPTURE.exists():
        pytest.skip("Local interrupted-campaign captures not installed")
    for _, item, candidate, old in captured_records():
        if old.get("error"):
            result = replay(item, candidate, old["raw_reply"])
            assert not result.get("error"), result.get("error")
            assert result["raw_reply"] == old["raw_reply"]
            grade(item, candidate, result)
            break
    else:
        pytest.fail("Expected the original captured evaluator failure")


def test_minimized_captured_external_row_is_context_not_protocol_credit():
    item = scoped_item()
    raw = judge(item, GOOD)
    # Verbatim evidence/verdict from the captured PR_MERGE-05 row; only the ID
    # is mapped to this portable fixture's frozen external requirement.
    external = {
        "rid": "EVIDENCE", "verdict": "unknown",
        "evidence": "This is an external requirement: neither the protocol nor "
        "the `SecurityCleared` guard can establish that an actual security "
        "review occurred or that the software is secure.",
    }
    raw["coverage"].append(external)
    reply = json.dumps(raw)
    result = replay(item, GOOD, reply)
    assert not result.get("error"), result.get("error")
    assert result["raw_reply"] == reply
    report = grade(item, GOOD, result)
    assert report["faithful"]
    assert len(report["coverage"]) == len(raw["coverage"]) - 1
    assert report["external_assessments"][0]["reported_verdict"] == "unknown"
    assert report["external_assessments"][0]["verdict"] == "not_assessed"
    assert report["external_assessments"][0]["evidence"] == external["evidence"]


def external_reply():
    item = scoped_item()
    raw = judge(item, GOOD)
    raw["coverage"].append({
        "rid": "EVIDENCE", "verdict": "unknown", "evidence": "External fact, not certified",
    })
    return item, raw


@pytest.mark.parametrize("verdict", ["yes", "partial", "no", "unknown", "external", "not_assessed"])
def test_external_reported_verdict_is_preserved_but_never_certified(verdict):
    item, raw = external_reply()
    raw["coverage"][-1]["verdict"] = verdict
    original = deepcopy(raw)
    normalized = normalize_judgment(item, raw)
    assert normalize_judgment(item, normalized) == normalized
    assert raw == original
    report = grade(item, GOOD, normalized)
    assert report["faithful"]
    assert report["external_assessments"][0]["reported_verdict"] == verdict
    assert report["external_assessments"][0]["scope"] == "external"
    assert report["external_assessments"][0]["verdict"] == "not_assessed"
    assert compare_grades(report, grade(item, GOOD, judge(item, GOOD))) == "unchanged"


@pytest.mark.parametrize("mutation", [
    "unknown", "duplicate_external", "duplicate_protocol", "cross_list_duplicate",
    "external_bad_scope", "protocol_bad_scope", "protocol_in_external",
    "external_bad_verdict", "protocol_not_assessed", "blank_evidence",
    "nonstring_evidence", "missing_rid", "row_not_object", "unhashable_rid",
    "external_not_list", "witness_bad_scope", "witness_not_assessed",
    "witness_unknown", "witness_duplicate", "witness_blank_evidence",
    "missing_faults", "invalid_faults", "missing_coverage", "missing_witnesses",
])
def test_external_normalization_does_not_mask_any_protocol_or_schema_error(mutation):
    item, raw = external_reply()
    if mutation == "unknown":
        raw["coverage"][0]["rid"] = "UNKNOWN-ID"
    elif mutation == "duplicate_external":
        raw["coverage"].append(deepcopy(raw["coverage"][-1]))
    elif mutation == "duplicate_protocol":
        raw["coverage"].append(deepcopy(raw["coverage"][0]))
    elif mutation == "cross_list_duplicate":
        raw["external_assessments"] = [deepcopy(raw["coverage"][-1])]
    elif mutation == "external_bad_scope":
        raw["coverage"][-1]["scope"] = "protocol"
    elif mutation == "protocol_bad_scope":
        raw["coverage"][0]["scope"] = "external"
    elif mutation == "protocol_in_external":
        raw["external_assessments"] = [raw["coverage"].pop(0)]
    elif mutation == "external_bad_verdict":
        raw["coverage"][-1]["verdict"] = "pass"
    elif mutation == "protocol_not_assessed":
        raw["coverage"][0]["verdict"] = "not_assessed"
    elif mutation == "blank_evidence":
        raw["coverage"][-1]["evidence"] = " "
    elif mutation == "nonstring_evidence":
        raw["coverage"][-1]["evidence"] = ["claim"]
    elif mutation == "missing_rid":
        del raw["coverage"][-1]["rid"]
    elif mutation == "row_not_object":
        raw["coverage"].append(None)
    elif mutation == "unhashable_rid":
        raw["coverage"][-1]["rid"] = []
    elif mutation == "external_not_list":
        raw["external_assessments"] = {}
    elif mutation == "witness_bad_scope":
        raw["witnesses"][0]["scope"] = "external"
    elif mutation == "witness_not_assessed":
        raw["witnesses"][0]["verdict"] = "not_assessed"
    elif mutation == "witness_unknown":
        raw["witnesses"][0]["wid"] = "UNKNOWN-ID"
    elif mutation == "witness_duplicate":
        raw["witnesses"].append(deepcopy(raw["witnesses"][0]))
    elif mutation == "witness_blank_evidence":
        raw["witnesses"][0]["evidence"] = ""
    elif mutation == "missing_faults":
        del raw["contradictions"]
    elif mutation == "invalid_faults":
        raw["contradictions"] = [{}]
    elif mutation == "missing_coverage":
        del raw["coverage"]
    elif mutation == "missing_witnesses":
        del raw["witnesses"]
    result = replay(item, GOOD, json.dumps(raw))
    assert result.get("error"), mutation
    with pytest.raises(ValueError):
        grade(item, GOOD, raw)


@pytest.mark.parametrize("reply", ["not json", "[]", "null", '{"coverage":'])
def test_parser_errors_stay_errors(reply):
    result = replay(scoped_item(), GOOD, reply)
    assert result.get("error")
    assert result["raw_reply"] == reply


@pytest.mark.parametrize("field", [
    "contradictions", "ungrounded_additions", "overconstraints", "coverage", "witnesses",
])
def test_external_context_cannot_erase_protocol_failures(field):
    item, raw = external_reply()
    if field == "coverage":
        raw[field][0]["verdict"] = "no"
    elif field == "witnesses":
        raw[field][0]["verdict"] = "fail"
    else:
        raw[field] = ["A concrete protocol fault remains."]
    result = replay(item, GOOD, json.dumps(raw))
    assert not result.get("error")
    report = grade(item, GOOD, result)
    assert not report["faithful"]
    if field == "coverage":
        assert report[field] == raw[field][:-1]
    else:
        assert report[field]


def test_error_flag_cannot_be_discarded_despite_otherwise_valid_fields():
    item, raw = external_reply()
    raw["error"] = "The evaluator could not complete its assessment"
    result = replay(item, GOOD, json.dumps(raw))
    assert result.get("error")
    with pytest.raises(ValueError, match="evaluator error"):
        grade(item, GOOD, raw)


def test_missing_protocol_rows_are_unknown_not_recovered_as_pass():
    item, raw = external_reply()
    raw["coverage"] = raw["coverage"][-1:]
    raw["witnesses"] = []
    result = replay(item, GOOD, json.dumps(raw))
    assert not result.get("error")
    report = grade(item, GOOD, result)
    assert not report["faithful"]
    assert report["coverage_recall"] == 0
    assert compare_grades(report, report) == "unknown"


def test_explicit_external_section_and_enumerated_prompt_allowlists():
    item, raw = external_reply()
    raw["external_assessments"] = [raw["coverage"].pop()]
    raw["external_assessments"][0]["verdict"] = "not_assessed"
    llm = MockChat([json.dumps(raw)])
    result = make_judge(llm, Meter(), "independent")(item, GOOD)
    assert not result.get("error")
    assert EVALUATOR_VERSION == "full-source-scoped-order-v4"
    system, user = llm.calls[0][1:3]
    assert "ONLY those IDs" in system
    block = user.split("=== PROTOCOL COVERAGE ID ALLOWLIST (coverage.rid only) ===\n")[1]
    assert json.loads(block.split("\n\n", 1)[0]) == ["ORDER"]
    block = user.split("=== EXTERNAL CONTEXT ID ALLOWLIST (never coverage.rid) ===\n")[1]
    assert json.loads(block.split("\n\n", 1)[0]) == ["EVIDENCE"]
    assert "explicit concurrency or order-independence" in system
    assert "the implementation may choose an order" in system
    assert "does NOT permit invented guards" in system


def saved_fixture():
    item, raw = external_reply()
    saved = {
        **raw, "raw_reply": json.dumps(raw),
        "evaluator_version": "full-source-scoped-order-v3",
        "source_sha256": digest(item.intent.encode()),
        "source_file_sha256": item.annotation["source"]["sha256"],
        "system_prompt_sha256": "original-prompt",
        "user_prompt_sha256": "original-user-prompt",
        "usage": {"tokens_in": 100, "tokens_out": 200, "usd": None},
        "error": "ValueError: Unknown or duplicate coverage ID: EVIDENCE",
    }
    return item, saved


def test_replay_is_bound_preserves_provenance_and_has_distinct_identity():
    item, saved = saved_fixture()
    original = deepcopy(saved)
    result = replay_judgment(item, GOOD, saved)
    assert not result.get("error")
    assert saved == original
    for key in ("raw_reply", "usage", "system_prompt_sha256", "user_prompt_sha256"):
        assert result[key] == saved[key]
    assert result["recovery"]["original_error"] == saved["error"]
    assert result["recovery"]["saved_judgment_sha256"] == json_digest(saved)
    assert result["recovery"]["new_model_calls"] == 0
    assert result["evaluator_version"] == REPLAY_EVALUATOR_VERSION != EVALUATOR_VERSION
    old_success = deepcopy(saved)
    old_success.pop("error")
    assert replay_judgment(item, GOOD, old_success)["judge"] == result["judge"]
    report = grade(item, GOOD, result)
    other_model = deepcopy(report)
    other_model["judge"] = "different-model"
    assert compare_grades(report, other_model) == "unknown"
    fresh = replay(item, GOOD, saved["raw_reply"])
    assert compare_grades(report, grade(item, GOOD, fresh)) == "unknown"


@pytest.mark.parametrize("field", [
    "item_id", "annotation_sha256", "candidate_sha256", "source_sha256",
    "source_file_sha256", "judge", "raw_reply", "evaluator_version",
])
def test_replay_refuses_missing_bindings_or_provenance(field):
    item, saved = saved_fixture()
    saved.pop(field)
    with pytest.raises(ValueError):
        replay_judgment(item, GOOD, saved)


def test_replay_rejects_true_errors_after_external_normalization():
    item, saved = saved_fixture()
    obj = json.loads(saved["raw_reply"])
    obj["coverage"].append(deepcopy(obj["coverage"][0]))
    saved["raw_reply"] = json.dumps(obj)
    result = replay_judgment(item, GOOD, saved)
    assert "duplicate" in result["error"]
    with pytest.raises(ValueError):
        grade(item, GOOD, result)


def audit_captured(campaign=CAPTURE, output=None):
    """Audit every original raw reply, plus every finalized cell, without calls."""
    from experiments.intent_loop.schema import parse_json_block

    records = []
    errors, rows, issues, cell_errors = Counter(), Counter(), Counter(), Counter()
    reports = {}
    for path, item, candidate, saved in captured_records(campaign):
        original_bytes = path.read_bytes()
        if saved.get("error"):
            errors[saved["error"]] += 1
        obj = parse_json_block(saved["raw_reply"])
        reqs = {r["rid"]: r["scope"] for r in item.annotation["requirements"]}
        scopes = {w["wid"]: witness_scope(w, item.annotation["requirements"])
                  for w in item.annotation["witnesses"]}
        for field, key, allowlist in (
            ("coverage", "rid", reqs), ("witnesses", "wid", scopes),
        ):
            seen = set()
            for row in obj[field]:
                rid = row[key]
                if rid in seen:
                    issues[f"duplicate_{field}_id"] += 1
                seen.add(rid)
                if rid not in allowlist:
                    issues[f"unknown_{field}_id"] += 1
                rows[f"{field}:{allowlist.get(rid, 'unknown')}:{row['verdict']}"] += 1
        current = replay_judgment(item, candidate, saved)
        live_replay = replay(item, candidate, saved["raw_reply"])
        assert current.get("error") == live_replay.get("error")
        report = None if current.get("error") else grade(item, candidate, current)
        if current.get("error"):
            issues[current["error"]] += 1
        reports[(item.item_id, saved["candidate_sha256"])] = report
        assert path.read_bytes() == original_bytes
        records.append({
            "path": str(path.relative_to(ROOT)),
            "cache_file_sha256": digest(original_bytes),
            "item_id": item.item_id,
            "candidate_sha256": saved["candidate_sha256"],
            "original_error": saved.get("error"),
            "replay_error": current.get("error"),
            "external_assessments": (report or {}).get("external_assessments", []),
            "faithful": (report or {}).get("faithful"),
        })
    cells = []
    ignored = {"judge", "evaluator_version", "external_assessments"}
    for path in campaign.glob("jobs/*/*/*/cells.jsonl"):
        for line in path.read_text(encoding="utf-8").splitlines():
            cell = json.loads(line)
            if cell.get("grading_error"):
                cell_errors[cell["grading_error"]] += 1
            report = reports.get((cell["item_id"], cell["candidate_sha256"]))
            if cell.get("grade") is not None:
                assert report is not None
                assert {k: v for k, v in cell["grade"].items() if k not in ignored} == {
                    k: v for k, v in report.items() if k not in ignored
                }, f"Previously successful grade changed: {cell['item_id']}"
            cells.append({
                "item_id": cell["item_id"], "trial": cell["trial"],
                "condition": cell["condition"],
                "original_grading_error": cell.get("grading_error"),
                "replay_valid": report is not None,
            })
    summary = {
        "unique_captured_judgments": len(records),
        "unique_original_errors": sum(errors.values()),
        "unique_recovered_errors": sum(
            bool(r["original_error"]) and not r["replay_error"] for r in records),
        "unique_still_invalid": sum(bool(r["replay_error"]) for r in records),
        "original_successful_judgments": len(records) - sum(errors.values()),
        "finalized_cells": len(cells),
        "finalized_cell_errors": sum(cell_errors.values()),
        "recovered_cell_errors": sum(
            bool(c["original_grading_error"]) and c["replay_valid"] for c in cells),
        "finalized_cells_still_invalid": sum(not c["replay_valid"] for c in cells),
        "previously_successful_cell_grades_unchanged": len(cells) - sum(cell_errors.values()),
        "new_model_calls": 0,
        "original_errors": dict(errors), "cell_errors": dict(cell_errors),
        "all_raw_row_classes": dict(rows), "additional_issues": dict(issues),
    }
    result = {"summary": summary, "judgments": records, "cells": cells}
    if output is not None:
        output = Path(output)
        assert output.resolve().is_relative_to(ROOT)
        assert not output.resolve().is_relative_to(campaign.resolve())
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def test_all_real_captures_recover_and_successes_keep_identical_scores():
    if not CAPTURE.exists():
        pytest.skip("Local interrupted-campaign captures not installed")
    summary = audit_captured()["summary"]
    assert summary["unique_captured_judgments"] == 108
    assert summary["unique_original_errors"] == summary["unique_recovered_errors"] == 46
    assert summary["unique_still_invalid"] == 0
    assert summary["finalized_cells"] == 124
    assert summary["finalized_cell_errors"] == summary["recovered_cell_errors"] == 53
    assert summary["finalized_cells_still_invalid"] == 0
    assert summary["additional_issues"] == {}


def test_continuation_reuses_captured_v3_prompt_bytes_and_replay_identity():
    if not CAPTURE.exists():
        pytest.skip("Local interrupted-campaign captures not installed")
    frozen = json.loads((CAPTURE / "campaign.json").read_text(encoding="utf-8"))
    system = frozen["identity"]["frozen_config"]["prompts"]["_JUDGE_SYSTEM"]
    for _, item, candidate, saved in captured_records():
        config = {"evaluator_version": saved["evaluator_version"],
                  "judge_id": saved["judge"], "system_prompt": system}
        normalized_id = saved["judge"] + "+external-scope-normalization-v1"
        llm = MockChat([saved["raw_reply"]])
        continued = make_continuation_judge(llm, Meter(), config)(item, candidate)
        historical = replay_judgment(item, candidate, saved)
        assert not continued.get("error")
        assert digest(llm.calls[0][1].encode()) == saved["system_prompt_sha256"]
        assert digest(llm.calls[0][2].encode()) == saved["user_prompt_sha256"]
        assert continued["judge"] == historical["judge"] == normalized_id
        assert continued["evaluator_version"] == historical["evaluator_version"]
        assert grade(item, candidate, continued) == grade(item, candidate, historical)


def continuation_config():
    return {
        "evaluator_version": "full-source-scoped-order-v3",
        "judge_id": "live-judge-testjudge-full-source-scoped-order-v3",
        "system_prompt": "Frozen original v3 system supplied by the campaign",
    }


def test_continuation_preserves_new_measured_call_and_normalizes_without_another():
    config = continuation_config()
    item, raw = external_reply()
    meter = Meter()

    class MeasuredChat:
        def complete(self, system, user, *, stage):
            meter.add(stage, len(system) + len(user), 100,
                      SimpleNamespace(prompt_tokens=123, completion_tokens=456), "testjudge")
            return json.dumps(raw)

    result = make_continuation_judge(MeasuredChat(), meter, config)(item, GOOD)
    assert not result.get("error")
    assert result["usage"] == {"tokens_in": 123, "tokens_out": 456, "usd": None}
    assert meter.calls == meter.measured_calls == 1
    assert result["recovery"]["new_model_calls"] == 0
    assert result["recovery"]["original_evaluator_version"] == config["evaluator_version"]
    assert result["system_prompt_sha256"] == digest(config["system_prompt"].encode())
    assert result["raw_reply"] == json.dumps(raw)


def test_continuation_preserves_raw_transport_failure_and_unknown_usage():
    config = continuation_config()
    meter = Meter()

    class FailingChat:
        def complete(self, system, user, *, stage):
            raise TimeoutError("Original transport timeout")

    result = make_continuation_judge(FailingChat(), meter, config)(scoped_item(), GOOD)
    assert result["raw_reply"] == ""
    assert result["error"] == "TimeoutError: Original transport timeout"
    assert result["recovery"]["original_error"] == result["error"]
    assert result["usage"] == {"tokens_in": None, "tokens_out": None, "usd": None}
    assert result["evaluator_version"] == REPLAY_EVALUATOR_VERSION
    assert result["judge"] == config["judge_id"] + "+external-scope-normalization-v1"


@pytest.mark.parametrize("reply", ["", "not JSON"])
def test_continuation_empty_and_malformed_reply_stay_fail_closed(reply):
    config = continuation_config()
    result = make_continuation_judge(MockChat([reply]), Meter(), config)(scoped_item(), GOOD)
    assert result["error"]
    assert result["raw_reply"] == reply
    assert result["evaluator_version"] == REPLAY_EVALUATOR_VERSION
    with pytest.raises(ValueError):
        grade(scoped_item(), GOOD, result)


def test_unexpected_replay_bug_propagates(monkeypatch):
    from experiments.intent_loop.benchmark import live

    item, saved = saved_fixture()

    def broken(*args):
        raise RuntimeError("Unexpected evaluator implementation bug")

    monkeypatch.setattr(live, "_judge_fields", broken)
    with pytest.raises(RuntimeError, match="implementation bug"):
        replay_judgment(item, GOOD, saved)
    config = continuation_config()
    with pytest.raises(RuntimeError, match="implementation bug"):
        make_continuation_judge(
            MockChat([saved["raw_reply"]]), Meter(), config)(item, GOOD)


def build_fake_adapters(monkeypatch, config=None):
    from experiments.intent_loop import settings
    from experiments.intent_loop.benchmark import live

    monkeypatch.setattr(settings, "load", lambda: SimpleNamespace(is_usable=lambda: True))
    monkeypatch.setattr(live, "build_chat", lambda meter, role: SimpleNamespace(
        model="generator" if role == "learner" else "testjudge"))
    monkeypatch.setattr(live, "transport_config", lambda llm: {"model": llm.model})
    return live.build_live_adapters(recovery_evaluator=config)


def test_builder_continuation_identity_and_frozen_prompts_default_unchanged(monkeypatch):
    default = build_fake_adapters(monkeypatch)
    config = continuation_config()
    continued = build_fake_adapters(monkeypatch, config)
    assert continued[3] == config["judge_id"] + "+external-scope-normalization-v1"
    assert continued[2] == default[2]
    old, new = default[0].frozen_config, continued[0].frozen_config
    assert old["evaluator_version"] == EVALUATOR_VERSION
    assert new["evaluator_version"] == REPLAY_EVALUATOR_VERSION
    assert new["prompts"]["_JUDGE_SYSTEM"] == config["system_prompt"]
    assert new["prompt_sha256"] == json_digest(new["prompts"])
    for key in old:
        if key not in {"evaluator_version", "prompts", "prompt_sha256"}:
            assert old[key] == new[key]
    for key in old["prompts"]:
        if key != "_JUDGE_SYSTEM":
            assert old["prompts"][key] == new["prompts"][key]


@pytest.mark.parametrize("field,value", [
    ("evaluator_version", "full-source-scoped-order-v4"),
    ("judge_id", "live-judge-wrong-model-full-source-scoped-order-v3"),
    ("judge_id", "live-judge-testjudge-full-source-scoped-order-v4"),
    ("system_prompt", ""),
])
def test_builder_rejects_changed_original_evaluator_or_model(monkeypatch, field, value):
    config = continuation_config()
    config[field] = value
    with pytest.raises(ValueError):
        build_fake_adapters(monkeypatch, config)
