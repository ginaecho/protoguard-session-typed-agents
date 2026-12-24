"""Offline regression tests for fixed-budget execution and restart boundaries."""
from dataclasses import replace
import json
from pathlib import Path

import pytest

from experiments.intent_loop.benchmark.campaign import DiskMemo, execute, read_json, write_json
from experiments.intent_loop.benchmark.smoke import generate, judge, synthetic_item, validate


def options(tmp_path):
    root = tmp_path / "repo"
    (root / "stjp_core").mkdir(parents=True)
    (root / "stjp_core" / "config.py").write_text("# fixture\n", encoding="utf-8")
    return {
        "items": (synthetic_item(),), "out": tmp_path / "campaign",
        "root": root, "trials": 2, "revisions": 3, "provisional": True,
        "generate": generate, "judge": judge, "validate": validate,
        "generator_id": "fixture", "judge_id": "synthetic-oracle-v1",
        "validator_id": "fixture", "frozen_config": {"purpose": "test"},
    }


@pytest.mark.parametrize("trials", [2, 20])
def test_fixed_budget_counts_every_trial_and_resume_never_calls_models(tmp_path, trials):
    kwargs = options(tmp_path)
    kwargs["trials"] = trials
    result = execute(**kwargs)
    assert result["status"] == "complete"
    assert result["trials_completed"] == trials
    assert result["final_cells_completed"] == 4 * trials
    semantic = result["results"]["arms"]["faithfulness_repair"]
    assert semantic["attempted"] == trials
    assert semantic["valid_and_faithful"] == trials
    generation = result["physical_adapter_usage"]["generation"]
    assert generation["calls_completed"] == 13 * trials
    assert result["physical_adapter_usage"]["judging"]["calls_completed"] == 2
    first_cells = read_json(kwargs["out"] / "jobs" / "synthetic_order" / "001" / "complete.json")
    assert first_cells["run"] == "run-001"

    def forbidden(*args):
        raise AssertionError("Resume must not make new calls for completed trials")

    resumed = execute(**{**kwargs, "generate": forbidden, "judge": forbidden}, resume=True)
    assert resumed["results"] == result["results"]
    assert not (kwargs["out"] / "campaign.lock").exists()


def test_cache_records_failures_and_blocks_uncertain_calls(tmp_path):
    cache = DiskMemo(tmp_path / "cache")
    value = {"error": "provider unavailable"}
    assert cache.call("generation", {"trial": 1}, lambda: value) == value
    assert cache.call("generation", {"trial": 1}, lambda: {}) == value

    def crash():
        raise RuntimeError("transport interrupted")

    with pytest.raises(RuntimeError, match="transport interrupted"):
        cache.call("generation", {"trial": 2}, crash)
    with pytest.raises(RuntimeError, match="refusing to reroll"):
        cache.call("generation", {"trial": 2}, lambda: {})
    assert cache.usage()["generation"]["uncertain_calls"] == 1


def test_resume_rejects_changed_configuration_or_evidence(tmp_path):
    kwargs = options(tmp_path)
    execute(**kwargs)
    with pytest.raises(ValueError, match="changed code"):
        execute(**{**kwargs, "revisions": 4}, resume=True)
    cells = kwargs["out"] / "jobs" / "synthetic_order" / "001" / "run-001" / "cells.jsonl"
    cells.write_text("{}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="evidence changed"):
        execute(**kwargs, resume=True)


def test_resume_replays_completed_calls_in_interrupted_trial(tmp_path):
    kwargs = options(tmp_path)
    calls = 0

    def interrupted(request):
        nonlocal calls
        calls += 1
        return generate(request)

    # A bookkeeping failure after completed model calls can be resumed without
    # reissuing those calls. An in-flight provider call cannot.
    from experiments.intent_loop.benchmark import campaign
    original = campaign.write_json

    def fail_completion(path, value):
        if path.name == "complete.json":
            raise OSError("checkpoint unavailable")
        original(path, value)

    from unittest.mock import patch
    with patch.object(campaign, "write_json", side_effect=fail_completion):
        with pytest.raises(OSError, match="checkpoint unavailable"):
            execute(**{**kwargs, "generate": interrupted})
    assert calls == 13
    result = execute(**{**kwargs, "generate": interrupted}, resume=True)
    assert calls == 26
    assert result["final_cells_completed"] == 8
    assert read_json(kwargs["out"] / "jobs" / "synthetic_order" / "001" /
                     "complete.json")["run"] == "run-002"


def test_multiple_cases_have_unique_paired_trial_keys(tmp_path):
    kwargs = options(tmp_path)
    first = synthetic_item()
    annotation = first.annotation
    annotation["item_id"] = "another_case"
    second = replace(first, item_id="another_case", annotation_json=json.dumps(annotation))
    result = execute(**{**kwargs, "items": (first, second)})
    assert result["trials_completed"] == 4
    assert result["results"]["paired_vs_one_shot"]["faithfulness_repair"]["n"] == 4
    assert set(result["per_case"]) == {"synthetic_order", "another_case"}


def test_failed_drafts_remain_in_every_denominator(tmp_path):
    from experiments.intent_loop.benchmark.runner import Response

    kwargs = options(tmp_path)
    result = execute(**{**kwargs, "generate": lambda _: Response(error="network error")})
    assert result["final_cells_completed"] == 8
    assert result["physical_adapter_usage"]["generation"]["calls_completed"] == 2
    assert result["physical_adapter_usage"]["judging"]["calls_completed"] == 0
    for arm in result["results"]["arms"].values():
        assert arm["attempted"] == 2
        assert arm["failed_cells"] == 2
        assert arm["valid_and_faithful"] == 0


def test_windows_checkpoint_sharing_retry_is_bounded(tmp_path, monkeypatch):
    original = Path.replace
    calls = 0

    def temporarily_locked(path, target):
        nonlocal calls
        calls += 1
        if calls <= 2:
            error = PermissionError("locked by another reader")
            error.winerror = 32
            raise error
        return original(path, target)

    monkeypatch.setattr(Path, "replace", temporarily_locked)
    monkeypatch.setattr("experiments.intent_loop.benchmark.campaign.time.sleep", lambda _: None)
    path = tmp_path / "checkpoint.json"
    write_json(path, {"preserved": True})
    assert calls == 3
    assert read_json(path) == {"preserved": True}
    def permanently_locked(path, target):
        nonlocal calls
        calls += 1
        error = PermissionError("permanently denied")
        error.winerror = 5
        raise error

    calls = 0
    monkeypatch.setattr(Path, "replace", permanently_locked)
    with pytest.raises(PermissionError, match="permanently denied"):
        write_json(path, {"preserved": False})
    assert calls == 6
    assert read_json(path) == {"preserved": True}


def test_grading_error_stops_before_spending_on_next_trial(tmp_path):
    kwargs = options(tmp_path)

    def malformed_judge(item, candidate):
        return {"judge": "synthetic-oracle-v1", "error": "Unknown coverage ID",
                "usage": {"tokens_in": 0, "tokens_out": 0, "usd": 0}}

    with pytest.raises(RuntimeError, match="Grading error circuit breaker"):
        execute(**{**kwargs, "judge": malformed_judge})
    progress = read_json(kwargs["out"] / "progress.json")
    assert progress["status"] == "interrupted"
    assert progress["trials_completed"] == 1
    assert progress["final_cells_completed"] == 4
    assert not (kwargs["out"] / "jobs" / "synthetic_order" / "002").exists()
    assert not (kwargs["out"] / "summary.json").exists()
    with pytest.raises(RuntimeError, match="Grading error circuit breaker"):
        execute(**{**kwargs, "judge": malformed_judge}, resume=True)
