"""Offline public-seam tests for the bounded v5 semantic evaluator."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from experiments.intent_loop.benchmark.roundwise_metric import extract_commitments
from experiments.scripts.roundwise_v5 import (
    FROZEN_API_VERSION,
    FROZEN_ENDPOINT,
    FROZEN_JUDGE_MODEL,
    FROZEN_MAX_COMPLETION_TOKENS,
    PRECISION_BATCH_SIZE,
    PRECISION_SYSTEM,
    RECALL_SYSTEM,
    V5ApiChat,
    aggregate_v5_judgment,
    build_v5_report,
    build_v5_evaluation_plan,
    create_v5_live_adapter,
    evaluate_v5_candidate,
    prepare_v5_input_artifact,
    render_v5_html,
    validate_v5_execution_contract,
    validate_v5_input_artifact,
    v5_execution_contract,
)
from experiments.intent_loop.benchmark.evidence_catalog import build_evidence_catalog
from experiments.intent_loop.benchmark.dataset import witness_scope
from experiments.intent_loop.llm import EmptyReplyError, Meter
from experiments.intent_loop.benchmark.smoke import GOOD, synthetic_item
from experiments.intent_loop.settings import Settings


ROOT = Path(__file__).resolve().parents[3]
V4_PARENT = (
    ROOT / ".copilot" /
    "faithfulness_roundwise_live_known_unsupported_feature_20260916T013828Z"
)
LARGE_SHA = "8ddfe11531754c931ee60a29604521d6246534c303305e4339fc57a167cbd986"
V5_INPUT = (
    ROOT / ".copilot" /
    "faithfulness_roundwise_v5_input_offline_20260916T030558Z"
)
V5_INPUT_SHA = "0cb02bfd6d8c92c4599ab83addee7d9073c28aaed1c24d5c4469e1772094b6dd"


def test_v5_plan_partitions_every_precision_unit_once_with_stable_local_ids():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)

    first = build_v5_evaluation_plan(item, GOOD, inventory)
    second = build_v5_evaluation_plan(item, GOOD, inventory)

    assert first == second
    assert first["evaluator_version"] == "roundwise-source-id-batched-judge-v5"
    assert first["inventory_sha256"] == second["inventory_sha256"]
    assert len(first["precision_batches"]) >= 1

    full_ids = []
    next_index = 1
    for batch in first["precision_batches"]:
        assert 1 <= len(batch["local_id_map"]) <= PRECISION_BATCH_SIZE
        assert list(batch["local_id_map"]) == [
            f"P{i:04d}"
            for i in range(next_index, next_index + len(batch["local_id_map"]))
        ]
        next_index += len(batch["local_id_map"])
        assert all(
            not row["local_id"].startswith("scribble-")
            for row in batch["request_units"]
        )
        full_ids.extend(batch["local_id_map"].values())

    expected = [row["commitment_id"] for row in inventory["units"]]
    assert full_ids == expected
    assert len(full_ids) == len(set(full_ids))


def test_v5_plan_bounds_exact_saved_1462_unit_candidate():
    path = V4_PARENT / "artifacts" / f"{LARGE_SHA}.txt"
    if not path.exists():
        return
    candidate = path.read_text(encoding="utf-8")
    inventory = extract_commitments(candidate)
    assert len(inventory["units"]) == 1462

    plan = build_v5_evaluation_plan(
        next(
            item for item in __import__(
                "experiments.intent_loop.benchmark.dataset",
                fromlist=["load_dataset"],
            ).load_dataset(
                ROOT / "experiments" / "intent_loop" / "benchmark" /
                "annotations.json",
                ROOT,
            )
            if item.item_id == "sdlc_release_gate_concurrent_withhold_v3"
        ),
        candidate,
        inventory,
    )

    assert len(plan["precision_batches"]) == 61
    assert all(row["capacity"]["within_limits"] for row in plan["requests"])
    assert all(
        row["capacity"]["estimated_input_tokens"]
        + row["capacity"]["max_completion_tokens"]
        <= row["capacity"]["operational_combined_context_budget_tokens"]
        for row in plan["requests"]
    )


def test_v5_capacity_reserves_full_completion_cap_in_combined_budget():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    baseline = build_v5_evaluation_plan(item, GOOD, inventory)
    largest_input = max(
        row["capacity"]["estimated_input_tokens"]
        for row in baseline["requests"]
    )

    with pytest.raises(ValueError, match="capacity exceeded"):
        build_v5_evaluation_plan(
            item,
            GOOD,
            inventory,
            operational_combined_context_budget_tokens=(
                largest_input + FROZEN_MAX_COMPLETION_TOKENS - 1
            ),
        )


def _complete_v5_responses(item, plan):
    source_id = build_evidence_catalog(item)["source"][0]["evidence_id"]
    recall = {
        "recall": [{
            "rid": row["rid"],
            "verdict": "yes",
            "explanation": "implemented",
        } for row in item.annotation["requirements"] if row["scope"] == "protocol"],
        "witnesses": [{
            "wid": row["wid"],
            "verdict": (
                "not_assessed"
                if witness_scope(row, item.annotation["requirements"]) == "external"
                else "pass"
            ),
            "evidence_ids": (
                []
                if witness_scope(row, item.annotation["requirements"]) == "external"
                else [source_id]
            ),
            "explanation": "protocol evidence assessed",
        } for row in item.annotation["witnesses"]],
        "contradictions": [],
    }
    precision = []
    for batch in plan["precision_batches"]:
        precision.append({
            "batch_id": batch["batch_id"],
            "precision": [{
                "local_id": local_id,
                "grounding": "yes",
                "compatibility": "yes",
                "evidence_ids": [source_id],
                "explanation": "source-grounded and compatible",
            } for local_id in batch["local_id_map"]],
            "contradictions": [],
            "ungrounded_additions": [],
            "overconstraints": [],
        })
    return recall, precision


def test_v5_aggregation_preserves_v3_hand_worked_f1():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    plan = build_v5_evaluation_plan(item, GOOD, inventory, batch_size=1)
    recall, precision = _complete_v5_responses(item, plan)
    recall["recall"][0]["verdict"] = "partial"
    precision[0]["precision"][0]["grounding"] = "partial"

    result = aggregate_v5_judgment(
        item, GOOD, inventory, plan, recall, precision,
        judge_id="fixture-v5",
    )

    assert result["score"]["recall"] == 50.0
    assert result["score"]["precision"] == pytest.approx(83.33333333333333)
    assert result["score"]["semantic_f1"] == 62.5
    assert result["score"]["recall_denominator"] == 1
    assert result["score"]["precision_denominator"] == 3
    assert result["score"]["evaluator_version"] == (
        "roundwise-source-id-batched-judge-v5"
    )


@pytest.mark.parametrize("mutation", [
    "missing_local",
    "duplicate_local",
    "foreign_local",
    "wrong_batch",
    "missing_batch",
])
def test_v5_aggregation_rejects_inexact_batch_coverage(mutation):
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    plan = build_v5_evaluation_plan(item, GOOD, inventory, batch_size=1)
    recall, precision = _complete_v5_responses(item, plan)

    if mutation == "missing_local":
        precision[0]["precision"] = []
    elif mutation == "duplicate_local":
        precision[0]["precision"].append(dict(precision[0]["precision"][0]))
    elif mutation == "foreign_local":
        precision[0]["precision"][0]["local_id"] = "P9999"
    elif mutation == "wrong_batch":
        precision[0]["batch_id"] = "B9999"
    else:
        precision.pop()

    with pytest.raises(ValueError):
        aggregate_v5_judgment(
            item, GOOD, inventory, plan, recall, precision,
            judge_id="fixture-v5",
        )


def test_v5_aggregation_rejects_fault_that_contradicts_validated_row():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    plan = build_v5_evaluation_plan(item, GOOD, inventory)
    recall, precision = _complete_v5_responses(item, plan)
    precision[0]["ungrounded_additions"] = [{
        "local_id": precision[0]["precision"][0]["local_id"],
        "explanation": "inconsistent with grounding yes",
    }]
    with pytest.raises(ValueError, match="requires no\\|partial .*grounding"):
        aggregate_v5_judgment(
            item, GOOD, inventory, plan, recall, precision,
            judge_id="fixture-v5",
        )


def test_v5_precision_request_keeps_context_once_and_hides_full_ids():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    plan = build_v5_evaluation_plan(item, GOOD, inventory)
    request = next(row for row in plan["requests"] if row["kind"] == "precision")
    assert request["user"].count("=== COMPLETE CANDIDATE PROTOCOL ===") == 1
    assert GOOD in request["user"]
    assert inventory["units"][0]["anchor"] in request["user"]
    assert inventory["units"][0]["commitment_id"] not in request["user"]


class _RecordLLM:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.calls = []

    def complete_record(self, system, user, *, stage):
        self.calls.append((stage, system, user))
        return {
            "text": next(self.replies),
            "provider_response": {"id": f"response-{len(self.calls)}"},
            "finish_reason": "stop",
            "content_filter_results": None,
            "prompt_filter_results": None,
            "completion_details": None,
            "provider_exception": None,
            "attempts": [{
                "attempt_number": 1,
                "started": True,
                "completed": True,
                "token_parameter": "max_completion_tokens",
                "max_completion_tokens": FROZEN_MAX_COMPLETION_TOKENS,
                "finish_reason": "stop",
            }],
        }


def test_v5_evaluator_guards_before_calls_and_persists_exact_metadata(tmp_path):
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    plan = build_v5_evaluation_plan(item, GOOD, inventory, batch_size=3)
    recall, precision = _complete_v5_responses(item, plan)
    llm = _RecordLLM([json.dumps(recall), json.dumps(precision[0])])
    meter = Meter()

    tampered = json.loads(json.dumps(plan))
    tampered["precision_batches"][0]["local_id_map"]["P0001"] = "foreign"
    with pytest.raises(ValueError, match="plan drift"):
        evaluate_v5_candidate(
            item, GOOD, inventory, tampered, llm, meter,
            judge_id="fixture-v5", cache_root=tmp_path / "tampered",
            transport={"provider": "fixture", "model": "judge"},
        )
    assert llm.calls == []

    result = evaluate_v5_candidate(
        item, GOOD, inventory, plan, llm, meter,
        judge_id="fixture-v5", cache_root=tmp_path / "valid",
        transport={"provider": "fixture", "model": "judge"},
    )
    assert result["status"] == "complete"
    assert result["aggregate"]["score"]["semantic_f1"] == 100.0
    records = sorted((tmp_path / "valid").glob("*.json"))
    assert len(records) == 2
    saved = json.loads(records[0].read_text(encoding="utf-8"))
    assert saved["request"]["system"] in (RECALL_SYSTEM, PRECISION_SYSTEM)
    assert saved["provider"]["finish_reason"] == "stop"
    assert saved["provider"]["provider_response"]["id"].startswith("response-")


def test_v5_transport_constructs_retry_zero_and_uses_one_explicit_create(
        monkeypatch):
    response_body = {
        "id": "provider-id",
        "choices": [{
            "finish_reason": "stop",
            "message": {"content": '{"ok":true}'},
            "content_filter_results": {"hate": {"filtered": False}},
        }],
        "prompt_filter_results": [{"content_filter_results": {}}],
        "usage": {
            "prompt_tokens": 11,
            "completion_tokens": 7,
            "completion_tokens_details": {"reasoning_tokens": 2},
        },
    }
    response = SimpleNamespace(
        choices=[SimpleNamespace(
            finish_reason="stop",
            message=SimpleNamespace(content='{"ok":true}'),
            content_filter_results={"hate": {"filtered": False}},
        )],
        usage=SimpleNamespace(
            prompt_tokens=11,
            completion_tokens=7,
            completion_tokens_details=SimpleNamespace(reasoning_tokens=2),
            prompt_tokens_details=None,
        ),
        prompt_filter_results=response_body["prompt_filter_results"],
        model_dump=lambda mode="json": response_body,
    )
    constructor = {}
    creates = []

    class Completions:
        def create(self, **kwargs):
            creates.append(kwargs)
            return response

    def azure_openai(**kwargs):
        constructor.update(kwargs)
        return SimpleNamespace(
            chat=SimpleNamespace(completions=Completions()))

    import openai
    monkeypatch.setattr(openai, "AzureOpenAI", azure_openai)
    settings = Settings(
        provider="azure",
        endpoint=FROZEN_ENDPOINT,
        api_key="fixture-key-never-persisted",
        model=FROZEN_JUDGE_MODEL,
        judge_model=FROZEN_JUDGE_MODEL,
        api_version=FROZEN_API_VERSION,
        max_tokens=FROZEN_MAX_COMPLETION_TOKENS,
    )
    chat = create_v5_live_adapter(
        settings, Meter(), v5_execution_contract())

    record = chat.complete_record("system", "user", stage="v5-test")

    assert constructor["max_retries"] == 0
    assert len(creates) == 1
    assert creates[0]["max_completion_tokens"] == FROZEN_MAX_COMPLETION_TOKENS
    assert "max_tokens" not in creates[0]
    assert record["text"] == '{"ok":true}'
    assert record["finish_reason"] == "stop"
    assert record["provider_response"] == response_body
    assert record["content_filter_results"] == {
        "hate": {"filtered": False}
    }
    assert record["prompt_filter_results"] == response_body["prompt_filter_results"]
    assert record["completion_details"]["completion_tokens_details"] == {
        "reasoning_tokens": 2
    }
    assert record["attempts"] == [{
        "attempt_number": 1,
        "started": True,
        "completed": True,
        "token_parameter": "max_completion_tokens",
        "max_completion_tokens": FROZEN_MAX_COMPLETION_TOKENS,
        "finish_reason": "stop",
        "visible_reply": True,
    }]
    assert chat.meter.tokens_in == 11
    assert chat.meter.tokens_out == 7


def test_v5_api_chat_does_not_retry_empty_or_incomplete_content():
    response = SimpleNamespace(
        choices=[SimpleNamespace(
            finish_reason="length",
            message=SimpleNamespace(content=""),
            content_filter_results=None,
        )],
        usage=SimpleNamespace(
            prompt_tokens=3, completion_tokens=16384,
            completion_tokens_details=None, prompt_tokens_details=None),
        prompt_filter_results=None,
        model_dump=lambda mode="json": {"id": "empty"},
    )
    chat = object.__new__(V5ApiChat)
    chat.settings = SimpleNamespace(model="judge")
    chat.meter = Meter()
    chat.max_tokens = 16384
    chat.label = "azure:judge"
    calls = []

    def create(messages, budget):
        calls.append(budget)
        return response

    chat._create = create
    with pytest.raises(EmptyReplyError):
        chat.complete_record("system", "user", stage="v5-test")
    assert calls == [16384]
    assert chat.last_completion_record["finish_reason"] == "length"


def test_v5_provider_exception_persists_available_metadata_and_one_attempt(
        tmp_path, monkeypatch):
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    plan = build_v5_evaluation_plan(item, GOOD, inventory)

    class ProviderFailure(RuntimeError):
        status_code = 429
        request_id = "req-filtered-123"
        body = {
            "error": {
                "code": "content_filter",
                "innererror": {"filtered": True},
            },
            "usage": {"prompt_tokens": 17, "completion_tokens": 0},
        }
        response = SimpleNamespace(
            status_code=429,
            headers={"authorization": "secret", "x-request-id": request_id},
            json=lambda: ProviderFailure.body,
        )

    class Completions:
        def create(self, **kwargs):
            raise ProviderFailure("blocked")

    import openai
    monkeypatch.setattr(
        openai,
        "AzureOpenAI",
        lambda **kwargs: SimpleNamespace(
            chat=SimpleNamespace(completions=Completions())),
    )
    settings = Settings(
        provider="azure",
        endpoint=FROZEN_ENDPOINT,
        api_key="fixture-key-never-persisted",
        model=FROZEN_JUDGE_MODEL,
        judge_model=FROZEN_JUDGE_MODEL,
        api_version=FROZEN_API_VERSION,
        max_tokens=FROZEN_MAX_COMPLETION_TOKENS,
    )
    meter = Meter()
    chat = create_v5_live_adapter(
        settings, meter, v5_execution_contract())
    with pytest.raises(RuntimeError, match="stopped at recall-witness"):
        evaluate_v5_candidate(
            item,
            GOOD,
            inventory,
            plan,
            chat,
            meter,
            judge_id=FROZEN_JUDGE_MODEL,
            cache_root=tmp_path,
            transport=v5_execution_contract(),
        )

    saved = json.loads(next(tmp_path.glob("*.json")).read_text("utf-8"))
    exception = saved["provider"]["provider_exception"]
    assert exception["status_code"] == 429
    assert exception["request_id"] == "req-filtered-123"
    assert exception["response_body"]["error"]["code"] == "content_filter"
    assert exception["headers_persisted"] is False
    assert "authorization" not in json.dumps(saved).lower()
    assert saved["provider"]["attempts"][0]["started"] is True
    assert saved["provider"]["attempts"][0]["completed"] is False
    assert saved["usage"]["tokens_in"] == 17
    assert saved["usage"]["tokens_out"] == 0
    assert meter.calls == 1


@pytest.mark.parametrize("field,bad", [
    ("endpoint", "https://other.example/"),
    ("model", "other-judge"),
    ("api_version", "2099-01-01"),
    ("max_completion_tokens", 1),
    ("sdk_max_retries", 2),
    ("token_parameter", "max_tokens"),
])
def test_v5_execution_contract_rejects_every_transport_mismatch(field, bad):
    contract = v5_execution_contract()
    candidate = dict(contract)
    candidate[field] = bad
    with pytest.raises(ValueError, match="execution contract"):
        validate_v5_execution_contract(candidate, contract)


def test_v5_cli_checks_external_manifest_before_adapter_creation(
        tmp_path, monkeypatch):
    from experiments.scripts import roundwise_v5 as module

    events = []

    def reject_manifest(*args, **kwargs):
        events.append("manifest")
        raise ValueError("externally reviewed v5 input full-manifest mismatch")

    def forbidden_adapter(*args, **kwargs):
        events.append("adapter")
        raise AssertionError("adapter constructed before manifest guard")

    monkeypatch.setattr(module, "validate_v5_input_artifact", reject_manifest)
    monkeypatch.setattr(module, "create_v5_live_adapter", forbidden_adapter)
    monkeypatch.setattr(sys, "argv", [
        "roundwise_v5",
        "evaluate",
        "--input", str(tmp_path / "input"),
        "--input-manifest-sha256", "0" * 64,
        "--out", str(tmp_path / "out"),
        "--endpoint", FROZEN_ENDPOINT,
        "--judge", FROZEN_JUDGE_MODEL,
        "--api-version", FROZEN_API_VERSION,
        "--max-completion-tokens", str(FROZEN_MAX_COMPLETION_TOKENS),
        "--authorized-live",
    ])

    with pytest.raises(
            ValueError, match="externally reviewed v5 input"):
        module.main()
    assert events == ["manifest"]


def test_v5_offline_prepare_requires_external_parent_manifest_before_writes(
        tmp_path):
    if not V4_PARENT.exists():
        return
    out = tmp_path / "must-not-exist"
    with pytest.raises(ValueError, match="externally reviewed parent"):
        prepare_v5_input_artifact(
            V4_PARENT,
            "0" * 64,
            out,
            ROOT / "experiments" / "intent_loop" / "benchmark" /
            "annotations.json",
        )
    assert not out.exists()


def test_v5_failed_response_is_persisted_and_never_rerolled(tmp_path):
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    plan = build_v5_evaluation_plan(item, GOOD, inventory)
    first = _RecordLLM(["{}"])
    with pytest.raises(RuntimeError, match="stopped at recall-witness"):
        evaluate_v5_candidate(
            item, GOOD, inventory, plan, first, Meter(),
            judge_id="fixture-v5", cache_root=tmp_path,
            transport={"provider": "fixture", "model": "judge"},
        )
    assert len(first.calls) == 1
    saved = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    assert saved["status"] == "failed"
    assert saved["raw_reply"] == "{}"

    second = _RecordLLM([])
    with pytest.raises(RuntimeError, match="no reroll"):
        evaluate_v5_candidate(
            item, GOOD, inventory, plan, second, Meter(),
            judge_id="fixture-v5", cache_root=tmp_path,
            transport={"provider": "fixture", "model": "judge"},
        )
    assert second.calls == []


def test_v5_rejects_stale_success_without_frozen_attempt_proof(tmp_path):
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    plan = build_v5_evaluation_plan(item, GOOD, inventory)
    recall, precision = _complete_v5_responses(item, plan)
    first = _RecordLLM([
        json.dumps(recall),
        *[json.dumps(row) for row in precision],
    ])
    evaluate_v5_candidate(
        item, GOOD, inventory, plan, first, Meter(),
        judge_id="fixture-v5", cache_root=tmp_path,
        transport={"provider": "fixture", "model": "judge"},
    )
    cached = sorted(tmp_path.glob("*.json"))[0]
    record = json.loads(cached.read_text("utf-8"))
    record["provider"]["attempts"] = [{
        "max_completion_tokens": FROZEN_MAX_COMPLETION_TOKENS,
        "finish_reason": "stop",
    }]
    cached.write_text(json.dumps(record), encoding="utf-8")

    second = _RecordLLM([])
    with pytest.raises(ValueError, match="attempt record is uncertain"):
        evaluate_v5_candidate(
            item, GOOD, inventory, plan, second, Meter(),
            judge_id="fixture-v5", cache_root=tmp_path,
            transport={"provider": "fixture", "model": "judge"},
        )
    assert second.calls == []


def test_v5_nonstop_provider_finish_is_uncertain_and_not_accepted(tmp_path):
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    plan = build_v5_evaluation_plan(item, GOOD, inventory)
    recall, _ = _complete_v5_responses(item, plan)
    llm = _RecordLLM([json.dumps(recall)])
    original = llm.complete_record

    def incomplete(*args, **kwargs):
        result = original(*args, **kwargs)
        result["finish_reason"] = "length"
        return result

    llm.complete_record = incomplete
    with pytest.raises(RuntimeError, match="finish_reason='length'"):
        evaluate_v5_candidate(
            item, GOOD, inventory, plan, llm, Meter(),
            judge_id="fixture-v5", cache_root=tmp_path,
            transport={"provider": "fixture", "model": "judge"},
        )
    saved = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    assert saved["provider"]["finish_reason"] == "length"
    assert saved["parsed_response"] is None


def test_v5_filtered_provider_response_is_terminal_and_persisted(tmp_path):
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    plan = build_v5_evaluation_plan(item, GOOD, inventory)
    recall, _ = _complete_v5_responses(item, plan)
    llm = _RecordLLM([json.dumps(recall)])
    original = llm.complete_record

    def filtered(*args, **kwargs):
        result = original(*args, **kwargs)
        result["content_filter_results"] = {
            "violence": {"filtered": True, "severity": "medium"},
        }
        return result

    llm.complete_record = filtered
    with pytest.raises(RuntimeError, match="content filtering"):
        evaluate_v5_candidate(
            item, GOOD, inventory, plan, llm, Meter(),
            judge_id="fixture-v5", cache_root=tmp_path,
            transport={"provider": "fixture", "model": "judge"},
        )
    saved = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    assert saved["status"] == "failed"
    assert saved["provider"]["content_filter_results"]["violence"]["filtered"]
    assert saved["parsed_response"] is None


def test_v5_report_keeps_duplicate_appearances_but_effective_n_is_unique():
    candidate_sha = extract_commitments(GOOD)["candidate_sha256"]
    cohort = {
        "unique_candidate_item_pairs": 1,
        "entries": [{
            "item_id": "synthetic",
            "candidate_sha256": candidate_sha,
            "appearances": [
                {
                    "trial": 1, "condition": "compiler_repair", "round": 0,
                    "slot": "proposal", "formal": {"valid": True},
                    "no_op": False, "accepted": True,
                    "acceptance_reason": "shared_initial_draft",
                },
                {
                    "trial": 1, "condition": "compiler_repair", "round": 0,
                    "slot": "retained", "formal": {"valid": True},
                    "no_op": False, "accepted": True,
                    "acceptance_reason": "shared_initial_draft",
                },
            ],
        }],
    }
    result = {
        "status": "complete",
        "candidate_sha256": candidate_sha,
        "aggregate": {
            "score": {
                "semantic_f1": 75.0,
                "recall": 60.0,
                "precision": 100.0,
                "score_complete": True,
            },
        },
    }

    report = build_v5_report(
        cohort, {f"synthetic:{candidate_sha}": result},
        {"logical_request_upper_bound": 2},
    )

    assert report["evaluator_version"] == "roundwise-source-id-batched-judge-v5"
    assert report["counts"]["unique_candidates_planned"] == 1
    assert report["counts"]["unique_candidates_complete"] == 1
    assert report["counts"]["appearances_planned"] == 2
    assert report["counts"]["appearances_known"] == 2
    assert report["round_metrics"][0]["effective_n"] == 1
    assert report["round_metrics"][0]["mean_semantic_f1"] == 75.0
    assert report["v4_scores_included"] == 0


def test_v5_report_handles_failed_result_with_null_score():
    candidate_sha = "f" * 64
    cohort = {
        "unique_candidate_item_pairs": 1,
        "entries": [{
            "item_id": "synthetic",
            "candidate_sha256": candidate_sha,
            "appearances": [{
                "trial": 1,
                "condition": "faithfulness_repair",
                "round": 1,
                "slot": "proposal",
                "formal": {"valid": False},
                "no_op": False,
                "accepted": True,
                "acceptance_reason": "accepted_without_semantic_oracle",
            }],
        }],
    }
    result = {
        "status": "failed",
        "candidate_sha256": candidate_sha,
        "error": "InternalServerError: provider returned 500",
        "score": None,
    }

    report = build_v5_report(
        cohort, {f"synthetic:{candidate_sha}": result},
        {"logical_request_upper_bound": 2},
        stop_error=result["error"],
    )

    assert report["counts"]["unique_candidates_failed"] == 1
    assert report["counts"]["unique_candidates_pending"] == 0
    assert report["counts"]["appearances_known"] == 0
    assert report["appearances"][0]["evaluation_status"] == "failed"
    assert report["appearances"][0]["score_complete"] is False
    assert report["stop_error"] == result["error"]


def test_v5_report_preserves_decisions_findings_and_both_paired_deltas(
        tmp_path):
    candidates = {
        "initial": ("a" * 64, 50.0, "pass", []),
        "rejected": (
            "b" * 64,
            20.0,
            "fail",
            [{"evidence_id": "unit-b", "explanation": "contradiction"}],
        ),
        "revised": ("c" * 64, 75.0, "pass", []),
    }

    def appearance(round_number, slot, accepted, reason, *, no_op=False):
        return {
            "trial": 1,
            "condition": "faithfulness_repair",
            "round": round_number,
            "slot": slot,
            "formal": {"valid": True},
            "no_op": no_op,
            "accepted": accepted,
            "acceptance_reason": reason,
        }

    cohort = {
        "unique_candidate_item_pairs": 3,
        "entries": [
            {
                "item_id": "synthetic",
                "candidate_sha256": candidates["initial"][0],
                "appearances": [
                    appearance(0, "proposal", True, "shared_initial_draft"),
                    appearance(0, "retained", True, "shared_initial_draft"),
                    appearance(
                        1, "retained", False,
                        "rejected_formal_validity_regression"),
                ],
            },
            {
                "item_id": "synthetic",
                "candidate_sha256": candidates["rejected"][0],
                "appearances": [
                    appearance(
                        1, "proposal", False,
                        "rejected_formal_validity_regression"),
                ],
            },
            {
                "item_id": "synthetic",
                "candidate_sha256": candidates["revised"][0],
                "appearances": [
                    appearance(
                        2, "proposal", True,
                        "accepted_without_semantic_oracle"),
                    appearance(
                        2, "retained", True,
                        "accepted_without_semantic_oracle"),
                    appearance(
                        3, "retained", False,
                        "compiler_already_valid", no_op=True),
                ],
            },
        ],
    }
    results = {}
    for _, (sha, score, witness, contradictions) in candidates.items():
        results[f"synthetic:{sha}"] = {
            "status": "complete",
            "aggregate": {
                "score": {
                    "semantic_f1": score,
                    "recall": score,
                    "precision": score,
                    "score_complete": True,
                    "witnesses": [{
                        "wid": "W1", "verdict": witness,
                        "evidence_ids": [], "explanation": "fixture",
                    }],
                    "contradictions": contradictions,
                    "ungrounded_additions": [],
                    "overconstraints": [],
                },
            },
        }

    report = build_v5_report(
        cohort, results, {"logical_request_upper_bound": 3})

    rejected = next(
        row for row in report["appearances"]
        if row["candidate_sha256"] == candidates["rejected"][0]
    )
    assert rejected["accepted"] is False
    assert rejected["rejected_proposal"] is True
    assert rejected["acceptance_reason"] == "rejected_formal_validity_regression"
    round_one_proposal = next(
        row for row in report["round_metrics"]
        if row["round"] == 1 and row["slot"] == "proposal"
    )
    assert round_one_proposal["rejected_proposals_n"] == 1
    assert round_one_proposal["witness_results"]["fail"] == 1
    assert round_one_proposal["fault_findings"]["contradictions"][
        "findings"] == 1

    paired = {
        (row["comparison"], row["to_round"]): row
        for row in report["paired_changes"]
    }
    assert paired[("initial", 2)]["mean_delta"] == 25.0
    assert paired[("initial", 2)]["improved"] == 1
    assert paired[("previous", 2)]["mean_delta"] == 25.0
    assert paired[("previous", 3)]["mean_delta"] == 0.0
    assert paired[("previous", 3)]["tied"] == 1
    assert paired[("initial", 1)]["unknown"] == 0
    assert report["selection"] == (
        "No best-of; all proposal and retained appearances are reported.")
    html_path = tmp_path / "report.html"
    render_v5_html(report, html_path)
    html = html_path.read_text("utf-8")
    assert "Paired retained-state change" in html
    assert "All proposal and retained decisions" in html
    assert "rejected_formal_validity_regression" in html


def test_exact_frozen_v5_input_validates_external_and_transitive_lineage():
    if not V5_INPUT.is_dir():
        pytest.skip("the reviewed offline v5 input artifact is not "
                    "distributed with this artifact")
    annotations = (
        ROOT / "experiments" / "intent_loop" / "benchmark" /
        "annotations.json"
    )
    validated = validate_v5_input_artifact(
        V5_INPUT, V5_INPUT_SHA, annotations)
    assert validated["file_count"] == 114
    assert validated["cohort"]["unique_candidate_item_pairs"] == 36
    assert validated["capacity"]["assessable_candidates"] == 35
    assert validated["capacity"]["inventory_unknown_candidates"] == 1
    assert validated["capacity"]["logical_request_upper_bound"] == 332
    assert validated["config"]["execution_contract"] == v5_execution_contract()
    with pytest.raises(ValueError, match="externally reviewed v5 input"):
        validate_v5_input_artifact(
            V5_INPUT, "0" * 64, annotations)
