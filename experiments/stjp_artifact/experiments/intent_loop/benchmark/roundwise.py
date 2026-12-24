"""Opt-in four-case, four-arm, per-round semantic-F1 benchmark.

No model call is made unless ``--authorized-live`` is supplied. Every live run
preflights the frozen Docker nuScr image first. Defaults are exactly the four
approved cases, 20 independent starts, and three revision opportunities.
"""
from __future__ import annotations

import argparse
import ast
from dataclasses import asdict
from datetime import datetime, timezone
import html
import inspect
import json
import math
import os
from pathlib import Path
import statistics
import textwrap
from typing import Callable

from experiments.intent_loop.benchmark.campaign import (
    DiskMemo, read_json, source_hashes, write_json,
)
from experiments.intent_loop.benchmark.dataset import Item, digest, json_digest, load_dataset
from experiments.intent_loop.benchmark.nuscr_validation import (
    DEFAULT_IMAGE, NUSCR_VALIDATOR_ID, NuscrDockerValidator,
)
from experiments.intent_loop.benchmark.roundwise_metric import (
    INVENTORY_VERSION, METRIC_VERSION, InventoryError, extract_commitments,
    score_judgment, score_judgment_v4,
)
from experiments.intent_loop.benchmark.runner import (
    CONDITIONS, FAITHFULNESS_FEEDBACK, GENERIC_FEEDBACK, Request, Response,
)
from experiments.seam_bench.t0.artifact_validation import validate_refinement_sidecar
from experiments.seam_bench.t0.drafter import split_guard_sidecar

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ANNOTATIONS = Path(__file__).with_name("annotations.json")
DEFAULT_CASES = (
    "finance",
    "agenticpay_settlement",
    "react18_migration",
    "sdlc_release_gate_concurrent_withhold_v3",
)
ROUNDWISE_VERSION = "roundwise-four-case-v4"
STOP_FILE = "STOP_AFTER_TRIAL"
FORMAL_CIRCUIT_BREAKERS = frozenset({"infrastructure", "tool_error", "unsupported"})
KNOWN_UNSUPPORTED_REPAIR_POLICY_VERSION = "roundwise-known-unsupported-repair-v1"
KNOWN_UNSUPPORTED_REPAIR_POLICY_ID = (
    "sdlc-non-tail-recursion-fixed-repair-budget-v1")
KNOWN_UNSUPPORTED_REPAIR_ITEM = "sdlc_release_gate_concurrent_withhold_v3"
KNOWN_UNSUPPORTED_REPAIR_CANDIDATE_SHA256 = (
    "5e74b9280adcc712c4434985699007a8390680dc248cad2dc85c69479004f2ae")
KNOWN_UNSUPPORTED_REPAIR_STDERR = (
    "check: I'm sorry, it is unfortunate Non tail-recursive protocol is not\n"
    "       implemented (raised at lib/mpst/gtype.ml: line 297)\n")
KNOWN_UNSUPPORTED_REPAIR_FORMAL_RECORD = (
    "cache/nuscr/"
    "0be465ea6e27d8087cce0958d9bef791d9d26b11693d124ca21458b4a7537979.json")
KNOWN_UNSUPPORTED_REPAIR_FORMAL_SHA256 = (
    "fef262a0692f845a3d6ea68f200daf3ae2365fcb632a5833cd09a0cb49004478")
KNOWN_UNSUPPORTED_FEATURE_POLICY_VERSION = (
    "roundwise-known-unsupported-feature-disposition-v1")
KNOWN_UNSUPPORTED_FEATURE_POLICY_ID = (
    "sdlc-non-tail-recursion-calibration-feature-disposition-v1")
KNOWN_UNSUPPORTED_FEATURE_ID = "nuscr-non-tail-recursion-not-implemented-v1"
KNOWN_UNSUPPORTED_FEATURE_SCOPE = (
    "approved4-single-trial-three-revision-calibration-v1")
KNOWN_UNSUPPORTED_FEATURE_STAGE_ROUNDS = (
    ("shared", "draft", 0),
    *(("compiler_repair", "compiler_repair", round_no)
      for round_no in range(1, 4)),
    *(("faithfulness_repair", "faithfulness_repair", round_no)
      for round_no in range(1, 4)),
    *(("generic_revision", "generic_revision", round_no)
      for round_no in range(1, 4)),
)

_POSITIVE_CONTROL = """module v1;
data <java> "java.lang.String" from "rt.jar" as String;
global protocol Positive(role A, role B) {
  Ping(String) from A to B;
  Pong(String) from B to A;
}
"""
_NEGATIVE_CONTROL = """module v1;
data <java> "java.lang.String" from "rt.jar" as String;
global protocol Invalid(role A, role B) {
  choice at A { Duplicate(String) from A to B; }
  or { Duplicate(String) from A to B; }
}
"""
_SUPPORTED_CORE_CONTROL = """module v1;
data <java> "java.lang.String" from "rt.jar" as String;
data <java> "java.lang.Boolean" from "rt.jar" as Bool;
global protocol SupportedCore(role Authority, role Worker, role Sink) {
  Authorization(Bool) from Authority to Worker;
  Act(String) from Worker to Sink;
  rec LOOP {
    choice at Sink {
      Again(String) from Sink to Worker;
      Looping(String) from Worker to Authority;
      continue LOOP;
    } or {
      Done(String) from Sink to Worker;
      Completion(String) from Worker to Authority;
    }
  }
}
=== REFN ===
[Authority -> Worker : Authorization]
type: bool
require: x is True
[Worker -> Sink : Act]
type: str
require: len(x) > 0
"""
_COMMON_RECEIVER_UNORDERED_CONTROL = """module v1;
data <java> "java.lang.String" from "rt.jar" as String;
global protocol UnorderedFanIn(role Left, role Right, role Gate) {
  par { LeftEvidence(String) from Left to Gate; }
  and { RightEvidence(String) from Right to Gate; }
}
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def run_tool_preflight(validator: NuscrDockerValidator, evidence: Path) -> dict:
    """Run reproducible positive and genuine-invalid controls before paid calls."""
    availability = validator.availability()
    result = {
        "schema_version": 1, "validator": NUSCR_VALIDATOR_ID,
        "image": validator.image, "image_identity": availability,
        "mode": validator.mode, "timeout_s": validator.timeout_s,
        "started": now(), "positive": None, "negative": None,
    }
    if not availability.get("available"):
        result.update(status="infrastructure_error", finished=now())
        write_json(evidence, result)
        raise RuntimeError("nuScr preflight infrastructure failure")
    result["positive"] = validator(_POSITIVE_CONTROL)
    result["negative"] = validator(_NEGATIVE_CONTROL)
    result["supported_core"] = validator(_SUPPORTED_CORE_CONTROL)
    core_protocol, core_sidecar = split_guard_sidecar(_SUPPORTED_CORE_CONTROL)
    core_refinement_ok, core_refinement_diagnostic = validate_refinement_sidecar(
        core_protocol, core_sidecar, required=True)
    result["supported_core_refinement"] = {
        "valid": core_refinement_ok,
        "diagnostic": core_refinement_diagnostic,
    }
    result["common_receiver_unordered_fan_in_capability"] = {
        "result": validator(_COMMON_RECEIVER_UNORDERED_CONTROL),
        "interpretation": (
            "Known active-toolchain limitation: common-receiver unordered fan-in "
            "using par is not demonstrated in the accepted nuScr fragment. This "
            "is not a claim of universal impossibility."),
        "campaign_gate": False,
        "scoring_policy": (
            "Keep all four approved cases and all concurrency obligations in "
            "their original denominators; a chosen sequence does not satisfy "
            "explicit arbitrary-order behavior."),
    }
    result["finished"] = now()
    result["status"] = (
        "pass" if result["positive"]["status"] == "ok"
        and result["negative"].get("failure_class") == "semantic_invalid"
        and result["supported_core"]["status"] == "ok"
        and core_refinement_ok
        and result["common_receiver_unordered_fan_in_capability"]["result"].get(
            "failure_class") == "unsupported"
        else "fail"
    )
    write_json(evidence, result)
    if result["status"] != "pass":
        raise RuntimeError(f"nuScr controls failed; see {evidence}")
    return result


def _artifact(out: Path, candidate: str) -> dict:
    sha = digest(candidate.encode())
    path = out / "artifacts" / f"{sha}.txt"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(candidate, encoding="utf-8")
    elif path.read_text(encoding="utf-8") != candidate:
        raise ValueError("artifact hash collision")
    return {"candidate_sha256": sha, "artifact": str(path.relative_to(out))}


def _formal(candidate: str, nuscr: dict) -> dict:
    """Combine a completed deterministic nuScr record with sidecar validation."""
    protocol, sidecar = split_guard_sidecar(candidate)
    refinement_ok, refinement_diagnostic = validate_refinement_sidecar(
        protocol, sidecar, required=False)
    result = {
        "nuscr": nuscr,
        "refinement": {
            "present": sidecar is not None,
            "valid": refinement_ok,
            "diagnostic": refinement_diagnostic,
            "scope": "supplied-sidecar validation; absence is not inferred as success",
        },
        "valid": nuscr.get("status") == "ok" and refinement_ok,
    }
    return result


def _accept_formal_proposal(retained_formal: dict | None,
                            proposal_formal: dict) -> bool:
    """Reject only a formally invalid proposal that regresses a valid retain."""
    return not (
        retained_formal
        and retained_formal["valid"]
        and not proposal_formal["valid"]
    )


def known_unsupported_feature_policy() -> dict:
    """Return the exact calibration-only feature disposition."""
    return {
        "policy_version": KNOWN_UNSUPPORTED_FEATURE_POLICY_VERSION,
        "decision_id": KNOWN_UNSUPPORTED_FEATURE_POLICY_ID,
        "campaign_scope": KNOWN_UNSUPPORTED_FEATURE_SCOPE,
        "item_id": KNOWN_UNSUPPORTED_REPAIR_ITEM,
        "trial": 1,
        "validator_id": NUSCR_VALIDATOR_ID,
        "feature_id": KNOWN_UNSUPPORTED_FEATURE_ID,
        "returncode": 124,
        "timed_out": False,
        "stdout": "",
        "stderr": KNOWN_UNSUPPORTED_REPAIR_STDERR,
        "failure_class_preserved": "unsupported",
        "formal_valid_preserved": False,
        "repair_budget": 3,
        "eligible_stage_rounds": [
            list(row) for row in KNOWN_UNSUPPORTED_FEATURE_STAGE_ROUNDS],
        "selected_by": "agent-after-user-unavailable",
        "human_approved": False,
    }


def is_known_unsupported_repair_eligible(
        item_id: str, trial: int, candidate_sha256: str,
        formal: dict | None, policy: dict | None, *,
        arm: str | None = None, stage: str | None = None,
        round_no: int | None = None) -> bool:
    """Match a reviewed target-fragment policy without granting validity."""
    if not isinstance(policy, dict) or not isinstance(formal, dict):
        return False
    nuscr = formal.get("nuscr")
    check = nuscr.get("check") if isinstance(nuscr, dict) else None
    if not isinstance(check, dict):
        return False
    if policy.get("policy_version") == KNOWN_UNSUPPORTED_FEATURE_POLICY_VERSION:
        diagnostics = nuscr.get("diagnostics")
        return (
            policy == known_unsupported_feature_policy()
            and (arm, stage, round_no)
            in KNOWN_UNSUPPORTED_FEATURE_STAGE_ROUNDS
            and item_id == KNOWN_UNSUPPORTED_REPAIR_ITEM
            and trial == 1
            and isinstance(candidate_sha256, str)
            and len(candidate_sha256) == 64
            and formal.get("valid") is False
            and nuscr.get("validator_id") == NUSCR_VALIDATOR_ID
            and nuscr.get("candidate_sha256") == candidate_sha256
            and nuscr.get("status") == "check_failed"
            and nuscr.get("failure_class") == "unsupported"
            and check.get("returncode") == 124
            and check.get("timed_out") is False
            and check.get("stdout") == ""
            and check.get("stderr") == KNOWN_UNSUPPORTED_REPAIR_STDERR
            and isinstance(diagnostics, dict)
            and diagnostics.get("compiler_error_class")
            == "unsupported_nuscr_feature"
            and diagnostics.get("raw_stdout") == ""
            and diagnostics.get("raw_stderr")
            == KNOWN_UNSUPPORTED_REPAIR_STDERR
        )
    expected = {
        "policy_version": KNOWN_UNSUPPORTED_REPAIR_POLICY_VERSION,
        "decision_id": KNOWN_UNSUPPORTED_REPAIR_POLICY_ID,
        "item_id": item_id,
        "trial": trial,
        "candidate_sha256": candidate_sha256,
        "validator_id": nuscr.get("validator_id"),
        "returncode": check.get("returncode"),
        "timed_out": check.get("timed_out"),
        "stdout": check.get("stdout"),
        "stderr": check.get("stderr"),
        "formal_record": KNOWN_UNSUPPORTED_REPAIR_FORMAL_RECORD,
        "formal_record_sha256": KNOWN_UNSUPPORTED_REPAIR_FORMAL_SHA256,
        "failure_class_preserved": "unsupported",
        "formal_valid_preserved": False,
        "repair_budget": 3,
        "human_approved": False,
    }
    return (
        all(policy.get(key) == value for key, value in expected.items())
        and item_id == KNOWN_UNSUPPORTED_REPAIR_ITEM
        and trial == 1
        and candidate_sha256
        == KNOWN_UNSUPPORTED_REPAIR_CANDIDATE_SHA256
        and check.get("stderr") == KNOWN_UNSUPPORTED_REPAIR_STDERR
        and formal.get("valid") is False
        and nuscr.get("candidate_sha256") == candidate_sha256
        and nuscr.get("status") == "check_failed"
        and nuscr.get("failure_class") == "unsupported"
        and check.get("timed_out") is False
        and check.get("returncode") == 124
    )


def _ast_sha256(function: Callable) -> str:
    source = textwrap.dedent(inspect.getsource(function))
    tree = ast.parse(source)
    return digest(ast.dump(tree, include_attributes=False).encode("utf-8"))


def generation_semantics_identity() -> dict:
    """Fingerprint request orchestration separately from proposal retention."""
    request_functions = {
        function.__name__: _ast_sha256(function)
        for function in (_response_call, _compiler_feedback, _generate_trial)
    }
    return {
        "schema_version": 1,
        "request_construction_version":
            "roundwise-request-orchestration-v1",
        "request_construction_sha256": json_digest(request_functions),
        "request_function_sha256": request_functions,
        "proposal_retention_version":
            "formal-validity-regression-only-v1",
        "proposal_retention_sha256": _ast_sha256(_accept_formal_proposal),
        "proposal_retention_rule": (
            "reject iff retained candidate is formally valid and proposal is "
            "formally invalid; semantic judgments never select candidates"
        ),
    }


def generation_regime_identity(generator_id: str, frozen_config: dict,
                               validator_config: dict) -> dict:
    """Record an auditable generation fingerprint in every future manifest."""
    generation_fields = (
        "method", "method_version", "generator_transport",
        "generation_prompts", "generation_prompt_identity",
        "generation_prompt_sha256", "paid_call_authorized",
    )
    generation_config = {
        key: frozen_config[key] for key in generation_fields
        if key in frozen_config
    }
    return {
        "schema_version": 1,
        "generator_id": generator_id,
        "generation_config_fields": list(generation_config),
        "generation_config_sha256": json_digest(generation_config),
        "semantics": generation_semantics_identity(),
        "validator": validator_config,
    }


def _compiler_feedback(formal: dict | None) -> str:
    """Render unchanged tool output plus source-addressable technical context."""
    if not formal:
        return "No valid current candidate"
    nuscr = formal["nuscr"]
    diagnostic = nuscr.get("diagnostics") or {}
    lines = [
        "=== NUSCR TECHNICAL DIAGNOSTICS (SHARED ACROSS CONTROLS) ===",
        "Raw stderr (unchanged):",
        diagnostic.get("raw_stderr", nuscr.get("check", {}).get("stderr", "")),
        "Raw stdout (unchanged):",
        diagnostic.get("raw_stdout", nuscr.get("check", {}).get("stdout", "")),
    ]
    for location in diagnostic.get("locations", []):
        translated = location["translated"]
        source = location.get("source")
        lines.append(
            "Translated nuScr location "
            f"{translated['line_start']}:{translated['column_start']}-"
            f"{translated['line_end']}:{translated['column_end']}: "
            f"{translated.get('excerpt')!r}")
        if source:
            lines.append(
                "Original candidate source location "
                f"{source['line_start']}:{source['column_start']}-"
                f"{source['line_end']}:{source['column_end']}: "
                f"{source.get('excerpt')!r}; confidence="
                f"{location['confidence']}; ambiguity="
                f"{location.get('ambiguity') or 'none'}")
        else:
            lines.append(
                "Original candidate source location unavailable; confidence="
                f"{location['confidence']}; ambiguity={location.get('ambiguity')}")
    if diagnostic:
        lines.extend([
            f"Compiler error class: {diagnostic.get('compiler_error_class')}",
            "Case-neutral rule: "
            f"{diagnostic.get('case_neutral_rule_explanation')}",
        ])
    lines.extend([
        "Refinement validation:",
        formal["refinement"].get("diagnostic", ""),
        "These diagnostics are technical evidence, not hidden semantic feedback.",
    ])
    return "\n".join(lines)


def _response_call(memo: DiskMemo, generate, key: dict, request: Request,
                   events: list[dict]) -> Response:
    key = {**key, "request": asdict(request)}
    value = memo.call("generation", key, lambda: asdict(generate(request)))
    response = Response(**value)
    events.append({"kind": "generation", "key": key, "request": asdict(request),
                   "response": value})
    return response


def _usage(events: list[dict]) -> dict:
    result = {"calls": len(events)}
    for field in ("tokens_in", "tokens_out", "usd"):
        values = [event["response"].get(field) for event in events]
        result[field] = sum(value for value in values if value is not None)
        result[f"{field}_unknown_calls"] = sum(value is None for value in values)
    return result


def _combine_usage(usages: list[dict]) -> dict:
    result = {"calls": sum(row["calls"] for row in usages)}
    for field in ("tokens_in", "tokens_out", "usd"):
        result[field] = sum(row[field] for row in usages)
        result[f"{field}_unknown_calls"] = sum(
            row[f"{field}_unknown_calls"] for row in usages)
    return result


def _disposed_unknown_evaluation(
        item: Item, candidate: str, inventory: dict, judgment: dict,
        key: dict, memo: DiskMemo, dispositions: dict | None) -> dict | None:
    if not dispositions:
        return None
    disposition = dispositions.get(digest(candidate.encode()))
    if not disposition:
        return None
    cache_path = (
        memo.root / "judging" / Path(disposition["cache_record"]).name)
    if (disposition.get("item_id") != item.item_id
            or disposition.get("candidate_sha256") != digest(candidate.encode())
            or disposition.get("decision") != "unknown_without_retry"
            or disposition.get("human_approved") is not False
            or disposition.get("error") != judgment.get("error")
            or disposition.get("cache_key_sha256") != json_digest(key)
            or not cache_path.is_file()
            or disposition.get("cache_record_sha256")
            != digest(cache_path.read_bytes())):
        raise RuntimeError("Independent grading disposition provenance mismatch")
    protocol_requirements = [
        row for row in item.annotation["requirements"]
        if row["scope"] == "protocol"
    ]
    score = {
        "metric_version": METRIC_VERSION,
        "evaluator_version": judgment.get("evaluator_version"),
        "candidate_sha256": digest(candidate.encode()),
        "inventory_sha256": json_digest(inventory),
        "recall": None,
        "precision": None,
        "semantic_f1": None,
        "score_complete": False,
        "recall_denominator": len(protocol_requirements),
        "precision_denominator": len(inventory["units"]),
        "recall_unknown": len(protocol_requirements),
        "precision_unknown": len(inventory["units"]),
        "evaluation_error": judgment["error"],
    }
    error_mask = {
        "disposition_id": disposition["disposition_id"],
        "item_id": item.item_id,
        "candidate_sha256": disposition["candidate_sha256"],
        "masked_components": ["semantic_f1", "recall", "precision"],
        "reason": judgment["error"],
        "cache_record": disposition["cache_record"],
        "cache_record_sha256": disposition["cache_record_sha256"],
        "decision": "unknown_without_retry",
        "human_approved": False,
    }
    return {
        "inventory": inventory,
        "inventory_status": "valid",
        "judgment": judgment,
        "score": score,
        "semantic_f1": None,
        "score_complete": False,
        "candidate_sha256": digest(candidate.encode()),
        "evaluation_error_mask": error_mask,
        "disposition_provenance": disposition,
    }


def _evaluate(item: Item, candidate: str, judge, memo: DiskMemo,
              dispositions: dict | None = None) -> dict:
    try:
        inventory = extract_commitments(candidate)
    except InventoryError as exc:
        return {
            "metric_version": METRIC_VERSION, "score_complete": False,
            "semantic_f1": None, "inventory_error": str(exc),
            "inventory_status": "unknown",
            "candidate_sha256": digest(candidate.encode()),
        }
    cache_identity = getattr(judge, "cache_identity", None)
    judge_cache_identity = (
        cache_identity(item, candidate, inventory)
        if callable(cache_identity)
        else {
            "evaluator_version": "legacy-or-test-callable",
            "judge_id": f"{getattr(judge, '__module__', '')}."
                        f"{getattr(judge, '__qualname__', type(judge).__name__)}",
        }
    )
    key = {
        "regime": ROUNDWISE_VERSION, "metric": METRIC_VERSION,
        "item": item.item_id, "annotation": json_digest(item.annotation),
        "candidate": digest(candidate.encode()),
        "inventory": json_digest(inventory),
        "source": digest(item.intent.encode()),
        "judge_identity": judge_cache_identity,
    }
    judgment = memo.call("judging", key, lambda: judge(item, candidate, inventory))
    if judgment.get("error"):
        disposed = _disposed_unknown_evaluation(
            item, candidate, inventory, judgment, key, memo, dispositions)
        if disposed is not None:
            return disposed
        raise RuntimeError(
            f"Independent grading error circuit breaker: {judgment['error']}")
    try:
        score = judgment.get("validated_score")
        if score is None:
            score = (
                score_judgment_v4(item, candidate, inventory, judgment)
                if judgment.get("evaluator_version", "").endswith("judge-v4")
                else score_judgment(item, candidate, inventory, judgment)
            )
    except (ValueError, TypeError, KeyError) as exc:
        raise RuntimeError(
            f"Independent grading error circuit breaker: {exc}") from exc
    return {"inventory": inventory, "judgment": judgment, "score": score,
            "semantic_f1": score["semantic_f1"],
            "score_complete": score["score_complete"],
            "candidate_sha256": score["candidate_sha256"]}


def _generate_trial(item: Item, trial: int, revisions: int, out: Path,
                    memo: DiskMemo, generate, validator,
                    known_unsupported_repair_policy: dict | None = None) -> dict:
    events: list[dict] = []
    trajectories: dict[str, list[dict]] = {}
    candidates: dict[str, str] = {}
    job = out / "jobs" / item.item_id / f"{trial:03}"

    def generation_hard_stop(stage: str, error: str) -> None:
        evidence = {
            "schema_version": 1, "status": "incomplete_generation",
            "item_id": item.item_id, "trial": trial, "stage": stage,
            "error": error, "events": events, "generation_usage": _usage(events),
            "retry_policy": "cached response is final; never reroll silently",
        }
        write_json(
            out / "jobs" / item.item_id / f"{trial:03}" /
            "incomplete_generation.json",
            evidence,
        )
        raise RuntimeError(
            f"generation provider/transport failure at {stage}: {error}")

    shared = _response_call(
        memo, generate,
        {"regime": ROUNDWISE_VERSION, "item": item.item_id, "trial": trial,
         "arm": "shared", "round": 0, "stage": "draft"},
        Request(item.intent, "draft", 0), events,
    )
    shared_usage = _usage(events)
    if shared.error:
        generation_hard_stop("draft", shared.error)
    candidate = shared.text
    formal_cache: dict[str, dict] = {}

    def formal(text: str) -> dict:
        sha = digest(text.encode())
        if sha not in formal_cache:
            nuscr = memo.call(
                "nuscr", {"regime": ROUNDWISE_VERSION, "candidate": sha,
                          "validator": NUSCR_VALIDATOR_ID,
                          "image": validator.image,
                          "image_identity": validator.availability(),
                          "mode": validator.mode,
                          "timeout_s": validator.timeout_s},
                lambda: validator(text))
            formal_cache[sha] = _formal(text, nuscr)
        return formal_cache[sha]

    def flat_partial_rows() -> list[dict]:
        return [
            {
                "item_id": item.item_id, "family": item.family, "trial": trial,
                "condition": arm, **row,
                "proposal_evaluation": None, "retained_evaluation": None,
            }
            for arm, arm_rows in trajectories.items() for row in arm_rows
        ]

    def formal_hard_stop(*, arm: str, round_no: int, stage: str,
                         proposal: str, proposal_formal: dict,
                         prior_retained: str | None,
                         retained_formal: dict | None,
                         calls_before: int) -> None:
        failure_class = proposal_formal["nuscr"].get("failure_class")
        status = proposal_formal["nuscr"].get("status")
        evidence = {
            "schema_version": 2,
            "status": "incomplete_formal_circuit_breaker",
            "item_id": item.item_id,
            "trial": trial,
            "arm": arm,
            "stage": stage,
            "stopped_round": round_no,
            "stop_reason": {
                "failure_class": failure_class,
                "validator_status": status,
                "action": "stop_campaign_without_semantic_scoring_or_reroll",
            },
            "proposal": _artifact(out, proposal),
            "proposal_formal": proposal_formal,
            "prior_retained": (
                _artifact(out, prior_retained) if prior_retained else None),
            "prior_retained_formal": retained_formal,
            "stopped_round_generation_usage": _usage(events[calls_before:]),
            "generation_usage_to_stop": _usage(events),
            "physical_adapter_usage_to_stop": memo.usage(),
            "events": events,
            "trajectories": trajectories,
            "partial_rows": flat_partial_rows(),
            "mask": {
                "acceptance": "not_applicable_formal_circuit_breaker",
                "proposal_semantic_evaluation": "not_run_generation_incomplete",
                "retained_semantic_evaluation": "not_run_generation_incomplete",
                "independent_judge_feedback_to_authoring": False,
            },
            "retry_policy": (
                "deterministic validator result is complete in cache; resume "
                "reuses it and never rerolls generation"),
        }
        write_json(job / "incomplete_trial.json", evidence)
        raise RuntimeError(
            f"nuScr {failure_class} circuit breaker: {status}")

    initial_formal = formal(candidate) if candidate else None
    initial_known_unsupported = bool(
        initial_formal and is_known_unsupported_repair_eligible(
            item.item_id, trial, digest(candidate.encode()),
            initial_formal, known_unsupported_repair_policy,
            arm="shared", stage="draft", round_no=0))
    if (initial_formal
            and initial_formal["nuscr"].get("failure_class")
            in FORMAL_CIRCUIT_BREAKERS
            and not initial_known_unsupported):
        for arm in CONDITIONS:
            trajectories[arm] = [{
                "round": 0,
                "proposal": _artifact(out, candidate),
                "retained": None,
                "proposal_formal": initial_formal,
                "retained_formal": None,
                "accepted": None,
                "acceptance_reason": "not_applicable_formal_circuit_breaker",
                "no_op_carry_forward": False,
                "generation_error": None,
                "generation_usage": _usage([]),
                "shared_initial_generation_usage": shared_usage,
                "formal_circuit_breaker_mask": True,
            }]
        formal_hard_stop(
            arm="shared", round_no=0, stage="draft", proposal=candidate,
            proposal_formal=initial_formal, prior_retained=None,
            retained_formal=None, calls_before=0)

    for arm in CONDITIONS:
        retained, retained_formal = candidate, initial_formal
        halted_error = None
        rows = []
        if retained:
            candidates[digest(retained.encode())] = retained
        rows.append({
            "round": 0, "proposal": _artifact(out, retained) if retained else None,
            "retained": _artifact(out, retained) if retained else None,
            "proposal_formal": retained_formal, "retained_formal": retained_formal,
            "accepted": retained is not None, "acceptance_reason": (
                "shared_initial_known_unsupported_repair_eligible"
                if initial_known_unsupported
                else "shared_initial_draft" if retained
                else "shared_initial_failure"),
            "no_op_carry_forward": False, "generation_error": halted_error,
            "generation_usage": _usage([]),
            "shared_initial_generation_usage": shared_usage,
            "known_unsupported_repair_eligible": initial_known_unsupported,
        })
        for round_no in range(1, revisions + 1):
            prior_retained = retained
            proposal = None
            proposal_formal = None
            accepted = False
            reason = ""
            calls_before = len(events)
            if halted_error:
                reason = "prior_generation_error"
            elif arm == "one_shot":
                reason = "one_shot_fixed_after_round0"
            elif arm == "compiler_repair" and retained_formal and retained_formal["valid"]:
                reason = "compiler_already_valid"
            else:
                feedback = _compiler_feedback(retained_formal)
                if arm in {"generic_revision", "faithfulness_repair"}:
                    semantic = arm == "faithfulness_repair"
                    review_instruction = (
                        (FAITHFULNESS_FEEDBACK if semantic else GENERIC_FEEDBACK)
                        + "\n\n" + feedback)
                    review_request = Request(
                        item.intent,
                        "faithfulness_feedback" if semantic else "generic_feedback",
                        round_no, retained or "",
                        review_instruction,
                    )
                    review = _response_call(
                        memo, generate,
                        {"regime": ROUNDWISE_VERSION, "item": item.item_id,
                         "trial": trial, "arm": arm, "round": round_no,
                         "stage": review_request.stage},
                        review_request, events)
                    if review.error:
                        generation_hard_stop(review_request.stage, review.error)
                    else:
                        feedback += "\n" + review.text
                if not halted_error:
                    request = Request(item.intent, arm, round_no, retained or "", feedback)
                    revised = _response_call(
                        memo, generate,
                        {"regime": ROUNDWISE_VERSION, "item": item.item_id,
                         "trial": trial, "arm": arm, "round": round_no,
                         "stage": arm},
                        request, events)
                    if revised.error:
                        generation_hard_stop(request.stage, revised.error)
                    else:
                        proposal = revised.text
                        candidates[digest(proposal.encode())] = proposal
                        proposal_formal = formal(proposal)
                        known_unsupported = is_known_unsupported_repair_eligible(
                            item.item_id, trial, digest(proposal.encode()),
                            proposal_formal, known_unsupported_repair_policy,
                            arm=arm, stage=request.stage, round_no=round_no)
                        if (proposal_formal["nuscr"].get("failure_class")
                                in FORMAL_CIRCUIT_BREAKERS
                                and not known_unsupported):
                            stop_row = {
                                "round": round_no,
                                "proposal": _artifact(out, proposal),
                                "retained": (
                                    _artifact(out, prior_retained)
                                    if prior_retained else None),
                                "proposal_formal": proposal_formal,
                                "retained_formal": retained_formal,
                                "accepted": None,
                                "acceptance_reason":
                                    "not_applicable_formal_circuit_breaker",
                                "no_op_carry_forward":
                                    proposal == prior_retained,
                                "generation_error": None,
                                "generation_usage":
                                    _usage(events[calls_before:]),
                                "formal_circuit_breaker_mask": True,
                            }
                            rows.append(stop_row)
                            trajectories[arm] = rows
                            formal_hard_stop(
                                arm=arm, round_no=round_no,
                                stage=request.stage, proposal=proposal,
                                proposal_formal=proposal_formal,
                                prior_retained=prior_retained,
                                retained_formal=retained_formal,
                                calls_before=calls_before)
                        accepted = _accept_formal_proposal(
                            retained_formal, proposal_formal)
                        if accepted:
                            retained, retained_formal = proposal, proposal_formal
                            reason = (
                                "accepted_known_unsupported_without_semantic_oracle"
                                if known_unsupported
                                else "accepted_without_semantic_oracle")
                        else:
                            reason = "rejected_formal_validity_regression"
            no_op = proposal is None or proposal == prior_retained
            rows.append({
                "round": round_no,
                "proposal": _artifact(out, proposal) if proposal else None,
                "retained": _artifact(out, retained) if retained else None,
                "proposal_formal": proposal_formal,
                "retained_formal": retained_formal,
                "accepted": accepted, "acceptance_reason": reason,
                "no_op_carry_forward": no_op,
                "generation_error": halted_error,
                "generation_usage": _usage(events[calls_before:]),
                "known_unsupported_repair_eligible": bool(
                    proposal_formal and is_known_unsupported_repair_eligible(
                        item.item_id, trial,
                        digest(proposal.encode()) if proposal else "",
                        proposal_formal, known_unsupported_repair_policy,
                        arm=arm, stage=arm, round_no=round_no)),
            })
        trajectories[arm] = rows

    flat = []
    for arm, rows in trajectories.items():
        for row in rows:
            flat.append({
                "item_id": item.item_id, "family": item.family, "trial": trial,
                "condition": arm, **row,
            })
    return {
        "schema_version": 1, "status": "generation_complete",
        "item_id": item.item_id, "trial": trial,
        "shared_initial": _artifact(out, candidate) if candidate else None,
        "shared_initial_error": shared.error,
        "shared_initial_usage": shared_usage,
        "rows": flat, "events": events,
        "unique_candidates": len(candidates),
        "candidates": [_artifact(out, text) for text in candidates.values()],
        "oracle_boundary": "generation_complete_before_any_independent_scoring",
    }


def _trial(item: Item, trial: int, revisions: int, out: Path, memo: DiskMemo,
           generate, judge, validator, dispositions: dict | None = None,
           known_unsupported_repair_policy: dict | None = None) -> dict:
    """Load or create the pre-judge checkpoint, then grade every candidate."""
    job = out / "jobs" / item.item_id / f"{trial:03}"
    marker = job / "generation_complete.json"
    if marker.exists():
        completion = read_json(marker)
        record_path = job / completion["record"]
        if digest(record_path.read_bytes()) != completion["sha256"]:
            raise ValueError("generation-complete evidence changed")
        generation = read_json(record_path)
        if generation.get("status") != "generation_complete":
            raise ValueError("invalid generation-complete checkpoint")
    else:
        generation = _generate_trial(
            item, trial, revisions, out, memo, generate, validator,
            known_unsupported_repair_policy)
        record_path = job / "generation.json"
        write_json(record_path, generation)
        write_json(marker, {
            "record": record_path.name,
            "sha256": digest(record_path.read_bytes()),
        })

    candidates = {}
    for artifact in generation["candidates"]:
        path = out / artifact["artifact"]
        text = path.read_text(encoding="utf-8")
        sha = digest(text.encode())
        if sha != artifact["candidate_sha256"]:
            raise ValueError(f"candidate artifact changed: {path}")
        candidates[sha] = text
    evaluations = {
        sha: _evaluate(item, text, judge, memo, dispositions)
        for sha, text in candidates.items()
    }
    flat = []
    for row in generation["rows"]:
        proposal_sha = (row["proposal"] or {}).get("candidate_sha256")
        retained_sha = (row["retained"] or {}).get("candidate_sha256")
        flat.append({
            **row,
            "proposal_evaluation": evaluations.get(proposal_sha),
            "retained_evaluation": evaluations.get(retained_sha),
        })
    return {
        **{key: value for key, value in generation.items()
           if key not in {"status", "candidates", "rows"}},
        "schema_version": 1,
        "rows": flat,
    }


def _ci95(values: list[float], lower: float = 0.0,
          upper: float = 100.0) -> list[float] | None:
    if not values:
        return None
    mean = statistics.fmean(values)
    if len(values) == 1:
        return [mean, mean]
    margin = 1.96 * statistics.stdev(values) / math.sqrt(len(values))
    return [max(lower, mean - margin), min(upper, mean + margin)]


def _round_summary(selected: list[dict], planned: int) -> dict:
    score_objects = [
        row["retained_evaluation"]["score"] for row in selected
        if row.get("retained_evaluation")
        and isinstance(row["retained_evaluation"].get("score"), dict)
    ]
    complete_score_objects = [
        score for score in score_objects if score.get("score_complete") is True
    ]

    def component(name: str) -> dict:
        values = [
            score[name] for score in score_objects if score.get(name) is not None
        ]
        return {
            "mean": statistics.fmean(values) if values else None,
            "ci95_descriptive": _ci95(values),
            "known": len(values),
            "unknown": len(selected) - len(values),
        }

    semantic = component("semantic_f1")
    recall = component("recall")
    precision = component("precision")
    witness_counts = {
        verdict: 0 for verdict in ("pass", "fail", "unknown", "not_assessed")
    }
    for score in complete_score_objects:
        for witness in score.get("witnesses", []):
            verdict = witness.get("verdict")
            if verdict in witness_counts:
                witness_counts[verdict] += 1
    witness_counts["total_assessments"] = sum(witness_counts.values())
    witness_counts["candidates_unavailable"] = (
        len(selected) - len(complete_score_objects))

    faults = {}
    for field in ("contradictions", "ungrounded_additions", "overconstraints"):
        counts = [len(score.get(field, [])) for score in complete_score_objects]
        faults[field] = {
            "findings": sum(counts),
            "candidates_with_findings": sum(count > 0 for count in counts),
            "candidates_evaluated": len(complete_score_objects),
            "candidates_unavailable": len(selected) - len(complete_score_objects),
        }

    return {
        "planned": planned, "completed": len(selected),
        "pending": planned - len(selected),
        "known_scores": semantic["known"],
        "unknown_scores": semantic["unknown"],
        "retained_evaluation_error_rows": sum(
            bool((row.get("retained_evaluation") or {}).get(
                "evaluation_error_mask"))
            for row in selected),
        "proposal_evaluation_error_rows": sum(
            bool((row.get("proposal_evaluation") or {}).get(
                "evaluation_error_mask"))
            for row in selected),
        "semantic_f1_mean": semantic["mean"],
        "semantic_f1_ci95_descriptive": semantic["ci95_descriptive"],
        "recall_mean": recall["mean"],
        "recall_ci95_descriptive": recall["ci95_descriptive"],
        "recall_known": recall["known"],
        "recall_unknown": recall["unknown"],
        "precision_mean": precision["mean"],
        "precision_ci95_descriptive": precision["ci95_descriptive"],
        "precision_known": precision["known"],
        "precision_unknown": precision["unknown"],
        "witness_results": witness_counts,
        "fault_findings": faults,
        "invalid_proposals": sum(
            row.get("proposal_formal") is not None
            and not row["proposal_formal"]["valid"] for row in selected),
        "invalid_retained": sum(
            row.get("retained_formal") is not None
            and not row["retained_formal"]["valid"] for row in selected),
        "no_op_carry_forwards": sum(
            bool(row["no_op_carry_forward"]) for row in selected),
        "generation_calls": sum(
            row["generation_usage"]["calls"] for row in selected),
        "tokens_in_known": sum(
            row["generation_usage"]["tokens_in"] for row in selected),
        "tokens_in_unknown_calls": sum(
            row["generation_usage"]["tokens_in_unknown_calls"]
            for row in selected),
        "tokens_out_known": sum(
            row["generation_usage"]["tokens_out"] for row in selected),
        "tokens_out_unknown_calls": sum(
            row["generation_usage"]["tokens_out_unknown_calls"]
            for row in selected),
        "usd_known": sum(
            row["generation_usage"]["usd"] for row in selected),
        "usd_unknown_calls": sum(
            row["generation_usage"]["usd_unknown_calls"] for row in selected),
        "cost_scope": (
            "generation calls logically assigned to this arm/round; shared initial "
            "and deduplicated independent-judge physical costs are reported separately"
        ),
    }


def _equal_case_macro(cases: dict, revisions: int) -> dict:
    arms = {}
    for arm in CONDITIONS:
        rounds = {}
        paired = {}
        for round_no in range(revisions + 1):
            case_rows = [
                case["arms"][arm]["rounds"][str(round_no)]
                for case in cases.values()
            ]

            def case_component(field: str) -> dict:
                values = [row[field] for row in case_rows if row[field] is not None]
                return {
                    "mean_of_case_means": (
                        statistics.fmean(values) if values else None),
                    "ci95_across_case_means": _ci95(values),
                    "cases_known": len(values),
                    "cases_unknown": len(case_rows) - len(values),
                }

            witness = {
                key: sum(row["witness_results"][key] for row in case_rows)
                for key in (
                    "pass", "fail", "unknown", "not_assessed",
                    "total_assessments", "candidates_unavailable")
            }
            faults = {
                field: {
                    key: sum(row["fault_findings"][field][key] for row in case_rows)
                    for key in (
                        "findings", "candidates_with_findings",
                        "candidates_evaluated", "candidates_unavailable")
                }
                for field in (
                    "contradictions", "ungrounded_additions", "overconstraints")
            }
            rounds[str(round_no)] = {
                "planned_cases": len(case_rows),
                "semantic_f1": case_component("semantic_f1_mean"),
                "recall": case_component("recall_mean"),
                "precision": case_component("precision_mean"),
                "witness_results_aggregate_counts": witness,
                "fault_findings_aggregate_counts": faults,
                "invalid_proposals": sum(
                    row["invalid_proposals"] for row in case_rows),
                "invalid_retained": sum(
                    row["invalid_retained"] for row in case_rows),
                "generation_calls": sum(
                    row["generation_calls"] for row in case_rows),
                "tokens_in_known": sum(
                    row["tokens_in_known"] for row in case_rows),
                "tokens_in_unknown_calls": sum(
                    row["tokens_in_unknown_calls"] for row in case_rows),
                "tokens_out_known": sum(
                    row["tokens_out_known"] for row in case_rows),
                "tokens_out_unknown_calls": sum(
                    row["tokens_out_unknown_calls"] for row in case_rows),
                "usd_known": sum(row["usd_known"] for row in case_rows),
                "usd_unknown_calls": sum(
                    row["usd_unknown_calls"] for row in case_rows),
            }
        for round_no in range(1, revisions + 1):
            case_pairs = [
                case["arms"][arm]["paired_vs_round0"][str(round_no)]
                for case in cases.values()
            ]
            values = [
                row["mean_paired_delta"] for row in case_pairs
                if row["mean_paired_delta"] is not None
            ]
            paired[str(round_no)] = {
                "planned_cases": len(case_pairs),
                "mean_of_case_mean_paired_deltas": (
                    statistics.fmean(values) if values else None),
                "ci95_across_case_mean_deltas": _ci95(
                    values, -100.0, 100.0),
                "cases_known": len(values),
                "cases_unknown": len(case_pairs) - len(values),
                "improved_trials": sum(row["improved"] for row in case_pairs),
                "tied_trials": sum(row["tied"] for row in case_pairs),
                "worsened_trials": sum(row["worsened"] for row in case_pairs),
                "unknown_trials": sum(row["unknown"] for row in case_pairs),
            }
        arms[arm] = {"rounds": rounds, "paired_vs_round0": paired}
    return {
        "weighting": (
            "Equal weight per case for score means; diagnostic and cost fields "
            "are explicitly aggregate counts, never score weights."
        ),
        "arms": arms,
    }


def _aggregate(rows: list[dict], items: tuple[Item, ...], trials: int,
               revisions: int, memo: DiskMemo, *, partial: bool) -> dict:
    cases = {}
    for item in items:
        case_rows = [r for r in rows if r["item_id"] == item.item_id]
        shared_rows = [
            r for r in case_rows
            if r["condition"] == CONDITIONS[0] and r["round"] == 0
        ]
        arms = {}
        for arm in CONDITIONS:
            rounds = {}
            for round_no in range(revisions + 1):
                selected = [r for r in case_rows
                            if r["condition"] == arm and r["round"] == round_no]
                rounds[str(round_no)] = _round_summary(selected, trials)
            paired = {}
            by_trial_round = {(r["trial"], r["round"]): r for r in case_rows
                              if r["condition"] == arm}
            for round_no in range(1, revisions + 1):
                counts = dict(improved=0, tied=0, worsened=0, unknown=0)
                deltas = []
                for trial in range(1, trials + 1):
                    first = by_trial_round.get((trial, 0))
                    last = by_trial_round.get((trial, round_no))
                    values = []
                    for row in (first, last):
                        ev = row.get("retained_evaluation") if row else None
                        values.append(ev.get("semantic_f1")
                                      if ev and ev.get("score_complete") else None)
                    if None in values:
                        counts["unknown"] += 1
                    else:
                        delta = values[1] - values[0]
                        deltas.append(delta)
                        counts["improved" if delta > 0 else
                               "worsened" if delta < 0 else "tied"] += 1
                paired[str(round_no)] = {
                    **counts, "planned": trials,
                    "completed_pairs": sum(counts.values()) - counts["unknown"],
                    "mean_paired_delta": statistics.fmean(deltas) if deltas else None,
                    "delta_ci95_descriptive": _ci95(
                        deltas, -100.0, 100.0) if deltas else None,
                }
            arms[arm] = {"rounds": rounds, "paired_vs_round0": paired}
        cases[item.item_id] = {
            "family": item.family,
            "shared_initial_physical_calls": len({
                r["trial"] for r in case_rows if r["round"] == 0}),
            "shared_initial_generation_usage": _combine_usage([
                r["shared_initial_generation_usage"] for r in shared_rows
            ]) if shared_rows else _combine_usage([]),
            "arms": arms,
        }
    macro = _equal_case_macro(cases, revisions)
    physical_usage = memo.usage()
    usage_ledgers = None
    disposition_path = memo.root.parent / "judgment_disposition.json"
    recovery_path = memo.root.parent / "recovery.json"
    if disposition_path.exists():
        disposition_record = read_json(disposition_path)
        prior = disposition_record["usage_ledgers"]
        generation = physical_usage["generation"]
        judging = physical_usage["judging"]
        inherited_generation_calls = disposition_record[
            "accounting"]["physical_generation_records"]
        inherited_judging_calls = disposition_record[
            "accounting"]["physical_judging_records"]
        inherited_generation_tokens_in = sum(
            ledger["input_tokens"] for name, ledger in prior.items()
            if name in {
                "inherited_finance_generation", "prior_agenticpay_generation",
                "prior_continuation_generation"})
        inherited_generation_tokens_out = sum(
            ledger["output_tokens"] for name, ledger in prior.items()
            if name in {
                "inherited_finance_generation", "prior_agenticpay_generation",
                "prior_continuation_generation"})
        inherited_judging_tokens_in = sum(
            ledger["input_tokens"] for name, ledger in prior.items()
            if name in {
                "completed_finance_v4_judge",
                "prior_continuation_successful_v4_judging",
                "completed_disposed_v4_judgment"})
        inherited_judging_tokens_out = sum(
            ledger["output_tokens"] for name, ledger in prior.items()
            if name in {
                "completed_finance_v4_judge",
                "prior_continuation_successful_v4_judging",
                "completed_disposed_v4_judgment"})
        usage_ledgers = {
            **prior,
            "future_generation": {
                "calls": generation["calls_completed"] - inherited_generation_calls,
                "input_tokens": (
                    generation["tokens_in"]["known_subtotal"]
                    - inherited_generation_tokens_in),
                "output_tokens": (
                    generation["tokens_out"]["known_subtotal"]
                    - inherited_generation_tokens_out),
                "known_usd": generation["usd"]["known_subtotal"],
                "usd_unknown_calls": max(
                    0, generation["usd"]["unknown_calls"]
                    - inherited_generation_calls),
            },
            "future_v4_judging": {
                "calls": judging["calls_completed"] - inherited_judging_calls,
                "input_tokens": (
                    judging["tokens_in"]["known_subtotal"]
                    - inherited_judging_tokens_in),
                "output_tokens": (
                    judging["tokens_out"]["known_subtotal"]
                    - inherited_judging_tokens_out),
                "known_usd": judging["usd"]["known_subtotal"],
                "usd_unknown_calls": max(
                    0, judging["usd"]["unknown_calls"]
                    - inherited_judging_calls),
            },
            "accounting_note": (
                "All pre-disposition generation and judging, including the one "
                "completed schema-invalid paid judgment, are inherited exactly. "
                "Offline disposition uses zero providers; only later physical "
                "differences are new. Unknown USD is never imputed as zero."
            ),
        }
    elif recovery_path.exists():
        recovered = read_json(recovery_path)["usage_ledgers"]
        inherited = recovered["inherited_generation"]
        generation = physical_usage["generation"]
        judging = physical_usage["judging"]
        usage_ledgers = {
            "inherited_generation": inherited,
            "historical_failed_v3_judge":
                recovered["historical_failed_v3_judge"],
            "deterministic_recovery": recovered["deterministic_recovery"],
            "continuation_new_generation": {
                "calls": generation["calls_completed"] - inherited["calls"],
                "input_tokens": (
                    generation["tokens_in"]["known_subtotal"]
                    - inherited["input_tokens"]),
                "output_tokens": (
                    generation["tokens_out"]["known_subtotal"]
                    - inherited["output_tokens"]),
                "known_usd": generation["usd"]["known_subtotal"],
                "usd_unknown_calls": max(
                    0, generation["usd"]["unknown_calls"]
                    - inherited["calls"]),
            },
            "future_v4_judge": {
                "calls": judging["calls_completed"],
                "input_tokens": judging["tokens_in"]["known_subtotal"],
                "output_tokens": judging["tokens_out"]["known_subtotal"],
                "known_usd": judging["usd"]["known_subtotal"],
                "usd_unknown_calls": judging["usd"]["unknown_calls"],
            },
            "accounting_note": (
                "physical_adapter_usage is cumulative linked-run usage; these "
                "disjoint ledgers prevent inherited generation or the historical "
                "failed v3 judgment from being counted as new continuation calls."
            ),
        }
    else:
        reclassification_path = (
            memo.root.parent / "imported_reclassification" /
            "reclassification.json")
        if reclassification_path.exists():
            recovered = read_json(reclassification_path)
            prior = recovered["usage_ledgers"]
            generation = physical_usage["generation"]
            judging = physical_usage["judging"]
            inherited_generation_calls = (
                prior["inherited_finance_generation"]["calls"]
                + prior["prior_agenticpay_generation"]["calls"])
            usage_ledgers = {
                **prior,
                "continuation_new_generation": {
                    "calls": (
                        generation["calls_completed"]
                        - inherited_generation_calls),
                    "input_tokens": (
                        generation["tokens_in"]["known_subtotal"]
                        - prior["inherited_finance_generation"]["input_tokens"]
                        - prior["prior_agenticpay_generation"]["input_tokens"]),
                    "output_tokens": (
                        generation["tokens_out"]["known_subtotal"]
                        - prior["inherited_finance_generation"]["output_tokens"]
                        - prior["prior_agenticpay_generation"]["output_tokens"]),
                    "known_usd": generation["usd"]["known_subtotal"],
                    "usd_unknown_calls": max(
                        0, generation["usd"]["unknown_calls"]
                        - inherited_generation_calls),
                },
                "continuation_new_v4_judging": {
                    "calls": (
                        judging["calls_completed"]
                        - prior["completed_finance_v4_judge"]["calls"]),
                    "input_tokens": (
                        judging["tokens_in"]["known_subtotal"]
                        - prior["completed_finance_v4_judge"]["input_tokens"]),
                    "output_tokens": (
                        judging["tokens_out"]["known_subtotal"]
                        - prior["completed_finance_v4_judge"]["output_tokens"]),
                    "known_usd": judging["usd"]["known_subtotal"],
                    "usd_unknown_calls": max(
                        0, judging["usd"]["unknown_calls"]
                        - prior["completed_finance_v4_judge"]["calls"]),
                },
                "accounting_note": (
                    "Finance generation, failed v3 grading, completed Finance "
                    "v4 grading, prior AgenticPay generation, deterministic "
                    "classification replay, and new continuation usage are "
                    "disjoint; unknown USD is never imputed as zero."
                ),
            }
    error_rows = [
        row for row in rows
        if ((row.get("retained_evaluation") or {}).get("evaluation_error_mask")
            or (row.get("proposal_evaluation") or {}).get(
                "evaluation_error_mask"))
    ]
    errors_by_candidate = {}
    for row in error_rows:
        for field in ("proposal_evaluation", "retained_evaluation"):
            mask = (row.get(field) or {}).get("evaluation_error_mask")
            if mask:
                errors_by_candidate[mask["candidate_sha256"]] = mask
    complete_status = (
        "complete_with_evaluation_errors" if errors_by_candidate else "complete")
    status = "partial" if partial else complete_status
    return {
        "schema_version": 1, "roundwise_version": ROUNDWISE_VERSION,
        "metric_version": METRIC_VERSION, "inventory_version": INVENTORY_VERSION,
        "status": status,
        "label": (
            "PROVISIONAL PARTIAL" if partial
            else "PROVISIONAL COMPLETED WITH EVALUATION ERRORS"
            if errors_by_candidate else "PROVISIONAL COMPLETED"),
        "evaluation_errors": {
            "mapped_rows": len(error_rows),
            "unique_candidates": len(errors_by_candidate),
            "errors": list(errors_by_candidate.values()),
            "score_policy": (
                "Affected semantic F1, recall, and precision remain unknown; "
                "unknown is never imputed as zero or omitted from planned counts."),
        },
        "cases": cases, "equal_case_macro": macro,
        "physical_adapter_usage": physical_usage,
        "usage_ledgers": usage_ledgers,
        "trials_planned_per_case": trials, "revision_opportunities": revisions,
        "planned_initial_drafts": len(items) * trials,
        "completed_initial_drafts": len({
            (r["item_id"], r["trial"]) for r in rows if r["round"] == 0}),
        "duplicate_initial_note": (
            "Each paired trial has one physical initial draft shared by four arms; "
            "arm-level round-0 means reuse it but effective independent n is trials, "
            "never four times trials."
        ),
        "selection": "No best-of; semantic scores never select or retain candidates.",
        "audit_caveat": (
            "Formal validity is reported beside semantic F1. Preserved Finance "
            "v4 judgments contain known same-unit calibration inconsistencies; "
            "n=1 and unknown round 0 do not establish improvement."
        ),
        "capability_context": {
            "common_receiver_unordered_fan_in": {
                "status": "not_demonstrated_in_active_nuscr_subset",
                "unsupported_surface": "par",
                "universal_impossibility_claim": False,
                "campaign_gate": False,
            },
            "planned_case_ids": [item.item_id for item in items],
            "cases_removed_due_to_capability": [],
            "scoring_policy": (
                "All approved protocol requirements retain their original "
                "denominators. A chosen sequential arrival does not satisfy an "
                "explicit concurrency or arbitrary-order requirement; partial "
                "semantic credit remains available when independently justified."
            ),
        },
        "uncertainty": (
            "95% normal intervals are descriptive across independent starts within "
            "each fixed case; they do not establish cross-case generalization."
        ),
    }


def render_html(report: dict, path: Path) -> None:
    def display(value) -> str:
        return "unknown" if value is None else f"{value:.2f}"

    round_rows = []
    paired_rows = []
    shared_rows = []
    for case_id, case in report["cases"].items():
        shared = case["shared_initial_generation_usage"]
        shared_rows.append(
            f"<tr><td>{html.escape(case_id)}</td><td>{shared['calls']}</td>"
            f"<td>{shared['tokens_in']} (+{shared['tokens_in_unknown_calls']} unknown)</td>"
            f"<td>{shared['tokens_out']} (+{shared['tokens_out_unknown_calls']} unknown)</td>"
            f"<td>{shared['usd']} (+{shared['usd_unknown_calls']} unknown)</td></tr>")
        for arm, arm_data in case["arms"].items():
            for round_no, data in arm_data["rounds"].items():
                score = data["semantic_f1_mean"]
                ci = data["semantic_f1_ci95_descriptive"]
                ci_text = "unknown" if ci is None else f"{ci[0]:.2f}–{ci[1]:.2f}"
                witness = data["witness_results"]
                faults = data["fault_findings"]
                round_rows.append(
                    f"<tr><td>{html.escape(case_id)}</td><td>{html.escape(arm)}</td>"
                    f"<td>{round_no}</td><td>{display(score)}</td>"
                    f"<td>{display(data['recall_mean'])}</td>"
                    f"<td>{display(data['precision_mean'])}</td>"
                    f"<td>{ci_text}</td>"
                    f"<td>{data['known_scores']}/{data['completed']}/{data['planned']}</td>"
                    f"<td>{witness['pass']}/{witness['fail']}/{witness['unknown']}/"
                    f"{witness['not_assessed']} (+{witness['candidates_unavailable']} unavailable)</td>"
                    f"<td>{faults['contradictions']['findings']}/"
                    f"{faults['ungrounded_additions']['findings']}/"
                    f"{faults['overconstraints']['findings']}</td>"
                    f"<td>{data['invalid_proposals']}/{data['invalid_retained']}</td>"
                    f"<td>{data['no_op_carry_forwards']}</td>"
                    f"<td>{data['generation_calls']}</td>"
                    f"<td>{data['tokens_in_known']} (+{data['tokens_in_unknown_calls']} unknown)</td>"
                    f"<td>{data['tokens_out_known']} (+{data['tokens_out_unknown_calls']} unknown)</td>"
                    f"<td>{data['usd_known']} (+{data['usd_unknown_calls']} unknown)</td></tr>")
            for round_no, data in arm_data["paired_vs_round0"].items():
                delta = data["mean_paired_delta"]
                ci = data["delta_ci95_descriptive"]
                ci_text = "unknown" if ci is None else f"{ci[0]:.2f}–{ci[1]:.2f}"
                paired_rows.append(
                    f"<tr><td>{html.escape(case_id)}</td><td>{html.escape(arm)}</td>"
                    f"<td>0→{round_no}</td>"
                    f"<td>{'unknown' if delta is None else f'{delta:.2f}'}</td>"
                    f"<td>{ci_text}</td><td>{data['improved']}</td>"
                    f"<td>{data['tied']}</td><td>{data['worsened']}</td>"
                    f"<td>{data['unknown']}</td>"
                    f"<td>{data['completed_pairs']}/{data['planned']}</td></tr>")
    macro_rows = []
    for arm, arm_data in report["equal_case_macro"]["arms"].items():
        for round_no, data in arm_data["rounds"].items():
            f1, recall, precision = (
                data["semantic_f1"], data["recall"], data["precision"])
            witnesses = data["witness_results_aggregate_counts"]
            faults = data["fault_findings_aggregate_counts"]
            macro_rows.append(
                f"<tr><td>{html.escape(arm)}</td><td>{round_no}</td>"
                f"<td>{display(f1['mean_of_case_means'])}</td>"
                f"<td>{display(recall['mean_of_case_means'])}</td>"
                f"<td>{display(precision['mean_of_case_means'])}</td>"
                f"<td>{f1['cases_known']}/{data['planned_cases']}</td>"
                f"<td>{witnesses['pass']}/{witnesses['fail']}/"
                f"{witnesses['unknown']}/{witnesses['not_assessed']}</td>"
                f"<td>{faults['contradictions']['findings']}/"
                f"{faults['ungrounded_additions']['findings']}/"
                f"{faults['overconstraints']['findings']}</td>"
                f"<td>{data['usd_known']} (+{data['usd_unknown_calls']} unknown)</td></tr>")
    physical = report["physical_adapter_usage"]
    ledgers = report.get("usage_ledgers")
    ledger_html = (
        "<h2>Disjoint recovery/continuation usage ledgers</h2><pre>"
        + html.escape(json.dumps(ledgers, ensure_ascii=False, indent=2))
        + "</pre>"
        if ledgers is not None else ""
    )
    audit_html = (
        "<h2>Audit caveat</h2><p>"
        + html.escape(report.get("audit_caveat", ""))
        + "</p>"
    )
    payload = html.escape(json.dumps(report, ensure_ascii=False))
    document = f"""<!doctype html><meta charset="utf-8">
<title>Roundwise faithfulness report</title>
<style>body{{font:14px system-ui;margin:2rem}}table{{border-collapse:collapse}}
th,td{{border:1px solid #bbb;padding:.4rem}}th{{background:#eee}}
.partial{{color:#a40;font-weight:bold}}</style>
<h1>Roundwise faithfulness — {html.escape(report['label'])}</h1>
<p class="partial">No best-of selection. Unknown and pending scores are not hidden.</p>
<h2>Toolchain capability context (not a score adjustment)</h2>
<pre>{html.escape(json.dumps(report['capability_context'], ensure_ascii=False, indent=2))}</pre>
<h2>Per-case shared initial generation (counted once, never four times)</h2>
<table><thead><tr><th>Case</th><th>Physical calls</th><th>Input tokens</th>
<th>Output tokens</th><th>USD reported</th></tr></thead>
<tbody>{''.join(shared_rows)}</tbody></table>
<h2>Per-arm round trajectories</h2>
<table><thead><tr><th>Case</th><th>Arm</th><th>Round</th><th>Mean F1</th>
<th>Mean recall</th><th>Mean precision</th><th>95% descriptive CI</th>
<th>Known/completed/planned</th><th>Witness pass/fail/unknown/not-assessed</th>
<th>Fault contradiction/addition/overconstraint</th>
<th>Invalid proposal/retained</th><th>No-op</th><th>Generation calls</th>
<th>Input tokens</th><th>Output tokens</th><th>USD reported</th></tr></thead>
<tbody>{''.join(round_rows)}</tbody></table>
<h2>Paired change from round 0</h2>
<table><thead><tr><th>Case</th><th>Arm</th><th>Rounds</th><th>Mean ΔF1</th>
<th>95% descriptive CI</th><th>Improved</th><th>Tied</th><th>Worsened</th>
<th>Unknown/pending</th><th>Known pairs/planned</th></tr></thead>
<tbody>{''.join(paired_rows)}</tbody></table>
<h2>Equal-case macro summary</h2>
<p>Score means weight each case equally. Witness, fault, and cost fields are aggregate counts.</p>
<table><thead><tr><th>Arm</th><th>Round</th><th>Macro F1</th>
<th>Macro recall</th><th>Macro precision</th><th>Cases known/planned</th>
<th>Witness pass/fail/unknown/not-assessed</th>
<th>Fault contradiction/addition/overconstraint</th><th>USD reported</th></tr></thead>
<tbody>{''.join(macro_rows)}</tbody></table>
<h2>Unique physical adapter usage</h2>
<pre>{html.escape(json.dumps(physical, ensure_ascii=False, indent=2))}</pre>
{ledger_html}
{audit_html}
<details><summary>Machine-readable report</summary><pre>{payload}</pre></details>"""
    path.write_text(document, encoding="utf-8")


def execute(items: tuple[Item, ...], *, out: Path, trials: int, revisions: int,
            generate, judge, validator: NuscrDockerValidator,
            generator_id: str, judge_id: str, frozen_config: dict,
            resume: bool = False, recover_from: Path | None = None,
            continue_from_reclassification: Path | None = None,
            reclassification_manifest_sha256: str | None = None,
            continue_from_judgment_disposition: Path | None = None,
            judgment_disposition_manifest_sha256: str | None = None,
            continue_from_known_unsupported_repair: Path | None = None,
            known_unsupported_repair_manifest_sha256: str | None = None,
            continue_from_projectability_reclassification: Path | None = None,
            projectability_reclassification_manifest_sha256: str | None = None,
            continue_from_known_unsupported_feature: Path | None = None,
            known_unsupported_feature_manifest_sha256: str | None = None,
            known_unsupported_repair_policy: dict | None = None) -> dict:
    if trials < 1 or revisions < 0:
        raise ValueError("trials must be positive and revisions nonnegative")
    if not items or len({i.item_id for i in items}) != len(items):
        raise ValueError("items must be nonempty and unique")
    availability = validator.availability()
    if not availability.get("available"):
        raise RuntimeError("Docker nuScr unavailable before generation")
    validator_config = {
        "validator_id": NUSCR_VALIDATOR_ID,
        "image": validator.image,
        "image_identity": availability,
        "mode": validator.mode,
        "timeout_s": validator.timeout_s,
    }
    continuation_compatibility = None
    modes = [
        recover_from is not None,
        continue_from_reclassification is not None,
        continue_from_judgment_disposition is not None,
        continue_from_known_unsupported_repair is not None,
        continue_from_projectability_reclassification is not None,
        continue_from_known_unsupported_feature is not None,
    ]
    if sum(modes) > 1:
        raise ValueError("recovery/continuation modes are mutually exclusive")
    if recover_from is not None:
        if resume:
            raise ValueError("--recover-from and --resume are mutually exclusive")
        if trials != 1 or revisions != 3 or items[0].item_id != "finance":
            raise ValueError(
                "captured recovery requires finance first, --trials 1, --revisions 3")
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_continuation_compatible,
        )
        continuation_compatibility = assert_continuation_compatible(
            recover_from,
            items,
            generator_id=generator_id,
            frozen_config=frozen_config,
            validator_config=validator_config,
            generation_semantics=generation_semantics_identity(),
        )
    elif continue_from_reclassification is not None:
        if resume:
            raise ValueError(
                "--continue-from-reclassification and --resume are mutually exclusive")
        if trials != 1 or revisions != 3 or tuple(
                item.item_id for item in items) != DEFAULT_CASES:
            raise ValueError(
                "linked reclassification continuation requires all four cases, "
                "--trials 1, --revisions 3")
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_reclassification_continuation_compatible,
        )
        continuation_compatibility = (
            assert_reclassification_continuation_compatible(
                continue_from_reclassification,
                items,
                generator_id=generator_id,
                frozen_config=frozen_config,
                validator_config=validator_config,
                judge_id=judge_id,
                judge_transport=frozen_config["judge_transport"],
                judge_config=frozen_config["judge"],
                reviewed_manifest_sha256=reclassification_manifest_sha256,
                generation_semantics=generation_semantics_identity(),
            )
        )
    elif continue_from_judgment_disposition is not None:
        if resume:
            raise ValueError(
                "--continue-from-judgment-disposition and --resume are mutually exclusive")
        if trials != 1 or revisions != 3 or tuple(
                item.item_id for item in items) != DEFAULT_CASES:
            raise ValueError(
                "linked judgment-disposition continuation requires all four cases, "
                "--trials 1, --revisions 3")
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_judgment_disposition_continuation_compatible,
        )
        continuation_compatibility = (
            assert_judgment_disposition_continuation_compatible(
                continue_from_judgment_disposition,
                items,
                generator_id=generator_id,
                frozen_config=frozen_config,
                validator_config=validator_config,
                judge_id=judge_id,
                judge_transport=frozen_config["judge_transport"],
                judge_config=frozen_config["judge"],
                reviewed_manifest_sha256=(
                    judgment_disposition_manifest_sha256),
                generation_semantics=generation_semantics_identity(),
            )
        )
    elif continue_from_known_unsupported_repair is not None:
        if resume:
            raise ValueError(
                "--continue-from-known-unsupported-repair and --resume are "
                "mutually exclusive")
        if trials != 1 or revisions != 3 or tuple(
                item.item_id for item in items) != DEFAULT_CASES:
            raise ValueError(
                "linked known-unsupported continuation requires all four cases, "
                "--trials 1, --revisions 3")
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_known_unsupported_repair_continuation_compatible,
        )
        continuation_compatibility = (
            assert_known_unsupported_repair_continuation_compatible(
                continue_from_known_unsupported_repair,
                items,
                generator_id=generator_id,
                frozen_config=frozen_config,
                validator_config=validator_config,
                judge_id=judge_id,
                judge_transport=frozen_config["judge_transport"],
                judge_config=frozen_config["judge"],
                reviewed_manifest_sha256=(
                    known_unsupported_repair_manifest_sha256),
                generation_semantics=generation_semantics_identity(),
            )
        )
        known_unsupported_repair_policy = continuation_compatibility[
            "operational_policy"]
    elif continue_from_projectability_reclassification is not None:
        if resume:
            raise ValueError(
                "--continue-from-projectability-reclassification and --resume "
                "are mutually exclusive")
        if trials != 1 or revisions != 3 or tuple(
                item.item_id for item in items) != DEFAULT_CASES:
            raise ValueError(
                "linked projectability reclassification continuation requires "
                "all four cases, --trials 1, --revisions 3")
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_projectability_reclassification_continuation_compatible,
        )
        continuation_compatibility = (
            assert_projectability_reclassification_continuation_compatible(
                continue_from_projectability_reclassification,
                items,
                generator_id=generator_id,
                frozen_config=frozen_config,
                validator_config=validator_config,
                judge_id=judge_id,
                judge_transport=frozen_config["judge_transport"],
                judge_config=frozen_config["judge"],
                reviewed_manifest_sha256=(
                    projectability_reclassification_manifest_sha256),
                generation_semantics=generation_semantics_identity(),
            )
        )
        known_unsupported_repair_policy = continuation_compatibility[
            "operational_policy"]
    elif continue_from_known_unsupported_feature is not None:
        if resume:
            raise ValueError(
                "--continue-from-known-unsupported-feature and --resume are "
                "mutually exclusive")
        if trials != 1 or revisions != 3 or tuple(
                item.item_id for item in items) != DEFAULT_CASES:
            raise ValueError(
                "linked known-unsupported feature continuation requires all "
                "four cases, --trials 1, --revisions 3")
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_known_unsupported_feature_continuation_compatible,
        )
        continuation_compatibility = (
            assert_known_unsupported_feature_continuation_compatible(
                continue_from_known_unsupported_feature,
                items,
                generator_id=generator_id,
                frozen_config=frozen_config,
                validator_config=validator_config,
                judge_id=judge_id,
                judge_transport=frozen_config["judge_transport"],
                judge_config=frozen_config["judge"],
                reviewed_manifest_sha256=(
                    known_unsupported_feature_manifest_sha256),
                generation_semantics=generation_semantics_identity(),
            )
        )
        known_unsupported_repair_policy = continuation_compatibility[
            "operational_policy"]
    identity = {
        "roundwise_version": ROUNDWISE_VERSION, "metric_version": METRIC_VERSION,
        "inventory_version": INVENTORY_VERSION, "cases": [i.item_id for i in items],
        "trials": trials, "revisions": revisions, "conditions": list(CONDITIONS),
        "annotations": [i.annotation for i in items],
        "sources": {i.item_id: i.intent for i in items},
        "source_hashes": source_hashes(ROOT), "generator": generator_id,
        "judge": judge_id, "validator": NUSCR_VALIDATOR_ID,
        "image": validator.image, "image_identity": availability,
        "validator_mode": validator.mode,
        "validator_timeout_s": validator.timeout_s,
        "frozen_config": frozen_config,
        "generation_regime": generation_regime_identity(
            generator_id, frozen_config, validator_config),
        "continuation_compatibility": continuation_compatibility,
        "schedule": "trial-major then declared case order; stop boundary between trials",
        "oracle_boundary": "complete all arm generation before grading every proposal",
    }
    if known_unsupported_repair_policy is not None:
        identity["known_unsupported_repair_policy"] = (
            known_unsupported_repair_policy)
    if recover_from is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            recover_generation,
        )
        recover_generation(recover_from, out, items[0], revisions)
    elif continue_from_reclassification is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            prepare_reclassification_continuation,
        )
        prepare_reclassification_continuation(
            continue_from_reclassification, out, items,
            reviewed_manifest_sha256=reclassification_manifest_sha256)
    elif continue_from_judgment_disposition is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            prepare_judgment_disposition_continuation,
        )
        prepare_judgment_disposition_continuation(
            continue_from_judgment_disposition, out, items,
            reviewed_manifest_sha256=judgment_disposition_manifest_sha256)
    elif continue_from_known_unsupported_repair is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            prepare_known_unsupported_repair_continuation,
        )
        prepared = prepare_known_unsupported_repair_continuation(
            continue_from_known_unsupported_repair, out, items,
            reviewed_manifest_sha256=(
                known_unsupported_repair_manifest_sha256))
        if (prepared["continuation_identity"]["operational_policy"]
                != known_unsupported_repair_policy):
            raise ValueError("known-unsupported policy changed during copy")
    elif continue_from_projectability_reclassification is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            prepare_projectability_reclassification_continuation,
        )
        prepared = prepare_projectability_reclassification_continuation(
            continue_from_projectability_reclassification, out, items,
            reviewed_manifest_sha256=(
                projectability_reclassification_manifest_sha256))
        if (prepared["continuation_identity"]["operational_policy"]
                != known_unsupported_repair_policy):
            raise ValueError(
                "projectability continuation policy changed during copy")
    elif continue_from_known_unsupported_feature is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            prepare_known_unsupported_feature_continuation,
        )
        prepared = prepare_known_unsupported_feature_continuation(
            continue_from_known_unsupported_feature, out, items,
            reviewed_manifest_sha256=(
                known_unsupported_feature_manifest_sha256))
        if (prepared["continuation_identity"]["operational_policy"]
                != known_unsupported_repair_policy):
            raise ValueError(
                "known-unsupported feature policy changed during copy")
    manifest = out / "campaign.json"
    if resume:
        saved = read_json(manifest)
        if (saved.get("identity") != identity
                or saved.get("identity_sha256") != json_digest(identity)):
            raise ValueError("cannot resume changed requests/config/code/image/metric")
    else:
        out.mkdir(parents=True, exist_ok=True)
        if manifest.exists():
            raise FileExistsError(f"campaign already exists; use --resume: {out}")
        write_json(manifest, {"created": now(), "identity": identity,
                              "identity_sha256": json_digest(identity)})
    memo = DiskMemo(out / "cache")
    dispositions = None
    if (continue_from_judgment_disposition is not None
            or continue_from_known_unsupported_repair is not None
            or continue_from_projectability_reclassification is not None
            or continue_from_known_unsupported_feature is not None):
        disposition = read_json(out / "judgment_disposition.json")["disposition"]
        dispositions = {disposition["candidate_sha256"]: disposition}
    lock = out / "campaign.lock"
    with lock.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps({"pid": os.getpid(), "started": now()}))
    rows = []
    stopped = False
    try:
        for trial in range(1, trials + 1):
            if (out / STOP_FILE).exists():
                stopped = True
                break
            for item in items:
                job = out / "jobs" / item.item_id / f"{trial:03}"
                marker = job / "complete.json"
                if marker.exists():
                    record = read_json(job / read_json(marker)["record"])
                else:
                    job.mkdir(parents=True, exist_ok=True)
                    record = _trial(item, trial, revisions, out, memo,
                                    generate, judge, validator, dispositions,
                                    known_unsupported_repair_policy)
                    record_path = job / "trial.json"
                    write_json(record_path, record)
                    write_json(marker, {
                        "record": record_path.name,
                        "sha256": digest(record_path.read_bytes())})
                if digest((job / "trial.json").read_bytes()) != read_json(marker)["sha256"]:
                    raise ValueError("completed trial evidence changed")
                rows.extend(record["rows"])
            partial_report = _aggregate(
                rows, items, trials, revisions, memo, partial=True)
            write_json(out / "progress.json", partial_report)
            render_html(partial_report, out / "report.html")
        result = _aggregate(
            rows, items, trials, revisions, memo,
            partial=stopped or len({
                (r["item_id"], r["trial"]) for r in rows if r["round"] == 0
            }) < len(items) * trials)
        write_json(out / ("progress.json" if result["status"] == "partial"
                          else "summary.json"), result)
        render_html(result, out / "report.html")
        return result
    except Exception as exc:
        incomplete_records = []
        incomplete_rows = []
        for path in sorted((out / "jobs").glob("*/*/incomplete_trial.json")):
            if (path.parent / "complete.json").exists():
                continue
            record = read_json(path)
            incomplete_records.append({
                "path": str(path.relative_to(out)),
                "status": record.get("status"),
                "item_id": record.get("item_id"),
                "trial": record.get("trial"),
                "arm": record.get("arm"),
                "stopped_round": record.get("stopped_round"),
                "stop_reason": record.get("stop_reason"),
            })
            incomplete_rows.extend(record.get("partial_rows", []))
        for marker_path in sorted(
                (out / "jobs").glob("*/*/generation_complete.json")):
            if (marker_path.parent / "complete.json").exists():
                continue
            completion = read_json(marker_path)
            generation_path = marker_path.parent / completion["record"]
            if digest(generation_path.read_bytes()) != completion["sha256"]:
                raise ValueError("generation-complete evidence changed during stop")
            generation = read_json(generation_path)
            incomplete_records.append({
                "path": str(generation_path.relative_to(out)),
                "status": "generation_complete_grading_incomplete",
                "item_id": generation["item_id"],
                "trial": generation["trial"],
                "arm": None,
                "stopped_round": None,
                "stop_reason": {
                    "failure_class": "independent_grading_error",
                    "action": "preserve_all_generated_rows_without_reroll",
                },
            })
            disposed_evaluations = {}
            if dispositions:
                for artifact in generation["candidates"]:
                    candidate_sha = artifact["candidate_sha256"]
                    if candidate_sha not in dispositions:
                        continue
                    candidate = (out / artifact["artifact"]).read_text(
                        encoding="utf-8")
                    disposed_evaluations[candidate_sha] = _evaluate(
                        next(item for item in items
                             if item.item_id == generation["item_id"]),
                        candidate, judge, memo, dispositions)
            incomplete_rows.extend([
                {
                    **row,
                    "proposal_evaluation": disposed_evaluations.get(
                        (row.get("proposal") or {}).get("candidate_sha256")),
                    "retained_evaluation": disposed_evaluations.get(
                        (row.get("retained") or {}).get("candidate_sha256")),
                }
                for row in generation["rows"]
            ])
        partial_report = _aggregate(
            rows + incomplete_rows, items, trials, revisions, memo, partial=True)
        partial_report["incomplete_trials"] = incomplete_records
        partial_report["stop_error"] = f"{type(exc).__name__}: {exc}"
        write_json(out / "progress.json", partial_report)
        render_html(partial_report, out / "report.html")
        write_json(out / "grading_or_infrastructure_stop.json", {
            "stopped": now(), "error": f"{type(exc).__name__}: {exc}",
            "incomplete_trials": incomplete_records,
            "progress": "progress.json",
            "action": "Do not reroll uncertain calls; inspect cache and resume only unchanged."})
        raise
    finally:
        lock.unlink(missing_ok=True)


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", type=Path, default=DEFAULT_ANNOTATIONS,
                        help="Approved four-case dataset (default: annotations.json)")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=20,
                        help="Independent initial drafts per case (default: 20)")
    parser.add_argument("--revisions", type=int, default=3,
                        help="Revision opportunities per arm (default: 3)")
    parser.add_argument("--case", action="append", choices=DEFAULT_CASES,
                        help="Opt-in subset; default is exactly all four approved cases")
    parser.add_argument("--endpoint")
    parser.add_argument("--generator", default="gpt-5.4")
    parser.add_argument("--judge", default="gpt-5.6-sol")
    parser.add_argument("--max-tokens", type=int, default=16384)
    parser.add_argument("--image", default=DEFAULT_IMAGE)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--resume", action="store_true")
    recovery = parser.add_mutually_exclusive_group()
    recovery.add_argument(
        "--recover-from", type=Path,
        help="Import immutable Finance generation/formal evidence; never regenerate it")
    recovery.add_argument(
        "--continue-from-reclassification", type=Path,
        help=(
            "Continue the reviewed linked formal reclassification; only missing "
            "generation/judging calls may run"
        ))
    recovery.add_argument(
        "--continue-from-judgment-disposition", type=Path,
        help=(
            "Continue an externally reviewed exact completed-judge-error "
            "disposition; only missing generation/judging calls may run"))
    recovery.add_argument(
        "--continue-from-known-unsupported-repair", type=Path,
        help=(
            "Continue an externally reviewed calibration-only allowance for "
            "one exact cached unsupported SDLC draft to use its fixed repairs"))
    recovery.add_argument(
        "--continue-from-projectability-reclassification", type=Path,
        help=(
            "Continue an externally reviewed whitespace-only projectability "
            "reclassification; only missing SDLC work may run"))
    recovery.add_argument(
        "--continue-from-known-unsupported-feature", type=Path,
        help=(
            "Continue the externally reviewed calibration-only exact "
            "non-tail-recursion feature disposition"))
    parser.add_argument(
        "--reclassification-manifest-sha256",
        help=(
            "Independently reviewed full file-manifest SHA-256; required with "
            "--continue-from-reclassification"
        ))
    parser.add_argument(
        "--judgment-disposition-manifest-sha256",
        help=(
            "Independently reviewed full file-manifest SHA-256; required with "
            "--continue-from-judgment-disposition"))
    parser.add_argument(
        "--known-unsupported-repair-manifest-sha256",
        help=(
            "Independently reviewed full file-manifest SHA-256; required with "
            "--continue-from-known-unsupported-repair"))
    parser.add_argument(
        "--projectability-reclassification-manifest-sha256",
        help=(
            "Independently reviewed full file-manifest SHA-256; required with "
            "--continue-from-projectability-reclassification"))
    parser.add_argument(
        "--known-unsupported-feature-manifest-sha256",
        help=(
            "Independently reviewed full file-manifest SHA-256; required with "
            "--continue-from-known-unsupported-feature"))
    parser.add_argument("--tool-preflight-only", action="store_true",
                        help="Run real Docker positive/invalid controls; no model calls")
    parser.add_argument("--authorized-live", action="store_true",
                        help="Required acknowledgment that this command makes paid model calls")
    return parser


def main() -> int:
    from unittest.mock import patch
    from experiments.intent_loop import settings
    from experiments.intent_loop.benchmark.live import (
        METHOD_VERSIONS, make_generate, transport_config,
    )
    from experiments.intent_loop.benchmark.roundwise_recovery import (
        generation_frozen_config, planned_transport_config,
    )
    from experiments.intent_loop.benchmark.roundwise_live import (
        EVALUATOR_VERSION, judge_frozen_config, make_roundwise_judge,
    )
    from experiments.intent_loop.llm import Meter, build_chat

    args = create_parser().parse_args()
    if args.out.exists() and not args.resume:
        raise FileExistsError(
            f"output already exists; choose a new path or use --resume: {args.out}")
    if not args.tool_preflight_only and not args.authorized_live:
        raise SystemExit("Refusing model calls without --authorized-live")
    if not args.tool_preflight_only and not args.endpoint:
        raise SystemExit("--endpoint is required for --authorized-live")
    selected = tuple(args.case or DEFAULT_CASES)
    items = tuple(i for i in load_dataset(args.annotations, ROOT)
                  if i.item_id in selected)
    if tuple(i.item_id for i in items) != selected:
        raise ValueError("dataset does not exactly contain selected approved cases in order")
    reviewed_reclassification = None
    reviewed_judgment_disposition = None
    reviewed_known_unsupported_repair = None
    reviewed_projectability_reclassification = None
    reviewed_known_unsupported_feature = None
    if args.continue_from_reclassification is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            validate_reclassification_child,
        )
        reviewed_reclassification = validate_reclassification_child(
            args.continue_from_reclassification,
            items,
            reviewed_manifest_sha256=args.reclassification_manifest_sha256,
        )
    elif args.reclassification_manifest_sha256 is not None:
        raise ValueError(
            "--reclassification-manifest-sha256 requires "
            "--continue-from-reclassification")
    if args.continue_from_judgment_disposition is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            validate_judgment_disposition_child,
        )
        reviewed_judgment_disposition = validate_judgment_disposition_child(
            args.continue_from_judgment_disposition,
            items,
            reviewed_manifest_sha256=(
                args.judgment_disposition_manifest_sha256),
        )
    elif args.judgment_disposition_manifest_sha256 is not None:
        raise ValueError(
            "--judgment-disposition-manifest-sha256 requires "
            "--continue-from-judgment-disposition")
    if args.continue_from_known_unsupported_repair is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            validate_known_unsupported_repair_child,
        )
        reviewed_known_unsupported_repair = (
            validate_known_unsupported_repair_child(
                args.continue_from_known_unsupported_repair,
                items,
                reviewed_manifest_sha256=(
                    args.known_unsupported_repair_manifest_sha256),
            )
        )
    elif args.known_unsupported_repair_manifest_sha256 is not None:
        raise ValueError(
            "--known-unsupported-repair-manifest-sha256 requires "
            "--continue-from-known-unsupported-repair")
    if args.continue_from_projectability_reclassification is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            validate_projectability_reclassification_child,
        )
        reviewed_projectability_reclassification = (
            validate_projectability_reclassification_child(
                args.continue_from_projectability_reclassification,
                items,
                reviewed_manifest_sha256=(
                    args.projectability_reclassification_manifest_sha256),
            )
        )
    elif args.projectability_reclassification_manifest_sha256 is not None:
        raise ValueError(
            "--projectability-reclassification-manifest-sha256 requires "
            "--continue-from-projectability-reclassification")
    if args.continue_from_known_unsupported_feature is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            validate_known_unsupported_feature_child,
        )
        reviewed_known_unsupported_feature = (
            validate_known_unsupported_feature_child(
                args.continue_from_known_unsupported_feature,
                items,
                reviewed_manifest_sha256=(
                    args.known_unsupported_feature_manifest_sha256),
            )
        )
    elif args.known_unsupported_feature_manifest_sha256 is not None:
        raise ValueError(
            "--known-unsupported-feature-manifest-sha256 requires "
            "--continue-from-known-unsupported-feature")

    configured = settings.Settings(
        provider="azure", endpoint=args.endpoint or "", model=args.generator,
        judge_model=args.judge, max_tokens=args.max_tokens)
    planned_generator_transport = planned_transport_config(
        provider=configured.provider,
        endpoint=configured.endpoint,
        model=configured.model,
        api_version=configured.api_version,
        max_tokens=configured.max_tokens,
    ) if not args.tool_preflight_only else None
    planned_generation = (
        generation_frozen_config(planned_generator_transport)
        if planned_generator_transport is not None else None
    )
    planned_judge_transport = planned_transport_config(
        provider=configured.provider,
        endpoint=configured.endpoint,
        model=configured.judge_model,
        api_version=configured.api_version,
        max_tokens=configured.max_tokens,
    ) if not args.tool_preflight_only else None
    planned_judge_config = (
        judge_frozen_config(items) if not args.tool_preflight_only else None)
    if args.recover_from is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_continuation_compatible,
        )

        parent_identity = read_json(args.recover_from / "campaign.json")["identity"]
        assert_continuation_compatible(
            args.recover_from,
            items,
            generator_id=(
                f"live-generator-{args.generator}-"
                f"{METHOD_VERSIONS['source_grounded']}"),
            frozen_config=planned_generation,
            validator_config={
                "validator_id": NUSCR_VALIDATOR_ID,
                "image": args.image,
                "image_identity": parent_identity["image_identity"],
                "mode": "coinductive-full",
                "timeout_s": args.timeout,
            },
            generation_semantics=generation_semantics_identity(),
        )
    elif args.continue_from_reclassification is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_reclassification_continuation_compatible,
        )
        reclassified = reviewed_reclassification["record"]
        assert_reclassification_continuation_compatible(
            args.continue_from_reclassification,
            items,
            generator_id=(
                f"live-generator-{args.generator}-"
                f"{METHOD_VERSIONS['source_grounded']}"),
            frozen_config=planned_generation,
            validator_config={
                "validator_id": NUSCR_VALIDATOR_ID,
                "image": args.image,
                "image_identity": reclassified[
                    "continuation_identity"]["validator_config"][
                        "image_identity"],
                "mode": "coinductive-full",
                "timeout_s": args.timeout,
            },
            judge_id=(
                f"live-judge-{args.judge}-{EVALUATOR_VERSION}"),
            judge_transport=planned_judge_transport,
            judge_config=planned_judge_config,
            reviewed_manifest_sha256=args.reclassification_manifest_sha256,
            generation_semantics=generation_semantics_identity(),
        )
    elif args.continue_from_judgment_disposition is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_judgment_disposition_continuation_compatible,
        )
        disposition_record = reviewed_judgment_disposition["record"]
        assert_judgment_disposition_continuation_compatible(
            args.continue_from_judgment_disposition,
            items,
            generator_id=(
                f"live-generator-{args.generator}-"
                f"{METHOD_VERSIONS['source_grounded']}"),
            frozen_config={
                **planned_generation,
                "judge_transport": planned_judge_transport,
                "judge": planned_judge_config,
            },
            validator_config={
                "validator_id": NUSCR_VALIDATOR_ID,
                "image": args.image,
                "image_identity": disposition_record[
                    "continuation_identity"]["validator_config"][
                        "image_identity"],
                "mode": "coinductive-full",
                "timeout_s": args.timeout,
            },
            judge_id=f"live-judge-{args.judge}-{EVALUATOR_VERSION}",
            judge_transport=planned_judge_transport,
            judge_config=planned_judge_config,
            reviewed_manifest_sha256=(
                args.judgment_disposition_manifest_sha256),
            generation_semantics=generation_semantics_identity(),
        )
    elif args.continue_from_known_unsupported_repair is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_known_unsupported_repair_continuation_compatible,
        )
        policy_record = reviewed_known_unsupported_repair["record"]
        assert_known_unsupported_repair_continuation_compatible(
            args.continue_from_known_unsupported_repair,
            items,
            generator_id=(
                f"live-generator-{args.generator}-"
                f"{METHOD_VERSIONS['source_grounded']}"),
            frozen_config={
                **planned_generation,
                "judge_transport": planned_judge_transport,
                "judge": planned_judge_config,
            },
            validator_config={
                "validator_id": NUSCR_VALIDATOR_ID,
                "image": args.image,
                "image_identity": policy_record[
                    "continuation_identity"]["validator_config"][
                        "image_identity"],
                "mode": "coinductive-full",
                "timeout_s": args.timeout,
            },
            judge_id=f"live-judge-{args.judge}-{EVALUATOR_VERSION}",
            judge_transport=planned_judge_transport,
            judge_config=planned_judge_config,
            reviewed_manifest_sha256=(
                args.known_unsupported_repair_manifest_sha256),
            generation_semantics=generation_semantics_identity(),
        )
    elif args.continue_from_projectability_reclassification is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_projectability_reclassification_continuation_compatible,
        )
        reclassification_record = (
            reviewed_projectability_reclassification["record"])
        assert_projectability_reclassification_continuation_compatible(
            args.continue_from_projectability_reclassification,
            items,
            generator_id=(
                f"live-generator-{args.generator}-"
                f"{METHOD_VERSIONS['source_grounded']}"),
            frozen_config={
                **planned_generation,
                "judge_transport": planned_judge_transport,
                "judge": planned_judge_config,
            },
            validator_config={
                "validator_id": NUSCR_VALIDATOR_ID,
                "image": args.image,
                "image_identity": reclassification_record[
                    "continuation_identity"]["validator_config"][
                        "image_identity"],
                "mode": "coinductive-full",
                "timeout_s": args.timeout,
            },
            judge_id=f"live-judge-{args.judge}-{EVALUATOR_VERSION}",
            judge_transport=planned_judge_transport,
            judge_config=planned_judge_config,
            reviewed_manifest_sha256=(
                args.projectability_reclassification_manifest_sha256),
            generation_semantics=generation_semantics_identity(),
        )
    elif args.continue_from_known_unsupported_feature is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_known_unsupported_feature_continuation_compatible,
        )
        feature_record = reviewed_known_unsupported_feature["record"]
        assert_known_unsupported_feature_continuation_compatible(
            args.continue_from_known_unsupported_feature,
            items,
            generator_id=(
                f"live-generator-{args.generator}-"
                f"{METHOD_VERSIONS['source_grounded']}"),
            frozen_config={
                **planned_generation,
                "judge_transport": planned_judge_transport,
                "judge": planned_judge_config,
            },
            validator_config={
                "validator_id": NUSCR_VALIDATOR_ID,
                "image": args.image,
                "image_identity": feature_record[
                    "continuation_identity"]["validator_config"][
                        "image_identity"],
                "mode": "coinductive-full",
                "timeout_s": args.timeout,
            },
            judge_id=f"live-judge-{args.judge}-{EVALUATOR_VERSION}",
            judge_transport=planned_judge_transport,
            judge_config=planned_judge_config,
            reviewed_manifest_sha256=(
                args.known_unsupported_feature_manifest_sha256),
            generation_semantics=generation_semantics_identity(),
        )

    validator = NuscrDockerValidator(
        stage_root=args.out / "nuscr_stage", image=args.image, timeout_s=args.timeout)
    if args.tool_preflight_only:
        args.out.mkdir(parents=True, exist_ok=True)
        result = run_tool_preflight(validator, args.out / "tool_preflight.json")
        print(json.dumps(result, indent=2))
        return 0
    args.out.mkdir(parents=True, exist_ok=True)
    run_tool_preflight(validator, args.out / "tool_preflight.json")
    if args.recover_from is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_continuation_compatible,
        )

        assert_continuation_compatible(
            args.recover_from,
            items,
            generator_id=(
                f"live-generator-{args.generator}-"
                f"{METHOD_VERSIONS['source_grounded']}"),
            frozen_config=planned_generation,
            validator_config={
                "validator_id": NUSCR_VALIDATOR_ID,
                "image": validator.image,
                "image_identity": validator.availability(),
                "mode": validator.mode,
                "timeout_s": validator.timeout_s,
            },
            generation_semantics=generation_semantics_identity(),
        )
    elif args.continue_from_reclassification is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_reclassification_continuation_compatible,
        )
        assert_reclassification_continuation_compatible(
            args.continue_from_reclassification,
            items,
            generator_id=(
                f"live-generator-{args.generator}-"
                f"{METHOD_VERSIONS['source_grounded']}"),
            frozen_config=planned_generation,
            validator_config={
                "validator_id": NUSCR_VALIDATOR_ID,
                "image": validator.image,
                "image_identity": validator.availability(),
                "mode": validator.mode,
                "timeout_s": validator.timeout_s,
            },
            judge_id=f"live-judge-{args.judge}-{EVALUATOR_VERSION}",
            judge_transport=planned_judge_transport,
            judge_config=planned_judge_config,
            reviewed_manifest_sha256=args.reclassification_manifest_sha256,
            generation_semantics=generation_semantics_identity(),
        )
    elif args.continue_from_judgment_disposition is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_judgment_disposition_continuation_compatible,
        )
        assert_judgment_disposition_continuation_compatible(
            args.continue_from_judgment_disposition,
            items,
            generator_id=(
                f"live-generator-{args.generator}-"
                f"{METHOD_VERSIONS['source_grounded']}"),
            frozen_config={
                **planned_generation,
                "judge_transport": planned_judge_transport,
                "judge": planned_judge_config,
            },
            validator_config={
                "validator_id": NUSCR_VALIDATOR_ID,
                "image": validator.image,
                "image_identity": validator.availability(),
                "mode": validator.mode,
                "timeout_s": validator.timeout_s,
            },
            judge_id=f"live-judge-{args.judge}-{EVALUATOR_VERSION}",
            judge_transport=planned_judge_transport,
            judge_config=planned_judge_config,
            reviewed_manifest_sha256=(
                args.judgment_disposition_manifest_sha256),
            generation_semantics=generation_semantics_identity(),
        )
    elif args.continue_from_known_unsupported_repair is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_known_unsupported_repair_continuation_compatible,
        )
        assert_known_unsupported_repair_continuation_compatible(
            args.continue_from_known_unsupported_repair,
            items,
            generator_id=(
                f"live-generator-{args.generator}-"
                f"{METHOD_VERSIONS['source_grounded']}"),
            frozen_config={
                **planned_generation,
                "judge_transport": planned_judge_transport,
                "judge": planned_judge_config,
            },
            validator_config={
                "validator_id": NUSCR_VALIDATOR_ID,
                "image": validator.image,
                "image_identity": validator.availability(),
                "mode": validator.mode,
                "timeout_s": validator.timeout_s,
            },
            judge_id=f"live-judge-{args.judge}-{EVALUATOR_VERSION}",
            judge_transport=planned_judge_transport,
            judge_config=planned_judge_config,
            reviewed_manifest_sha256=(
                args.known_unsupported_repair_manifest_sha256),
            generation_semantics=generation_semantics_identity(),
        )
    elif args.continue_from_projectability_reclassification is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_projectability_reclassification_continuation_compatible,
        )
        assert_projectability_reclassification_continuation_compatible(
            args.continue_from_projectability_reclassification,
            items,
            generator_id=(
                f"live-generator-{args.generator}-"
                f"{METHOD_VERSIONS['source_grounded']}"),
            frozen_config={
                **planned_generation,
                "judge_transport": planned_judge_transport,
                "judge": planned_judge_config,
            },
            validator_config={
                "validator_id": NUSCR_VALIDATOR_ID,
                "image": validator.image,
                "image_identity": validator.availability(),
                "mode": validator.mode,
                "timeout_s": validator.timeout_s,
            },
            judge_id=f"live-judge-{args.judge}-{EVALUATOR_VERSION}",
            judge_transport=planned_judge_transport,
            judge_config=planned_judge_config,
            reviewed_manifest_sha256=(
                args.projectability_reclassification_manifest_sha256),
            generation_semantics=generation_semantics_identity(),
        )
    elif args.continue_from_known_unsupported_feature is not None:
        from experiments.intent_loop.benchmark.roundwise_recovery import (
            assert_known_unsupported_feature_continuation_compatible,
        )
        assert_known_unsupported_feature_continuation_compatible(
            args.continue_from_known_unsupported_feature,
            items,
            generator_id=(
                f"live-generator-{args.generator}-"
                f"{METHOD_VERSIONS['source_grounded']}"),
            frozen_config={
                **planned_generation,
                "judge_transport": planned_judge_transport,
                "judge": planned_judge_config,
            },
            validator_config={
                "validator_id": NUSCR_VALIDATOR_ID,
                "image": validator.image,
                "image_identity": validator.availability(),
                "mode": validator.mode,
                "timeout_s": validator.timeout_s,
            },
            judge_id=f"live-judge-{args.judge}-{EVALUATOR_VERSION}",
            judge_transport=planned_judge_transport,
            judge_config=planned_judge_config,
            reviewed_manifest_sha256=(
                args.known_unsupported_feature_manifest_sha256),
            generation_semantics=generation_semantics_identity(),
        )
    with patch.object(settings, "load", return_value=configured):
        generator_meter, judge_meter = Meter(), Meter()
        generator_llm = build_chat(generator_meter, role="learner")
        judge_llm = build_chat(judge_meter, role="judge")
        gen_transport, judge_transport = (
            transport_config(generator_llm), transport_config(judge_llm))
        if gen_transport != planned_generator_transport:
            raise ValueError(
                "constructed generator transport differs from pre-adapter identity")
        if gen_transport["model"] == judge_transport["model"]:
            raise ValueError("generator and independent judge must differ")
        generate = make_generate(
            generator_llm, generator_meter, method="source_grounded")
        judge_id = f"live-judge-{judge_transport['model']}-{EVALUATOR_VERSION}"
        judge = make_roundwise_judge(
            judge_llm, judge_meter, judge_id, items=items)
        if judge.frozen_config != planned_judge_config:
            raise ValueError(
                "constructed judge configuration differs from pre-adapter identity")
        frozen = {
            **planned_generation,
            "judge_transport": judge_transport,
            "judge": judge.frozen_config,
        }
        result = execute(
            items, out=args.out, trials=args.trials, revisions=args.revisions,
            generate=generate, judge=judge, validator=validator,
            generator_id=f"live-generator-{gen_transport['model']}-"
                         f"{METHOD_VERSIONS['source_grounded']}",
            judge_id=judge_id, frozen_config=frozen, resume=args.resume,
            recover_from=args.recover_from,
            continue_from_reclassification=args.continue_from_reclassification,
            reclassification_manifest_sha256=(
                args.reclassification_manifest_sha256),
            continue_from_judgment_disposition=(
                args.continue_from_judgment_disposition),
            judgment_disposition_manifest_sha256=(
                args.judgment_disposition_manifest_sha256),
            continue_from_known_unsupported_repair=(
                args.continue_from_known_unsupported_repair),
            known_unsupported_repair_manifest_sha256=(
                args.known_unsupported_repair_manifest_sha256),
            continue_from_projectability_reclassification=(
                args.continue_from_projectability_reclassification),
            projectability_reclassification_manifest_sha256=(
                args.projectability_reclassification_manifest_sha256),
            continue_from_known_unsupported_feature=(
                args.continue_from_known_unsupported_feature),
            known_unsupported_feature_manifest_sha256=(
                args.known_unsupported_feature_manifest_sha256))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
