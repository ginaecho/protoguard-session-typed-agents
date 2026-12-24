"""Bounded semantic-feedback repair until a candidate passes one combined gate."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Callable

from experiments.intent_loop.benchmark.dataset import Item, digest
from experiments.intent_loop.benchmark.roundwise_metric import (
    InventoryError, extract_commitments,
)
from experiments.intent_loop.benchmark.runner import Generate, Request


REPAIR_TO_GATE_VERSION = "semantic-feedback-compatible-elaboration-gate-v4"


@dataclass(frozen=True)
class LearningPoint:
    kind: str
    evidence_id: str
    source: str
    problem: str
    repair: str
    preserve: str


Validate = Callable[[str], dict]
Assess = Callable[[Item, str, dict, int], dict]
Checkpoint = Callable[[dict], None]


def _formal_diagnostic(formal: dict) -> str:
    messages = []
    nuscr = formal.get("nuscr") or {}
    for value in (
        nuscr.get("stderr"),
        (nuscr.get("check") or {}).get("stderr"),
        nuscr.get("diagnostic"),
        formal.get("diagnostic"),
        (formal.get("refinement") or {}).get("diagnostic"),
    ):
        if isinstance(value, str) and value.strip() and value.strip() not in messages:
            messages.append(value.strip())
    return "\n".join(messages) or "Formal validation did not pass."


def _formal_repair(formal: dict) -> str:
    diagnostic = _formal_diagnostic(formal)
    if "reachable but not unavoidable" in diagnostic:
        return (
            "nuScr balance requires each reachable role to remain unavoidable "
            "across the relevant alternatives. Notify that role on every "
            "branch, or remove the optional recurring path that makes the role "
            "reachable only on some executions. Do not add rejection branches "
            "or business preconditions that the source does not require."
        )
    return (
        "Correct the exact formal defect without removing source obligations "
        "or adding unsupported business requirements."
    )


def _assessment_score(assessment: dict | None) -> dict | None:
    if not isinstance(assessment, dict):
        return None
    score = assessment.get("score")
    if isinstance(score, dict):
        return score
    aggregate = assessment.get("aggregate")
    if isinstance(aggregate, dict):
        score = aggregate.get("score")
        if isinstance(score, dict):
            return score
    return assessment


def _quality(
        formal: dict, assessment: dict | None,
        must_requirement_ids: set[str]) -> dict:
    score = _assessment_score(assessment)
    if not score or not score.get("score_complete"):
        return {
            "formal_valid": bool(formal.get("valid")),
            "semantic_complete": False,
            "must_gaps": len(must_requirement_ids),
            "witness_failures": 10**9,
            "semantic_f1": None,
        }
    recall = {
        row.get("rid"): row.get("verdict")
        for row in score.get("recall_assessments", [])
    }
    return {
        "formal_valid": bool(formal.get("valid")),
        "semantic_complete": True,
        "must_gaps": sum(
            recall.get(rid) != "yes" for rid in must_requirement_ids),
        "witness_failures": sum(
            row.get("scope") != "external" and row.get("verdict") != "pass"
            for row in score.get("witnesses", [])),
        "semantic_f1": score.get("semantic_f1"),
    }


def _neutral_implementation_order_ids(score: dict) -> set[str]:
    """Identify compatible local-order choices that are not business additions."""
    return {
        str(row.get("commitment_id"))
        for row in score.get("precision_assessments", [])
        if ":control_dependency:" in str(row.get("commitment_id"))
        and row.get("grounding") != "yes"
        and row.get("compatibility") == "yes"
    }


def _blocking_ungrounded_ids(score: dict) -> set[str]:
    neutral_order_ids = _neutral_implementation_order_ids(score)
    return {
        str(row.get("commitment_id"))
        for row in score.get("precision_assessments", [])
        if row.get("grounding") in {"no", "unknown", None}
        and row.get("commitment_id") not in neutral_order_ids
    }


def _accept_proposal(proposal: dict, retained: dict | None) -> tuple[bool, str]:
    if retained is None:
        return True, "initial_candidate"
    if proposal["formal_valid"] and not retained["formal_valid"]:
        return True, "formal_validity_improved"
    if retained["formal_valid"] and not proposal["formal_valid"]:
        return False, "formal_validity_regressed"
    if proposal["semantic_complete"] and not retained["semantic_complete"]:
        return True, "semantic_assessment_became_complete"
    if retained["semantic_complete"] and not proposal["semantic_complete"]:
        return False, "semantic_assessment_regressed"
    if proposal["must_gaps"] < retained["must_gaps"]:
        return True, "must_requirement_coverage_improved"
    if proposal["must_gaps"] > retained["must_gaps"]:
        return False, "must_requirement_coverage_regressed"
    if proposal["witness_failures"] < retained["witness_failures"]:
        return True, "protocol_witnesses_improved"
    if proposal["witness_failures"] > retained["witness_failures"]:
        return False, "protocol_witnesses_regressed"
    proposal_f1 = proposal["semantic_f1"]
    retained_f1 = retained["semantic_f1"]
    if proposal_f1 is not None and (
            retained_f1 is None or proposal_f1 >= retained_f1):
        return True, "semantic_f1_not_lower"
    return False, "semantic_f1_regressed"


def compose_faithful_valid_gate(
        formal: dict, assessment: dict | None,
        must_requirement_ids: set[str] | None = None) -> dict:
    """Return one fail-closed gate while preserving all diagnostic dimensions."""
    score = _assessment_score(assessment)
    reasons = []
    if not formal.get("valid"):
        reasons.append("formal_validation_failed")
    if not score or not score.get("score_complete"):
        reasons.append("semantic_assessment_incomplete")
    else:
        blocking_ungrounded_ids = _blocking_ungrounded_ids(score)
        recall_rows = score.get("recall_assessments", [])
        required_rows = (
            [row for row in recall_rows
             if row.get("rid") in must_requirement_ids]
            if must_requirement_ids is not None else recall_rows
        )
        if any(
                row.get("verdict") != "yes"
                for row in required_rows):
            reasons.append("must_requirements_not_fully_covered")
        if any(
                row.get("commitment_id") in blocking_ungrounded_ids
                for row in score.get("precision_assessments", [])):
            reasons.append("commitments_not_fully_grounded")
        if any(
                row.get("compatibility") != "yes"
                for row in score.get("precision_assessments", [])):
            reasons.append("commitments_not_fully_compatible")
        if any(
                row.get("scope") != "external"
                and row.get("verdict") != "pass"
                for row in score.get("witnesses", [])):
            reasons.append("protocol_witnesses_not_all_passed")
        harmful_ungrounded = [
            row for row in score.get("ungrounded_additions", [])
            if row.get("evidence_id") in blocking_ungrounded_ids
        ]
        if (
                score.get("contradictions")
                or harmful_ungrounded
                or score.get("overconstraints")):
            reasons.append("semantic_fault_findings_present")
    return {
        "version": REPAIR_TO_GATE_VERSION,
        "passed": not reasons,
        "reasons": reasons,
        "semantic_f1": score.get("semantic_f1") if score else None,
        "recall": score.get("recall") if score else None,
        "precision": score.get("precision") if score else None,
        "formal_valid": bool(formal.get("valid")),
        "must_requirement_ids": (
            sorted(must_requirement_ids)
            if must_requirement_ids is not None else None),
        "neutral_implementation_order_ids": (
            sorted(_neutral_implementation_order_ids(score))
            if score else []),
        "blocking_ungrounded_ids": (
            sorted(_blocking_ungrounded_ids(score)) if score else []),
    }


def build_learning_points(
        item: Item, candidate: str, formal: dict, inventory: dict | None,
        assessment: dict | None, inventory_error: str | None = None,
) -> list[LearningPoint]:
    """Convert exact formal and semantic failures into repair instructions."""
    points = []
    if not formal.get("valid"):
        points.append(LearningPoint(
            kind="formal",
            evidence_id="formal-validation",
            source="nuScr and refinement validation",
            problem=_formal_diagnostic(formal),
            repair=_formal_repair(formal),
            preserve="Preserve every source obligation already represented.",
        ))
    if inventory_error:
        points.append(LearningPoint(
            kind="inventory",
            evidence_id="commitment-inventory",
            source="deterministic candidate inventory",
            problem=inventory_error,
            repair=(
                "Trace each unknown guard name to its message sender and receiver. "
                "Move the choice to a role that observes the value, or send the "
                "needed value to the deciding role before the choice."
            ),
            preserve=(
                "Preserve the required threshold, branch outcomes, approvals, "
                "and final-report ordering."
            ),
        ))

    score = _assessment_score(assessment)
    if not score:
        return points

    requirements = {
        row["rid"]: row for row in item.annotation["requirements"]
        if row["scope"] == "protocol"
    }
    for row in score.get("recall_assessments", []):
        if row.get("verdict") == "yes":
            continue
        requirement = requirements.get(row.get("rid"), {})
        points.append(LearningPoint(
            kind="missing_or_partial_requirement",
            evidence_id=str(row.get("rid", "")),
            source=str(requirement.get("source_quote", "")),
            problem=str(row.get("explanation", "")),
            repair=(
                "Add or correct only the messages, ordering, branch, or guard "
                "needed to implement this source obligation."
            ),
            preserve=(
                "Preserve every other requirement currently assessed as fully "
                "covered."
            ),
        ))

    units = {
        row["commitment_id"]: row
        for row in (inventory or {}).get("units", [])
    }
    blocking_ungrounded_ids = _blocking_ungrounded_ids(score)
    for row in score.get("precision_assessments", []):
        commitment_id = row.get("commitment_id")
        unit = units.get(commitment_id, {})
        if (
                commitment_id in blocking_ungrounded_ids):
            points.append(LearningPoint(
                kind="ungrounded_commitment",
                evidence_id=str(commitment_id or ""),
                source=str(unit.get("anchor", "")),
                problem=str(row.get("explanation", "")),
                repair=(
                    "Remove this commitment or replace it with the narrowest "
                    "source-grounded implementation."
                ),
                preserve=(
                    "Preserve required behavior that does not depend on this "
                    "unsupported commitment."
                ),
            ))
        if row.get("compatibility") != "yes":
            points.append(LearningPoint(
                kind="incompatible_commitment",
                evidence_id=str(commitment_id or ""),
                source=str(unit.get("anchor", "")),
                problem=str(row.get("explanation", "")),
                repair=(
                    "Correct this commitment so it preserves every required and "
                    "permitted behavior in the original intent."
                ),
                preserve=(
                    "Preserve all grounded commitments and reachable required "
                    "outcomes."
                ),
            ))
    witnesses = {
        row["wid"]: row for row in item.annotation["witnesses"]
    }
    for row in score.get("witnesses", []):
        if row.get("scope") == "external" or row.get("verdict") == "pass":
            continue
        witness = witnesses.get(row.get("wid"), {})
        points.append(LearningPoint(
            kind="failed_protocol_witness",
            evidence_id=str(row.get("wid", "")),
            source=str(witness.get("description", "")),
            problem=str(row.get("explanation", "")),
            repair=(
                "Change the protocol so this required allow or reject scenario "
                "has the expected result."
            ),
            preserve=(
                "Preserve all passing witnesses and fully covered requirements."
            ),
        ))
    return points


def render_learning_points(
        points: list[LearningPoint], score: dict | None = None) -> str:
    lines = [
        "=== STRUCTURED LEARNING POINTS ===",
        "Repair every listed problem. Preserve all unlisted covered behavior.",
    ]
    if score:
        lines.append(
            "Current semantic metrics: "
            f"F1={score.get('semantic_f1')}, recall={score.get('recall')}, "
            f"precision={score.get('precision')}."
        )
    for index, point in enumerate(points, 1):
        lines.extend([
            "",
            f"Learning point {index}",
            f"kind: {point.kind}",
            f"evidence_id: {point.evidence_id}",
            f"source_or_anchor: {point.source}",
            f"problem: {point.problem}",
            f"required_repair: {point.repair}",
            f"preserve: {point.preserve}",
        ])
    return "\n".join(lines)


def run_repair_to_gate(
        item: Item, initial_candidate: str, *, generate: Generate,
        validate: Validate, assess: Assess, max_repairs: int = 3,
        checkpoint: Checkpoint | None = None,
) -> dict:
    """Repair one candidate until the combined gate passes or budget ends."""
    if max_repairs < 0:
        raise ValueError("max_repairs must be nonnegative")
    proposal = initial_candidate
    attempts = []
    retained = None
    retained_quality = None
    retained_points = None
    must_requirement_ids = {
        row["rid"] for row in item.annotation["requirements"]
        if row["scope"] == "protocol" and row["priority"] == "must"
    }
    for round_no in range(max_repairs + 1):
        formal = validate(proposal)
        if not isinstance(formal, dict) or type(formal.get("valid")) is not bool:
            raise ValueError("validate must return a formal result with valid bool")
        inventory = None
        inventory_error = None
        assessment = None
        try:
            inventory = extract_commitments(proposal)
        except InventoryError as exc:
            inventory_error = str(exc)
        if inventory is not None:
            assessment = assess(item, proposal, inventory, round_no)
            if not isinstance(assessment, dict):
                raise ValueError("assess must return a result object")
        gate = compose_faithful_valid_gate(
            formal, assessment, must_requirement_ids)
        points = build_learning_points(
            item, proposal, formal, inventory, assessment, inventory_error)
        quality = _quality(formal, assessment, must_requirement_ids)
        accepted, acceptance_reason = _accept_proposal(
            quality, retained_quality)
        if gate["passed"]:
            accepted, acceptance_reason = True, "combined_gate_passed"
        if accepted:
            retained = proposal
            retained_quality = quality
            retained_points = points
        attempt = {
            "round": round_no,
            "candidate_sha256": digest(proposal.encode()),
            "candidate": proposal,
            "formal": formal,
            "inventory_error": inventory_error,
            "assessment": assessment,
            "gate": gate,
            "learning_points": [asdict(point) for point in points],
            "quality": quality,
            "accepted": accepted,
            "acceptance_reason": acceptance_reason,
            "retained_candidate_sha256": (
                digest(retained.encode()) if retained is not None else None),
        }
        attempts.append(attempt)
        if checkpoint:
            checkpoint(attempt)
        if gate["passed"]:
            return {
                "schema_version": 1,
                "version": REPAIR_TO_GATE_VERSION,
                "status": "passed",
                "repairs_used": round_no,
                "max_repairs": max_repairs,
                "final_candidate": proposal,
                "final_candidate_sha256": digest(proposal.encode()),
                "attempts": attempts,
            }
        if round_no == max_repairs:
            break
        if retained is None or retained_points is None:
            raise RuntimeError("repair loop has no retained candidate")
        retained_attempt = next(
            row for row in reversed(attempts) if row["accepted"])
        feedback = render_learning_points(
            retained_points,
            _assessment_score(retained_attempt["assessment"]))
        if not accepted:
            feedback += (
                "\n\n=== REJECTED PROPOSAL ===\n"
                f"The last proposal was rejected because {acceptance_reason}. "
                "Revise the retained candidate instead. Do not reintroduce "
                "requirements or witnesses that the rejected proposal lost."
            )
        attempt["repair_feedback"] = feedback
        response = generate(Request(
            intent=item.intent,
            stage="faithfulness_repair",
            round=round_no + 1,
            candidate=retained,
            feedback=feedback,
        ))
        attempt["generation"] = {
            "error": response.error,
            "tokens_in": response.tokens_in,
            "tokens_out": response.tokens_out,
            "next_candidate_sha256": (
                digest(response.text.encode()) if response.text else None),
        }
        if checkpoint:
            checkpoint(attempt)
        if response.error:
            return {
                "schema_version": 1,
                "version": REPAIR_TO_GATE_VERSION,
                "status": "generation_failed",
                "repairs_used": round_no,
                "max_repairs": max_repairs,
                "error": response.error,
                "attempts": attempts,
            }
        if response.text == retained:
            return {
                "schema_version": 1,
                "version": REPAIR_TO_GATE_VERSION,
                "status": "no_progress",
                "repairs_used": round_no + 1,
                "max_repairs": max_repairs,
                "final_candidate": retained,
                "final_candidate_sha256": digest(retained.encode()),
                "attempts": attempts,
            }
        proposal = response.text
    if retained is None:
        raise RuntimeError("repair loop ended without a retained candidate")
    return {
        "schema_version": 1,
        "version": REPAIR_TO_GATE_VERSION,
        "status": "budget_exhausted",
        "repairs_used": max_repairs,
        "max_repairs": max_repairs,
        "final_candidate": retained,
        "final_candidate_sha256": digest(retained.encode()),
        "attempts": attempts,
    }
