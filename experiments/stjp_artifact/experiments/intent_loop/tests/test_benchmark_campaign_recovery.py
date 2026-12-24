"""Offline checks for uniform evaluator recovery with no resampling."""
from copy import deepcopy
from pathlib import Path

import pytest

from experiments.intent_loop.benchmark.campaign import execute, read_json
from experiments.intent_loop.benchmark.dataset import json_digest
from experiments.intent_loop.benchmark.recovery import verify_identity
from experiments.intent_loop.benchmark.smoke import generate, judge, synthetic_item, validate


def settings(tmp_path: Path) -> dict:
    root = tmp_path / "repo"
    (root / "stjp_core").mkdir(parents=True)
    (root / "stjp_core" / "config.py").write_text("# test\n", encoding="utf-8")
    return dict(items=(synthetic_item(),), out=tmp_path / "original", root=root,
                trials=1, revisions=3, provisional=True, generate=generate, judge=judge,
                validate=validate, generator_id="fixture", judge_id="synthetic-oracle-v1",
                validator_id="fixture", frozen_config={"method_version": "frozen"})


def forbidden(*args):
    raise AssertionError("Recovery must not spend or reroll saved work")


def test_uniform_recovery_replays_successes_and_errors_without_generation(tmp_path):
    kwargs = settings(tmp_path)
    kwargs["trials"] = 2
    seen = 0

    def partly_broken(item, candidate):
        nonlocal seen
        seen += 1
        return ({"judge": kwargs["judge_id"], "error": "coverage routing",
                 "usage": {"tokens_in": 10, "tokens_out": 20, "usd": None}}
                if seen == 1 else judge(item, candidate))

    with pytest.raises(RuntimeError, match="Grading error circuit breaker"):
        execute(**{**kwargs, "judge": partly_broken})
    snapshot = {str(p): p.read_bytes() for p in kwargs["out"].rglob("*") if p.is_file()}
    replayed = []

    def replay(item, candidate, old):
        replayed.append(old)
        return {**judge(item, candidate), "judge": "fixed",
                "usage": old.get("usage")}

    recovered = execute(**{**kwargs, "out": tmp_path / "recovered",
                           "generate": forbidden, "judge": forbidden, "judge_id": "fixed"},
                        recover_from=kwargs["out"], replay_judgment=replay,
                        recovery_only=True)
    assert recovered["status"] == "recovery_verified"
    assert recovered["trials_completed"] == 1
    assert not (tmp_path / "recovered" / "jobs" / "synthetic_order" / "002").exists()
    assert len(replayed) == 2
    assert sum(bool(row.get("error")) for row in replayed) == 1
    assert snapshot == {str(p): p.read_bytes() for p in kwargs["out"].rglob("*") if p.is_file()}
    assert recovered["physical_adapter_usage"]["generation"]["calls_completed"] == 13
    assert recovered["physical_adapter_usage"]["judging"]["calls_completed"] == 2
    assert read_json(tmp_path / "recovered" / "recovery.json")["interrupted_generation_calls"] == []


def test_uncertain_generation_is_counted_as_interrupted_not_retried(tmp_path):
    kwargs = settings(tmp_path)

    def interrupted(request):
        raise RuntimeError("stopped during initial draft")

    with pytest.raises(RuntimeError, match="stopped during initial draft"):
        execute(**{**kwargs, "generate": interrupted})
    result = execute(**{**kwargs, "out": tmp_path / "recovered",
                        "generate": forbidden, "judge": forbidden},
                     recover_from=kwargs["out"], replay_judgment=forbidden)
    assert result["status"] == "complete"
    assert result["physical_adapter_usage"]["generation"]["calls_started"] == 1
    assert result["physical_adapter_usage"]["generation"]["calls_completed"] == 0
    assert result["physical_adapter_usage"]["generation"]["interrupted_calls"] == 1
    assert result["physical_adapter_usage"]["generation"]["tokens_in"]["unknown_calls"] == 1
    for arm in result["results"]["arms"].values():
        assert arm["attempted"] == 1
        assert arm["failed_cells"] == 1
    audit = read_json(tmp_path / "recovered" / "recovery.json")
    assert len(audit["interrupted_generation_calls"]) == 1


def test_recovery_rejects_generation_or_validation_changes():
    previous = {
        "generator": "fixed", "source_hashes": {"runner.py": "old"},
        "frozen_config": {"evaluator_version": "old",
                          "prompts": {"_DRAFT_SYSTEM": "same", "_JUDGE_SYSTEM": "old"}}}
    previous["frozen_config"]["prompt_sha256"] = json_digest(previous["frozen_config"]["prompts"])
    current = deepcopy(previous)
    current["frozen_config"]["evaluator_version"] = "new"
    current["frozen_config"]["prompts"]["_JUDGE_SYSTEM"] = "new"
    current["frozen_config"]["prompt_sha256"] = json_digest(current["frozen_config"]["prompts"])
    assert verify_identity(previous, current) == {}
    current["frozen_config"]["prompts"]["_DRAFT_SYSTEM"] = "better"
    with pytest.raises(ValueError, match="generation prompts"):
        verify_identity(previous, current)
    current = deepcopy(previous)
    current["source_hashes"]["runner.py"] = "new"
    with pytest.raises(ValueError, match="implementation"):
        verify_identity(previous, current)


def test_remaining_replay_error_prevents_new_directory_and_calls(tmp_path):
    kwargs = settings(tmp_path)
    execute(**kwargs)

    def broken(item, candidate, old):
        return {**old, "error": "still malformed"}

    out = tmp_path / "recovered"
    with pytest.raises(ValueError, match="replay still fails"):
        execute(**{**kwargs, "out": out, "generate": forbidden, "judge": forbidden},
                recover_from=kwargs["out"], replay_judgment=broken)
    assert not out.exists()
