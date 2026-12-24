"""Offline tests for the opt-in per-round semantic-F1 benchmark."""
from __future__ import annotations

from copy import deepcopy
import json
import shutil
import sys

import pytest

from experiments.intent_loop.benchmark.dataset import (
    digest, json_digest, load_dataset, witness_scope,
)
from experiments.intent_loop.benchmark.authoring_contract import (
    AUTHORING_CONTRACT, AUTHORING_CONTRACT_SHA256, AUTHORING_CONTRACT_VERSION,
)
from experiments.intent_loop.benchmark.live import (
    generation_prompt_identity, make_generate,
)
from experiments.intent_loop.benchmark.campaign import DiskMemo, source_hashes
from experiments.intent_loop.benchmark.nuscr_validation import NUSCR_VALIDATOR_ID
from experiments.intent_loop.benchmark.roundwise import (
    CONDITIONS, DEFAULT_ANNOTATIONS, ROOT, ROUNDWISE_VERSION, _generate_trial, execute,
    generation_semantics_identity, is_known_unsupported_repair_eligible,
    main as roundwise_main,
)
from experiments.intent_loop.benchmark.roundwise_recovery import (
    _REVIEWED_GENERATION_SEMANTICS,
    assert_continuation_compatible,
    assert_judgment_disposition_continuation_compatible,
    assert_known_unsupported_repair_continuation_compatible,
    assert_known_unsupported_feature_continuation_compatible,
    assert_projectability_reclassification_continuation_compatible,
    assert_reclassification_continuation_compatible,
    allow_known_unsupported_repair,
    apply_known_unsupported_feature_disposition,
    dispose_stopped_judgment,
    file_manifest, generation_frozen_config, planned_transport_config,
    main as recovery_main,
    prepare_judgment_disposition_continuation,
    prepare_known_unsupported_repair_continuation,
    prepare_known_unsupported_feature_continuation,
    prepare_projectability_reclassification_continuation,
    prepare_reclassification_continuation, recover_generation,
    reclassify_stopped_campaign, validate_parent,
    reclassify_projectability_whitespace_stop,
    validate_judgment_disposition_child,
    validate_known_unsupported_repair_child,
    validate_known_unsupported_feature_child,
    validate_projectability_reclassification_child,
)
from experiments.intent_loop.benchmark.roundwise_metric import (
    INVENTORY_VERSION, METRIC_VERSION, InventoryError, extract_commitments,
    score_judgment, score_judgment_v4,
)
from experiments.intent_loop.benchmark.roundwise_live import (
    EVALUATOR_VERSION, JUDGE_SCHEMA_VERSION, JUDGE_SYSTEM,
    build_evidence_catalog, judge_frozen_config, make_roundwise_judge,
)
from experiments.intent_loop.benchmark.smoke import BAD, GOOD, SOURCE, synthetic_item
from experiments.intent_loop.benchmark.runner import Request, Response
from experiments.intent_loop.benchmark.repair_to_gate import (
    build_learning_points, compose_faithful_valid_gate, run_repair_to_gate,
)
from experiments.intent_loop.llm import Meter, MockChat
from experiments.scripts.finance_repair_to_gate import (
    load_reused_assessment, normalize_azure_openai_endpoint,
)


def judgment(item, candidate, inventory, *, recall="yes", precision="yes"):
    return {
        "item_id": item.item_id,
        "annotation_sha256": json_digest(item.annotation),
        "candidate_sha256": inventory["candidate_sha256"],
        "inventory_sha256": json_digest(inventory),
        "metric_version": METRIC_VERSION,
        "evaluator_version": "fixture-v1",
        "judge": "fixture-independent",
        "recall": [{
            "rid": row["rid"], "verdict": recall,
            "source_quote": row["source_quote"], "explanation": "fixture"
        } for row in item.annotation["requirements"] if row["scope"] == "protocol"],
        "precision": [{
            "commitment_id": unit["commitment_id"],
            "grounding": precision, "compatibility": precision,
            "candidate_anchor": unit["anchor"], "source_quote": SOURCE,
            "explanation": "fixture",
        } for unit in inventory["units"]],
        "witnesses": [{
            "wid": row["wid"], "verdict": "pass",
            "source_quote": SOURCE, "explanation": "fixture",
        } for row in item.annotation["witnesses"]],
        "contradictions": [], "ungrounded_additions": [], "overconstraints": [],
    }


def judgment_v4(item, candidate, inventory, *, recall="yes", precision="yes"):
    annotation = item.annotation
    catalog = build_evidence_catalog(item)
    source_id = catalog["source"][0]["evidence_id"]
    return {
        "item_id": item.item_id,
        "annotation_sha256": json_digest(item.annotation),
        "candidate_sha256": inventory["candidate_sha256"],
        "inventory_sha256": json_digest(inventory),
        "source_sha256": digest(item.intent.encode()),
        "source_catalog_sha256": catalog["catalog_sha256"],
        "metric_version": METRIC_VERSION,
        "evaluator_version": EVALUATOR_VERSION,
        "judge_schema_version": JUDGE_SCHEMA_VERSION,
        "judge": "fixture-independent-v4",
        "recall": [{
            "rid": row["rid"], "verdict": recall, "explanation": "fixture"
        } for row in annotation["requirements"] if row["scope"] == "protocol"],
        "precision": [{
            "commitment_id": unit["commitment_id"],
            "grounding": precision, "compatibility": precision,
            "evidence_ids": [source_id] if precision in {"yes", "partial"} else [],
            "explanation": "fixture",
        } for unit in inventory["units"]],
        "witnesses": [{
            "wid": row["wid"],
            "verdict": (
                "not_assessed"
                if witness_scope(row, annotation["requirements"]) == "external"
                else "pass"
            ),
            "evidence_ids": (
                []
                if witness_scope(row, annotation["requirements"]) == "external"
                else [source_id]
            ),
            "explanation": "fixture",
        } for row in annotation["witnesses"]],
        "contradictions": [], "ungrounded_additions": [], "overconstraints": [],
    }


def test_known_unsupported_repair_eligibility_is_exact_and_opt_in():
    formal = {
        "valid": False,
        "nuscr": {
            "validator_id": "docker-nuscr-coind-coinductive-full-v4",
            "candidate_sha256":
                "5e74b9280adcc712c4434985699007a8390680dc248cad2dc85c69479004f2ae",
            "status": "check_failed",
            "failure_class": "unsupported",
            "check": {
                "returncode": 124,
                "timed_out": False,
                "stdout": "",
                "stderr": (
                    "check: I'm sorry, it is unfortunate Non tail-recursive protocol is not\n"
                    "       implemented (raised at lib/mpst/gtype.ml: line 297)\n"),
            },
        },
    }
    policy = {
        "policy_version": "roundwise-known-unsupported-repair-v1",
        "decision_id": "sdlc-non-tail-recursion-fixed-repair-budget-v1",
        "item_id": "sdlc_release_gate_concurrent_withhold_v3",
        "trial": 1,
        "candidate_sha256":
            "5e74b9280adcc712c4434985699007a8390680dc248cad2dc85c69479004f2ae",
        "validator_id": "docker-nuscr-coind-coinductive-full-v4",
        "returncode": 124,
        "timed_out": False,
        "stdout": "",
        "stderr": formal["nuscr"]["check"]["stderr"],
        "formal_record": _known_sdlc_formal_relative(),
        "formal_record_sha256":
            "fef262a0692f845a3d6ea68f200daf3ae2365fcb632a5833cd09a0cb49004478",
        "failure_class_preserved": "unsupported",
        "formal_valid_preserved": False,
        "repair_budget": 3,
        "human_approved": False,
    }
    assert is_known_unsupported_repair_eligible(
        "sdlc_release_gate_concurrent_withhold_v3", 1,
        policy["candidate_sha256"], formal, policy)
    assert not is_known_unsupported_repair_eligible(
        "sdlc_release_gate_concurrent_withhold_v3", 1,
        policy["candidate_sha256"], formal, None)
    for mutation in (
        ("candidate_sha256", "0" * 64),
        ("returncode", 1),
        ("timed_out", True),
        ("stderr", "some other unsupported feature"),
    ):
        changed = deepcopy(policy)
        changed[mutation[0]] = mutation[1]
        assert not is_known_unsupported_repair_eligible(
            "sdlc_release_gate_concurrent_withhold_v3", 1,
            policy["candidate_sha256"], formal, changed)
    for key, value in (
        ("status", "tool_error"),
        ("failure_class", "tool_error"),
        ("failure_class", "infrastructure"),
    ):
        changed_formal = deepcopy(formal)
        changed_formal["nuscr"][key] = value
        assert not is_known_unsupported_repair_eligible(
            "sdlc_release_gate_concurrent_withhold_v3", 1,
            policy["candidate_sha256"], changed_formal, policy)
    for key, value in (
        ("returncode", 1),
        ("timed_out", True),
        ("stdout", "garbage"),
        ("stderr", ""),
    ):
        changed_formal = deepcopy(formal)
        changed_formal["nuscr"]["check"][key] = value
        assert not is_known_unsupported_repair_eligible(
            "sdlc_release_gate_concurrent_withhold_v3", 1,
            policy["candidate_sha256"], changed_formal, policy)


def _known_non_tail_feature_policy():
    return {
        "policy_version":
            "roundwise-known-unsupported-feature-disposition-v1",
        "decision_id":
            "sdlc-non-tail-recursion-calibration-feature-disposition-v1",
        "campaign_scope":
            "approved4-single-trial-three-revision-calibration-v1",
        "item_id": "sdlc_release_gate_concurrent_withhold_v3",
        "trial": 1,
        "validator_id": NUSCR_VALIDATOR_ID,
        "feature_id": "nuscr-non-tail-recursion-not-implemented-v1",
        "returncode": 124,
        "timed_out": False,
        "stdout": "",
        "stderr": (
            "check: I'm sorry, it is unfortunate Non tail-recursive protocol is not\n"
            "       implemented (raised at lib/mpst/gtype.ml: line 297)\n"),
        "failure_class_preserved": "unsupported",
        "formal_valid_preserved": False,
        "repair_budget": 3,
        "eligible_stage_rounds": [
            ["shared", "draft", 0],
            ["compiler_repair", "compiler_repair", 1],
            ["compiler_repair", "compiler_repair", 2],
            ["compiler_repair", "compiler_repair", 3],
            ["faithfulness_repair", "faithfulness_repair", 1],
            ["faithfulness_repair", "faithfulness_repair", 2],
            ["faithfulness_repair", "faithfulness_repair", 3],
            ["generic_revision", "generic_revision", 1],
            ["generic_revision", "generic_revision", 2],
            ["generic_revision", "generic_revision", 3],
        ],
        "selected_by": "agent-after-user-unavailable",
        "human_approved": False,
    }


def _known_non_tail_feature_formal(candidate_sha):
    stderr = _known_non_tail_feature_policy()["stderr"]
    return {
        "valid": False,
        "nuscr": {
            "validator_id": NUSCR_VALIDATOR_ID,
            "candidate_sha256": candidate_sha,
            "status": "check_failed",
            "failure_class": "unsupported",
            "check": {
                "returncode": 124, "timed_out": False,
                "stdout": "", "stderr": stderr,
            },
            "diagnostics": {
                "raw_stdout": "", "raw_stderr": stderr,
                "compiler_error_class": "unsupported_nuscr_feature",
            },
        },
    }


def test_known_non_tail_feature_disposition_matches_recurrence_not_candidate():
    policy = _known_non_tail_feature_policy()
    for candidate in (
            "5e74b9280adcc712c4434985699007a8390680dc248cad2dc85c69479004f2ae",
            "1a261626a972533a2fa0793969227c10f20e151500087b5f855fe886006f889a"):
        formal = _known_non_tail_feature_formal(candidate)
        assert is_known_unsupported_repair_eligible(
            "sdlc_release_gate_concurrent_withhold_v3", 1, candidate,
            formal, policy, arm="generic_revision",
            stage="generic_revision", round_no=1)
        assert formal["valid"] is False
        assert formal["nuscr"]["failure_class"] == "unsupported"


@pytest.mark.parametrize("mutation", [
    ("policy", "campaign_scope", "other-campaign"),
    ("policy", "policy_version", "unknown-v0"),
    ("policy", "decision_id", "unknown-decision"),
    ("policy", "feature_id", "some-other-unsupported-feature"),
    ("policy", "item_id", "finance"),
    ("policy", "trial", 2),
    ("policy", "validator_id", "docker-nuscr-other-v1"),
    ("policy", "human_approved", True),
    ("formal", "valid", True),
    ("nuscr", "status", "tool_error"),
    ("nuscr", "failure_class", "infrastructure"),
    ("nuscr", "validator_id", "docker-nuscr-other-v1"),
    ("check", "returncode", 1),
    ("check", "timed_out", True),
    ("check", "stdout", "unexpected"),
    ("check", "stderr", "another unsupported feature"),
    ("diagnostics", "compiler_error_class", "container_runtime_failure"),
    ("diagnostics", "raw_stderr", "another unsupported feature"),
])
def test_known_non_tail_feature_disposition_fails_closed(mutation):
    candidate = "1a261626a972533a2fa0793969227c10f20e151500087b5f855fe886006f889a"
    policy = _known_non_tail_feature_policy()
    formal = _known_non_tail_feature_formal(candidate)
    section, key, value = mutation
    if section == "policy":
        policy[key] = value
    elif section == "formal":
        formal[key] = value
    elif section == "nuscr":
        formal["nuscr"][key] = value
    else:
        formal["nuscr"][section][key] = value
    assert not is_known_unsupported_repair_eligible(
        "sdlc_release_gate_concurrent_withhold_v3", 1, candidate,
        formal, policy, arm="generic_revision",
        stage="generic_revision", round_no=1)


@pytest.mark.parametrize(
    ("item_id", "trial", "arm", "stage", "round_no"),
    [
        ("finance", 1, "generic_revision", "generic_revision", 1),
        ("sdlc_release_gate_concurrent_withhold_v3", 2,
         "generic_revision", "generic_revision", 1),
        ("sdlc_release_gate_concurrent_withhold_v3", 1,
         "one_shot", "one_shot", 1),
        ("sdlc_release_gate_concurrent_withhold_v3", 1,
         "generic_revision", "generic_feedback", 1),
        ("sdlc_release_gate_concurrent_withhold_v3", 1,
         "generic_revision", "generic_revision", 4),
    ],
)
def test_known_non_tail_feature_disposition_is_limited_to_fixed_schedule(
        item_id, trial, arm, stage, round_no):
    candidate = "1a261626a972533a2fa0793969227c10f20e151500087b5f855fe886006f889a"
    assert not is_known_unsupported_repair_eligible(
        item_id, trial, candidate, _known_non_tail_feature_formal(candidate),
        _known_non_tail_feature_policy(), arm=arm, stage=stage,
        round_no=round_no)


def test_inventory_complete_categories_dedup_and_versioned_ids():
    candidate = """module D;
data <java> "java.lang.String" from "rt.jar" as String;
data <java> "java.lang.Integer" from "rt.jar" as Int;
global protocol D(role A, role B, role C) {
  Start(String) from A to B;
  Start(String) from A to B;
  choice at B {
    Left(Int) from B to C;
    rec X { Again(String) from C to B; continue X; }
  } or {
    Right(Int) from B to C;
  }
  Finish(String) from C to A;
}
=== REFN ===
[B -> C : Left]
type: int
require: x > 0
"""
    inventory = extract_commitments(candidate)
    categories = {row["category"] for row in inventory["units"]}
    assert inventory["inventory_version"] == INVENTORY_VERSION
    assert {"message", "branch", "control_dependency", "recursion",
            "continue", "value_refinement"} <= categories
    starts = [row for row in inventory["units"]
              if row["category"] == "message" and "Start" in row["anchor"]]
    assert len(starts) == 1
    assert all(row["commitment_id"].startswith(INVENTORY_VERSION + ":")
               for row in inventory["units"])
    assert [row["kind"] for row in inventory["prefix_declarations"]] == [
        "module", "data", "data"]


def test_inventory_uses_participant_causality_across_independent_actions():
    candidate = """global protocol Causal(role A, role B, role C, role D, role E) {
      X(String) from A to B;
      Independent(String) from C to D;
      Z(String) from B to E;
    }"""
    units = extract_commitments(candidate)["units"]
    dependencies = [
        row for row in units if row["category"] == "control_dependency"
    ]
    anchors = {row["anchor"] for row in dependencies}
    assert (
        "X(String) from A to B; PARTICIPANT_LOCAL_BEFORE(B) "
        "Z(String) from B to E;"
    ) in anchors
    assert not any("Independent" in anchor for anchor in anchors)
    assert dependencies[0]["details"]["shared_participants"] == ["B"]


def test_causal_dependencies_retain_distinct_branch_contexts():
    candidate = """global protocol BranchCausal(role A, role B, role C, role D) {
      Start(String) from A to B;
      choice at B {
        Left(String) from B to C;
        LeftDone(String) from C to D;
      } or {
        Right(String) from B to C;
        RightDone(String) from C to D;
      }
      Finish(String) from D to A;
    }"""
    dependencies = [
        row for row in extract_commitments(candidate)["units"]
        if row["category"] == "control_dependency"
    ]
    exits = [
        row for row in dependencies
        if ("Done(String)" in row["anchor"]
            and "PARTICIPANT_LOCAL_BEFORE(D) Finish(" in row["anchor"])
    ]
    assert len(exits) == 2
    assert exits[0]["context"] != exits[1]["context"]
    assert all(any(part.startswith("choice:B:") for part in row["context"])
               for row in exits)


def test_continue_path_does_not_fall_through_recursion_exit():
    candidate = """global protocol LoopExit(role A, role B, role C) {
      rec Loop {
        choice at A {
          Again(String) from A to B;
          continue Loop;
        } or {
          Stop(String) from A to B;
        }
      }
      Done(String) from B to C;
    }"""
    dependencies = [
        row["details"] for row in extract_commitments(candidate)["units"]
        if row["category"] == "control_dependency"
    ]
    pairs = {(row["before"], row["after"]) for row in dependencies}
    assert ("A->B:Stop(String)", "B->C:Done(String)") in pairs
    assert ("A->B:Again(String)", "B->C:Done(String)") not in pairs


def test_nested_continue_targets_are_nonfallthrough_at_correct_scope():
    candidate = """global protocol Nested(role A, role B, role C) {
      rec Outer {
        choice at A {
          Enter(String) from A to B;
          rec Inner {
            choice at B {
              InnerAgain(String) from B to C;
              continue Inner;
            } or {
              EscapeOuter(String) from B to C;
              continue Outer;
            } or {
              ExitInner(String) from B to C;
            }
          }
          AfterInner(String) from C to A;
          continue Outer;
        } or {
          Stop(String) from A to B;
        }
      }
      Done(String) from B to C;
    }"""
    dependencies = [
        row["details"] for row in extract_commitments(candidate)["units"]
        if row["category"] == "control_dependency"
    ]
    pairs = {(row["before"], row["after"]) for row in dependencies}
    assert ("B->C:ExitInner(String)", "C->A:AfterInner(String)") in pairs
    assert ("B->C:InnerAgain(String)", "C->A:AfterInner(String)") not in pairs
    assert ("B->C:EscapeOuter(String)", "C->A:AfterInner(String)") not in pairs
    assert ("A->B:Stop(String)", "B->C:Done(String)") in pairs
    assert ("C->A:AfterInner(String)", "B->C:Done(String)") not in pairs


def test_continue_to_inactive_recursion_fails_closed():
    candidate = """global protocol BadContinue(role A, role B) {
      X(String) from A to B;
      continue Missing;
    }"""
    with pytest.raises(InventoryError, match="inactive recursion: Missing"):
        extract_commitments(candidate)


@pytest.mark.parametrize("candidate", [
    "nonsense; global protocol P(role A, role B) { X() from A to B; }",
    "import Foo; global protocol P(role A, role B) { X() from A to B; }",
    "// @use Child from \"child.scr\";\n"
    "global protocol P(role A, role B) { X() from A to B; }",
    "global protocol P(role A, role B) { do Q(A, B); }",
    "global protocol P(role A, role B) { parallel { X() from A to B; } }",
    "global protocol P(role A, role B) { nonsense; }",
    "global protocol P(role A, role B) { X() from A to B; } trailing",
])
def test_inventory_fails_closed_on_unsupported_or_malformed(candidate):
    with pytest.raises(InventoryError, match="unsupported"):
        extract_commitments(candidate)


def test_f1_arithmetic_partial_unknown_and_empty_fail_closed():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    half = judgment(item, GOOD, inventory, recall="partial", precision="yes")
    score = score_judgment(item, GOOD, inventory, half)
    assert score["recall"] == 50
    assert score["precision"] == 100
    assert score["semantic_f1"] == pytest.approx(200 / 3)
    unknown = judgment(item, GOOD, inventory, recall="unknown")
    assert score_judgment(item, GOOD, inventory, unknown)["semantic_f1"] is None
    missing = judgment(item, GOOD, inventory)
    missing["precision"].pop()
    with pytest.raises(ValueError, match="exactly match fixed denominator"):
        score_judgment(item, GOOD, inventory, missing)
    extra = judgment(item, GOOD, inventory)
    extra["precision"].append({**extra["precision"][0],
                               "commitment_id": "judge-selected-extra"})
    with pytest.raises(ValueError, match="exactly match fixed denominator"):
        score_judgment(item, GOOD, inventory, extra)


def test_metric_rejects_fabricated_or_wrong_candidate_evidence():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    raw = judgment(item, GOOD, inventory)
    raw["recall"][0]["source_quote"] = "invented"
    with pytest.raises(ValueError, match="fabricated|approved"):
        score_judgment(item, GOOD, inventory, raw)


def test_metric_rejects_fault_findings_that_contradict_scalar_rows():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    raw = judgment(item, GOOD, inventory)
    cid = raw["precision"][0]["commitment_id"]
    raw["ungrounded_additions"] = [{
        "evidence_id": cid, "explanation": "claims this grounded unit is ungrounded",
    }]
    with pytest.raises(ValueError, match=r"requires no\|partial precision grounding"):
        score_judgment(item, GOOD, inventory, raw)

    consistent = judgment(item, GOOD, inventory)
    consistent["precision"][0]["grounding"] = "no"
    consistent["ungrounded_additions"] = [{
        "evidence_id": cid, "explanation": "the row and finding agree",
    }]
    assert score_judgment(item, GOOD, inventory, consistent)["precision"] < 100


@pytest.mark.parametrize(
    "field,id_kind,dimension,allowed",
    [
        ("contradictions", "requirement", "verdict", True),
        ("contradictions", "commitment", "compatibility", True),
        ("ungrounded_additions", "requirement", "verdict", False),
        ("ungrounded_additions", "commitment", "grounding", True),
        ("overconstraints", "requirement", "verdict", False),
        ("overconstraints", "commitment", "compatibility", True),
    ],
)
@pytest.mark.parametrize("consistent_verdict", ["no", "partial"])
def test_fault_fields_enforce_id_kind_and_associated_verdict(
        field, id_kind, dimension, allowed, consistent_verdict):
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    raw = judgment(item, GOOD, inventory)
    if id_kind == "requirement":
        row = raw["recall"][0]
        evidence_id = row["rid"]
    else:
        row = raw["precision"][0]
        evidence_id = row["commitment_id"]
    row[dimension] = consistent_verdict
    raw[field] = [{"evidence_id": evidence_id, "explanation": "fixture fault"}]

    if not allowed:
        with pytest.raises(ValueError, match="evidence_id kind"):
            score_judgment(item, GOOD, inventory, raw)
        return

    assert score_judgment(item, GOOD, inventory, raw)[field]
    for inconsistent_verdict in ("yes", "unknown"):
        inconsistent = deepcopy(raw)
        target = (inconsistent["recall"][0] if id_kind == "requirement"
                  else inconsistent["precision"][0])
        target[dimension] = inconsistent_verdict
        with pytest.raises(ValueError, match=r"requires no\|partial"):
            score_judgment(item, GOOD, inventory, inconsistent)


def test_frozen_judge_prompt_states_field_specific_fault_rules():
    assert "PARTICIPANT_LOCAL_BEFORE" in JUDGE_SYSTEM
    assert "contradictions may cite a requirement ID" in JUDGE_SYSTEM
    assert "ungrounded_additions may cite only a commitment ID" in JUDGE_SYSTEM
    assert "overconstraints may cite only a commitment ID" in JUDGE_SYSTEM
    assert "Requirement IDs are forbidden in the latter two fields" in JUDGE_SYSTEM


def test_independent_judge_prompt_is_blind_to_arm_and_round():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    full = judgment_v4(item, GOOD, inventory)
    reply = json.dumps({key: full[key] for key in (
        "recall", "precision", "witnesses", "contradictions",
        "ungrounded_additions", "overconstraints")})
    chat = MockChat([reply])
    result = make_roundwise_judge(
        chat, Meter(), "fixture-independent")(item, GOOD, inventory)
    assert not result.get("error")
    assert result["evaluator_version"] == EVALUATOR_VERSION
    system, user = chat.calls[0][1], chat.calls[0][2]
    assert system == JUDGE_SYSTEM
    for leaked in ("faithfulness_repair", "generic_revision",
                   "compiler_repair", "ROUND 1", "trial"):
        assert leaked not in user
    assert '"evidence_id": "SRC-L' in user
    assert "candidate_anchor" not in result["precision"][0]
    assert result["validated_score"]["precision_assessments"][0][
        "resolved_candidate_anchor"]["provenance"] == (
        "immutable_syntax_inventory"
    )
    raw = judgment(item, GOOD, inventory)
    raw["precision"][0]["candidate_anchor"] = "invented"
    with pytest.raises(ValueError, match="immutable syntax anchor"):
        score_judgment(item, GOOD, inventory, raw)


def test_v4_source_ids_remove_literal_copy_failure_without_mutating_v3():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    old = judgment(item, GOOD, inventory)
    old["precision"][0]["source_quote"] = SOURCE.capitalize()
    with pytest.raises(ValueError, match="fabricated source grounding"):
        score_judgment(item, GOOD, inventory, old)

    new = judgment_v4(item, GOOD, inventory)
    score = score_judgment_v4(item, GOOD, inventory, new)
    assert score["semantic_f1"] == 100
    assert score["precision_assessments"][0]["resolved_evidence"][0][
        "provenance"] == "original_source"


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (lambda row: row.__setitem__("evidence_ids", ["SRC-L9999"]), "unknown evidence"),
        (lambda row: row.__setitem__("evidence_ids", ["FIN-01"]), "namespace"),
        (lambda row: row.__setitem__("evidence_ids", row["evidence_ids"] * 2),
         "duplicate evidence"),
        (lambda row: row.__setitem__("evidence_ids", []), "needs source or elaboration"),
        (lambda row: row.__setitem__("source_quote", SOURCE), "keys differ"),
        (lambda row: row.__setitem__("candidate_anchor", "invented"), "keys differ"),
    ],
)
def test_v4_precision_evidence_schema_fails_closed(mutation, message):
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    raw = judgment_v4(item, GOOD, inventory)
    mutation(raw["precision"][0])
    with pytest.raises(ValueError, match=message):
        score_judgment_v4(item, GOOD, inventory, raw)


def test_v4_elaboration_provenance_unknown_and_irrelevant_ids_are_visible():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    raw = judgment_v4(item, GOOD, inventory)
    catalog = build_evidence_catalog(item)
    elaboration = catalog["allowed_elaborations"][0]
    raw["precision"][0]["evidence_ids"] = [elaboration["evidence_id"]]
    score = score_judgment_v4(item, GOOD, inventory, raw)
    assert score["precision_assessments"][0]["resolved_evidence"] == [elaboration]
    assert elaboration["provenance"] == "annotation_allowed_elaboration"
    assert "entail" in score["limitation"]

    raw = judgment_v4(item, GOOD, inventory, recall="unknown", precision="unknown")
    assert score_judgment_v4(item, GOOD, inventory, raw)["semantic_f1"] is None


def test_v4_arithmetic_and_fault_rules_match_v3_for_fixed_verdicts():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    old = judgment(item, GOOD, inventory, recall="partial", precision="partial")
    new = judgment_v4(item, GOOD, inventory, recall="partial", precision="partial")
    cid = inventory["units"][0]["commitment_id"]
    old["precision"][0]["grounding"] = "no"
    new["precision"][0]["grounding"] = "no"
    old["ungrounded_additions"] = [
        {"evidence_id": cid, "explanation": "fixed fixture"}
    ]
    new["ungrounded_additions"] = deepcopy(old["ungrounded_additions"])
    old_score = score_judgment(item, GOOD, inventory, old)
    new_score = score_judgment_v4(item, GOOD, inventory, new)
    for field in ("recall", "precision", "semantic_f1", "partial_credit",
                  "recall_denominator", "precision_denominator"):
        assert new_score[field] == old_score[field]
    assert new_score["ungrounded_additions"] == old_score["ungrounded_additions"]


def test_v4_catalog_and_cache_identity_bind_every_evaluator_input():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    reply = judgment_v4(item, GOOD, inventory)
    chat = MockChat([json.dumps({key: reply[key] for key in (
        "recall", "precision", "witnesses", "contradictions",
        "ungrounded_additions", "overconstraints")})])
    judge = make_roundwise_judge(chat, Meter(), "fixture-independent-v4")
    identity = judge.cache_identity(item, GOOD, inventory)
    assert identity["evaluator_version"] == EVALUATOR_VERSION
    assert identity["judge_schema_version"] == JUDGE_SCHEMA_VERSION
    assert identity["judge_id"] == "fixture-independent-v4"
    assert identity["system_prompt_sha256"] == digest(JUDGE_SYSTEM.encode())
    assert identity["source_catalog_sha256"] == build_evidence_catalog(item)[
        "catalog_sha256"]
    assert identity["annotation_sha256"] == json_digest(item.annotation)
    assert identity["inventory_sha256"] == json_digest(inventory)
    assert identity["candidate_sha256"] == digest(GOOD.encode())


FINANCE_UNKNOWN_GUARD = """module Demo;
data <java> "java.lang.Double" from "rt.jar" as Double;
data <java> "java.lang.String" from "rt.jar" as String;
global protocol Demo(role Fetcher, role Analyst, role Verifier, role Sink) {
    FetchRevenueData(Double) from Fetcher to Analyst;
    RevenueAnalysis(String) from Analyst to Verifier;
    choice at Verifier {
        High(String) from Verifier to Sink;
    } or {
        Standard(String) from Verifier to Sink;
    }
}
=== REFN ===
[choice at Verifier]
when: float(FetchRevenueData) > 50000
require: High
over: Standard
"""

FINANCE_OBSERVABLE_GUARD = FINANCE_UNKNOWN_GUARD.replace(
    "RevenueAnalysis(String) from Analyst to Verifier;",
    "RevenueAmount(Double) from Analyst to Verifier;",
).replace("float(FetchRevenueData)", "float(RevenueAmount)")


def _passing_gate_assessment(item, inventory):
    return {
        "score": {
            "score_complete": True,
            "semantic_f1": 100.0,
            "recall": 100.0,
            "precision": 100.0,
            "recall_assessments": [{
                "rid": row["rid"], "verdict": "yes", "explanation": "covered",
            } for row in item.annotation["requirements"]
                if row["scope"] == "protocol"],
            "precision_assessments": [{
                "commitment_id": row["commitment_id"],
                "grounding": "yes",
                "compatibility": "yes",
                "explanation": "grounded and compatible",
            } for row in inventory["units"]],
            "witnesses": [{
                "wid": row["wid"], "scope": "protocol", "verdict": "pass",
            } for row in item.annotation["witnesses"]],
            "contradictions": [],
            "ungrounded_additions": [],
            "overconstraints": [],
        },
    }


def test_repair_to_gate_turns_inventory_failure_into_learning_point():
    item = synthetic_item()
    calls = []

    def generate(request):
        calls.append(request)
        return Response(FINANCE_OBSERVABLE_GUARD)

    def validate(candidate):
        valid = candidate == FINANCE_OBSERVABLE_GUARD
        return {
            "valid": valid,
            "diagnostic": "unknown expression names: ['FetchRevenueData']"
            if not valid else "valid",
        }

    result = run_repair_to_gate(
        item,
        FINANCE_UNKNOWN_GUARD,
        generate=generate,
        validate=validate,
        assess=lambda current_item, _candidate, inventory, _round:
            _passing_gate_assessment(current_item, inventory),
        max_repairs=2,
    )
    assert result["status"] == "passed"
    assert result["repairs_used"] == 1
    assert result["attempts"][0]["inventory_error"] == (
        "refinement validation: unknown expression names: "
        "['FetchRevenueData']")
    assert calls[0].stage == "faithfulness_repair"
    assert "FetchRevenueData" in calls[0].feedback
    assert "send the needed value to the deciding role" in calls[0].feedback
    assert "preserve:" in calls[0].feedback
    assert result["attempts"][0]["repair_feedback"] == calls[0].feedback
    assert result["attempts"][0]["generation"]["next_candidate_sha256"]
    assert result["attempts"][1]["gate"]["semantic_f1"] == 100.0


def test_repair_to_gate_reports_exact_semantic_learning_points():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    commitment = inventory["units"][0]
    assessment = _passing_gate_assessment(item, inventory)
    score = assessment["score"]
    score["semantic_f1"] = 50.0
    score["recall"] = 50.0
    score["precision"] = 50.0
    score["recall_assessments"][0].update(
        verdict="partial", explanation="Payment ordering is incomplete.")
    score["precision_assessments"][0].update(
        grounding="no", compatibility="partial",
        explanation="This interaction lacks source support and restricts order.")
    points = build_learning_points(
        item, GOOD, {"valid": True}, inventory, assessment)
    assert {point.kind for point in points} == {
        "missing_or_partial_requirement",
        "ungrounded_commitment",
        "incompatible_commitment",
    }
    requirement = next(
        point for point in points
        if point.kind == "missing_or_partial_requirement")
    assert requirement.evidence_id == "ORDER"
    assert requirement.source == SOURCE
    commitment_points = [
        point for point in points if point.evidence_id == commitment["commitment_id"]]
    assert len(commitment_points) == 2
    assert all(point.source == commitment["anchor"] for point in commitment_points)
    assert compose_faithful_valid_gate(
        {"valid": True}, assessment)["passed"] is False


def test_repair_to_gate_requires_must_but_reports_should():
    assessment = {
        "score": {
            "score_complete": True,
            "semantic_f1": 90.0,
            "recall": 90.0,
            "precision": 100.0,
            "recall_assessments": [
                {"rid": "MUST", "verdict": "yes"},
                {"rid": "SHOULD", "verdict": "partial"},
            ],
            "precision_assessments": [],
            "witnesses": [],
            "contradictions": [],
            "ungrounded_additions": [],
            "overconstraints": [],
        },
    }
    gate = compose_faithful_valid_gate(
        {"valid": True}, assessment, {"MUST"})
    assert gate["passed"] is True
    assert gate["semantic_f1"] == 90.0
    assert gate["must_requirement_ids"] == ["MUST"]


def test_repair_to_gate_reads_v5_aggregate_score_shape():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    score = _passing_gate_assessment(item, inventory)["score"]
    assessment = {
        "schema_version": 1,
        "status": "complete",
        "aggregate": {"score": score},
    }
    points = build_learning_points(
        item, GOOD, {"valid": True}, inventory, assessment)
    gate = compose_faithful_valid_gate(
        {"valid": True}, assessment, {"ORDER"})
    assert points == []
    assert gate["passed"] is True
    assert gate["semantic_f1"] == 100.0


def test_repair_runner_normalizes_openai_v1_endpoint():
    assert normalize_azure_openai_endpoint(
        "https://example.openai.azure.com/openai/v1") == (
            "https://example.openai.azure.com/")
    assert normalize_azure_openai_endpoint(
        "https://example.openai.azure.com/") == (
            "https://example.openai.azure.com/")


def test_repair_runner_reuses_direct_v5_assessment(tmp_path):
    candidate_sha256 = "candidate"
    path = tmp_path / "assessment.json"
    path.write_text(json.dumps({
        "status": "complete",
        "candidate_sha256": candidate_sha256,
        "plan_sha256": "plan",
        "aggregate": {
            "combined_judgment": {"item_id": "react18_migration"},
        },
    }), encoding="utf-8")

    assessment, provenance = load_reused_assessment(
        path, candidate_sha256, "react18_migration")

    assert assessment["plan_sha256"] == "plan"
    assert provenance["candidate_sha256"] == candidate_sha256
    assert provenance["assessment_plan_sha256"] == "plan"


def test_repair_runner_rejects_reused_assessment_for_other_item(tmp_path):
    path = tmp_path / "assessment.json"
    path.write_text(json.dumps({
        "status": "complete",
        "candidate_sha256": "candidate",
        "aggregate": {
            "combined_judgment": {"item_id": "agenticpay_settlement"},
        },
    }), encoding="utf-8")

    with pytest.raises(
            ValueError,
            match="reused assessment item differs from the selected item"):
        load_reused_assessment(path, "candidate", "react18_migration")


def test_repair_runner_reuse_policy_applies_only_to_round_zero():
    initial_sha256 = digest(GOOD.encode())
    reused = {"status": "complete"}

    def select(candidate, round_no):
        if reused is not None and round_no == 0:
            if digest(candidate.encode()) != initial_sha256:
                raise ValueError(
                    "reused repair assessment applies only to round 0 candidate")
            return reused
        return {"status": "live"}

    assert select(GOOD, 0) is reused
    assert select(BAD, 1) == {"status": "live"}


def test_repair_to_gate_rejects_must_coverage_regression():
    item = synthetic_item()
    calls = []

    def generate(request):
        calls.append(request)
        return Response(BAD if len(calls) == 1 else GOOD)

    def assess(current_item, candidate, inventory, _round):
        result = _passing_gate_assessment(current_item, inventory)
        if candidate == BAD:
            result["score"]["recall_assessments"][0].update(
                verdict="no", explanation="Required order is missing.")
            result["score"]["recall"] = 0.0
            result["score"]["semantic_f1"] = 0.0
        return result

    result = run_repair_to_gate(
        item,
        GOOD,
        generate=generate,
        validate=lambda _candidate: {
            "valid": False, "diagnostic": "not projectable"},
        assess=assess,
        max_repairs=2,
    )
    assert result["attempts"][1]["accepted"] is False
    assert result["attempts"][1]["acceptance_reason"] == (
        "must_requirement_coverage_regressed")
    assert calls[1].candidate == GOOD
    assert "REJECTED PROPOSAL" in calls[1].feedback


def test_gate_allows_compatible_ungrounded_control_order_only():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    assessment = _passing_gate_assessment(item, inventory)
    score = assessment["score"]
    row = next(
        row for row in score["precision_assessments"]
        if ":control_dependency:" in row["commitment_id"])
    row.update(
        grounding="no",
        compatibility="yes",
        explanation="The exact local order is unstated but harmless.")
    score["ungrounded_additions"] = [{
        "evidence_id": row["commitment_id"],
        "explanation": "The exact local order is unstated but harmless.",
    }]
    score["precision"] = 95.0
    score["semantic_f1"] = 97.0

    gate = compose_faithful_valid_gate(
        {"valid": True}, assessment, {"ORDER"})
    points = build_learning_points(
        item, GOOD, {"valid": True}, inventory, assessment)

    assert gate["passed"] is True
    assert gate["semantic_f1"] == 97.0
    assert gate["neutral_implementation_order_ids"] == [row["commitment_id"]]
    assert points == []


def test_gate_allows_compatible_partially_grounded_encoding():
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    assessment = _passing_gate_assessment(item, inventory)
    score = assessment["score"]
    row = next(
        row for row in score["precision_assessments"]
        if ":message:" in row["commitment_id"])
    row.update(
        grounding="partial",
        compatibility="yes",
        explanation="The interaction is required; its payload encoding is an elaboration.")
    score["ungrounded_additions"] = [{
        "evidence_id": row["commitment_id"],
        "explanation": "The payload encoding is implementation-specific.",
    }]
    score["precision"] = 95.0
    score["semantic_f1"] = 97.0

    gate = compose_faithful_valid_gate(
        {"valid": True}, assessment, {"ORDER"})
    points = build_learning_points(
        item, GOOD, {"valid": True}, inventory, assessment)

    assert gate["passed"] is True
    assert gate["blocking_ungrounded_ids"] == []
    assert points == []


def test_repair_to_gate_reports_budget_exhaustion_without_reroll():
    item = synthetic_item()
    proposals = [BAD, GOOD]

    def generate(_request):
        return Response(proposals.pop(0))

    def assess(current_item, _candidate, inventory, _round):
        result = _passing_gate_assessment(current_item, inventory)
        result["score"]["recall_assessments"][0]["verdict"] = "no"
        result["score"]["recall"] = 0.0
        result["score"]["semantic_f1"] = 0.0
        return result

    result = run_repair_to_gate(
        item,
        GOOD,
        generate=generate,
        validate=lambda _candidate: {
            "valid": False, "diagnostic": "not projectable"},
        assess=assess,
        max_repairs=2,
    )
    assert result["status"] == "budget_exhausted"
    assert result["repairs_used"] == 2
    assert len(result["attempts"]) == 3
    assert not proposals


def test_shared_authoring_contract_is_identical_complete_and_case_neutral():
    stages = (
        "draft", "compiler_repair", "generic_feedback", "generic_revision",
        "faithfulness_feedback", "faithfulness_repair",
    )
    chat = MockChat(lambda _system, _user: GOOD)
    generate = make_generate(chat, Meter(), method="source_grounded")
    for stage in stages:
        generate(Request(
            "A neutral task with an explicitly required order.",
            stage, 1, GOOD + "\n=== REFN ===\n"
            "[Buyer -> Seller : Order]\ntype: float\nrequire: x > 0",
            "check: User error at 2:1 to 2:5"))
    assert len(chat.calls) == len(stages)
    for call in chat.calls:
        system = call[1]
        assert system.count(AUTHORING_CONTRACT) == 1
        for required in (
            "SAME peer", "distinct", "`par`", "`do`", "imports",
            "tail recursion", "=== REFN ===", "`True`", "`False`",
            "explicit concurrency", "technical information",
        ):
            assert required in system
        for leaked in (
            "approved annotation", "reference protocol:", "semantic_f1",
            "judge verdict", "R-FIN-", "W-FIN-",
        ):
            assert leaked not in system
    identity = generation_prompt_identity()
    assert identity["authoring_contract_version"] == AUTHORING_CONTRACT_VERSION
    assert identity["authoring_contract_sha256"] == AUTHORING_CONTRACT_SHA256
    assert set(identity["stage_systems"]) == set(stages)
    assert len(set(identity["stage_system_sha256"].values())) > 1
    assert ROUNDWISE_VERSION == "roundwise-four-case-v4"


class FakeNuscr:
    image = "fixture-nuscr:immutable"
    mode = "coinductive-full"
    timeout_s = 60.0

    def availability(self):
        return {"available": True, "image_id": "sha256:fixture"}

    def __call__(self, candidate):
        good = candidate == GOOD
        return {
            "validator_id": "fixture", "status": "ok" if good else "check_failed",
            "failure_class": None if good else "semantic_invalid",
            "check": {"stdout": "Well-formed: yes" if good else "Well-formed: no",
                      "stderr": ""},
        }


def fixture_judge(item, candidate, inventory):
    return judgment(item, candidate, inventory,
                    recall="yes" if candidate == GOOD else "no")


def fixture_generate(request: Request) -> Response:
    if request.stage.endswith("_feedback"):
        return Response("Review feedback", tokens_in=1, tokens_out=1)
    return Response(GOOD if request.stage in {"draft", "faithfulness_repair"}
                    else BAD, tokens_in=1, tokens_out=1)


def test_roundwise_persists_every_proposal_retention_pairing_and_noops(tmp_path):
    out = tmp_path / "roundwise"
    result = execute(
        (synthetic_item(),), out=out, trials=1, revisions=3,
        generate=fixture_generate, judge=fixture_judge, validator=FakeNuscr(),
        generator_id="fixture-generator", judge_id="fixture-independent",
        frozen_config={"fixture": True})
    assert result["status"] == "complete"
    record = json.loads(
        (out / "jobs" / "synthetic_order" / "001" / "trial.json").read_text())
    generation_marker = json.loads(
        (out / "jobs" / "synthetic_order" / "001" /
         "generation_complete.json").read_text())
    generation_record = json.loads(
        (out / "jobs" / "synthetic_order" / "001" /
         generation_marker["record"]).read_text())
    assert len(generation_record["rows"]) == len(CONDITIONS) * 4
    assert record["oracle_boundary"] == "generation_complete_before_any_independent_scoring"
    assert len(record["rows"]) == len(CONDITIONS) * 4
    assert len({row["retained"]["candidate_sha256"] for row in record["rows"]
                if row["round"] == 0}) == 1
    generic = [row for row in record["rows"]
               if row["condition"] == "generic_revision" and row["round"] > 0]
    assert all(row["acceptance_reason"] == "rejected_formal_validity_regression"
               for row in generic)
    assert all(row["proposal_evaluation"]["semantic_f1"] == 0 for row in generic)
    assert all(row["retained_evaluation"]["semantic_f1"] == 100 for row in generic)
    one_shot = result["cases"]["synthetic_order"]["arms"]["one_shot"]["rounds"]
    assert one_shot["3"]["no_op_carry_forwards"] == 1
    assert result["cases"]["synthetic_order"]["shared_initial_physical_calls"] == 1
    shared_usage = result["cases"]["synthetic_order"]["shared_initial_generation_usage"]
    assert shared_usage["calls"] == 1
    assert shared_usage["tokens_in"] == 1
    html = (out / "report.html").read_text(encoding="utf-8")
    assert "Paired change from round 0" in html
    assert "Invalid proposal/retained" in html
    assert result["physical_adapter_usage"]["generation"]["calls_completed"] == 13
    assert result["physical_adapter_usage"]["judging"]["calls_completed"] == 2
    round_one = result["cases"]["synthetic_order"]["arms"]["faithfulness_repair"][
        "rounds"]["1"]
    assert round_one["recall_mean"] == 100
    assert round_one["precision_mean"] == 100
    assert set(round_one["witness_results"]) >= {
        "pass", "fail", "unknown", "not_assessed", "candidates_unavailable"}
    assert set(round_one["fault_findings"]) == {
        "contradictions", "ungrounded_additions", "overconstraints"}
    assert round_one["usd_known"] == 0
    assert round_one["usd_unknown_calls"] == 2
    macro = result["equal_case_macro"]["arms"]["faithfulness_repair"]["rounds"]["1"]
    assert macro["semantic_f1"]["mean_of_case_means"] == 100
    assert macro["semantic_f1"]["cases_known"] == 1
    assert "Equal-case macro summary" in html
    assert "Mean recall" in html and "USD reported" in html
    assert (out / "report.html").exists()


def test_unsupported_nuscr_feature_stops_instead_of_counting_invalid(tmp_path):
    class UnsupportedNuscr(FakeNuscr):
        def __call__(self, candidate):
            return {
                "validator_id": "fixture", "status": "check_failed",
                "failure_class": "unsupported",
                "check": {"stdout": "", "stderr": "not implemented"},
            }

    with pytest.raises(RuntimeError, match="unsupported circuit breaker"):
        execute(
            (synthetic_item(),), out=tmp_path / "unsupported", trials=1,
            revisions=1, generate=fixture_generate, judge=fixture_judge,
            validator=UnsupportedNuscr(), generator_id="fixture-generator",
            judge_id="fixture-independent", frozen_config={"fixture": True})
    out = tmp_path / "unsupported"
    cache = list((out / "cache" / "nuscr").glob("*.json"))
    assert len(cache) == 1
    assert json.loads(cache[0].read_text())["status"] == "complete"
    incomplete = json.loads(
        (out / "jobs" / "synthetic_order" / "001" /
         "incomplete_trial.json").read_text())
    assert incomplete["status"] == "incomplete_formal_circuit_breaker"
    assert incomplete["stop_reason"]["failure_class"] == "unsupported"
    assert incomplete["proposal_formal"]["nuscr"]["failure_class"] == "unsupported"
    assert incomplete["mask"]["proposal_semantic_evaluation"].startswith("not_run")
    progress = json.loads((out / "progress.json").read_text())
    assert progress["status"] == "partial"
    assert progress["completed_initial_drafts"] == 1
    assert progress["physical_adapter_usage"]["judging"]["calls_started"] == 0


def test_exact_known_unsupported_draft_uses_fixed_repairs_then_scores(tmp_path):
    parent = _real_known_unsupported_parent()
    if not parent.exists():
        pytest.skip("captured SDLC unsupported stop is not available")
    unsupported = (parent / "artifacts" /
                   "5e74b9280adcc712c4434985699007a8390680dc248cad2dc85c69479004f2ae.txt"
                   ).read_text(encoding="utf-8")
    unsupported_sha = digest(unsupported.encode())
    stderr = (
        "check: I'm sorry, it is unfortunate Non tail-recursive protocol is not\n"
        "       implemented (raised at lib/mpst/gtype.ml: line 297)\n")
    sequence = []

    class ExactUnsupportedNuscr(FakeNuscr):
        def __call__(self, candidate):
            if candidate == unsupported:
                return {
                    "validator_id": "docker-nuscr-coind-coinductive-full-v4",
                    "candidate_sha256": unsupported_sha,
                    "status": "check_failed",
                    "failure_class": "unsupported",
                    "check": {
                        "returncode": 124, "timed_out": False,
                        "stdout": "", "stderr": stderr,
                    },
                }
            return {
                "validator_id": "docker-nuscr-coind-coinductive-full-v4",
                "candidate_sha256": digest(candidate.encode()),
                "status": "ok", "failure_class": None,
                "check": {
                    "returncode": 0, "timed_out": False,
                    "stdout": "Well-formed: yes", "stderr": "",
                },
            }

    def generate(request):
        sequence.append(("generate", request.stage, request.round))
        if request.stage == "draft":
            return Response(unsupported, tokens_in=1, tokens_out=1)
        if request.stage.endswith("_feedback"):
            return Response("review", tokens_in=1, tokens_out=1)
        if request.stage == "generic_revision" and request.round == 2:
            return Response(unsupported, tokens_in=1, tokens_out=1)
        return Response(GOOD, tokens_in=1, tokens_out=1)

    def judge(item, candidate, inventory):
        sequence.append(("judge", digest(candidate.encode())))
        return judgment_v4(item, candidate, inventory)

    policy = {
        "policy_version": "roundwise-known-unsupported-repair-v1",
        "decision_id": "sdlc-non-tail-recursion-fixed-repair-budget-v1",
        "item_id": "sdlc_release_gate_concurrent_withhold_v3", "trial": 1,
        "candidate_sha256": unsupported_sha,
        "validator_id": "docker-nuscr-coind-coinductive-full-v4",
        "returncode": 124, "timed_out": False, "stdout": "", "stderr": stderr,
        "formal_record": _known_sdlc_formal_relative(),
        "formal_record_sha256":
            "fef262a0692f845a3d6ea68f200daf3ae2365fcb632a5833cd09a0cb49004478",
        "failure_class_preserved": "unsupported",
        "formal_valid_preserved": False,
        "repair_budget": 3,
        "human_approved": False,
    }
    item = _approved_items()[-1]
    result = execute(
        (item,), out=tmp_path / "known-unsupported",
        trials=1, revisions=3, generate=generate, judge=judge,
        validator=ExactUnsupportedNuscr(), generator_id="fixture-generator",
        judge_id="fixture-independent", frozen_config={"fixture": True},
        known_unsupported_repair_policy=policy)
    assert result["status"] == "complete"
    rows = json.loads((
        tmp_path / "known-unsupported" / "jobs" / item.item_id /
        "001" / "trial.json").read_text())["rows"]
    initial = [row for row in rows if row["round"] == 0]
    assert len(initial) == 4
    assert all(not row["retained_formal"]["valid"] for row in initial)
    assert all(row["retained_formal"]["nuscr"]["failure_class"] == "unsupported"
               for row in initial)
    assert all(row["known_unsupported_repair_eligible"] for row in initial)
    compiler = [row for row in rows if row["condition"] == "compiler_repair"]
    assert compiler[1]["retained_formal"]["valid"]
    assert [row["acceptance_reason"] for row in compiler[2:]] == [
        "compiler_already_valid", "compiler_already_valid"]
    generic_two = next(
        row for row in rows
        if row["condition"] == "generic_revision" and row["round"] == 2)
    assert generic_two["proposal_formal"]["nuscr"]["failure_class"] == "unsupported"
    assert generic_two["accepted"] is False
    assert generic_two["acceptance_reason"] == "rejected_formal_validity_regression"
    first_judge = next(i for i, event in enumerate(sequence) if event[0] == "judge")
    assert all(event[0] == "generate" for event in sequence[:first_judge])


def test_feature_disposition_consumes_only_fixed_rounds_before_scoring(tmp_path):
    parent = (
        ROOT / ".copilot" /
        "faithfulness_roundwise_live_projectability_20260916T003721Z")
    artifact = (
        parent / "artifacts" /
        "1a261626a972533a2fa0793969227c10f20e151500087b5f855fe886006f889a.txt")
    if not artifact.exists():
        pytest.skip("captured recurrent SDLC unsupported proposal is unavailable")
    unsupported = artifact.read_text(encoding="utf-8")
    candidate_sha = digest(unsupported.encode())
    sequence = []

    class RecurrentKnownUnsupported(FakeNuscr):
        def __call__(self, candidate):
            assert candidate == unsupported
            return _known_non_tail_feature_formal(
                digest(candidate.encode()))["nuscr"]

    def generate(request):
        sequence.append(("generate", request.stage, request.round))
        return Response(
            "review" if request.stage.endswith("_feedback") else unsupported,
            tokens_in=1, tokens_out=1)

    def judge(item, candidate, inventory):
        sequence.append(("judge", candidate_sha, None))
        return judgment_v4(item, candidate, inventory)

    item = _approved_items()[-1]
    result = execute(
        (item,), out=tmp_path / "feature-disposition", trials=1, revisions=3,
        generate=generate, judge=judge, validator=RecurrentKnownUnsupported(),
        generator_id="fixture-generator", judge_id="fixture-independent",
        frozen_config={"fixture": True},
        known_unsupported_repair_policy=_known_non_tail_feature_policy())
    assert result["status"] == "complete"
    rows = json.loads((
        tmp_path / "feature-disposition" / "jobs" / item.item_id /
        "001" / "trial.json").read_text())["rows"]
    assert len(rows) == 16
    proposals = [
        row for row in rows
        if row["condition"] != "one_shot" and row["round"] > 0]
    assert len(proposals) == 9
    assert all(row["known_unsupported_repair_eligible"] for row in proposals)
    assert all(row["accepted"] is True for row in proposals)
    assert all(row["proposal_formal"]["valid"] is False for row in proposals)
    assert all(
        row["proposal_formal"]["nuscr"]["failure_class"] == "unsupported"
        for row in proposals)
    assert len([event for event in sequence if event[0] == "generate"]) == 16
    assert len([event for event in sequence if event[0] == "judge"]) == 1
    first_judge = next(i for i, event in enumerate(sequence) if event[0] == "judge")
    assert all(event[0] == "generate" for event in sequence[:first_judge])


def test_late_formal_stop_persists_proposal_retained_cost_and_resumes_without_reroll(
        tmp_path):
    out = tmp_path / "late-unsupported"
    unsupported = """global protocol Unsupported(role A, role B, role C) {
      par { X(String) from A to C; } and { Y(String) from B to C; }
    }"""
    generated_calls = 0

    def generate(request):
        nonlocal generated_calls
        generated_calls += 1
        if request.stage.endswith("_feedback"):
            assert "NUSCR TECHNICAL DIAGNOSTICS" in request.feedback
            return Response("Review without unsupported syntax", tokens_in=2, tokens_out=3)
        if request.stage == "draft" or request.stage == "faithfulness_repair":
            return Response(GOOD, tokens_in=2, tokens_out=3)
        if request.stage == "generic_revision":
            return Response(unsupported, tokens_in=2, tokens_out=3)
        return Response(BAD, tokens_in=2, tokens_out=3)

    class LateUnsupported(FakeNuscr):
        def __call__(self, candidate):
            if " par " in candidate or "\n      par " in candidate:
                return {
                    "validator_id": "fixture", "status": "unsupported_feature",
                    "failure_class": "unsupported",
                    "check": {"stdout": "", "stderr": ""},
                }
            return super().__call__(candidate)

    options = dict(
        items=(synthetic_item(),), out=out, trials=1, revisions=1,
        generate=generate, judge=fixture_judge, validator=LateUnsupported(),
        generator_id="fixture-generator", judge_id="fixture-independent",
        frozen_config={"fixture": True})
    with pytest.raises(RuntimeError, match="unsupported circuit breaker"):
        execute(**options)

    incomplete = json.loads(
        (out / "jobs" / "synthetic_order" / "001" /
         "incomplete_trial.json").read_text())
    assert incomplete["arm"] == "generic_revision"
    assert incomplete["stopped_round"] == 1
    assert incomplete["proposal"]["candidate_sha256"] == digest(
        unsupported.encode())
    assert incomplete["prior_retained"]["candidate_sha256"] == digest(
        GOOD.encode())
    assert incomplete["stopped_round_generation_usage"] == {
        "calls": 2, "tokens_in": 4, "tokens_in_unknown_calls": 0,
        "tokens_out": 6, "tokens_out_unknown_calls": 0,
        "usd": 0, "usd_unknown_calls": 2,
    }
    assert len(incomplete["partial_rows"]) == len(CONDITIONS) * 2
    assert incomplete["partial_rows"][-1]["accepted"] is None
    assert incomplete["partial_rows"][-1]["formal_circuit_breaker_mask"] is True
    proposal_path = out / incomplete["proposal"]["artifact"]
    assert proposal_path.read_text(encoding="utf-8") == unsupported
    progress = json.loads((out / "progress.json").read_text())
    assert progress["completed_initial_drafts"] == 1
    assert progress["capability_context"]["cases_removed_due_to_capability"] == []
    assert progress["physical_adapter_usage"]["generation"]["calls_completed"] == 5
    assert progress["physical_adapter_usage"]["judging"]["calls_started"] == 0

    first_call_count = generated_calls

    def forbidden(_request):
        raise AssertionError("completed generation must not reroll")

    class CachedOnly(LateUnsupported):
        def __call__(self, _candidate):
            raise AssertionError("completed deterministic validation must not rerun")

    with pytest.raises(RuntimeError, match="unsupported circuit breaker"):
        execute(**{**options, "generate": forbidden, "judge": forbidden,
                   "validator": CachedOnly()}, resume=True)
    assert generated_calls == first_call_count


def test_resume_never_rerolls_and_stop_is_between_trials(tmp_path):
    out = tmp_path / "resume"
    options = dict(
        items=(synthetic_item(),), out=out, trials=1, revisions=1,
        generate=fixture_generate, judge=fixture_judge, validator=FakeNuscr(),
        generator_id="fixture-generator", judge_id="fixture-independent",
        frozen_config={"fixture": True})
    first = execute(**options)

    def forbidden(*_args, **_kwargs):
        raise AssertionError("completed calls must not reroll")

    resumed = execute(**{**options, "generate": forbidden, "judge": forbidden},
                      resume=True)
    assert resumed["cases"] == first["cases"]

    stopped_out = tmp_path / "stopped"
    stopped_out.mkdir()
    (stopped_out / "STOP_AFTER_TRIAL").write_text("stop", encoding="utf-8")
    stopped = execute(**{**options, "out": stopped_out, "trials": 2})
    assert stopped["status"] == "partial"
    assert stopped["completed_initial_drafts"] == 0


def test_generator_transport_failure_hard_stops_and_never_completes_trial(tmp_path):
    out = tmp_path / "provider-failure"
    calls = 0

    def provider_failure(_request):
        nonlocal calls
        calls += 1
        return Response(
            error="TimeoutError: provider unavailable",
            tokens_in=None, tokens_out=None, usd=None)

    with pytest.raises(RuntimeError, match="provider/transport failure"):
        execute(
            (synthetic_item(),), out=out, trials=1, revisions=1,
            generate=provider_failure, judge=fixture_judge, validator=FakeNuscr(),
            generator_id="fixture-generator", judge_id="fixture-independent",
            frozen_config={"fixture": True})
    assert not (out / "summary.json").exists()
    assert not (out / "jobs" / "synthetic_order" / "001" / "complete.json").exists()
    incomplete = json.loads(
        (out / "jobs" / "synthetic_order" / "001" /
         "incomplete_generation.json").read_text())
    assert incomplete["status"] == "incomplete_generation"
    assert incomplete["events"][0]["response"]["error"].startswith("TimeoutError")
    assert incomplete["generation_usage"]["tokens_in_unknown_calls"] == 1
    cache = list((out / "cache" / "generation").glob("*.json"))
    assert len(cache) == 1
    assert json.loads(cache[0].read_text())["status"] == "complete"
    assert (out / "grading_or_infrastructure_stop.json").exists()

    def forbidden_retry(_request):
        raise AssertionError("cached provider failure must not be rerolled")

    with pytest.raises(RuntimeError, match="provider/transport failure"):
        execute(
            (synthetic_item(),), out=out, trials=1, revisions=1,
            generate=forbidden_retry, judge=fixture_judge, validator=FakeNuscr(),
            generator_id="fixture-generator", judge_id="fixture-independent",
            frozen_config={"fixture": True}, resume=True)
    assert calls == 1


@pytest.mark.parametrize(("field", "value"), [
    ("timeout_s", 1.0),
    ("mode", "changed-projection-mode"),
])
def test_resume_rejects_changed_nuscr_timeout_or_mode(tmp_path, field, value):
    out = tmp_path / field
    original = FakeNuscr()
    options = dict(
        items=(synthetic_item(),), out=out, trials=1, revisions=0,
        generate=fixture_generate, judge=fixture_judge, validator=original,
        generator_id="fixture-generator", judge_id="fixture-independent",
        frozen_config={"fixture": True})
    execute(**options)
    nuscr_records = list((out / "cache" / "nuscr").glob("*.json"))
    assert len(nuscr_records) == 1
    cache_key = json.loads(nuscr_records[0].read_text())["key"]
    assert cache_key["mode"] == original.mode
    assert cache_key["timeout_s"] == original.timeout_s
    changed = FakeNuscr()
    setattr(changed, field, value)
    with pytest.raises(ValueError, match="cannot resume changed"):
        execute(**{**options, "validator": changed}, resume=True)


def test_grading_error_circuit_breaker_after_all_generation(tmp_path):
    calls = []

    def tracked(request):
        calls.append(request)
        return fixture_generate(request)

    def bad_judge(item, candidate, inventory):
        return {"error": "malformed evaluator response"}

    with pytest.raises(RuntimeError, match="grading error circuit breaker"):
        execute(
            (synthetic_item(),), out=tmp_path / "bad", trials=1, revisions=1,
            generate=tracked, judge=bad_judge, validator=FakeNuscr(),
            generator_id="fixture-generator", judge_id="fixture-independent",
            frozen_config={"fixture": True})
    assert len(calls) == 5  # shared + 2 generic + 2 faithfulness; compiler is valid
    out = tmp_path / "bad"
    assert (out / "grading_or_infrastructure_stop.json").exists()
    marker = json.loads(
        (out / "jobs" / "synthetic_order" / "001" /
         "generation_complete.json").read_text())
    generation = json.loads(
        (out / "jobs" / "synthetic_order" / "001" /
         marker["record"]).read_text())
    assert len(generation["rows"]) == len(CONDITIONS) * 2
    progress = json.loads((out / "progress.json").read_text())
    assert progress["completed_initial_drafts"] == 1
    assert progress["incomplete_trials"][0]["status"] == (
        "generation_complete_grading_incomplete"
    )
    assert progress["physical_adapter_usage"]["generation"]["calls_completed"] == 5


def _real_recovery_parent():
    return (
        ROOT / ".copilot" /
        "faithfulness_roundwise_live_preflight_20260915T171535Z"
    )


def _real_stopped_child():
    return (
        ROOT / ".copilot" /
        "faithfulness_roundwise_live_recovered_20260915T191227Z"
    )


def _real_judgment_error_parent():
    return (
        ROOT / ".copilot" /
        "faithfulness_roundwise_live_reclassified_20260915T210334Z"
    )


def _finance_item():
    return {
        item.item_id: item for item in load_dataset(DEFAULT_ANNOTATIONS, ROOT)
    }["finance"]


def _approved_items():
    by_id = {
        item.item_id: item for item in load_dataset(DEFAULT_ANNOTATIONS, ROOT)
    }
    return tuple(by_id[item_id] for item_id in (
        "finance",
        "agenticpay_settlement",
        "react18_migration",
        "sdlc_release_gate_concurrent_withhold_v3",
    ))


def _real_known_unsupported_parent():
    return (
        ROOT / ".copilot" /
        "faithfulness_roundwise_live_disposition_20260915T222327Z"
    )


def _real_projectability_parent():
    return (
        ROOT / ".copilot" /
        "faithfulness_roundwise_live_known_unsupported_20260915T232157Z"
    )


def _real_feature_disposition_parent():
    return (
        ROOT / ".copilot" /
        "faithfulness_roundwise_live_projectability_20260916T003721Z"
    )


def _create_projectability_reclassification(tmp_path):
    parent = _real_projectability_parent()
    child = tmp_path / "projectability-reclassification"
    reclassify_projectability_whitespace_stop(
        parent, child, _approved_items(),
        reviewed_parent_manifest_sha256=json_digest(file_manifest(parent)))
    return child, json_digest(file_manifest(child))


def _create_known_unsupported_feature_disposition(tmp_path):
    parent = _real_feature_disposition_parent()
    child = tmp_path / "known-unsupported-feature-disposition"
    apply_known_unsupported_feature_disposition(
        parent, child, _approved_items(),
        reviewed_parent_manifest_sha256=json_digest(file_manifest(parent)))
    return child, json_digest(file_manifest(child))


def test_feature_disposition_reconstructs_exact_stopped_round_without_calls(
        tmp_path):
    parent = _real_feature_disposition_parent()
    if not parent.exists():
        pytest.skip("captured recurrent SDLC unsupported stop is unavailable")
    before = file_manifest(parent)
    child, reviewed = _create_known_unsupported_feature_disposition(tmp_path)
    verified = validate_known_unsupported_feature_child(
        child, _approved_items(), reviewed_manifest_sha256=reviewed)
    record = verified["record"]
    assert record["offline_calls"] == {"provider_calls": 0, "docker_calls": 0}
    assert record["imported"] == {
        "generation_records": 57,
        "formal_records": 34,
        "judging_records": 25,
        "completed_case_rows": 48,
        "sdlc_partial_rows": 14,
    }
    assert record["source_delta"]["changed_sources"] == [
        "experiments\\intent_loop\\benchmark\\roundwise.py",
        "experiments\\intent_loop\\benchmark\\roundwise_recovery.py",
    ]
    partial = record["derived_sdlc_partial_state"]
    target = partial["partial_rows"][-1]
    assert (target["condition"], target["round"]) == ("generic_revision", 1)
    assert target["proposal"]["candidate_sha256"] == (
        "1a261626a972533a2fa0793969227c10f20e151500087b5f855fe886006f889a")
    assert target["retained"] == target["proposal"]
    assert target["accepted"] is True
    assert target["acceptance_reason"] == (
        "accepted_known_unsupported_without_semantic_oracle")
    assert target["known_unsupported_repair_eligible"] is True
    assert target["retained_formal"]["valid"] is False
    assert target["retained_formal"]["nuscr"]["failure_class"] == "unsupported"
    assert file_manifest(parent / "cache" / "generation") == file_manifest(
        child / "cache" / "generation")
    assert file_manifest(parent / "cache" / "nuscr") == file_manifest(
        child / "cache" / "nuscr")
    assert file_manifest(parent / "cache" / "judging") == file_manifest(
        child / "cache" / "judging")
    assert file_manifest(parent) == before


def test_feature_disposition_requires_external_manifest_and_rejects_tamper(
        tmp_path):
    parent = _real_feature_disposition_parent()
    if not parent.exists():
        pytest.skip("captured recurrent SDLC unsupported stop is unavailable")
    child, reviewed = _create_known_unsupported_feature_disposition(tmp_path)
    for supplied, match in (
        (None, "64 lowercase"),
            ("not-a-digest", "64 lowercase"),
            ("0" * 64, "manifest mismatch")):
        with pytest.raises(ValueError, match=match):
            validate_known_unsupported_feature_child(
                child, _approved_items(),
                reviewed_manifest_sha256=supplied)
    record_path = child / "known_unsupported_feature_disposition.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["feature_disposition"]["metric_version"] = "tampered"
    record_path.write_text(json.dumps(record), encoding="utf-8")
    completion_path = (
        child / "known_unsupported_feature_disposition_complete.json")
    completion = json.loads(completion_path.read_text(encoding="utf-8"))
    completion["sha256"] = digest(record_path.read_bytes())
    completion_path.write_text(json.dumps(completion), encoding="utf-8")
    with pytest.raises(ValueError, match="manifest mismatch"):
        validate_known_unsupported_feature_child(
            child, _approved_items(), reviewed_manifest_sha256=reviewed)


def test_feature_disposition_compatibility_and_copy_are_exact(tmp_path):
    parent = _real_feature_disposition_parent()
    if not parent.exists():
        pytest.skip("captured recurrent SDLC unsupported stop is unavailable")
    child, reviewed = _create_known_unsupported_feature_disposition(tmp_path)
    before = file_manifest(child)
    record = validate_known_unsupported_feature_child(
        child, _approved_items(), reviewed_manifest_sha256=reviewed)["record"]
    continuation = record["continuation_identity"]
    compatible = assert_known_unsupported_feature_continuation_compatible(
        child, _approved_items(),
        generator_id=continuation["generator"],
        frozen_config=continuation["generation_config"],
        validator_config=continuation["validator_config"],
        judge_id=continuation["judge"],
        judge_transport=continuation["judge_transport"],
        judge_config=continuation["judge_config"],
        reviewed_manifest_sha256=reviewed,
        generation_semantics=generation_semantics_identity())
    assert compatible["compatible"] is True
    assert compatible["operational_policy"] == _known_non_tail_feature_policy()
    changed_judge = deepcopy(continuation["judge_config"])
    changed_judge["prompt_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="configuration drift"):
        assert_known_unsupported_feature_continuation_compatible(
            child, _approved_items(),
            generator_id=continuation["generator"],
            frozen_config=continuation["generation_config"],
            validator_config=continuation["validator_config"],
            judge_id=continuation["judge"],
            judge_transport=continuation["judge_transport"],
            judge_config=changed_judge,
            reviewed_manifest_sha256=reviewed,
            generation_semantics=generation_semantics_identity())
    destination = tmp_path / "live"
    prepare_known_unsupported_feature_continuation(
        child, destination, _approved_items(),
        reviewed_manifest_sha256=reviewed)
    assert file_manifest(child) == before
    assert len(list((destination / "cache" / "generation").glob("*.json"))) == 57
    assert len(list((destination / "cache" / "nuscr").glob("*.json"))) == 34
    assert len(list((destination / "cache" / "judging").glob("*.json"))) == 25
    assert (destination / "imported_known_unsupported_feature_disposition" /
            "known_unsupported_feature_disposition.json").is_file()


def test_cli_feature_disposition_guard_passes_before_model_adapters(
        tmp_path, monkeypatch):
    parent = _real_feature_disposition_parent()
    if not parent.exists():
        pytest.skip("captured recurrent SDLC unsupported stop is unavailable")
    child, reviewed = _create_known_unsupported_feature_disposition(tmp_path)
    from experiments.intent_loop import llm
    adapters = []

    def reached_adapter(*args, **kwargs):
        adapters.append((args, kwargs))
        raise AssertionError("model adapter reached after all integrity gates")

    monkeypatch.setattr(llm, "build_chat", reached_adapter)
    monkeypatch.setattr(
        "experiments.intent_loop.benchmark.roundwise.run_tool_preflight",
        lambda validator, path: {"status": "test-preflight"})
    monkeypatch.setattr(sys, "argv", [
        "roundwise", "--out", str(tmp_path / "guard-passed"),
        "--continue-from-known-unsupported-feature", str(child),
        "--known-unsupported-feature-manifest-sha256", reviewed,
        "--endpoint", "https://your-resource.openai.azure.com/",
        "--generator", "gpt-5.4", "--judge", "gpt-5.6-sol",
        "--max-tokens", "16384", "--image", "nuscr-coind:latest",
        "--timeout", "60", "--trials", "1", "--revisions", "3",
        "--authorized-live",
    ])
    with pytest.raises(
            AssertionError, match="model adapter reached after all integrity gates"):
        roundwise_main()
    assert len(adapters) == 1


@pytest.mark.parametrize("supplied", [None, "bad", "0" * 64])
def test_cli_feature_disposition_rejects_bad_digest_before_adapters(
        tmp_path, monkeypatch, supplied):
    parent = _real_feature_disposition_parent()
    if not parent.exists():
        pytest.skip("captured recurrent SDLC unsupported stop is unavailable")
    child, _reviewed = _create_known_unsupported_feature_disposition(tmp_path)
    from experiments.intent_loop import llm
    adapters = []

    def forbidden_adapter(*args, **kwargs):
        adapters.append((args, kwargs))
        raise AssertionError("adapter constructed before external manifest gate")

    monkeypatch.setattr(llm, "build_chat", forbidden_adapter)
    argv = [
        "roundwise", "--out", str(tmp_path / f"must-not-start-{supplied}"),
        "--continue-from-known-unsupported-feature", str(child),
        "--endpoint", "https://your-resource.openai.azure.com/",
        "--generator", "gpt-5.4", "--judge", "gpt-5.6-sol",
        "--max-tokens", "16384", "--image", "nuscr-coind:latest",
        "--timeout", "60", "--trials", "1", "--revisions", "3",
        "--authorized-live",
    ]
    if supplied is not None:
        argv[3:3] = [
            "--known-unsupported-feature-manifest-sha256", supplied]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(
            ValueError, match="must be 64 lowercase hex|manifest mismatch"):
        roundwise_main()
    assert adapters == []


def test_cli_feature_disposition_rejects_config_drift_before_adapters(
        tmp_path, monkeypatch):
    parent = _real_feature_disposition_parent()
    if not parent.exists():
        pytest.skip("captured recurrent SDLC unsupported stop is unavailable")
    child, reviewed = _create_known_unsupported_feature_disposition(tmp_path)
    from experiments.intent_loop import llm
    adapters = []

    def forbidden_adapter(*args, **kwargs):
        adapters.append((args, kwargs))
        raise AssertionError("adapter constructed despite config drift")

    monkeypatch.setattr(llm, "build_chat", forbidden_adapter)
    monkeypatch.setattr(sys, "argv", [
        "roundwise", "--out", str(tmp_path / "config-drift"),
        "--continue-from-known-unsupported-feature", str(child),
        "--known-unsupported-feature-manifest-sha256", reviewed,
        "--endpoint", "https://your-resource.openai.azure.com/",
        "--generator", "gpt-5.4", "--judge", "gpt-5.6-sol",
        "--max-tokens", "8192", "--image", "nuscr-coind:latest",
        "--timeout", "60", "--trials", "1", "--revisions", "3",
        "--authorized-live",
    ])
    with pytest.raises(ValueError, match="configuration drift"):
        roundwise_main()
    assert adapters == []


def test_feature_disposition_continuation_reuses_three_cases_and_only_remaining_budget(
        tmp_path):
    parent = _real_feature_disposition_parent()
    if not parent.exists():
        pytest.skip("captured recurrent SDLC unsupported stop is unavailable")
    child, reviewed = _create_known_unsupported_feature_disposition(tmp_path)
    record = json.loads((
        child / "known_unsupported_feature_disposition.json").read_text(
            encoding="utf-8"))
    identity = record["continuation_identity"]
    calls = []

    class ReplayValidator:
        image = identity["validator_config"]["image"]
        mode = identity["validator_config"]["mode"]
        timeout_s = identity["validator_config"]["timeout_s"]

        def availability(self):
            return identity["validator_config"]["image_identity"]

        def __call__(self, candidate):
            calls.append(("formal", digest(candidate.encode()), None))
            return {
                "validator_id": NUSCR_VALIDATOR_ID,
                "candidate_sha256": digest(candidate.encode()),
                "status": "ok", "failure_class": None,
                "check": {
                    "returncode": 0, "timed_out": False,
                    "stdout": "Well-formed: yes", "stderr": "",
                },
            }

    sdlc = _approved_items()[-1]

    def generate(request):
        assert request.intent == sdlc.intent
        assert request.stage in {"generic_feedback", "generic_revision"}
        assert request.round in {2, 3}
        calls.append(("generate", request.stage, request.round))
        if request.stage == "generic_feedback":
            return Response("review", tokens_in=1, tokens_out=1)
        return Response(
            GOOD + f"\n// calibration-round-{request.round}",
            tokens_in=1, tokens_out=1)

    def judge(item, candidate, inventory):
        assert item.item_id == sdlc.item_id
        calls.append(("judge", digest(candidate.encode()), None))
        return judgment_v4(item, candidate, inventory)

    frozen = {
        **identity["generation_config"],
        "judge_transport": identity["judge_transport"],
        "judge": identity["judge_config"],
    }
    result = execute(
        _approved_items(), out=tmp_path / "continued-feature",
        trials=1, revisions=3, generate=generate, judge=judge,
        validator=ReplayValidator(), generator_id=identity["generator"],
        judge_id=identity["judge"], frozen_config=frozen,
        continue_from_known_unsupported_feature=child,
        known_unsupported_feature_manifest_sha256=reviewed)
    assert result["status"] == "complete_with_evaluation_errors"
    generated = [event for event in calls if event[0] == "generate"]
    judged = [event for event in calls if event[0] == "judge"]
    assert generated == [
        ("generate", "generic_feedback", 2),
        ("generate", "generic_revision", 2),
        ("generate", "generic_feedback", 3),
        ("generate", "generic_revision", 3),
    ]
    assert len(judged) == 10
    assert len({event[1] for event in judged}) == 10
    first_judge = next(i for i, event in enumerate(calls) if event[0] == "judge")
    assert all(event[0] != "judge" for event in calls[:first_judge])
    rows = json.loads((
        tmp_path / "continued-feature" / "jobs" / sdlc.item_id /
        "001" / "trial.json").read_text(encoding="utf-8"))["rows"]
    generic_one = next(
        row for row in rows
        if row["condition"] == "generic_revision" and row["round"] == 1)
    assert generic_one["proposal"]["candidate_sha256"] == (
        "1a261626a972533a2fa0793969227c10f20e151500087b5f855fe886006f889a")
    assert generic_one["accepted"] is True
    assert generic_one["retained_formal"]["valid"] is False
    assert generic_one["retained_formal"]["nuscr"]["failure_class"] == "unsupported"


def test_projectability_reclassification_is_exact_linked_and_zero_call(tmp_path):
    parent = _real_projectability_parent()
    if not parent.exists():
        pytest.skip("captured wrapped-role projectability stop is not available")
    before = file_manifest(parent)
    child, reviewed = _create_projectability_reclassification(tmp_path)
    assert file_manifest(parent) == before

    checked = validate_projectability_reclassification_child(
        child, _approved_items(), reviewed_manifest_sha256=reviewed)
    record = checked["record"]
    assert record["offline_calls"] == {
        "provider_calls": 0, "docker_calls": 0}
    assert record["imported"] == {
        "generation_records": 48,
        "raw_formal_records": 29,
        "derived_formal_records": 29,
        "judging_records": 25,
        "completed_case_rows": 48,
        "sdlc_partial_rows": 7,
    }
    assert record["classification_changes"] == [{
        "candidate_sha256":
            "12b1b10ab0b52b8bebe77811d744721c24ae623dae59d0122c4e0a490059f457",
        "raw_record_sha256":
            "ebf67e5bba6b3dbcb8d9d7bdfcf380a662e9ff3dcff5955eb13160ca4e4f0302",
        "old_status": "enum_failed",
        "old_failure_class": "tool_error",
        "new_status": "projectability_failed",
        "new_failure_class": "semantic_invalid",
        "matched_rule_id": "user-error-unable-to-merge-role-v2",
        "projected_role": "SecurityReviewer",
    }]
    assert file_manifest(parent / "cache" / "generation") == file_manifest(
        child / "cache" / "generation")
    assert file_manifest(parent / "cache" / "judging") == file_manifest(
        child / "cache" / "judging")
    assert file_manifest(parent / "cache" / "nuscr") == file_manifest(
        child / "imported_projectability_raw_nuscr")
    state = record["derived_sdlc_partial_state"]
    assert state["status"] == "reclassified_ready_for_continuation"
    assert state["partial_rows"][-1]["accepted"] is True
    assert state["partial_rows"][-1]["acceptance_reason"] == (
        "accepted_without_semantic_oracle")
    assert state["partial_rows"][-1]["retained"]["candidate_sha256"] == (
        "12b1b10ab0b52b8bebe77811d744721c24ae623dae59d0122c4e0a490059f457")
    assert state["partial_rows"][-1]["retained_formal"]["nuscr"][
        "failure_class"] == "semantic_invalid"


def test_projectability_reclassification_manifest_and_config_fail_closed(
        tmp_path):
    parent = _real_projectability_parent()
    if not parent.exists():
        pytest.skip("captured wrapped-role projectability stop is not available")
    child, reviewed = _create_projectability_reclassification(tmp_path)
    with pytest.raises(ValueError, match="must be 64 lowercase hex"):
        validate_projectability_reclassification_child(
            child, _approved_items(), reviewed_manifest_sha256=None)
    with pytest.raises(ValueError, match="manifest mismatch"):
        validate_projectability_reclassification_child(
            child, _approved_items(), reviewed_manifest_sha256="0" * 64)
    record = json.loads(
        (child / "projectability_reclassification.json").read_text(
            encoding="utf-8"))
    frozen = deepcopy(record["continuation_identity"]["generation_config"])
    frozen["judge_transport"] = record["continuation_identity"]["judge_transport"]
    frozen["judge"] = record["continuation_identity"]["judge_config"]
    frozen["generator_transport"]["max_tokens"] += 1
    with pytest.raises(ValueError, match="regime/configuration drift"):
        assert_projectability_reclassification_continuation_compatible(
            child, _approved_items(),
            generator_id=record["continuation_identity"]["generator"],
            frozen_config=frozen,
            validator_config=record["continuation_identity"]["validator_config"],
            judge_id=record["continuation_identity"]["judge"],
            judge_transport=record["continuation_identity"]["judge_transport"],
            judge_config=record["continuation_identity"]["judge_config"],
            reviewed_manifest_sha256=reviewed,
            generation_semantics=generation_semantics_identity())
    tampered = tmp_path / "tampered-projectability"
    shutil.copytree(child, tampered)
    target = next(
        path for path in (tampered / "cache" / "nuscr").glob("*.json")
        if json.loads(path.read_text(encoding="utf-8"))["key"]["candidate"]
        .startswith("12b1b10a"))
    value = json.loads(target.read_text(encoding="utf-8"))
    value["value"]["status"] = "ok"
    target.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="manifest mismatch"):
        validate_projectability_reclassification_child(
            tampered, _approved_items(), reviewed_manifest_sha256=reviewed)


def test_projectability_continuation_reuses_all_captured_calls_and_budget(
        tmp_path):
    parent = _real_projectability_parent()
    if not parent.exists():
        pytest.skip("captured wrapped-role projectability stop is not available")
    child, reviewed = _create_projectability_reclassification(tmp_path)
    record = json.loads(
        (child / "projectability_reclassification.json").read_text(
            encoding="utf-8"))
    identity = record["continuation_identity"]
    calls = []

    class ReplayValidator:
        image = identity["validator_config"]["image"]
        mode = identity["validator_config"]["mode"]
        timeout_s = identity["validator_config"]["timeout_s"]

        def availability(self):
            return identity["validator_config"]["image_identity"]

        def __call__(self, candidate):
            calls.append(("formal", digest(candidate.encode())))
            return {
                "validator_id": NUSCR_VALIDATOR_ID,
                "candidate_sha256": digest(candidate.encode()),
                "status": "ok", "failure_class": None,
                "check": {
                    "returncode": 0, "timed_out": False,
                    "stdout": "Well-formed: yes", "stderr": "",
                },
            }

    sdlc = _approved_items()[-1]

    def generate(request):
        assert request.intent == sdlc.intent
        assert request.stage != "draft"
        if request.stage == "compiler_repair":
            assert request.round == 3
        calls.append(("generate", request.stage, request.round))
        if request.stage.endswith("_feedback"):
            return Response("review", tokens_in=1, tokens_out=1)
        return Response(GOOD, tokens_in=1, tokens_out=1)

    def judge(item, candidate, inventory):
        assert item.item_id == sdlc.item_id
        calls.append(("judge", digest(candidate.encode())))
        return judgment_v4(item, candidate, inventory)

    frozen = {
        **identity["generation_config"],
        "judge_transport": identity["judge_transport"],
        "judge": identity["judge_config"],
    }
    result = execute(
        _approved_items(), out=tmp_path / "continued-projectability",
        trials=1, revisions=3, generate=generate, judge=judge,
        validator=ReplayValidator(), generator_id=identity["generator"],
        judge_id=identity["judge"], frozen_config=frozen,
        continue_from_projectability_reclassification=child,
        projectability_reclassification_manifest_sha256=reviewed)
    assert result["status"] == "complete_with_evaluation_errors"
    generated = [event for event in calls if event[0] == "generate"]
    assert len(generated) == 13
    assert ("generate", "compiler_repair", 1) not in generated
    assert ("generate", "compiler_repair", 2) not in generated
    first_judge = next(i for i, event in enumerate(calls) if event[0] == "judge")
    assert all(event[0] != "judge" for event in calls[:first_judge])
    rows = json.loads((
        tmp_path / "continued-projectability" / "jobs" / sdlc.item_id /
        "001" / "trial.json").read_text(encoding="utf-8"))["rows"]
    compiler = [
        row for row in rows if row["condition"] == "compiler_repair"]
    assert compiler[2]["proposal"]["candidate_sha256"].startswith("12b1b10a")
    assert compiler[2]["accepted"] is True
    assert compiler[2]["retained"]["candidate_sha256"].startswith("12b1b10a")
    assert compiler[2]["retained_formal"]["nuscr"]["failure_class"] == (
        "semantic_invalid")


def test_cli_projectability_manifest_guard_runs_before_model_adapters(
        tmp_path, monkeypatch):
    parent = _real_projectability_parent()
    if not parent.exists():
        pytest.skip("captured wrapped-role projectability stop is not available")
    child, reviewed = _create_projectability_reclassification(tmp_path)
    from experiments.intent_loop import llm
    adapters = []

    def reached_adapter(*args, **kwargs):
        adapters.append((args, kwargs))
        raise AssertionError("model adapter reached after all integrity gates")

    monkeypatch.setattr(llm, "build_chat", reached_adapter)
    monkeypatch.setattr(
        "experiments.intent_loop.benchmark.roundwise.run_tool_preflight",
        lambda validator, path: {"status": "test-preflight"})
    monkeypatch.setattr(
        "sys.argv",
        [
            "roundwise", "--out", str(tmp_path / "guard-passed"),
            "--continue-from-projectability-reclassification", str(child),
            "--projectability-reclassification-manifest-sha256", reviewed,
            "--endpoint", "https://your-resource.openai.azure.com/",
            "--generator", "gpt-5.4", "--judge", "gpt-5.6-sol",
            "--max-tokens", "16384", "--image", "nuscr-coind:latest",
            "--timeout", "60", "--trials", "1", "--revisions", "3",
            "--authorized-live",
        ],
    )
    with pytest.raises(
            AssertionError, match="model adapter reached after all integrity gates"):
        roundwise_main()
    assert len(adapters) == 1


@pytest.mark.parametrize("supplied", [None, "bad", "0" * 64])
def test_cli_projectability_requires_external_digest_before_model_adapters(
        tmp_path, monkeypatch, supplied):
    parent = _real_projectability_parent()
    if not parent.exists():
        pytest.skip("captured wrapped-role projectability stop is not available")
    child, _reviewed = _create_projectability_reclassification(tmp_path)
    from experiments.intent_loop import llm
    adapters = []

    def forbidden_adapter(*args, **kwargs):
        adapters.append((args, kwargs))
        raise AssertionError("adapter constructed before external manifest gate")

    monkeypatch.setattr(llm, "build_chat", forbidden_adapter)
    argv = [
        "roundwise", "--out", str(tmp_path / f"must-not-start-{supplied}"),
        "--continue-from-projectability-reclassification", str(child),
        "--endpoint", "https://your-resource.openai.azure.com/",
        "--generator", "gpt-5.4", "--judge", "gpt-5.6-sol",
        "--max-tokens", "16384", "--image", "nuscr-coind:latest",
        "--timeout", "60", "--trials", "1", "--revisions", "3",
        "--authorized-live",
    ]
    if supplied is not None:
        argv[3:3] = [
            "--projectability-reclassification-manifest-sha256", supplied]
    monkeypatch.setattr("sys.argv", argv)
    with pytest.raises(
            ValueError, match="must be 64 lowercase hex|manifest mismatch"):
        roundwise_main()
    assert adapters == []


def test_offline_known_unsupported_policy_is_linked_exact_and_zero_call(tmp_path):
    parent = _real_known_unsupported_parent()
    if not parent.exists():
        pytest.skip("captured SDLC unsupported stop is not available")
    before = file_manifest(parent)
    out = tmp_path / "known-unsupported-offline"
    record = allow_known_unsupported_repair(
        parent, out, _approved_items(),
        reviewed_parent_manifest_sha256=json_digest(before))
    assert file_manifest(parent) == before
    assert record["offline_calls"] == {
        "provider_calls": 0, "docker_calls": 0}
    assert record["imported"] == {
        "generation_records": 46,
        "formal_records": 27,
        "judging_records": 25,
        "completed_case_rows": 48,
        "sdlc_reconstructed_initial_rows": 4,
    }
    policy = record["continuation_identity"]["operational_policy"]
    assert policy["candidate_sha256"] == (
        "5e74b9280adcc712c4434985699007a8390680dc248cad2dc85c69479004f2ae")
    assert policy["failure_class_preserved"] == "unsupported"
    assert policy["formal_valid_preserved"] is False
    reviewed = json_digest(file_manifest(out))
    validated = validate_known_unsupported_repair_child(
        out, _approved_items(), reviewed_manifest_sha256=reviewed)
    assert validated["record"]["continuation_identity"][
        "operational_policy"] == policy
    live = tmp_path / "prepared-live"
    prepare_known_unsupported_repair_continuation(
        out, live, _approved_items(), reviewed_manifest_sha256=reviewed)
    for namespace in ("generation", "nuscr", "judging"):
        assert file_manifest(out / "cache" / namespace) == file_manifest(
            live / "cache" / namespace)
    assert not (live / "campaign.json").exists()
    assert (live / "jobs" / "finance" / "001" / "complete.json").exists()
    assert not (
        live / "jobs" / "sdlc_release_gate_concurrent_withhold_v3" /
        "001" / "generation_complete.json").exists()


def _create_known_unsupported_repair(tmp_path):
    parent = _real_known_unsupported_parent()
    child = tmp_path / "reviewed-known-unsupported"
    allow_known_unsupported_repair(
        parent, child, _approved_items(),
        reviewed_parent_manifest_sha256=json_digest(file_manifest(parent)))
    return child, json_digest(file_manifest(child))


def test_historical_known_unsupported_continuation_requires_new_validator_child(
        tmp_path):
    parent = _real_known_unsupported_parent()
    if not parent.exists():
        pytest.skip("captured SDLC unsupported stop is not available")
    child, reviewed = _create_known_unsupported_repair(tmp_path)
    identity = json.loads(
        (parent / "campaign.json").read_text(encoding="utf-8"))["identity"]
    calls = []

    class ReplayValidator:
        image = identity["image"]
        mode = identity["validator_mode"]
        timeout_s = identity["validator_timeout_s"]

        def availability(self):
            return identity["image_identity"]

        def __call__(self, candidate):
            calls.append(("formal", digest(candidate.encode())))
            return {
                "validator_id": NUSCR_VALIDATOR_ID,
                "candidate_sha256": digest(candidate.encode()),
                "status": "ok", "failure_class": None,
                "check": {
                    "returncode": 0, "timed_out": False,
                    "stdout": "Well-formed: yes", "stderr": "",
                },
            }

    sdlc = _approved_items()[-1]

    def generate(request):
        assert request.intent == sdlc.intent
        assert request.stage != "draft"
        calls.append(("generate", request.stage, request.round))
        if request.stage.endswith("_feedback"):
            return Response("review", tokens_in=1, tokens_out=1)
        return Response(GOOD, tokens_in=1, tokens_out=1)

    def judge(item, candidate, inventory):
        assert item.item_id == sdlc.item_id
        calls.append(("judge", digest(candidate.encode())))
        return judgment_v4(item, candidate, inventory)

    with pytest.raises(
            ValueError,
            match="known-unsupported continuation regime/configuration drift"):
        execute(
            _approved_items(), out=tmp_path / "continued", trials=1, revisions=3,
            generate=generate, judge=judge, validator=ReplayValidator(),
            generator_id=identity["generator"], judge_id=identity["judge"],
            frozen_config=deepcopy(identity["frozen_config"]),
            continue_from_known_unsupported_repair=child,
            known_unsupported_repair_manifest_sha256=reviewed)
    assert calls == []


def test_known_unsupported_external_digest_and_configuration_drift_fail_closed(
        tmp_path):
    parent = _real_known_unsupported_parent()
    if not parent.exists():
        pytest.skip("captured SDLC unsupported stop is not available")
    child, reviewed = _create_known_unsupported_repair(tmp_path)
    identity = json.loads(
        (parent / "campaign.json").read_text(encoding="utf-8"))["identity"]
    validator_config = identity["generation_regime"]["validator"]
    with pytest.raises(ValueError, match="must be 64 lowercase hex"):
        validate_known_unsupported_repair_child(
            child, _approved_items(), reviewed_manifest_sha256=None)
    with pytest.raises(ValueError, match="manifest mismatch"):
        validate_known_unsupported_repair_child(
            child, _approved_items(), reviewed_manifest_sha256="0" * 64)
    frozen = deepcopy(identity["frozen_config"])
    frozen["generator_transport"]["max_tokens"] += 1
    with pytest.raises(ValueError, match="regime/configuration drift"):
        assert_known_unsupported_repair_continuation_compatible(
            child, _approved_items(),
            generator_id=identity["generator"], frozen_config=frozen,
            validator_config=validator_config, judge_id=identity["judge"],
            judge_transport=identity["frozen_config"]["judge_transport"],
            judge_config=identity["frozen_config"]["judge"],
            reviewed_manifest_sha256=reviewed,
            generation_semantics=generation_semantics_identity())
    changed = tmp_path / "tampered"
    shutil.copytree(child, changed)
    formal = changed / _known_sdlc_formal_relative()
    cached = json.loads(formal.read_text(encoding="utf-8"))
    cached["value"]["status"] = "ok"
    formal.write_text(json.dumps(cached, indent=2) + "\n", encoding="utf-8")
    completion = json.loads((
        changed / "known_unsupported_repair_complete.json").read_text())
    record_path = changed / completion["record"]
    completion["sha256"] = digest(record_path.read_bytes())
    (changed / "known_unsupported_repair_complete.json").write_text(
        json.dumps(completion, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="manifest mismatch"):
        validate_known_unsupported_repair_child(
            changed, _approved_items(), reviewed_manifest_sha256=reviewed)


@pytest.mark.parametrize(
    ("digest_arg", "extra", "match"),
    [
        ("wrong", [], "manifest mismatch"),
        ("reviewed", ["--max-tokens", "8192"], "regime/configuration drift"),
    ],
)
def test_known_unsupported_cli_guard_runs_before_adapters(
        tmp_path, monkeypatch, digest_arg, extra, match):
    parent = _real_known_unsupported_parent()
    if not parent.exists():
        pytest.skip("captured SDLC unsupported stop is not available")
    child, reviewed = _create_known_unsupported_repair(tmp_path)
    supplied = "0" * 64 if digest_arg == "wrong" else reviewed

    def forbidden(*_args, **_kwargs):
        raise AssertionError("adapter constructed before integrity guard")

    monkeypatch.setattr(
        "experiments.intent_loop.benchmark.roundwise.NuscrDockerValidator",
        forbidden)
    monkeypatch.setattr(
        "experiments.intent_loop.llm.build_chat", forbidden)
    monkeypatch.setattr(sys, "argv", [
        "roundwise.py",
        "--continue-from-known-unsupported-repair", str(child),
        "--known-unsupported-repair-manifest-sha256", supplied,
        "--out", str(tmp_path / f"never-created-{digest_arg}"),
        "--endpoint", "https://your-resource.openai.azure.com/",
        "--generator", "gpt-5.4",
        "--judge", "gpt-5.6-sol",
        "--trials", "1",
        "--revisions", "3",
        "--authorized-live",
        *extra,
    ])
    with pytest.raises(ValueError, match=match):
        roundwise_main()


def _known_sdlc_formal_relative():
    return (
        "cache/nuscr/"
        "0be465ea6e27d8087cce0958d9bef791d9d26b11693d124ca21458b4a7537979.json"
    )


def _real_continuation_inputs(parent):
    identity = validate_parent(parent, _finance_item())["identity"]
    frozen = deepcopy(identity["frozen_config"])
    frozen["generator_transport"] = planned_transport_config(
        provider="azure",
        endpoint="https://your-resource.openai.azure.com/",
        model="gpt-5.4",
        api_version="2024-12-01-preview",
        max_tokens=16384,
    )
    frozen.update(generation_frozen_config(frozen["generator_transport"]))
    return identity, frozen


def test_real_parent_generation_identity_is_readonly_and_complete():
    parent = _real_recovery_parent()
    if not parent.exists():
        pytest.skip("captured live parent is not available")
    before = file_manifest(parent)
    verified = validate_parent(parent, _finance_item())
    assert len(verified["generation"]) == 16
    assert len(verified["nuscr"]) == 10
    assert len(verified["artifacts"]) == 10
    assert file_manifest(parent) == before


def test_offline_recovery_reconstructs_all_rows_without_provider_calls(tmp_path):
    parent = _real_recovery_parent()
    if not parent.exists():
        pytest.skip("captured live parent is not available")
    before = file_manifest(parent)
    out = tmp_path / "recovered"
    result = recover_generation(parent, out, _finance_item())
    assert result["imported"] == {
        "generation_records": 16, "formal_records": 10, "artifacts": 10,
    }
    assert result["reconstructed_rows"] == 16
    assert result["unique_candidates"] == 10
    assert result["inventory_valid_candidates"] == 9
    assert result["inventory_unknown_candidates"] == 1
    assert result["usage_ledgers"]["inherited_generation"] == {
        "calls": 16, "input_tokens": 70730, "output_tokens": 20821,
        "known_usd": 0.0, "usd_unknown": True,
    }
    assert result["usage_ledgers"]["historical_failed_v3_judge"] == {
        "calls": 1, "input_tokens": 35206, "output_tokens": 14673,
        "known_usd": 0.0, "usd_unknown": True,
    }
    assert result["usage_ledgers"]["deterministic_recovery"]["calls"] == 0
    assert not (out / "cache" / "judging").exists()
    generation = json.loads((
        out / "jobs" / "finance" / "001" / "generation.json"
    ).read_text(encoding="utf-8"))
    assert len(generation["rows"]) == 16
    assert all("proposal_evaluation" not in row for row in generation["rows"])
    initial = [row for row in generation["rows"] if row["round"] == 0]
    assert len(initial) == 4
    assert all(row["proposal_formal"]["refinement"]["valid"] is False
               for row in initial)
    assert file_manifest(parent) == before


def test_stopped_child_reclassification_is_offline_linked_and_exact(
        tmp_path, monkeypatch):
    parent = _real_stopped_child()
    if not parent.exists():
        pytest.skip("captured stopped live child is not available")
    roots = [
        parent,
        _real_recovery_parent(),
        ROOT / ".copilot" /
        "faithfulness_roundwise_recovery_offline_20260915T181211Z",
    ]
    before = {str(path): file_manifest(path) for path in roots}

    def forbidden(*_args, **_kwargs):
        raise AssertionError("offline reclassification attempted external work")

    monkeypatch.setattr(
        "experiments.intent_loop.benchmark.nuscr_validation._run_docker",
        forbidden,
    )
    monkeypatch.setattr(
        "experiments.intent_loop.benchmark.roundwise_recovery._generate_trial",
        forbidden,
    )
    out = tmp_path / "reclassified"
    result = reclassify_stopped_campaign(parent, out, _approved_items())

    assert result["imported"] == {
        "generation_records": 25,
        "raw_formal_records": 14,
        "completed_v4_judgments": 9,
        "artifacts": 14,
        "partial_rows": 14,
    }
    assert result["classification_changes"] == 1
    change = result["changes"][0]
    assert change["candidate_sha256"] == (
        "3df106e2fe94984d31e88387ba8ca6bfda938f6d6c20bbcc11c2e29096618689"
    )
    assert change["old_status"] == "enum_failed"
    assert change["new_status"] == "projectability_failed"
    assert change["new_failure_class"] == "semantic_invalid"
    assert change["matched_rule_id"] == "user-error-unable-to-merge-role-v1"
    assert change["projected_role"] == "Seller"
    assert result["continuation"]["remaining_agenticpay_generic_revisions"] == [2, 3]
    assert result["continuation"]["retained_candidate_sha256"] == (
        "de83c3d682256bf4ab4caffc70656f19c897d48f7f6e2a0cc413c1f3dfa29d3d"
    )
    assert result["continuation"]["generic_round_1"]["accepted"] is False
    assert result["continuation"]["generic_round_1"]["acceptance_reason"] == (
        "rejected_formal_validity_regression"
    )
    assert len(list((out / "cache" / "generation").glob("*.json"))) == 25
    assert len(list((out / "cache" / "judging").glob("*.json"))) == 9
    assert len(list((out / "cache" / "nuscr").glob("*.json"))) == 14
    assert len(list((out / "raw_parent" / "cache" / "nuscr").glob("*.json"))) == 14
    for kind in ("generation", "judging"):
        source = parent / "cache" / kind
        copied = out / "cache" / kind
        assert {
            path.name: path.read_bytes() for path in source.glob("*.json")
        } == {
            path.name: path.read_bytes() for path in copied.glob("*.json")
        }
    assert file_manifest(out / "jobs" / "finance") == file_manifest(
        parent / "jobs" / "finance")
    finance_trial = json.loads((
        out / "jobs" / "finance" / "001" / "trial.json"
    ).read_text(encoding="utf-8"))
    scored = [
        row for row in finance_trial["rows"]
        if (row["round"] > 0 and row["proposal_evaluation"]
            and row["proposal_evaluation"]["score_complete"])
    ]
    assert len(scored) == 9
    assert all(
        "valid" in row["proposal_formal"]
        and "semantic_f1" in row["proposal_evaluation"]["score"]
        for row in scored
    )
    assert result["usage_ledgers"]["inherited_finance_generation"] == {
        "calls": 16, "input_tokens": 70730, "output_tokens": 20821,
        "known_usd": 0.0, "usd_unknown": True,
    }
    assert result["usage_ledgers"]["sunk_failed_v3_judge"] == {
        "calls": 1, "input_tokens": 35206, "output_tokens": 14673,
        "known_usd": 0.0, "usd_unknown": True,
    }
    assert result["usage_ledgers"]["completed_finance_v4_judge"] == {
        "calls": 9, "input_tokens": 292773, "output_tokens": 74528,
        "known_usd": 0.0, "usd_unknown": True,
    }
    assert result["usage_ledgers"]["prior_agenticpay_generation"] == {
        "calls": 9, "input_tokens": 23100, "output_tokens": 7852,
        "known_usd": 0.0, "usd_unknown": True,
    }
    assert result["usage_ledgers"]["classifier_replay"]["calls"] == 0
    assert all(file_manifest(path) == before[str(path)] for path in roots)


def _reclassification_compatibility_inputs(child):
    record = json.loads(
        (child / "reclassification.json").read_text(encoding="utf-8"))
    expected = record["continuation_identity"]
    return {
        "reviewed_manifest_sha256": json_digest(file_manifest(child)),
        "generator_id": expected["generator"],
        "frozen_config": expected["generation_config"],
        "validator_config": deepcopy(expected["validator_config"]),
        "judge_id": expected["judge"],
        "judge_transport": deepcopy(expected["judge_transport"]),
        "judge_config": judge_frozen_config(_approved_items()),
        "generation_semantics": deepcopy(expected["generation_semantics"]),
        "current_source_hashes": deepcopy(expected["implementation_source_hashes"]),
    }


@pytest.mark.parametrize(
    "drift",
    [
        "generator", "model", "endpoint", "max_tokens", "retry", "prompt",
        "contract", "validator", "image", "timeout", "judge", "judge_transport",
        "acceptance", "source_code", "judge_prompt", "metric", "inventory",
    ],
)
def test_reclassification_continuation_guard_rejects_every_regime_drift(
        tmp_path, drift):
    parent = _real_stopped_child()
    if not parent.exists():
        pytest.skip("captured stopped live child is not available")
    child = tmp_path / "reclassified"
    reclassify_stopped_campaign(parent, child, _approved_items())
    state = _reclassification_compatibility_inputs(child)
    mutations = {
        "generator": lambda: state.__setitem__("generator_id", "other"),
        "model": lambda: state["frozen_config"]["generator_transport"].__setitem__(
            "model", "other"),
        "endpoint": lambda: state["frozen_config"]["generator_transport"].__setitem__(
            "endpoint", "https://other.invalid/"),
        "max_tokens": lambda: state["frozen_config"]["generator_transport"].__setitem__(
            "max_tokens", 8192),
        "retry": lambda: state["frozen_config"]["generator_transport"].__setitem__(
            "sdk_retries", 99),
        "prompt": lambda: state["frozen_config"]["generation_prompts"].__setitem__(
            "draft", "changed"),
        "contract": lambda: state["frozen_config"]["generation_prompt_identity"].__setitem__(
            "authoring_contract_sha256", "0" * 64),
        "validator": lambda: state["validator_config"].__setitem__(
            "validator_id", "other"),
        "image": lambda: state["validator_config"].__setitem__("image", "other"),
        "timeout": lambda: state["validator_config"].__setitem__("timeout_s", 61),
        "judge": lambda: state.__setitem__("judge_id", "other"),
        "judge_transport": lambda: state["judge_transport"].__setitem__(
            "model", "other"),
        "judge_prompt": lambda: state["judge_config"].__setitem__(
            "judge_system_sha256", "0" * 64),
        "metric": lambda: state["judge_config"].__setitem__(
            "metric_version", "other"),
        "inventory": lambda: state["judge_config"].__setitem__(
            "inventory_version", "other"),
        "acceptance": lambda: state["generation_semantics"].__setitem__(
            "proposal_retention_sha256", "0" * 64),
        "source_code": lambda: state["current_source_hashes"].__setitem__(
            next(iter(state["current_source_hashes"])), "0" * 64),
    }
    mutations[drift]()
    with pytest.raises(
            ValueError, match="reclassification continuation regime drift"):
        assert_reclassification_continuation_compatible(
            child, _approved_items(), **state)


def test_historical_reclassification_cannot_replay_under_new_validator_identity(
        tmp_path):
    parent = _real_stopped_child()
    if not parent.exists():
        pytest.skip("captured stopped live child is not available")
    child = tmp_path / "reclassified"
    reclassify_stopped_campaign(parent, child, _approved_items())
    out = tmp_path / "continuation"
    reviewed_sha256 = json_digest(file_manifest(child))
    prepare_reclassification_continuation(
        child, out, _approved_items(),
        reviewed_manifest_sha256=reviewed_sha256)
    retained_sha = (
        "de83c3d682256bf4ab4caffc70656f19c897d48f7f6e2a0cc413c1f3dfa29d3d"
    )
    retained = (out / "artifacts" / f"{retained_sha}.txt").read_text(
        encoding="utf-8")
    calls = []

    def remaining_only(request):
        calls.append((request.stage, request.round))
        if request.stage == "generic_feedback":
            return Response(
                text="case-neutral review", tokens_in=1, tokens_out=1)
        return Response(text=retained, tokens_in=1, tokens_out=1)

    class ForbiddenFormal:
        image = "nuscr-coind:latest"
        mode = "coinductive-full"
        timeout_s = 60.0

        @staticmethod
        def availability():
            return {
                "available": True,
                "image_id": (
                    "sha256:643fa941ddde068334d185aa49932b18676c7ce1fc04a0413a912f579547ab75"
                ),
            }

        def __call__(self, _candidate):
            raise AssertionError("captured candidates must replay formal evidence")

    with pytest.raises(
            AssertionError, match="captured candidates must replay formal evidence"):
        _generate_trial(
            _approved_items()[1], 1, 3, out, DiskMemo(out / "cache"),
            remaining_only, ForbiddenFormal())
    assert calls == []


def test_reclassification_copy_rechecks_reviewed_source_manifest(
        tmp_path, monkeypatch):
    parent = _real_stopped_child()
    if not parent.exists():
        pytest.skip("captured stopped live child is not available")
    child = tmp_path / "reclassified"
    reclassify_stopped_campaign(parent, child, _approved_items())
    reviewed_sha256 = json_digest(file_manifest(child))
    real_copytree = shutil.copytree
    mutated = False

    def copy_then_mutate(source, destination, *args, **kwargs):
        nonlocal mutated
        result = real_copytree(source, destination, *args, **kwargs)
        if not mutated:
            (child / "changed-during-copy").write_text("drift", encoding="utf-8")
            mutated = True
        return result

    monkeypatch.setattr(shutil, "copytree", copy_then_mutate)
    with pytest.raises(
            ValueError,
            match="reviewed reclassification manifest changed during continuation copy"):
        prepare_reclassification_continuation(
            child, tmp_path / "continuation", _approved_items(),
            reviewed_manifest_sha256=reviewed_sha256)


def test_cli_reclassification_guard_fails_before_adapter_construction(
        tmp_path, monkeypatch):
    parent = _real_stopped_child()
    if not parent.exists():
        pytest.skip("captured stopped live child is not available")
    child = tmp_path / "reclassified"
    reclassify_stopped_campaign(parent, child, _approved_items())
    reviewed_sha256 = json_digest(file_manifest(child))
    from experiments.intent_loop import llm

    adapters = []

    def forbidden_adapter(*args, **kwargs):
        adapters.append((args, kwargs))
        raise AssertionError("adapter constructed before reclassification guard")

    monkeypatch.setattr(llm, "build_chat", forbidden_adapter)
    out = tmp_path / "must-not-start"
    monkeypatch.setattr(
        "sys.argv",
        [
            "roundwise",
            "--out", str(out),
            "--continue-from-reclassification", str(child),
            "--reclassification-manifest-sha256", reviewed_sha256,
            "--endpoint", "https://your-resource.openai.azure.com/",
            "--generator", "gpt-5.5",
            "--judge", "gpt-5.6-sol",
            "--trials", "1",
            "--revisions", "3",
            "--authorized-live",
        ],
    )
    with pytest.raises(
            ValueError, match="reclassification continuation regime drift"):
        roundwise_main()
    assert adapters == []
    assert not out.exists()


@pytest.mark.parametrize(
    "mutation", ["metric", "inventory", "judge_prompt", "formal"])
def test_cli_reclassification_guard_rejects_self_rehashed_child_before_adapters(
        tmp_path, monkeypatch, mutation):
    parent = _real_stopped_child()
    if not parent.exists():
        pytest.skip("captured stopped live child is not available")
    child = tmp_path / "reclassified"
    reclassify_stopped_campaign(parent, child, _approved_items())
    reviewed_sha256 = json_digest(file_manifest(child))
    if mutation != "formal":
        path = child / "reclassification.json"
        value = json.loads(path.read_text(encoding="utf-8"))
        if mutation == "metric":
            value["continuation_identity"]["metric_version"] = "tampered"
        elif mutation == "inventory":
            value["continuation_identity"]["inventory_version"] = "tampered"
        else:
            value["continuation_identity"]["judge_config"][
                "judge_system"
            ] += "\ntampered"
    else:
        path = next((child / "cache" / "nuscr").glob(
            "*3df106e2*"  # candidate is in the value, not necessarily the filename
        ), None)
        if path is None:
            path = next(
                candidate for candidate in (child / "cache" / "nuscr").glob("*.json")
                if json.loads(candidate.read_text(encoding="utf-8"))["key"][
                    "candidate"
                ].startswith("3df106e2")
            )
        value = json.loads(path.read_text(encoding="utf-8"))
        value["value"]["status"] = "ok"
        value["value"]["failure_class"] = None
        value["value"]["all_roles_projected"] = True
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    if mutation != "formal":
        complete_path = child / "reclassification_complete.json"
        complete = json.loads(complete_path.read_text(encoding="utf-8"))
        complete["sha256"] = digest(path.read_bytes())
        complete_path.write_text(
            json.dumps(complete, indent=2) + "\n", encoding="utf-8")

    from experiments.intent_loop import llm
    adapters = []

    def forbidden_adapter(*args, **kwargs):
        adapters.append((args, kwargs))
        raise AssertionError("adapter constructed before reviewed-manifest guard")

    monkeypatch.setattr(llm, "build_chat", forbidden_adapter)
    monkeypatch.setattr(
        "sys.argv",
        [
            "roundwise", "--out", str(tmp_path / "must-not-start"),
            "--continue-from-reclassification", str(child),
            "--reclassification-manifest-sha256", reviewed_sha256,
            "--endpoint", "https://your-resource.openai.azure.com/",
            "--generator", "gpt-5.4", "--judge", "gpt-5.6-sol",
            "--max-tokens", "16384", "--image", "nuscr-coind:latest",
            "--timeout", "60", "--trials", "1", "--revisions", "3",
            "--authorized-live",
        ],
    )
    with pytest.raises(ValueError, match="reviewed reclassification manifest mismatch"):
        roundwise_main()
    assert adapters == []


@pytest.mark.parametrize(
    "missing",
    [
        "judge_system_sha256",
        "judge_schema_version",
        "source_catalog_sha256",
        "judge_user_prompt_version",
    ],
)
def test_reviewed_child_with_incomplete_judge_identity_still_fails_config_guard(
        tmp_path, missing):
    parent = _real_stopped_child()
    if not parent.exists():
        pytest.skip("captured stopped live child is not available")
    child = tmp_path / "reclassified"
    reclassify_stopped_campaign(parent, child, _approved_items())
    state = _reclassification_compatibility_inputs(child)
    path = child / "reclassification.json"
    value = json.loads(path.read_text(encoding="utf-8"))
    del value["continuation_identity"]["judge_config"][missing]
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    complete_path = child / "reclassification_complete.json"
    complete = json.loads(complete_path.read_text(encoding="utf-8"))
    complete["sha256"] = digest(path.read_bytes())
    complete_path.write_text(
        json.dumps(complete, indent=2) + "\n", encoding="utf-8")
    state["reviewed_manifest_sha256"] = json_digest(file_manifest(child))

    with pytest.raises(
            ValueError, match="reclassification continuation regime drift"):
        assert_reclassification_continuation_compatible(
            child, _approved_items(), **state)


@pytest.mark.parametrize("supplied", [None, "bad", "0" * 64])
def test_cli_requires_exact_external_reclassification_manifest_before_adapters(
        tmp_path, monkeypatch, supplied):
    parent = _real_stopped_child()
    if not parent.exists():
        pytest.skip("captured stopped live child is not available")
    child = tmp_path / "reclassified"
    reclassify_stopped_campaign(parent, child, _approved_items())
    args = [
        "roundwise", "--out", str(tmp_path / "must-not-start"),
        "--continue-from-reclassification", str(child),
        "--endpoint", "https://your-resource.openai.azure.com/",
        "--generator", "gpt-5.4", "--judge", "gpt-5.6-sol",
        "--trials", "1", "--revisions", "3", "--authorized-live",
    ]
    if supplied is not None:
        args += ["--reclassification-manifest-sha256", supplied]
    adapters = []

    def forbidden_adapter(*adapter_args, **adapter_kwargs):
        adapters.append((adapter_args, adapter_kwargs))
        raise AssertionError("adapter constructed before reviewed-manifest guard")

    from experiments.intent_loop import llm
    monkeypatch.setattr(llm, "build_chat", forbidden_adapter)
    monkeypatch.setattr("sys.argv", args)
    with pytest.raises(
            (ValueError, SystemExit),
            match="reclassification-manifest-sha256|reviewed reclassification manifest"):
        roundwise_main()
    assert adapters == []


def test_cli_correct_manifest_still_rejects_current_judge_config_drift(
        tmp_path, monkeypatch):
    parent = _real_stopped_child()
    if not parent.exists():
        pytest.skip("captured stopped live child is not available")
    child = tmp_path / "reclassified"
    reclassify_stopped_campaign(parent, child, _approved_items())
    reviewed_sha256 = json_digest(file_manifest(child))
    from experiments.intent_loop import llm
    from experiments.intent_loop.benchmark import roundwise_live

    adapters = []
    monkeypatch.setattr(roundwise_live, "JUDGE_SYSTEM", JUDGE_SYSTEM + "\ndrift")
    monkeypatch.setattr(
        llm, "build_chat",
        lambda *args, **kwargs: adapters.append((args, kwargs)))
    monkeypatch.setattr(
        "sys.argv",
        [
            "roundwise", "--out", str(tmp_path / "must-not-start"),
            "--continue-from-reclassification", str(child),
            "--reclassification-manifest-sha256", reviewed_sha256,
            "--endpoint", "https://your-resource.openai.azure.com/",
            "--generator", "gpt-5.4", "--judge", "gpt-5.6-sol",
            "--trials", "1", "--revisions", "3", "--authorized-live",
        ],
    )
    with pytest.raises(
            ValueError, match="reclassification continuation regime drift"):
        roundwise_main()
    assert adapters == []


def test_recovery_rejects_generation_prompt_drift_before_import(tmp_path):
    parent = _real_recovery_parent()
    if not parent.exists():
        pytest.skip("captured live parent is not available")
    changed = tmp_path / "changed-parent"
    shutil.copytree(parent, changed)
    campaign_path = changed / "campaign.json"
    campaign = json.loads(campaign_path.read_text(encoding="utf-8"))
    campaign["identity"]["frozen_config"]["generation_prompt_identity"][
        "authoring_contract_sha256"] = "0" * 64
    campaign["identity_sha256"] = json_digest(campaign["identity"])
    campaign_path.write_text(
        json.dumps(campaign, indent=2) + "\n", encoding="utf-8")
    out = tmp_path / "must-not-exist"
    with pytest.raises(ValueError, match="generation prompt/contract drift"):
        recover_generation(changed, out, _finance_item())
    assert not out.exists()


def test_legacy_parent_requires_linked_reclassification_after_validator_change():
    parent = _real_recovery_parent()
    if not parent.exists():
        pytest.skip("captured live parent is not available")
    identity, frozen = _real_continuation_inputs(parent)
    with pytest.raises(ValueError, match="continuation generation regime drift"):
        assert_continuation_compatible(
            parent,
            _approved_items(),
            generator_id=identity["generator"],
            frozen_config=frozen,
            validator_config={
                "validator_id": identity["validator"],
                "image": identity["image"],
                "image_identity": identity["image_identity"],
                "mode": identity["validator_mode"],
                "timeout_s": identity["validator_timeout_s"],
            },
            generation_semantics=generation_semantics_identity(),
        )


@pytest.mark.parametrize(
    ("field", "mutate"),
    [
        ("generator", lambda state: state.__setitem__("generator_id", "other")),
        ("adapter", lambda state: state["frozen"]["generator_transport"].__setitem__(
            "adapter", "other.Adapter")),
        ("provider", lambda state: state["frozen"]["generator_transport"].__setitem__(
            "provider", "openai")),
        ("model", lambda state: state["frozen"]["generator_transport"].__setitem__(
            "model", "gpt-5.5")),
        ("endpoint", lambda state: state["frozen"]["generator_transport"].__setitem__(
            "endpoint", "https://other.openai.azure.com/")),
        ("api_version", lambda state: state["frozen"]["generator_transport"].__setitem__(
            "api_version", "changed")),
        ("max_tokens", lambda state: state["frozen"]["generator_transport"].__setitem__(
            "max_tokens", 8192)),
        ("empty_reply_retry", lambda state: state["frozen"]["generator_transport"].__setitem__(
            "empty_reply_retry_max_tokens", 65536)),
        ("sdk_retries", lambda state: state["frozen"]["generator_transport"].__setitem__(
            "sdk_retries", 3)),
        ("token_parameter", lambda state: state["frozen"]["generator_transport"].__setitem__(
            "token_parameter", "changed")),
        ("sdk_version", lambda state: state["frozen"]["generator_transport"].__setitem__(
            "openai_sdk_version", "changed")),
        ("sampling", lambda state: state["frozen"]["generator_transport"]["sampling"].__setitem__(
            "temperature", 0)),
        ("method", lambda state: state["frozen"].__setitem__(
            "method", "legacy")),
        ("method_version", lambda state: state["frozen"].__setitem__(
            "method_version", "changed")),
        ("prompt", lambda state: state["frozen"]["generation_prompts"].__setitem__(
            "draft", "changed")),
        ("prompt_hash", lambda state: state["frozen"].__setitem__(
            "generation_prompt_sha256", "0" * 64)),
        ("contract", lambda state: state["frozen"]["generation_prompt_identity"].__setitem__(
            "authoring_contract_sha256", "0" * 64)),
        ("stage_system", lambda state: state["frozen"]["generation_prompt_identity"][
            "stage_system_sha256"].__setitem__("draft", "0" * 64)),
        ("validator_id", lambda state: state["validator"].__setitem__(
            "validator_id", "other")),
        ("validator_image", lambda state: state["validator"].__setitem__(
            "image", "other:latest")),
        ("validator_image_identity", lambda state: state["validator"][
            "image_identity"].__setitem__("image_id", "sha256:other")),
        ("validator_mode", lambda state: state["validator"].__setitem__(
            "mode", "other")),
        ("validator_timeout", lambda state: state["validator"].__setitem__(
            "timeout_s", 61.0)),
        ("request_construction", lambda state: state["semantics"].__setitem__(
            "request_construction_sha256", "0" * 64)),
        ("acceptance", lambda state: state["semantics"].__setitem__(
            "proposal_retention_sha256", "0" * 64)),
    ],
)
def test_continuation_regime_drift_fails_closed_before_import(field, mutate):
    parent = _real_recovery_parent()
    if not parent.exists():
        pytest.skip("captured live parent is not available")
    identity, frozen = _real_continuation_inputs(parent)
    state = {
        "generator_id": identity["generator"],
        "frozen": frozen,
        "validator": {
            "validator_id": identity["validator"],
            "image": identity["image"],
            "image_identity": deepcopy(identity["image_identity"]),
            "mode": identity["validator_mode"],
            "timeout_s": identity["validator_timeout_s"],
        },
        "semantics": generation_semantics_identity(),
    }
    mutate(state)
    with pytest.raises(ValueError, match="continuation generation regime drift"):
        assert_continuation_compatible(
            parent,
            _approved_items(),
            generator_id=state["generator_id"],
            frozen_config=state["frozen"],
            validator_config=state["validator"],
            generation_semantics=state["semantics"],
        )


def test_continuation_rejects_unexpected_parent_source_hash_difference():
    parent = _real_recovery_parent()
    if not parent.exists():
        pytest.skip("captured live parent is not available")
    identity, frozen = _real_continuation_inputs(parent)
    current = deepcopy(identity["source_hashes"])
    unchanged = next(
        path for path in current
        if path not in {
            "experiments\\intent_loop\\benchmark\\roundwise.py",
            "experiments\\intent_loop\\benchmark\\roundwise_live.py",
            "experiments\\intent_loop\\benchmark\\roundwise_metric.py",
        }
    )
    current[unchanged] = "0" * 64
    current.update({
        "experiments\\intent_loop\\benchmark\\evidence_catalog.py": "added",
        "experiments\\intent_loop\\benchmark\\roundwise_recovery.py": "added",
    })
    with pytest.raises(ValueError, match="unexpected implementation source drift"):
        assert_continuation_compatible(
            parent,
            _approved_items(),
            generator_id=identity["generator"],
            frozen_config=frozen,
            validator_config={
                "validator_id": identity["validator"],
                "image": identity["image"],
                "image_identity": identity["image_identity"],
                "mode": identity["validator_mode"],
                "timeout_s": identity["validator_timeout_s"],
            },
            generation_semantics=_REVIEWED_GENERATION_SEMANTICS,
            current_source_hashes=current,
        )


@pytest.mark.parametrize(
    "path",
    [
        "experiments\\intent_loop\\benchmark\\roundwise.py",
        "experiments\\intent_loop\\benchmark\\roundwise_live.py",
        "experiments\\intent_loop\\benchmark\\roundwise_metric.py",
        "experiments\\intent_loop\\benchmark\\evidence_catalog.py",
        "experiments\\intent_loop\\benchmark\\roundwise_recovery.py",
    ],
)
def test_every_reviewed_source_exception_is_fingerprint_bound(path):
    parent = _real_recovery_parent()
    if not parent.exists():
        pytest.skip("captured live parent is not available")
    identity, frozen = _real_continuation_inputs(parent)
    current = source_hashes(ROOT)
    current[path] = "0" * 64
    with pytest.raises(ValueError, match="unexpected implementation source drift"):
        assert_continuation_compatible(
            parent,
            _approved_items(),
            generator_id=identity["generator"],
            frozen_config=frozen,
            validator_config={
                "validator_id": identity["validator"],
                "image": identity["image"],
                "image_identity": identity["image_identity"],
                "mode": identity["validator_mode"],
                "timeout_s": identity["validator_timeout_s"],
            },
            generation_semantics=_REVIEWED_GENERATION_SEMANTICS,
            current_source_hashes=current,
        )


def test_execute_rejects_recovery_regime_before_import_or_generator(tmp_path):
    parent = _real_recovery_parent()
    if not parent.exists():
        pytest.skip("captured live parent is not available")
    identity, frozen = _real_continuation_inputs(parent)
    calls = []

    class FrozenFormal:
        image = identity["image"]
        mode = identity["validator_mode"]
        timeout_s = identity["validator_timeout_s"]

        @staticmethod
        def availability():
            return identity["image_identity"]

    frozen["generator_transport"]["max_tokens"] = 8192
    out = tmp_path / "must-not-import"
    with pytest.raises(ValueError, match="continuation generation regime drift"):
        execute(
            (_finance_item(),), out=out, trials=1, revisions=3,
            generate=lambda request: calls.append(request),
            judge=lambda *_: None, validator=FrozenFormal(),
            generator_id=identity["generator"], judge_id="fixture-v4",
            frozen_config=frozen, recover_from=parent,
        )
    assert calls == []
    assert not out.exists()


def test_cli_rejects_recovery_drift_before_adapter_construction(
        tmp_path, monkeypatch):
    parent = _real_recovery_parent()
    if not parent.exists():
        pytest.skip("captured live parent is not available")
    from experiments.intent_loop import llm

    adapters = []

    def forbidden_adapter(*args, **kwargs):
        adapters.append((args, kwargs))
        raise AssertionError("adapter must not be constructed before compatibility")

    out = tmp_path / "must-not-start"
    monkeypatch.setattr(llm, "build_chat", forbidden_adapter)
    monkeypatch.setattr(
        "sys.argv",
        [
            "roundwise",
            "--out", str(out),
            "--recover-from", str(parent),
            "--endpoint", "https://your-resource.openai.azure.com/",
            "--generator", "gpt-5.5",
            "--trials", "1",
            "--revisions", "3",
            "--authorized-live",
        ],
    )
    with pytest.raises(ValueError, match="continuation generation regime drift"):
        roundwise_main()
    assert adapters == []
    assert not out.exists()


@pytest.mark.parametrize(
    ("collection", "mutate"),
    [
        ("recall", lambda rows: rows.pop()),
        ("recall", lambda rows: rows.append(deepcopy(rows[0]))),
        ("precision", lambda rows: rows.pop()),
        ("precision", lambda rows: rows.append(deepcopy(rows[0]))),
        ("witnesses", lambda rows: rows.pop()),
        ("witnesses", lambda rows: rows.append(deepcopy(rows[0]))),
    ],
)
def test_v4_denominator_rows_are_exact_and_duplicate_free(collection, mutate):
    item = synthetic_item()
    inventory = extract_commitments(GOOD)
    result = judgment_v4(item, GOOD, inventory)
    mutate(result[collection])
    with pytest.raises(ValueError, match="exactly match|duplicate"):
        score_judgment_v4(item, GOOD, inventory, result)


def test_captured_v3_reply_remains_rejected_without_case_normalization():
    parent = _real_recovery_parent()
    if not parent.exists():
        pytest.skip("captured live parent is not available")
    cache_path = next((parent / "cache" / "judging").glob("*.json"))
    record = json.loads(cache_path.read_text(encoding="utf-8"))
    value = record["value"]
    artifact = parent / "artifacts" / f"{value['candidate_sha256']}.txt"
    candidate = artifact.read_text(encoding="utf-8")
    inventory = extract_commitments(candidate)
    reply = json.loads(value["raw_reply"])
    reply.update({
        "item_id": value["item_id"],
        "annotation_sha256": value["annotation_sha256"],
        "candidate_sha256": value["candidate_sha256"],
        "inventory_sha256": value["inventory_sha256"],
        "metric_version": value["metric_version"],
        "evaluator_version": value["evaluator_version"],
        "judge": value["judge"],
    })
    with pytest.raises(ValueError, match="fabricated source grounding"):
        score_judgment(_finance_item(), candidate, inventory, reply)


def test_legacy_live_recovery_path_is_blocked_after_validator_change(
        tmp_path):
    parent = _real_recovery_parent()
    if not parent.exists():
        pytest.skip("captured live parent is not available")
    item = _finance_item()
    identity = validate_parent(parent, item)["identity"]

    class FrozenFormal:
        image = identity["image"]
        mode = identity["validator_mode"]
        timeout_s = identity["validator_timeout_s"]

        @staticmethod
        def availability():
            return identity["image_identity"]

        @staticmethod
        def __call__(_candidate):
            raise AssertionError("formal evidence must be recovered")

    generation_calls = []
    judge_calls = []

    def forbidden_generator(request):
        generation_calls.append(request)
        raise AssertionError("Finance must not be regenerated")

    def v4_judge(bound_item, candidate, inventory):
        judge_calls.append(inventory["candidate_sha256"])
        return judgment_v4(bound_item, candidate, inventory)

    with pytest.raises(ValueError, match="continuation generation regime drift"):
        execute(
            (item,), out=tmp_path / "live-recovery", trials=1, revisions=3,
            generate=forbidden_generator, judge=v4_judge,
            validator=FrozenFormal(), generator_id=identity["generator"],
            judge_id="fixture-v4",
            frozen_config=_real_continuation_inputs(parent)[1],
            recover_from=parent,
        )
    assert generation_calls == []
    assert judge_calls == []
    assert not (tmp_path / "live-recovery").exists()


def test_offline_judgment_disposition_preserves_parent_and_maps_exact_error_unknown(
        tmp_path):
    parent = _real_judgment_error_parent()
    if not parent.exists():
        pytest.skip("captured React grading stop is not available")
    before = file_manifest(parent)
    out = tmp_path / "judgment-disposition"
    result = dispose_stopped_judgment(
        parent,
        out,
        _approved_items(),
        reviewed_parent_manifest_sha256=json_digest(before),
        reviewed_failed_cache_sha256=(
            "4d3b022184d333be3e006a5e23109f7595f54dd0d9245937a09906580c0f5dff"
        ),
    )
    assert result["disposition"]["decision"] == "unknown_without_retry"
    assert result["disposition"]["human_approved"] is False
    assert result["disposition"]["candidate_sha256"] == (
        "2df264e60f90cf2873ea3c6f628669fb848d9bee74aeaf27e7352be66ead2e86"
    )
    assert result["imported"] == {
        "generation_records": 45,
        "formal_records": 26,
        "judging_records": 17,
        "successful_judgments": 16,
        "disposed_judgment_errors": 1,
    }
    assert result["react_generation_checkpoint"]["rows"] == 16
    assert result["react_generation_checkpoint"]["unique_candidates"] == 10
    assert result["usage_ledgers"]["offline_disposition"]["calls"] == 0
    assert result["usage_ledgers"]["prior_continuation_generation"] == {
        "calls": 20, "input_tokens": 67848, "output_tokens": 23645,
        "known_usd": 0.0, "usd_unknown": True,
    }
    assert result["usage_ledgers"][
        "prior_continuation_successful_v4_judging"] == {
            "calls": 7, "input_tokens": 109411, "output_tokens": 31551,
            "known_usd": 0.0, "usd_unknown": True,
        }
    assert result["usage_ledgers"]["completed_disposed_v4_judgment"] == {
        "calls": 1, "input_tokens": 38240, "output_tokens": 8914,
        "known_usd": 0.0, "usd_unknown": True,
    }
    assert file_manifest(parent) == before
    for kind in ("generation", "nuscr", "judging"):
        source = parent / "cache" / kind
        target = out / "cache" / kind
        assert {
            path.name: path.read_bytes() for path in source.glob("*.json")
        } == {
            path.name: path.read_bytes() for path in target.glob("*.json")
        }
    for item_id in ("finance", "agenticpay_settlement", "react18_migration"):
        assert file_manifest(parent / "jobs" / item_id) == file_manifest(
            out / "jobs" / item_id)


@pytest.mark.parametrize(
    ("parent_sha", "failed_sha", "match"),
    [
        (None, "4d3b022184d333be3e006a5e23109f7595f54dd0d9245937a09906580c0f5dff",
         "stopped-parent manifest SHA-256"),
        ("not-a-digest", "4d3b022184d333be3e006a5e23109f7595f54dd0d9245937a09906580c0f5dff",
         "stopped-parent manifest SHA-256"),
        ("0" * 64, "4d3b022184d333be3e006a5e23109f7595f54dd0d9245937a09906580c0f5dff",
         "stopped-parent manifest mismatch"),
        ("REAL", None, "failed-cache SHA-256"),
        ("REAL", "0" * 64, "failed-cache SHA-256 mismatch"),
    ],
)
def test_offline_judgment_disposition_requires_external_parent_and_cache_pins(
        tmp_path, parent_sha, failed_sha, match):
    parent = _real_judgment_error_parent()
    if not parent.exists():
        pytest.skip("captured React grading stop is not available")
    if parent_sha == "REAL":
        parent_sha = json_digest(file_manifest(parent))
    with pytest.raises(ValueError, match=match):
        dispose_stopped_judgment(
            parent, tmp_path / "must-not-exist", _approved_items(),
            reviewed_parent_manifest_sha256=parent_sha,
            reviewed_failed_cache_sha256=failed_sha,
        )
    assert not (tmp_path / "must-not-exist").exists()


def test_offline_judgment_disposition_cli_requires_and_uses_reviewed_digests(
        tmp_path):
    parent = _real_judgment_error_parent()
    if not parent.exists():
        pytest.skip("captured React grading stop is not available")
    out = tmp_path / "cli-disposition"
    assert recovery_main([
        "--dispose-judgment-from", str(parent),
        "--reviewed-parent-manifest-sha256", json_digest(file_manifest(parent)),
        "--reviewed-failed-cache-sha256",
        "4d3b022184d333be3e006a5e23109f7595f54dd0d9245937a09906580c0f5dff",
        "--out", str(out),
        "--recovery-only",
    ]) == 0
    completion = json.loads(
        (out / "judgment_disposition_complete.json").read_text(encoding="utf-8"))
    assert completion["provider_calls"] == 0
    assert completion["docker_calls"] == 0


def _create_real_disposition(tmp_path):
    parent = _real_judgment_error_parent()
    out = tmp_path / "reviewed-disposition"
    dispose_stopped_judgment(
        parent, out, _approved_items(),
        reviewed_parent_manifest_sha256=json_digest(file_manifest(parent)),
        reviewed_failed_cache_sha256=(
            "4d3b022184d333be3e006a5e23109f7595f54dd0d9245937a09906580c0f5dff"
        ),
    )
    return out, json_digest(file_manifest(out))


def test_reviewed_disposition_continuation_guard_and_exact_copy(tmp_path):
    parent = _real_judgment_error_parent()
    if not parent.exists():
        pytest.skip("captured React grading stop is not available")
    child, reviewed_sha256 = _create_real_disposition(tmp_path)
    campaign = json.loads((parent / "campaign.json").read_text(encoding="utf-8"))
    identity = campaign["identity"]
    result = assert_judgment_disposition_continuation_compatible(
        child,
        _approved_items(),
        generator_id=identity["generator"],
        frozen_config=deepcopy(identity["frozen_config"]),
        validator_config=deepcopy(identity["generation_regime"]["validator"]),
        judge_id=identity["judge"],
        judge_transport=deepcopy(identity["frozen_config"]["judge_transport"]),
        judge_config=deepcopy(identity["frozen_config"]["judge"]),
        reviewed_manifest_sha256=reviewed_sha256,
        generation_semantics=generation_semantics_identity(),
    )
    assert result["compatible"] is True
    assert result["allowed_difference"] == (
        "one exact completed cached judge schema error maps to unknown; "
        "all authoring, formal validity, retention, metric, and evaluator behavior "
        "remain unchanged"
    )
    out = tmp_path / "continuation"
    prepare_judgment_disposition_continuation(
        child, out, _approved_items(),
        reviewed_manifest_sha256=reviewed_sha256)
    assert (out / "judgment_disposition.json").read_bytes() == (
        child / "judgment_disposition.json").read_bytes()
    assert {
        path.name: path.read_bytes()
        for path in (out / "cache" / "generation").glob("*.json")
    } == {
        path.name: path.read_bytes()
        for path in (child / "cache" / "generation").glob("*.json")
    }


def test_disposition_continuation_reuses_all_known_calls_and_reports_unknown(
        tmp_path):
    parent = _real_judgment_error_parent()
    if not parent.exists():
        pytest.skip("captured React grading stop is not available")
    child, reviewed_sha256 = _create_real_disposition(tmp_path)
    identity = json.loads(
        (parent / "campaign.json").read_text(encoding="utf-8"))["identity"]
    generated = []
    judged = []
    items = _approved_items()

    class FrozenFormal:
        image = identity["image"]
        mode = identity["validator_mode"]
        timeout_s = identity["validator_timeout_s"]

        @staticmethod
        def availability():
            return identity["image_identity"]

        @staticmethod
        def __call__(_candidate):
            return {
                "valid": True, "status": "ok", "failure_class": None,
                "validator_id": identity["validator"],
            }

    def generator(request):
        generated.append(request)
        return Response(
            text=GOOD, tokens_in=1, tokens_out=1, usd=None)

    def judge(item, candidate, inventory):
        judged.append((item.item_id, inventory["candidate_sha256"]))
        return judgment_v4(item, candidate, inventory)

    cached_identities = {
        record["key"]["candidate"]: record["key"]["judge_identity"]
        for record in (
            json.loads(path.read_text(encoding="utf-8"))
            for path in (parent / "cache" / "judging").glob("*.json")
        )
    }
    def cache_identity(item, candidate, inventory):
        if inventory["candidate_sha256"] in cached_identities:
            return cached_identities[inventory["candidate_sha256"]]
        return {
            "evaluator_version": EVALUATOR_VERSION,
            "judge_schema_version": JUDGE_SCHEMA_VERSION,
            "judge_id": identity["judge"],
            "user_prompt_sha256": digest(b"fixture"),
            "source_catalog_sha256": build_evidence_catalog(item)["catalog_sha256"],
            "annotation_sha256": json_digest(item.annotation),
            "inventory_sha256": json_digest(inventory),
            "source_sha256": digest(item.intent.encode()),
            "candidate_sha256": inventory["candidate_sha256"],
        }

    judge.cache_identity = cache_identity
    frozen = deepcopy(identity["frozen_config"])
    with pytest.raises(ValueError, match="regime/configuration drift"):
        execute(
            items, out=tmp_path / "continued", trials=1, revisions=3,
            generate=generator, judge=judge, validator=FrozenFormal(),
            generator_id=identity["generator"], judge_id=identity["judge"],
            frozen_config=frozen,
            continue_from_judgment_disposition=child,
            judgment_disposition_manifest_sha256=reviewed_sha256,
        )
    assert generated == []
    assert judged == []
    assert not (tmp_path / "continued").exists()


def test_disposition_cli_guard_passes_before_constructing_live_adapter(
        tmp_path, monkeypatch):
    parent = _real_judgment_error_parent()
    if not parent.exists():
        pytest.skip("captured React grading stop is not available")
    child, reviewed_sha256 = _create_real_disposition(tmp_path)
    from experiments.intent_loop import llm
    adapters = []
    identity = json.loads(
        (parent / "campaign.json").read_text(encoding="utf-8"))["identity"]

    class NoDockerValidator:
        def __init__(self, stage_root, image, timeout_s):
            self.image = image
            self.timeout_s = timeout_s
            self.mode = "coinductive-full"

        @staticmethod
        def availability():
            return identity["image_identity"]

    def reached_adapter(*args, **kwargs):
        adapters.append((args, kwargs))
        raise RuntimeError("reached-adapter-after-guard")

    monkeypatch.setattr(llm, "build_chat", reached_adapter)
    monkeypatch.setattr(
        "experiments.intent_loop.benchmark.roundwise.NuscrDockerValidator",
        NoDockerValidator)
    monkeypatch.setattr(
        "experiments.intent_loop.benchmark.roundwise.run_tool_preflight",
        lambda *_: {"available": True})
    monkeypatch.setattr(
        "sys.argv",
        [
            "roundwise", "--out", str(tmp_path / "live"),
            "--continue-from-judgment-disposition", str(child),
            "--judgment-disposition-manifest-sha256", reviewed_sha256,
            "--endpoint", "https://your-resource.openai.azure.com/",
            "--generator", "gpt-5.4", "--judge", "gpt-5.6-sol",
            "--max-tokens", "16384", "--image", "nuscr-coind:latest",
            "--timeout", "60", "--trials", "1", "--revisions", "3",
            "--authorized-live",
        ],
    )
    with pytest.raises(ValueError, match="regime/configuration drift"):
        roundwise_main()
    assert adapters == []


def test_disposition_cli_rejects_config_drift_before_adapter_construction(
        tmp_path, monkeypatch):
    parent = _real_judgment_error_parent()
    if not parent.exists():
        pytest.skip("captured React grading stop is not available")
    child, reviewed_sha256 = _create_real_disposition(tmp_path)
    from experiments.intent_loop import llm
    adapters = []

    def forbidden_adapter(*args, **kwargs):
        adapters.append((args, kwargs))
        raise AssertionError("adapter must not be constructed")

    monkeypatch.setattr(llm, "build_chat", forbidden_adapter)
    monkeypatch.setattr(
        "sys.argv",
        [
            "roundwise", "--out", str(tmp_path / "must-not-start"),
            "--continue-from-judgment-disposition", str(child),
            "--judgment-disposition-manifest-sha256", reviewed_sha256,
            "--endpoint", "https://your-resource.openai.azure.com/",
            "--generator", "gpt-5.4", "--judge", "gpt-5.6-sol",
            "--max-tokens", "8192", "--trials", "1", "--revisions", "3",
            "--authorized-live",
        ],
    )
    with pytest.raises(ValueError, match="regime/configuration drift"):
        roundwise_main()
    assert adapters == []
    assert not (tmp_path / "must-not-start").exists()


@pytest.mark.parametrize(
    "mutation",
    [
        "wrong_candidate", "wrong_error", "wrong_evaluator", "wrong_schema",
        "previous_success", "provider_timeout", "malformed_usage",
        "wrong_root_error",
    ],
)
def test_disposition_rejects_any_nonexact_completed_judgment_before_output(
        tmp_path, mutation):
    parent = _real_judgment_error_parent()
    if not parent.exists():
        pytest.skip("captured React grading stop is not available")
    changed = tmp_path / f"parent-{mutation}"
    shutil.copytree(parent, changed)
    failed_path = (
        changed / "cache" / "judging" /
        "01bea31f48de19892c6fabed88bf227f740129a111b7aabfaf0da42e64de4c4e.json"
    )
    failed = json.loads(failed_path.read_text(encoding="utf-8"))
    if mutation == "wrong_candidate":
        failed["value"]["candidate_sha256"] = "0" * 64
    elif mutation == "wrong_error":
        failed["value"]["error"] = "ValueError: another schema error"
    elif mutation == "wrong_evaluator":
        failed["value"]["evaluator_version"] = "other"
    elif mutation == "wrong_schema":
        failed["value"]["judge_schema_version"] = "other"
    elif mutation == "provider_timeout":
        failed["status"] = "pending"
    elif mutation == "malformed_usage":
        failed["value"]["usage"]["tokens_in"] = None
    elif mutation == "previous_success":
        successful_path = next(
            path for path in (changed / "cache" / "judging").glob("*.json")
            if path != failed_path
        )
        successful = json.loads(successful_path.read_text(encoding="utf-8"))
        successful["value"]["candidate_sha256"] = failed["value"][
            "candidate_sha256"]
        successful_path.write_text(
            json.dumps(successful, indent=2) + "\n", encoding="utf-8")
    elif mutation == "wrong_root_error":
        stop_path = changed / "grading_or_infrastructure_stop.json"
        stop = json.loads(stop_path.read_text(encoding="utf-8"))
        stop["error"] = "RuntimeError: another failure"
        stop_path.write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
    failed_path.write_text(
        json.dumps(failed, indent=2) + "\n", encoding="utf-8")
    out = tmp_path / "must-not-exist"
    with pytest.raises(ValueError):
        dispose_stopped_judgment(
            changed, out, _approved_items(),
            reviewed_parent_manifest_sha256=json_digest(file_manifest(changed)),
            reviewed_failed_cache_sha256=digest(failed_path.read_bytes()),
        )
    assert not out.exists()


def test_reviewed_disposition_manifest_covers_formal_and_metadata_bytes(tmp_path):
    parent = _real_judgment_error_parent()
    if not parent.exists():
        pytest.skip("captured React grading stop is not available")
    child, reviewed_sha256 = _create_real_disposition(tmp_path)
    formal_path = next((child / "cache" / "nuscr").glob("*.json"))
    formal = json.loads(formal_path.read_text(encoding="utf-8"))
    formal["value"]["status"] = "ok"
    formal_path.write_text(json.dumps(formal, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="manifest mismatch"):
        validate_judgment_disposition_child(
            child, _approved_items(),
            reviewed_manifest_sha256=reviewed_sha256)


def test_self_rehashed_disposition_metadata_cannot_change_frozen_regime(tmp_path):
    parent = _real_judgment_error_parent()
    if not parent.exists():
        pytest.skip("captured React grading stop is not available")
    child, _ = _create_real_disposition(tmp_path)
    record_path = child / "judgment_disposition.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["continuation_identity"]["metric_version"] = "changed"
    record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    completion_path = child / "judgment_disposition_complete.json"
    completion = json.loads(completion_path.read_text(encoding="utf-8"))
    completion["sha256"] = digest(record_path.read_bytes())
    completion_path.write_text(
        json.dumps(completion, indent=2) + "\n", encoding="utf-8")
    new_manifest = json_digest(file_manifest(child))
    identity = json.loads(
        (parent / "campaign.json").read_text(encoding="utf-8"))["identity"]
    with pytest.raises(ValueError, match="regime/configuration drift"):
        assert_judgment_disposition_continuation_compatible(
            child, _approved_items(),
            generator_id=identity["generator"],
            frozen_config=deepcopy(identity["frozen_config"]),
            validator_config=deepcopy(identity["generation_regime"]["validator"]),
            judge_id=identity["judge"],
            judge_transport=deepcopy(identity["frozen_config"]["judge_transport"]),
            judge_config=deepcopy(identity["frozen_config"]["judge"]),
            reviewed_manifest_sha256=new_manifest,
            generation_semantics=generation_semantics_identity(),
        )


def test_disposition_decision_cannot_be_self_rehashed_into_general_waiver(tmp_path):
    parent = _real_judgment_error_parent()
    if not parent.exists():
        pytest.skip("captured React grading stop is not available")
    child, _ = _create_real_disposition(tmp_path)
    record_path = child / "judgment_disposition.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["disposition"]["decision"] = "waive_all_errors"
    record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    completion_path = child / "judgment_disposition_complete.json"
    completion = json.loads(completion_path.read_text(encoding="utf-8"))
    completion["sha256"] = digest(record_path.read_bytes())
    completion_path.write_text(
        json.dumps(completion, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="malformed or unauthorized"):
        validate_judgment_disposition_child(
            child, _approved_items(),
            reviewed_manifest_sha256=json_digest(file_manifest(child)))


@pytest.mark.parametrize(
    "mutation",
    ["generator", "judge_prompt", "validator", "retention", "judge_id"],
)
def test_reviewed_disposition_rejects_current_regime_drift_before_copy(
        tmp_path, mutation):
    parent = _real_judgment_error_parent()
    if not parent.exists():
        pytest.skip("captured React grading stop is not available")
    child, reviewed_sha256 = _create_real_disposition(tmp_path)
    identity = json.loads(
        (parent / "campaign.json").read_text(encoding="utf-8"))["identity"]
    state = {
        "generator": identity["generator"],
        "frozen": deepcopy(identity["frozen_config"]),
        "validator": deepcopy(identity["generation_regime"]["validator"]),
        "judge_id": identity["judge"],
        "judge_config": deepcopy(identity["frozen_config"]["judge"]),
        "semantics": generation_semantics_identity(),
    }
    if mutation == "generator":
        state["frozen"]["generator_transport"]["max_tokens"] = 8192
    elif mutation == "judge_prompt":
        state["judge_config"]["system_prompt"] = "changed"
    elif mutation == "validator":
        state["validator"]["timeout_s"] = 61.0
    elif mutation == "retention":
        state["semantics"]["proposal_retention_sha256"] = "0" * 64
    elif mutation == "judge_id":
        state["judge_id"] = "other"
    with pytest.raises(ValueError, match="regime/configuration drift"):
        assert_judgment_disposition_continuation_compatible(
            child, _approved_items(),
            generator_id=state["generator"],
            frozen_config=state["frozen"],
            validator_config=state["validator"],
            judge_id=state["judge_id"],
            judge_transport=state["frozen"]["judge_transport"],
            judge_config=state["judge_config"],
            reviewed_manifest_sha256=reviewed_sha256,
            generation_semantics=state["semantics"],
        )


def test_future_different_judge_error_still_stops_and_preserves_disposed_unknown(
        tmp_path):
    parent = _real_judgment_error_parent()
    if not parent.exists():
        pytest.skip("captured React grading stop is not available")
    child, reviewed_sha256 = _create_real_disposition(tmp_path)
    identity = json.loads(
        (parent / "campaign.json").read_text(encoding="utf-8"))["identity"]
    items = _approved_items()
    cached_identities = {
        record["key"]["candidate"]: record["key"]["judge_identity"]
        for record in (
            json.loads(path.read_text(encoding="utf-8"))
            for path in (parent / "cache" / "judging").glob("*.json")
        )
    }

    class FrozenFormal:
        image = identity["image"]
        mode = identity["validator_mode"]
        timeout_s = identity["validator_timeout_s"]

        @staticmethod
        def availability():
            return identity["image_identity"]

    def judge(item, candidate, inventory):
        return {"error": "different future evaluator failure"}

    judge.cache_identity = lambda item, candidate, inventory: (
        cached_identities.get(inventory["candidate_sha256"], {
            "evaluator_version": EVALUATOR_VERSION,
            "judge_schema_version": JUDGE_SCHEMA_VERSION,
            "judge_id": identity["judge"],
            "candidate_sha256": inventory["candidate_sha256"],
        })
    )
    out = tmp_path / "stopped"
    with pytest.raises(ValueError, match="regime/configuration drift"):
        execute(
            items, out=out, trials=1, revisions=3,
            generate=lambda _request: pytest.fail("SDLC must not start"),
            judge=judge, validator=FrozenFormal(),
            generator_id=identity["generator"], judge_id=identity["judge"],
            frozen_config=deepcopy(identity["frozen_config"]),
            continue_from_judgment_disposition=child,
            judgment_disposition_manifest_sha256=reviewed_sha256,
        )
    assert not out.exists()
