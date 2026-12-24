"""Budgeted fixed-input experiment with a separate final-oracle boundary."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from typing import Callable

from experiments.intent_loop.benchmark.dataset import (
    Item, digest, json_digest, validate_approval,
)
from experiments.intent_loop.benchmark.grading import (
    POLICY_VERSION, compare_grades, grade,
)

CONDITIONS = ("one_shot", "compiler_repair", "faithfulness_repair",
              "generic_revision")
GENERIC_FEEDBACK = (
    "Review this protocol against the original intent. Suggest improvements "
    "without adding new stakeholder requirements. Check completeness and "
    "consistency. Do not use any held-out checklist or reference protocol."
)
FAITHFULNESS_FEEDBACK = (
    "Independently extract atomic obligations from the original intent. "
    "For each, cite executable protocol or refinement evidence; identify "
    "omissions, contradictions, unsupported restrictions and additions. "
    "Separate external facts from protocol obligations. Suggest concrete "
    "repairs without adding requirements. Do not use a held-out checklist."
)


@dataclass(frozen=True)
class Request:
    """Only public intent and this arm's own history reach the generator."""
    intent: str
    stage: str
    round: int
    candidate: str = ""
    feedback: str = ""


@dataclass(frozen=True)
class Response:
    text: str = ""
    error: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    usd: float | None = None

    def __post_init__(self) -> None:
        if self.error is not None and (not isinstance(self.error, str)
                                       or not self.error.strip()):
            raise ValueError("Response error must be nonempty")
        if not isinstance(self.text, str) or (not self.error and not self.text.strip()):
            raise ValueError("Response needs content or an explicit failure")
        for name in ("tokens_in", "tokens_out"):
            value = getattr(self, name)
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError(f"Invalid usage: {name}")
        if self.usd is not None and (isinstance(self.usd, bool)
                                     or not math.isfinite(self.usd) or self.usd < 0):
            raise ValueError("Invalid usage: usd")


@dataclass(frozen=True)
class Validation:
    structure: bool
    refinements: bool
    diagnostic: str

    def __post_init__(self) -> None:
        if type(self.structure) is not bool or type(self.refinements) is not bool:
            raise ValueError("Validity flags must be booleans")
        if not isinstance(self.diagnostic, str):
            raise ValueError("Validation diagnostic must be text")

    @property
    def valid(self) -> bool:
        return self.structure and self.refinements


Generate = Callable[[Request], Response]
Judge = Callable[[Item, str], dict]
Validate = Callable[[str, bool], Validation]


def compiler_validator(candidate: str, require_guards: bool) -> Validation:
    """Optional real local toolchain adapter; never a model call."""
    from experiments.seam_bench.eval.validity import validate
    from experiments.seam_bench.t0.artifact_validation import validate_artifact
    from experiments.seam_bench.t0.drafter import split_guard_sidecar

    protocol, _sidecar = split_guard_sidecar(candidate)
    structure, message = validate(protocol)
    refinements, guard_message = validate_artifact(
        candidate, validate_fn=lambda _text: (True, ""),
        require_guard_sidecar=require_guards)
    diagnostic = "\n".join(text for text in (message, guard_message) if text)
    # Keep compiler feedback actionable without allowing verifier traces to
    # dominate the next model request.
    if len(diagnostic) > 12000:
        diagnostic = diagnostic[:9000] + "\n...[diagnostic truncated]...\n" + diagnostic[-3000:]
    return Validation(structure, refinements, diagnostic)


def _write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


def _append(path: Path, value: object) -> None:
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(value, ensure_ascii=False) + "\n")


def _cost(events: list[dict]) -> dict:
    result: dict = {"requests": len(events)}
    for key in ("tokens_in", "tokens_out", "usd"):
        values = [e["response"][key] for e in events]
        result[key] = sum(values) if all(v is not None for v in values) else None
        result[f"{key}_known_subtotal"] = sum(v for v in values if v is not None)
    return result


def summarize(cells: list[dict]) -> dict:
    """All cells, including failed generations and unknown grades, count."""
    arms = {}
    for condition in CONDITIONS:
        rows = [c for c in cells if c["condition"] == condition]
        n = len(rows)
        if not n:
            raise ValueError(f"No attempted cells for {condition}")
        valid = sum(c["valid"] for c in rows)
        successes = sum(c["valid_and_faithful"] for c in rows)
        costs = [c["cost"] for c in rows]
        arms[condition] = {
            "attempted": n,
            "structurally_valid": sum(c["validation"]["structure"] for c in rows),
            "refinement_valid": sum(c["validation"]["refinements"] for c in rows),
            "valid": valid,
            "valid_and_faithful": successes,
            "yield": successes / n,
            "faithful_given_valid": successes / valid if valid else None,
            "failed_cells": sum(c["error"] is not None for c in rows),
            "grading_errors": sum(c["grading_error"] is not None for c in rows),
            "unknown_final_grades": sum(c["grade"] is None for c in rows),
            "requests": sum(c["requests"] for c in costs),
            "cost_includes_failed_attempts": True,
        }
        graded = [c["grade"] for c in rows if c["grade"] is not None]
        if graded:
            arms[condition]["faithfulness_metrics"] = {
                "graded": len(graded),
                "coverage_recall_mean": sum(
                    g["coverage_recall"] for g in graded) / len(graded),
                "coverage_all_yes_rate": sum(
                    all(r["verdict"] == "yes" for r in g["coverage"])
                    for g in graded) / len(graded),
                "witness_all_pass_rate": sum(
                    all(w["verdict"] == "pass" for w in g["witnesses"]
                        if w.get("scope") != "external")
                    for g in graded) / len(graded),
                "witness_rate_scope": "Protocol and mixed witnesses only; external truth not assessed",
                "denominator_note": "These diagnostic rates condition on graded cells; yield and paired comparisons retain every attempted cell",
                "no_contradictions_rate": sum(
                    not g["contradictions"] for g in graded) / len(graded),
                "no_ungrounded_additions_rate": sum(
                    not g["ungrounded_additions"] for g in graded) / len(graded),
                "no_overconstraints_rate": sum(
                    not g["overconstraints"] for g in graded) / len(graded),
                "must_requirements_satisfied_rate": sum(
                    not g["must_unmet"] for g in graded) / len(graded),
            }
        for key in ("tokens_in", "tokens_out", "usd"):
            values = [c[key] for c in costs]
            arms[condition][key] = (sum(values)
                                   if all(v is not None for v in values) else None)
            arms[condition][f"{key}_known_subtotal"] = sum(
                c[f"{key}_known_subtotal"] for c in costs)
    paired = {}
    by_arm = {arm: {(c["item_id"], c["trial"]): c for c in cells
                    if c["condition"] == arm} for arm in CONDITIONS}
    baseline = by_arm["one_shot"]
    for arm in CONDITIONS[1:]:
        if by_arm[arm].keys() != baseline.keys():
            raise ValueError("Unpaired trial matrix")
        wins = losses = 0
        directions = ("improved", "unchanged", "worsened", "mixed", "unknown")
        semantic = dict.fromkeys(directions, 0)
        validity = dict.fromkeys(directions, 0)
        for key, first in baseline.items():
            last = by_arm[arm][key]
            before = first["valid_and_faithful"]
            after = last["valid_and_faithful"]
            wins += after and not before
            losses += before and not after
            failed = any(c.get("error") is not None or c.get("grading_error") is not None
                         for c in (first, last))
            direction = "unknown" if failed else compare_grades(first["grade"], last["grade"])
            semantic[direction] += 1
            # Compiler validity is not semantic evidence. Compare its two
            # independent booleans, never trade one off against the other.
            if any(c.get("error") is not None for c in (first, last)):
                validity["unknown"] += 1
            else:
                delta = [int(last["validation"][k]) - int(first["validation"][k])
                         for k in ("structure", "refinements")]
                up, down = any(d > 0 for d in delta), any(d < 0 for d in delta)
                direction = ("mixed" if up and down else "improved" if up
                             else "worsened" if down else "unchanged")
                validity[direction] += 1
        paired[arm] = {"n": len(baseline), "wins": wins, "regressions": losses,
                       "delta_percentage_points": 100 * (wins - losses) / len(baseline),
                       "semantic_change": semantic,
                       "compiler_validity_change": validity}
    return {"policy_version": POLICY_VERSION, "arms": arms,
            "paired_vs_one_shot": paired,
            "paired_comparison_policy": (
                "All pairs remain in n. Errors, unknown verdicts, or incompatible "
                "policy/annotation/IDs give unknown semantic change. Otherwise compare "
                "every protocol requirement (no < partial < yes), protocol/mixed "
                "witness (fail < pass), and exact finding membership separately in "
                "each semantic fault category. Improved means at least one gain "
                "and no loss; worsened is its converse; mixed has both; unchanged "
                "has neither. Reworded/replaced findings count as removal plus "
                "addition (conservatively mixed), not semantic equivalence; a smaller "
                "fault count never compensates for a new fault. External-only "
                "witnesses are not assessed, not passed. Compiler structure and "
                "refinement validity are compared separately from semantics. "
                "Full valid-and-faithful yield wins/regressions are retained."
            ),
            "uncertainty": "Descriptive only; calibration fixtures do not estimate model improvement"}


def run(items: tuple[Item, ...], *, generate: Generate, judge: Judge,
        validate: Validate, out: Path, revisions: int = 2, trials: int = 1,
        fixture: bool = False, generator_id: str, judge_id: str,
        validator_id: str, frozen_config: dict,
        initial_drafts: dict[tuple[str, int], Response] | None = None,
        nuscr_validate: Callable[[str], dict] | None = None) -> dict:
    """Persist an auditable paired run, without configuring any API transport.

    Semantic and generic arms use exactly the same revision and critique
    request allowance. This matches opportunities, NOT tokens or dollars.
    Final judgments never influence stopping, candidate selection or prompts.
    Expected adapter failures must return Response(error=..., usage...).
    Unexpected exceptions propagate, leaving a manifest marked incomplete.

    ``nuscr_validate``, when given, is called exactly once per distinct
    final candidate (deduped by SHA-256, mirroring the judging dedupe
    below), strictly AFTER every arm's compiler-facing final validation
    has already been computed. It is a SEPARATE, honest, non-repair
    record (``cell["nuscr_validation"]`` / ``nuscr_validations.jsonl``):
    it never feeds ``validate`` and ``validate`` never substitutes for
    it. See ``nuscr_validation.py`` for what "unavailable" means there.
    """
    if type(revisions) is not int or revisions < 0 or type(trials) is not int or trials < 1:
        raise ValueError("revisions must be nonnegative; trials must be positive")
    if not items or len({i.item_id for i in items}) != len(items):
        raise ValueError("Need nonempty, unique items")
    if not all(isinstance(s, str) and s.strip()
               for s in (generator_id, judge_id, validator_id)):
        raise ValueError("All adapter identities are required")
    for item in items:
        validate_approval(item.annotation, allow_draft=fixture)
    # Exclusive creation prevents accidental overwrites of prior evidence.
    out.mkdir(parents=True, exist_ok=False)
    manifest = {
        "schema_version": 2, "policy_version": POLICY_VERSION,
        "status": "incomplete", "fixture": fixture,
        "started": datetime.now(timezone.utc).isoformat(),
        "generator": generator_id, "judge": judge_id, "validator": validator_id,
        "conditions": CONDITIONS, "trials": trials, "revision_cap": revisions,
        "paired_initial": True,
        "final_selection": (
            "last validity-preserving candidate; compiler validation only, "
            "never oracle-selected"
        ),
        "revision_acceptance": (
            "A revision that would regress a valid candidate to invalid is "
            "recorded but rejected; invalid candidates may still be replaced "
            "to recover validity."
        ),
        "semantic_generic_budget": "equal critique/revision request allowances, not equal tokens or USD",
        "frozen_config": frozen_config, "config_sha256": json_digest(frozen_config),
        "feedback_prompts": {"generic": GENERIC_FEEDBACK,
                             "faithfulness": FAITHFULNESS_FEEDBACK},
        "refinement_feedback_scope": "Validate emitted sidecars only during generation; final required-guards validation occurs after ALL generation and before grading.",
        "nuscr_validation_enabled": nuscr_validate is not None,
        "nuscr_validation_scope": "Separate, honest, non-repair record computed after every final validation; never substitutes for or falls back from the compiler validator above." if nuscr_validate is not None else None,
        "annotations": [i.annotation for i in items],
        "annotation_sha256": json_digest([i.annotation for i in items]),
        "harness_sha256": {
            path.name: digest(path.read_bytes())
            for path in sorted(Path(__file__).parent.glob("*.py"))},
        "sources": {i.item_id: i.intent for i in items},
        "cost_note": "Shared draft attributed to every arm; physically requested once per item/trial unless explicitly reused from a frozen run (reused drafts are excluded from physical generation cost). Final judging cached per item/candidate and accounted separately.",
    }
    _write(out / "manifest.json", manifest)
    cells = []
    physical_events: list[dict] = []
    pending: list[tuple[Item, dict, str | None]] = []

    def call(request: Request, cell_id: str) -> dict:
        _append(out / "requests.jsonl", {"cell": cell_id, **asdict(request)})
        response = generate(request)
        event = {"cell": cell_id, "request": asdict(request),
                 "response": asdict(response)}
        _append(out / "events.jsonl", event)
        physical_events.append(event)
        return event

    for item in items:
        for trial in range(1, trials + 1):
            draft_request = Request(item.intent, "draft", 0)
            if initial_drafts is None:
                initial = call(draft_request, f"{item.item_id}:{trial}:shared")
            else:
                response = initial_drafts[(item.item_id, trial)]
                initial = {"cell": f"{item.item_id}:{trial}:shared",
                           "request": asdict(draft_request),
                           "response": asdict(response), "reused": True}
                _append(out / "events.jsonl", initial)
            for condition in CONDITIONS:
                cell_id = f"{item.item_id}:{trial}:{condition}"
                events = [initial]
                error = initial["response"]["error"]
                candidate = initial["response"]["text"] if not error else None
                validation = (validate(candidate, False) if candidate
                              else Validation(False, False, "No candidate"))
                attempts = []
                rejected_feedback = ""
                if candidate:
                    attempts.append({"round": 0, "candidate": candidate,
                                     "validation": asdict(validation),
                                     "accepted": True})
                    _append(out / "attempts.jsonl", {"cell": cell_id, **attempts[-1]})
                if condition != "one_shot" and not error:
                    for round_no in range(1, revisions + 1):
                        if condition == "compiler_repair" and validation.valid:
                            break
                        feedback = validation.diagnostic + rejected_feedback
                        if condition in {"faithfulness_repair", "generic_revision"}:
                            semantic = condition == "faithfulness_repair"
                            review = call(Request(
                                item.intent,
                                "faithfulness_feedback" if semantic else "generic_feedback",
                                round_no, candidate or "",
                                (FAITHFULNESS_FEEDBACK if semantic else GENERIC_FEEDBACK)
                                + rejected_feedback), cell_id)
                            events.append(review)
                            error = review["response"]["error"]
                            if error:
                                break
                            feedback += "\n" + review["response"]["text"]
                        revised = call(Request(item.intent, condition, round_no,
                                               candidate or "", feedback), cell_id)
                        events.append(revised)
                        error = revised["response"]["error"]
                        if error:
                            break
                        revised_candidate = revised["response"]["text"]
                        revised_validation = validate(
                            revised_candidate, False)
                        accepted = not (validation.valid and
                                        not revised_validation.valid)
                        if accepted:
                            candidate = revised_candidate
                            validation = revised_validation
                            rejection_reason = None
                            rejected_feedback = ""
                        else:
                            rejection_reason = (
                                "revision rejected because it regressed a "
                                "valid candidate to invalid"
                            )
                            rejected_feedback = (
                                "\n=== LAST REJECTED PROPOSAL (not the current artifact) ===\n"
                                f"sha256: {digest(revised_candidate.encode())}\n"
                                f"{revised_candidate[:4000]}\n"
                                "=== REJECTION DIAGNOSTICS ===\n"
                                f"{revised_validation.diagnostic[:4000]}\n"
                                "Do not repeat this invalid proposal. Repair the cause "
                                "while preserving the current artifact's valid behavior.\n")
                        attempt = {
                            "round": round_no,
                            "candidate": revised_candidate,
                            "validation": asdict(revised_validation),
                            "accepted": accepted,
                        }
                        if rejection_reason:
                            attempt["rejection_reason"] = rejection_reason
                        attempts.append(attempt)
                        _append(out / "attempts.jsonl", {"cell": cell_id, **attempts[-1]})
                cell = {"item_id": item.item_id, "family": item.family,
                        "split": item.split, "trial": trial, "condition": condition,
                        "error": error, "attempts": attempts,
                        "repair_validation": asdict(validation),
                        "candidate_sha256": digest(candidate.encode()) if candidate else None,
                        "validation": asdict(validation), "valid": validation.valid,
                        "grade": None, "grading_error": None,
                        "valid_and_faithful": False,
                        "nuscr_validation": None,
                        "cost": _cost(events)}
                pending.append((item, cell, candidate))

    # Finish all drafting first, so even a stateful generator cannot see
    # final-grader results from earlier items through this interface.
    # Oracle-required guard presence is a FINAL check, never a repair signal.
    for item, cell, candidate in pending:
        if candidate is not None:
            final_validation = validate(candidate, item.requires_guards)
            cell["validation"] = asdict(final_validation)
            cell["valid"] = final_validation.valid
            _append(out / "final_validations.jsonl", {
                "item_id": item.item_id, "trial": cell["trial"],
                "condition": cell["condition"],
                "candidate_sha256": cell["candidate_sha256"],
                "require_guards": item.requires_guards,
                "validation": asdict(final_validation)})
    # A further, SEPARATE, honest validation record: real Docker nuScr
    # well-formedness/balance + all-role coinductive-full projection.
    # Deduped by candidate SHA-256 so byte-identical candidates across
    # trials/conditions are not re-checked. Never feeds `validate`/repair
    # feedback above, and is computed only after every final validation.
    if nuscr_validate is not None:
        nuscr_cache: dict[str, dict] = {}
        for item, cell, candidate in pending:
            if candidate is not None:
                csha = cell["candidate_sha256"]
                if csha not in nuscr_cache:
                    nuscr_cache[csha] = nuscr_validate(candidate)
                record = nuscr_cache[csha]
                cell["nuscr_validation"] = record
                _append(out / "nuscr_validations.jsonl", {
                    "item_id": item.item_id, "trial": cell["trial"],
                    "condition": cell["condition"],
                    "candidate_sha256": csha, "nuscr_validation": record})
    judge_usage = []
    judgments: dict[tuple[str, str], dict] = {}
    for item, cell, candidate in pending:
        if candidate is not None:
            key = (item.item_id, digest(candidate.encode()))
            if key not in judgments:
                judgments[key] = judge(item, candidate)
                usage = judgments[key].get("usage", {})
                Response(text="usage validation", **{
                    name: usage.get(name) for name in ("tokens_in", "tokens_out", "usd")})
                judge_usage.append({"response": {
                    name: usage.get(name) for name in ("tokens_in", "tokens_out", "usd")}})
            raw_grade = judgments[key]
            if raw_grade.get("judge") != judge_id:
                raise ValueError("Judge identity differs from frozen manifest")
            _append(out / "judgments.jsonl",
                    {"item_id": item.item_id, "trial": cell["trial"],
                     "condition": cell["condition"], "judgment": raw_grade})
            grading_error = raw_grade.get("error")
            if grading_error is not None:
                if not isinstance(grading_error, str) or not grading_error.strip():
                    raise ValueError("Final grading error must be nonempty")
                cell["grading_error"] = grading_error
            else:
                cell["grade"] = grade(item, candidate, raw_grade)
            cell["valid_and_faithful"] = (
                cell["error"] is None and cell["valid"]
                and cell["grade"] is not None and cell["grade"]["faithful"])
        cells.append(cell)
        _append(out / "cells.jsonl", cell)
    summary = summarize(cells)
    summary["fixture"] = fixture
    summary["empirical_claim_allowed"] = False
    summary["physical_generation_cost"] = _cost(physical_events)
    summary["final_judging_cost"] = _cost(judge_usage)
    _write(out / "summary.json", summary)
    manifest["status"] = "complete"
    _write(out / "manifest.json", manifest)
    return summary
