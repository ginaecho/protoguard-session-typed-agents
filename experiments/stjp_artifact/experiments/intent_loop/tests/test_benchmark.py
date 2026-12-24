"""Offline acceptance tests for the independent intent benchmark."""
from dataclasses import asdict, replace
import json
import socket

import pytest

from experiments.intent_loop.benchmark.dataset import digest, json_digest, load_dataset
from experiments.intent_loop.benchmark.grading import grade
from experiments.intent_loop.benchmark.replay import Replay
from experiments.intent_loop.benchmark.runner import (
    CONDITIONS, Request, Response, Validation, compiler_validator, run,
)
from experiments.intent_loop.benchmark.smoke import (
    BAD, GOOD, SOURCE, generate, judge, run_smoke, synthetic_item, validate,
)


def _dataset(tmp_path, *, approved=False):
    source = tmp_path / "intent.txt"
    source.write_bytes(SOURCE.encode())
    row = synthetic_item().annotation
    row["source"] = {"path": "intent.txt", "sha256": digest(source.read_bytes())}
    if approved:
        payload = {k: v for k, v in row.items() if k != "approval"}
        row["approval"] = {"status": "approved", "reviewer": "test-only",
                           "annotation_sha256": json_digest(payload)}
    path = tmp_path / "annotations.json"
    path.write_text(json.dumps({"schema_version": 1, "items": [row]}),
                    encoding="utf-8")
    return path


def _run(tmp_path, **kwargs):
    options = {"items": (synthetic_item(),), "generate": generate, "judge": judge,
               "validate": validate, "out": tmp_path / "run", "fixture": True,
               "generator_id": "fixture", "judge_id": "synthetic-oracle-v1",
               "validator_id": "fixture", "frozen_config": {"lessons": []}}
    options.update(kwargs)
    return run(**options)


def test_annotations_require_approval_and_source_integrity(tmp_path):
    path = _dataset(tmp_path)
    with pytest.raises(ValueError, match="approval"):
        load_dataset(path, tmp_path)
    assert len(load_dataset(path, tmp_path, allow_draft=True)) == 1
    (tmp_path / "intent.txt").write_text("Changed requirement", encoding="utf-8")
    with pytest.raises(ValueError, match="Source hash changed"):
        load_dataset(path, tmp_path, allow_draft=True)


def test_approval_is_bound_to_requirements_and_witnesses(tmp_path):
    path = _dataset(tmp_path, approved=True)
    assert len(load_dataset(path, tmp_path)) == 1
    data = json.loads(path.read_text())
    data["items"][0]["requirements"][0]["text"] = "A different requirement"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="Stale annotation approval"):
        load_dataset(path, tmp_path)


@pytest.mark.parametrize("mutation, message", [
    ("quote", "Unverifiable"), ("family", "crosses"), ("duplicate", "Duplicate"),
    ("path", "escapes"), ("witness", "unknown requirements"),
])
def test_annotation_schema_rejects_invalid_evidence(tmp_path, mutation, message):
    path = _dataset(tmp_path)
    data = json.loads(path.read_text())
    item = data["items"][0]
    if mutation == "quote":
        item["requirements"][0]["source_quote"] = "Invented source"
    elif mutation == "family":
        second = json.loads(json.dumps(item))
        second.update(item_id="paraphrase", split="held_out")
        data["items"].append(second)
    elif mutation == "duplicate":
        item["requirements"].append(item["requirements"][0])
    elif mutation == "path":
        item["source"]["path"] = "../outside.txt"
    else:
        item["witnesses"][0]["requirement_ids"] = ["unknown"]
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        load_dataset(path, tmp_path, allow_draft=True)


def test_independent_oracle_catches_distiller_omission():
    item = synthetic_item()
    # The generator supplies no checklist. The source oracle still contains ORDER.
    report = grade(item, BAD, judge(item, BAD))
    assert report["must_unmet"] == ["ORDER"]
    assert not report["faithful"]
    assert grade(item, GOOD, judge(item, GOOD))["faithful"]


def test_missing_critical_requirement_cannot_hide_in_average():
    item = synthetic_item()
    annotation = item.annotation
    for index in range(20):
        annotation["requirements"].append({
            **annotation["requirements"][0], "rid": f"CONVENIENCE-{index}",
            "priority": "should"})
    item = replace(item, annotation_json=json.dumps(annotation))
    raw = judge(item, GOOD)
    raw["coverage"][0]["verdict"] = "partial"
    raw["coverage"].extend(
        {"rid": f"CONVENIENCE-{index}", "verdict": "yes", "evidence": "fixture"}
        for index in range(20))
    result = grade(item, GOOD, raw)
    assert result["coverage_recall"] > .95
    assert not result["faithful"]


@pytest.mark.parametrize("key", ["coverage", "witnesses"])
def test_missing_or_duplicate_evidence_blocks_certification(key):
    item = synthetic_item()
    raw = judge(item, GOOD)
    raw[key] = []
    assert not grade(item, GOOD, raw)["faithful"]
    raw = judge(item, GOOD)
    raw[key].append(raw[key][0])
    with pytest.raises(ValueError, match="duplicate"):
        grade(item, GOOD, raw)


@pytest.mark.parametrize("key", [
    "overconstraints", "contradictions", "ungrounded_additions",
])
def test_semantic_faults_block_even_with_complete_coverage(key):
    item = synthetic_item()
    raw = judge(item, GOOD)
    raw[key] = ["Unrequested rejection of a legal behavior"]
    assert not grade(item, GOOD, raw)["faithful"]


def test_judgments_bound_to_candidate():
    with pytest.raises(ValueError, match="bound"):
        grade(synthetic_item(), BAD, judge(synthetic_item(), GOOD))


@pytest.mark.parametrize("field", ["item_id", "annotation_sha256"])
def test_common_grading_boundary_checks_item_and_annotation(field):
    item = synthetic_item()
    raw = judge(item, GOOD)
    raw[field] = "different"
    with pytest.raises(ValueError, match="bound"):
        grade(item, GOOD, raw)


def test_programmatic_run_rechecks_approval_before_generation(tmp_path):
    item = synthetic_item()
    row = item.annotation
    row["approval"] = {
        "status": "approved", "reviewer": "test-only",
        "annotation_sha256": json_digest({k: v for k, v in row.items() if k != "approval"}),
    }
    row["requirements"][0]["text"] = "Changed after review"
    stale = replace(item, annotation_json=json.dumps(row))
    with pytest.raises(ValueError, match="Stale annotation approval"):
        _run(tmp_path, items=(stale,), fixture=False)
    assert not (tmp_path / "run").exists()


def test_smoke_is_offline_and_explicitly_not_empirical(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Network access is prohibited in offline tests")
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    summary = run_smoke(tmp_path / "smoke")
    assert summary["fixture"] and not summary["empirical_claim_allowed"]
    assert summary["arms"]["one_shot"]["yield"] == 0
    assert summary["arms"]["faithfulness_repair"]["yield"] == 1
    assert summary["physical_generation_cost"]["usd"] == 0
    assert summary["final_judging_cost"]["usd"] == 0
    manifest = json.loads((tmp_path / "smoke" / "manifest.json").read_text())
    assert manifest["status"] == "complete"
    assert manifest["annotations"][0]["approval"]["status"] == "draft"


def test_pairing_equal_revision_allowance_and_oracle_isolation(tmp_path):
    calls = []
    judging_started = False
    def tracked_generate(request):
        assert not judging_started
        assert "ORDER" not in json.dumps(asdict(request))
        calls.append(request)
        return generate(request)
    def tracked_judge(item, candidate):
        nonlocal judging_started
        judging_started = True
        return judge(item, candidate)
    def tracked_validate(candidate, require_guards):
        assert require_guards is False  # no hidden annotations in repair signals
        return validate(candidate, require_guards)
    summary = _run(tmp_path, generate=tracked_generate, judge=tracked_judge,
                   validate=tracked_validate, revisions=3)
    assert sum(r.stage == "draft" for r in calls) == 1
    for stage in ("faithfulness_repair", "faithfulness_feedback",
                  "generic_revision", "generic_feedback"):
        assert sum(r.stage == stage for r in calls) == 3
    assert summary["arms"]["faithfulness_repair"]["requests"] == 7
    assert summary["arms"]["generic_revision"]["requests"] == 7


def test_generation_failures_remain_in_denominators_and_cost(tmp_path):
    failed = replace(synthetic_item(), item_id="failure", intent="fail")
    def failing(request):
        if request.intent == "fail":
            return Response(error="provider refused", tokens_in=3, tokens_out=0, usd=.25)
        return generate(request)
    summary = _run(tmp_path, items=(synthetic_item(), failed), generate=failing)
    for arm in CONDITIONS:
        assert summary["arms"][arm]["attempted"] == 2
        assert summary["arms"][arm]["failed_cells"] == 1
        assert summary["arms"][arm]["usd"] == .25
    assert summary["arms"]["faithfulness_repair"]["yield"] == .5
    assert summary["physical_generation_cost"]["usd"] == .25


def test_failed_revisions_count_even_when_previous_artifact_was_valid(tmp_path):
    def failing(request):
        if request.stage == "faithfulness_repair":
            return Response(error="timeout", tokens_in=5, tokens_out=0, usd=.3)
        return generate(request)
    summary = _run(tmp_path, generate=failing)
    assert summary["arms"]["faithfulness_repair"]["failed_cells"] == 1
    assert summary["arms"]["faithfulness_repair"]["yield"] == 0
    assert summary["arms"]["faithfulness_repair"]["usd"] == .3


def test_grading_failure_is_unknown_not_a_dropped_item(tmp_path):
    def unavailable(item, candidate):
        return {"judge": "synthetic-oracle-v1", "error": "grader unavailable",
                "usage": {"tokens_in": 2, "tokens_out": 0, "usd": .1}}
    summary = _run(tmp_path, judge=unavailable)
    for arm in CONDITIONS:
        assert summary["arms"][arm]["grading_errors"] == 1
        assert summary["arms"][arm]["unknown_final_grades"] == 1
        assert summary["arms"][arm]["yield"] == 0
    assert summary["final_judging_cost"]["usd"] == pytest.approx(.2)


def test_identical_candidates_get_one_blind_final_judgment(tmp_path):
    calls = []
    def counted(item, candidate):
        calls.append(candidate)
        return judge(item, candidate)
    _run(tmp_path, judge=counted, trials=2)
    assert calls == [BAD, GOOD]


def test_complete_capture_replays_same_paired_results(tmp_path):
    expected = _run(tmp_path)
    directory = tmp_path / "run"
    events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()]
    attempts = [json.loads(line) for line in (directory / "attempts.jsonl").read_text().splitlines()]
    raw_judgments = [json.loads(line) for line in (directory / "judgments.jsonl").read_text().splitlines()]
    unique_judgments = {}
    for record in raw_judgments:
        value = record["judgment"]
        value.update(item_id=record["item_id"],
                     annotation_sha256=json_digest(synthetic_item().annotation))
        unique_judgments[value["candidate_sha256"]] = value
    data = {
        "schema_version": 1,
        "events": [{"request_sha256": json_digest(e["request"]),
                    "response": e["response"]} for e in events],
        "validations": {digest(a["candidate"].encode()): a["validation"] for a in attempts},
        "judgments": list(unique_judgments.values()),
    }
    path = tmp_path / "capture.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    replay = Replay(path)
    actual = _run(tmp_path, out=tmp_path / "replayed",
                  generate=replay.generate, validate=replay.validate, judge=replay.judge)
    assert actual == expected


def test_unknown_usage_is_not_zero(tmp_path):
    summary = _run(tmp_path, generate=lambda request: Response(BAD))
    assert summary["arms"]["one_shot"]["usd"] is None
    assert summary["physical_generation_cost"]["tokens_in"] is None


def test_no_implicit_live_execution_and_no_overwrite(tmp_path):
    with pytest.raises(ValueError, match="approval"):
        _run(tmp_path, fixture=False)
    _run(tmp_path)
    with pytest.raises(FileExistsError):
        _run(tmp_path)


def test_unexpected_adapter_error_leaves_incomplete_manifest(tmp_path):
    def broken(request):
        raise RuntimeError("adapter bug")
    with pytest.raises(RuntimeError, match="adapter bug"):
        _run(tmp_path, generate=broken)
    manifest = json.loads((tmp_path / "run" / "manifest.json").read_text())
    assert manifest["status"] == "incomplete"
    assert not (tmp_path / "run" / "summary.json").exists()


def test_replay_binds_requests_and_oracle(tmp_path):
    item = synthetic_item()
    request = Request(SOURCE, "draft", 0)
    raw = judge(item, BAD)
    raw.update(item_id=item.item_id, annotation_sha256=json_digest(item.annotation))
    data = {"schema_version": 1, "events": [
        {"request_sha256": json_digest(asdict(request)),
         "response": asdict(Response(BAD))}],
        "validations": {digest(BAD.encode()): asdict(validate(BAD, False))},
        "judgments": [raw]}
    path = tmp_path / "replay.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    replay = Replay(path)
    assert replay.generate(request).text == BAD
    assert replay.validate(BAD, False).valid
    assert replay.judge(item, BAD)["coverage"][0]["verdict"] == "no"
    with pytest.raises(ValueError, match="exhausted"):
        replay.generate(request)
    with pytest.raises(ValueError, match="mismatch"):
        Replay(path).generate(replace(request, intent="different"))
    changed = item.annotation
    changed["requirements"][0]["text"] = "Changed oracle"
    with pytest.raises(KeyError):
        replay.judge(replace(item, annotation_json=json.dumps(changed)), BAD)


@pytest.mark.parametrize("kwargs", [
    {"tokens_in": -1}, {"tokens_out": True}, {"usd": float("nan")}, {"usd": -1},
])
def test_invalid_usage_rejected(kwargs):
    with pytest.raises(ValueError, match="usage"):
        Response(BAD, **kwargs)


def test_validity_flags_cannot_be_truthy_strings():
    with pytest.raises(ValueError, match="booleans"):
        Validation("false", True, "malformed adapter")  # type: ignore[arg-type]


def test_smoke_honors_trial_and_revision_options(tmp_path):
    result = run_smoke(tmp_path / "limited", trials=2, revisions=0)
    for arm in CONDITIONS:
        assert result["arms"][arm]["attempted"] == 2
        assert result["arms"][arm]["yield"] == 0


def test_cli_rejects_silently_ignored_real_validator(monkeypatch):
    from experiments.intent_loop.benchmark.__main__ import main
    monkeypatch.setattr("sys.argv", ["benchmark", "--smoke", "--real-validator"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2


@pytest.mark.parametrize("suffix", [
    "\n=== REFN ===", "\n=== REFN ===\n# comment only",
    "\n=== REFN ===\ngarbage",
])
def test_local_adapter_rejects_optional_emitted_empty_sidecars(monkeypatch, suffix):
    from experiments.seam_bench.eval import validity
    monkeypatch.setattr(validity, "validate", lambda _text: (True, "fixture structure"))
    result = compiler_validator(BAD + suffix, False)
    assert result.structure
    assert not result.refinements and not result.valid


def test_local_adapter_uses_real_parser_for_good_sidecar(monkeypatch):
    from experiments.intent_loop import mockdata
    from experiments.seam_bench.eval import validity
    monkeypatch.setattr(validity, "validate", lambda _text: (True, "fixture structure"))
    assert compiler_validator(mockdata.GUARDED_FIXED_DRAFT, True).valid


@pytest.mark.parametrize("arm", ["faithfulness_repair", "generic_revision"])
def test_rejected_proposal_persisted_and_diagnostic_reaches_next_round(tmp_path, arm):
    requests = []
    invalid = "module Broken; unknown role BranchActor"
    def generator(request):
        requests.append(request)
        if request.stage == "draft":
            return Response(GOOD)
        if request.stage == arm and request.round == 1:
            return Response(invalid)
        return Response("review" if request.stage.endswith("_feedback") else GOOD)
    def validator(candidate, require_guards):
        return Validation(candidate != invalid, True,
                          "Source role not enabled: BranchActor" if candidate == invalid else "")
    result = _run(tmp_path, generate=generator, validate=validator, revisions=2)
    rows = [json.loads(s) for s in (tmp_path / "run" / "cells.jsonl").read_text().splitlines()]
    cell = next(c for c in rows if c["condition"] == arm)
    assert cell["attempts"][1]["candidate"] == invalid
    assert cell["attempts"][1]["accepted"] is False
    assert cell["candidate_sha256"] == digest(GOOD.encode())
    next_repair = next(r for r in requests if r.stage == arm and r.round == 2)
    assert next_repair.candidate == GOOD
    assert "Source role not enabled: BranchActor" in next_repair.feedback
    assert digest(invalid.encode()) in next_repair.feedback
    assert result["arms"][arm]["yield"] == 1


def test_invalid_initial_can_recover_without_oracle_selection(tmp_path):
    def generator(request):
        return Response(BAD if request.stage == "draft" else
                        "review" if request.stage.endswith("_feedback") else GOOD)
    result = _run(tmp_path, generate=generator,
                  validate=lambda c, g: Validation(c == GOOD, True, "repair syntax"))
    assert result["arms"]["one_shot"]["valid"] == 0
    assert all(result["arms"][a]["valid"] == 1 for a in CONDITIONS[1:])


def test_required_guards_only_checked_after_all_generation(tmp_path):
    item = synthetic_item()
    annotation = item.annotation
    annotation["requirements"][0]["kind"] = "value"
    item = replace(item, annotation_json=json.dumps(annotation))
    final_checks = []
    def generator(request):
        assert not final_checks
        assert "SECRET_REQUIRED_GUARD" not in request.feedback
        return generate(request)
    def validator(candidate, require_guards):
        if require_guards:
            final_checks.append(candidate)
            return Validation(True, False, "SECRET_REQUIRED_GUARD")
        return Validation(True, True, "")
    summary = _run(tmp_path, items=(item,), generate=generator, validate=validator)
    assert len(final_checks) == 4
    assert all(summary["arms"][arm]["valid"] == 0 for arm in CONDITIONS)
    rows = [json.loads(s) for s in (tmp_path / "run" / "cells.jsonl").read_text().splitlines()]
    assert all(c["repair_validation"]["refinements"] for c in rows)
    assert not any(c["validation"]["refinements"] for c in rows)
    assert (tmp_path / "run" / "final_validations.jsonl").exists()


@pytest.mark.parametrize("field", ["coverage", "witnesses", "contradictions",
                                  "ungrounded_additions", "overconstraints"])
@pytest.mark.parametrize("malformed", ["missing", "string", "bad_row"])
def test_live_judge_schema_failure_is_explicit(field, malformed):
    from experiments.intent_loop.benchmark.live import make_judge
    from experiments.intent_loop.llm import MockChat, Meter
    item = synthetic_item()
    raw = judge(item, GOOD)
    if malformed == "missing":
        raw.pop(field)
    elif malformed == "string":
        raw[field] = "none"
    else:
        raw[field] = [None]
    result = make_judge(MockChat([json.dumps(raw)]), Meter(), "judge-test")(item, GOOD)
    assert result["error"]
    assert "coverage" not in result


def test_live_judge_receives_full_source_allowances_notes_and_original_acceptance():
    from experiments.intent_loop.benchmark.live import make_judge
    from experiments.intent_loop.llm import MockChat, Meter
    item = synthetic_item()
    llm = MockChat([json.dumps(judge(item, GOOD))])
    result = make_judge(llm, Meter(), "judge-test")(item, GOOD)
    assert grade(item, GOOD, result)["faithful"]
    prompt = llm.calls[0][2]
    assert item.intent in prompt
    assert item.annotation["allowed_elaborations"][0] in prompt
    assert item.annotation["annotation_notes"][0] in prompt
    assert json.dumps(item.annotation, ensure_ascii=False, indent=2) in prompt


def test_source_grounded_method_is_local_and_shared_draft_is_unchanged():
    from experiments.intent_loop.benchmark.live import make_generate
    from experiments.intent_loop.llm import MockChat, Meter
    chats = {}
    for method in ("legacy", "source_grounded"):
        llm = MockChat(lambda system, user: GOOD)
        adapter = make_generate(llm, Meter(), method=method)
        adapter(Request(SOURCE, "draft", 0))
        adapter(Request(SOURCE, "faithfulness_feedback", 1, BAD, "Review source"))
        adapter(Request(SOURCE, "faithfulness_repair", 1, BAD, "Missing goods"))
        chats[method] = llm.calls
    assert chats["legacy"][0] == chats["source_grounded"][0]
    assert "Do not add new roles" in chats["legacy"][2][1]
    assert "New messages, roles" in chats["source_grounded"][2][1]
    assert "causal knowledge" in chats["source_grounded"][1][1]
    assert SOURCE in chats["source_grounded"][2][2]
    assert "ORDER" not in chats["source_grounded"][2][2]


def _training_run(tmp_path, *, split="calibration"):
    path = _dataset(tmp_path, approved=True)
    item = load_dataset(path, tmp_path)[0]
    annotation = item.annotation
    annotation["split"] = split
    annotation["approval"]["annotation_sha256"] = json_digest(
        {k: v for k, v in annotation.items() if k != "approval"})
    item = replace(item, split=split, annotation_json=json.dumps(annotation))
    # Synthetic artifacts exercise mining only; never presented as learned data.
    _run(tmp_path, items=(item,), fixture=False,
         validator_id="local-scribble-and-refinement-checks")
    return item, tmp_path / "run"


def test_training_mines_only_valid_faithful_and_binds_full_provenance(tmp_path):
    from experiments.intent_loop.benchmark.training import build_training_pack, load_training_pack
    item, directory = _training_run(tmp_path)
    pack_path = tmp_path / "pack.json"
    pack = build_training_pack([directory], pack_path, tmp_path, version="test-v1")
    loaded = load_training_pack(pack_path, tmp_path)
    assert loaded.identity == pack.identity
    assert pack.payload["exemplars"]
    assert all(e["protocol"] == GOOD for e in pack.payload["exemplars"])
    provenance = pack.identity["provenance"]
    assert provenance["runs"][0]["files"]["manifest.json"]
    assert all(p["source_sha256"] == item.annotation["source"]["sha256"]
               and p["family"] == item.family for p in provenance["items"])
    with pytest.raises(FileExistsError):
        build_training_pack([directory], pack_path, tmp_path, version="test-v2")
    (directory / "events.jsonl").write_text("changed")
    with pytest.raises(ValueError, match="hash changed"):
        load_training_pack(pack_path, tmp_path)


@pytest.mark.parametrize("collision", ["item_id", "family", "source"])
def test_training_eval_exclusion_and_explicit_development_reuse(tmp_path, collision):
    from experiments.intent_loop.benchmark.training import build_training_pack
    item, directory = _training_run(tmp_path)
    pack = build_training_pack([directory], tmp_path / "pack.json", tmp_path, version="test")
    ann = item.annotation
    ann["source"]["sha256"] = "a" * 64
    evaluation = replace(item, item_id="new", family="new", intent="new",
                         annotation_json=json.dumps(ann))
    assert pack.check_eval((evaluation,))["disjoint"]
    evaluation = replace(evaluation, **{
        "item_id": {"item_id": item.item_id},
        "family": {"family": item.family},
        "source": {"intent": item.intent},
    }[collision])
    with pytest.raises(ValueError, match="overlap"):
        pack.check_eval((evaluation,))
    assert "development" in pack.check_eval((evaluation,), allow_overlap=True)["claim_scope"]
    with pytest.raises(ValueError, match="held_out"):
        pack.check_eval((replace(evaluation, split="held_out"),), allow_overlap=True)


def test_heldout_training_is_prohibited(tmp_path):
    from experiments.intent_loop.benchmark.training import build_training_pack
    _, directory = _training_run(tmp_path, split="held_out")
    with pytest.raises(ValueError, match="held_out"):
        build_training_pack([directory], tmp_path / "pack.json", tmp_path, version="test")


def test_training_pack_never_changes_baselines_or_shared_draft(tmp_path):
    from experiments.intent_loop.benchmark.training import build_training_pack
    from experiments.intent_loop.benchmark.live import make_generate
    from experiments.intent_loop.llm import MockChat, Meter
    _, directory = _training_run(tmp_path)
    pack = build_training_pack([directory], tmp_path / "pack.json", tmp_path, version="test")
    def prompts(training):
        llm = MockChat(lambda system, user: GOOD)
        adapter = make_generate(llm, Meter(), training_pack=training)
        for stage in ("draft", "compiler_repair", "generic_feedback",
                      "generic_revision", "faithfulness_feedback", "faithfulness_repair"):
            adapter(Request(SOURCE, stage, 1, BAD, "review"))
        return llm.calls
    plain, trained = prompts(None), prompts(pack)
    assert plain[:4] == trained[:4]
    assert "FROZEN TRAINING CONTEXT" in trained[4][1]
    assert "FROZEN TRAINING CONTEXT" in trained[5][1]


def test_reused_initial_drafts_preserve_pairing_and_do_not_spend(tmp_path):
    from experiments.intent_loop.benchmark.training import load_initial_drafts
    item, directory = _training_run(tmp_path)
    drafts, snapshot = load_initial_drafts(directory, (item,), 1)
    def generator(request):
        assert request.stage != "draft"
        return generate(request)
    result = _run(tmp_path, items=(item,), generate=generator,
                  initial_drafts=drafts, out=tmp_path / "paired")
    assert snapshot["sha256"]
    assert result["physical_generation_cost"]["requests"] == 8
    assert result["arms"]["one_shot"]["requests"] == 1
    with pytest.raises(ValueError, match="source mismatch"):
        load_initial_drafts(directory, (replace(item, intent="different"),), 1)


@pytest.mark.parametrize("argv", [
    ["--live", "--out", "unused"],
    ["--smoke", "--training-pack", "unused"],
    ["--build-training-pack", "--out", "unused"],
    ["--live", "--real-validator", "--allow-training-overlap"],
])
def test_cli_fails_before_paid_adapter_creation(argv, monkeypatch):
    from experiments.intent_loop.benchmark.__main__ import main
    monkeypatch.setattr("sys.argv", ["benchmark", *argv])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2


def test_transport_freeze_is_actual_and_secret_free():
    from types import SimpleNamespace
    from experiments.intent_loop.benchmark.live import transport_config
    from experiments.intent_loop.settings import Settings
    settings = Settings(endpoint="https://example.openai.azure.com", api_key="SECRET",
                        model="actual-deployment", max_tokens=4096)
    actual = transport_config(SimpleNamespace(settings=settings, max_tokens=4096))
    assert actual["model"] == "actual-deployment"
    assert actual["max_tokens"] == 4096
    assert actual["sampling"]["temperature"] == "provider default (not sent)"
    assert "SECRET" not in json.dumps(actual)
    settings.endpoint += "?api-key=SECRET"
    with pytest.raises(ValueError, match="Endpoint"):
        transport_config(SimpleNamespace(settings=settings, max_tokens=4096))


def test_training_uses_compiler_rejections_not_final_judge_findings(tmp_path):
    from experiments.intent_loop.benchmark.training import build_training_pack
    path = _dataset(tmp_path, approved=True)
    item = load_dataset(path, tmp_path)[0]
    invalid = "missing module"
    def generator(request):
        if request.stage == "faithfulness_repair" and request.round == 1:
            return Response(invalid)
        return Response("review" if request.stage.endswith("_feedback") else GOOD)
    _run(tmp_path, items=(item,), generate=generator,
         validate=lambda c, g: Validation(c != invalid, True, invalid if c == invalid else ""),
         fixture=False, validator_id="local-scribble-and-refinement-checks")
    pack = build_training_pack([tmp_path / "run"], tmp_path / "pack.json", tmp_path,
                               version="test")
    assert len(pack.payload["exemplars"]) == 1  # repeated successful arms are not extra examples
    assert any("module <Name>" in line for line in pack.payload["rulebook"])
    assert any(row["rejected_attempts"] for row in pack.identity["provenance"]["items"])
    assert "curated" in pack.payload["lesson_origin"].lower()
    assert all("ORDER" not in e["intent"] for e in pack.payload["exemplars"])


@pytest.mark.parametrize("mutation", ["source", "pack"])
def test_training_pack_detects_changed_source_or_content(tmp_path, mutation):
    from experiments.intent_loop.benchmark.training import build_training_pack, load_training_pack
    _, directory = _training_run(tmp_path)
    path = tmp_path / "pack.json"
    build_training_pack([directory], path, tmp_path, version="test")
    if mutation == "source":
        (tmp_path / "intent.txt").write_text("changed")
    else:
        data = json.loads(path.read_text())
        data["payload"]["exemplars"][0]["protocol"] = BAD
        path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="hash"):
        load_training_pack(path, tmp_path)


def test_training_rejects_incomplete_fixture_and_unvalidated_runs(tmp_path):
    from experiments.intent_loop.benchmark.training import build_training_pack
    _, directory = _training_run(tmp_path)
    path = directory / "manifest.json"
    original = json.loads(path.read_text())
    for patch in ({"status": "incomplete"}, {"fixture": True},
                  {"validator": "unvalidated-live-run"}):
        path.write_text(json.dumps(original | patch))
        with pytest.raises(ValueError):
            build_training_pack([directory], tmp_path / "pack.json", tmp_path, version="test")
    assert not (tmp_path / "pack.json").exists()


def test_cli_build_and_check_pack_are_offline(tmp_path, monkeypatch, capsys):
    from experiments.intent_loop.benchmark.__main__ import main
    _, directory = _training_run(tmp_path)
    path = tmp_path / "pack.json"
    monkeypatch.setattr("sys.argv", ["benchmark", "--build-training-pack",
                        "--training-run", str(directory), "--pack-version", "test",
                        "--repo-root", str(tmp_path), "--out", str(path)])
    assert main() == 0
    monkeypatch.setattr("sys.argv", ["benchmark", "--check-training-pack",
                        "--training-pack", str(path), "--allow-training-overlap",
                        "--repo-root", str(tmp_path),
                        "--annotations", str(tmp_path / "annotations.json")])
    assert main() == 0
    assert "development same-case reuse" in capsys.readouterr().out


def test_replay_requires_explicit_final_guard_capture(tmp_path):
    path = tmp_path / "capture.json"
    path.write_text(json.dumps({"schema_version": 1, "judgments": [],
                               "validations": {digest(GOOD.encode()): asdict(validate(GOOD, False))}}))
    assert Replay(path).validate(GOOD, False).valid
    assert not Replay(path).validate(GOOD, True).valid


def test_live_adapter_freezes_actual_models_prompts_and_training_scope(monkeypatch):
    from types import SimpleNamespace
    from experiments.intent_loop import settings
    from experiments.intent_loop.benchmark import live
    monkeypatch.setattr(settings, "load", lambda: settings.Settings(
        endpoint="https://example.openai.azure.com", model="configured",
        judge_model="configured-judge", api_key="SECRET"))
    def build(meter, role):
        return SimpleNamespace(settings=settings.Settings(
            endpoint="https://example.openai.azure.com", api_key="SECRET",
            model="actual-" + role), max_tokens=4096)
    monkeypatch.setattr(live, "build_chat", build)
    generate_adapter, _, gen_id, judge_id, _, _ = live.build_live_adapters()
    config = generate_adapter.frozen_config
    assert "actual-learner" in gen_id and "actual-judge" in judge_id
    assert live.EVALUATOR_VERSION in judge_id
    assert config["prompt_sha256"] == json_digest(config["prompts"])
    assert config["training_pack"] is None
    assert config["training_target"] == "faithfulness_feedback and faithfulness_repair only"
    assert "SECRET" not in json.dumps(config)


def test_failed_live_call_preserves_reported_usage():
    from types import SimpleNamespace
    from experiments.intent_loop.benchmark.live import make_generate
    from experiments.intent_loop.llm import Meter, EmptyReplyError
    meter = Meter()
    class FailingChat:
        def complete(self, *args, **kwargs):
            meter.add("draft", 0, 0,
                      usage=SimpleNamespace(prompt_tokens=9, completion_tokens=12))
            raise EmptyReplyError("empty after paid provider reply")
    response = make_generate(FailingChat(), meter)(Request(SOURCE, "draft", 0))
    assert response.error
    assert (response.tokens_in, response.tokens_out) == (9, 12)


def test_programmatic_live_training_requires_exclusion_preflight():
    from experiments.intent_loop.benchmark.live import build_live_adapters
    with pytest.raises(ValueError, match="evaluation items"):
        build_live_adapters(training_pack=object())
