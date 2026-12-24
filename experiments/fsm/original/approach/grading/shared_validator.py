"""Validate Copilot judgments and aggregate complete single-attempt GCG/GCR."""
from collections import Counter, defaultdict
from datetime import datetime
import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VERSION = "copilot-c1-gcg-gcr-audit-v1"
STATUSES = {"achieved", "not_achieved", "not_applicable", "not_assessable"}


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False).encode()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def conjunction(values):
    if any(value is False for value in values):
        return False
    return None if any(value is None for value in values) else True


def disjunction(values):
    if any(value is True for value in values):
        return True
    return None if any(value is None for value in values) else False


def truth(value):
    if value is not None and type(value) is not bool:
        raise ValueError("A metric must be boolean or null")
    return value


def validate_judgment(judgment, requirements, evidence):
    identifiers = [goal["id"] for goal in judgment["goals"]]
    if len(identifiers) != len(set(identifiers)) or set(identifiers) != set(requirements):
        raise ValueError("Every source-grounded goal must be judged exactly once")
    inputs = {record["id"]: record for record in evidence["actual_role_inputs"]}
    outputs = {record["id"]: record for record in evidence["actual_role_outputs"]}
    statuses = []
    for goal in judgment["goals"]:
        status = goal["status"]
        if status not in STATUSES or not isinstance(goal["reason"], str) or not goal["reason"].strip():
            raise ValueError("Invalid goal status or missing reason")
        if (status == "not_applicable"
                and requirements[goal["id"]]["conditional"].split(";", 1)[0].strip().casefold() == "always"):
            raise ValueError("An unconditional goal cannot be inapplicable")
        if any(type(index) is not int or not 1 <= index <= len(evidence["events"])
               for index in goal["events"]):
            raise ValueError("Judge cited a missing delivered event")
        if any(identifier not in inputs for identifier in goal["inputs"]):
            raise ValueError("Judge cited a missing actual role input")
        if any(identifier not in outputs for identifier in goal["outputs"]):
            raise ValueError("Judge cited a missing authentic output")
        if status == "achieved" and not goal["events"] and not goal["inputs"]:
            raise ValueError("A communication milestone requires delivery, not only an output")
        statuses.append(False if status == "not_achieved" else
                        None if status == "not_assessable" else True)
    gcg = conjunction(statuses)
    if truth(judgment["gcg"]) is not gcg:
        raise ValueError("GCG disagrees with the complete per-goal ledger")
    parts = [gcg] + [truth(judgment[key]) for key in
                     ("policy_correct", "follow_through_complete", "terminal_outcome")]
    if truth(judgment["gcr"]) is not conjunction(parts):
        raise ValueError("GCR must be a conjunction within one attempt")
    if judgment["ordering"] not in {"conformant", "nonconformant", "not_assessable"}:
        raise ValueError("Invalid ordering assessment")
    if judgment["gcr"] is True and judgment["ordering"] == "nonconformant":
        raise ValueError("A known business-ordering failure cannot be a GCR success")
    if judgment["literal_c1_adherence"] not in {
        "consistent", "violated", "source_incompatible", "not_assessable"
    }:
        raise ValueError("Invalid literal C1 adherence field")
    if judgment["external_task_execution_verified"] is not False:
        raise ValueError("Message-only evidence does not establish external execution")
    if not judgment["cause"].strip() or not judgment["reason"].strip():
        raise ValueError("Missing explanation of the actual outcome")


def metrics(rows, prefix):
    result = {"n": len(rows)}
    for key in ("gcg", "gcr"):
        values = [row[f"{prefix}_{key}"] for row in rows]
        successes = sum(value is True for value in values)
        unknown = sum(value is None for value in values)
        result[key] = {"confirmed_successes": successes, "unknown": unknown,
                       "confirmed_failures": len(values) - successes - unknown,
                       "rate_confirmed": successes / len(values),
                       "identification_bounds": [successes / len(values),
                                                 (successes + unknown) / len(values)]}
    return result


def aggregate():
    preparation = read(ROOT / "preparation.json")
    binding = read(ROOT / "private-bindings.json")
    if preparation["version"] != VERSION or preparation["primary_slots"] != 720:
        raise ValueError("Unexpected prepared inventory")
    judgments, sources, requirements_by_case, conflicts = {}, {}, {}, {}
    cases = sorted({trial["case"] for trial in binding["trials"]})
    for case in cases:
        inventory = read(ROOT / "blind" / case / "inventory.json")
        path = ROOT / "judgments" / f"{case}.json"
        report = read(path)
        sources[str(path.relative_to(ROOT))] = hashlib.sha256(path.read_bytes()).hexdigest()
        if (report["version"] != VERSION or report["case"] != case or report["opinion_count"] != 1
                or report["primary_comparison_eligible"] is not False):
            raise ValueError("Unexpected case reviewer/instrument")
        requirements = {record["id"]: record for record in report["requirements"]}
        if len(requirements) != len(report["requirements"]) or not requirements:
            raise ValueError("Empty or duplicate requirement IDs")
        if not any(record["conditional"].split(";", 1)[0].strip().casefold() == "always"
                   for record in requirements.values()):
            raise ValueError("A whole-task audit requires an unconditional milestone")
        requirements_by_case[case] = list(requirements.values())
        conflicts[case] = report["source_conflicts"]
        expected = set(inventory["items"])
        actual = [judgment["item"] for judgment in report["judgments"]]
        if len(actual) != len(set(actual)) or set(actual) != expected:
            raise ValueError(f"Incomplete/duplicate review coverage: {case}")
        card = read(ROOT / "requirements" / f"{case}.json")
        card_id = card.pop("sha256")
        if hashlib.sha256(canonical(card)).hexdigest() != card_id:
            raise ValueError("Frozen requirement card changed")
        for judgment in report["judgments"]:
            identifier = judgment["item"]
            evidence = read(ROOT / "blind" / case / f"{identifier}.json")
            if hashlib.sha256(canonical(evidence)).hexdigest() != identifier:
                raise ValueError("Prepared evidence changed after verification")
            if evidence["requirements_card"] != card_id:
                raise ValueError("Judgment refers to another source requirement card")
            validate_judgment(judgment, requirements, evidence)
            if identifier in judgments:
                raise ValueError("Cross-case duplicate item identity")
            judgments[identifier] = judgment
    by_trial = defaultdict(list)
    for attempt in binding["attempts"]:
        by_trial[attempt["trial_id"]].append(attempt)
    rows = []
    for trial in binding["trials"]:
        attempts = sorted(by_trial[trial["trial_id"]], key=lambda record: record["attempt"])
        if [record["attempt"] for record in attempts] != list(range(1, len(attempts) + 1)):
            raise ValueError("Trial attempts are incomplete or not ordinal")
        if len(attempts) != len(trial["attempt_items"]):
            raise ValueError("Trial/attempt bindings disagree")
        votes = [judgments[attempt["item"]] for attempt in attempts]
        if not votes and trial["outcome"] != "construction_failure":
            raise ValueError("Only construction-failure slots may have no runtime judgment")
        first = votes[0] if votes else {"gcg": False, "gcr": False, "cause": "construction_failure"}
        old = any(attempt["old_diagnostic"]["interaction_success"] for attempt in attempts)
        row = {
            "trial_id": trial["trial_id"], "wave": trial["wave"], "source": trial["source"],
            "model": trial["model"], "case": trial["case"], "episode": trial["episode"],
            "run_name": trial["run_name"], "runtime_stop": trial["outcome"],
            "attempts": len(votes), "first_gcg": first["gcg"], "first_gcr": first["gcr"],
            "eventual_gcg": disjunction([vote["gcg"] for vote in votes]),
            "eventual_gcr": disjunction([vote["gcr"] for vote in votes]),
            "first_cause": first["cause"], "attempt_causes": [vote["cause"] for vote in votes],
            "old_diagnostic_pass": old, "attempt_items": trial["attempt_items"],
            "delivered_messages": sum(attempt["delivered_messages"] for attempt in attempts),
            "completed_role_calls": sum(attempt["completed_role_calls"] for attempt in attempts),
            "literal_c1_assessments": [vote["literal_c1_adherence"] for vote in votes],
        }
        rows.append(row)
    if len(rows) != 720 or len(judgments) != preparation["unique_judge_items"]:
        raise ValueError("Full primary coverage was not preserved")
    if sum(row["old_diagnostic_pass"] for row in rows) != 43:
        raise ValueError("Old diagnostic replay must reproduce43/720 exactly")
    final = read(ROOT.parent / "20261107_fsm_final" / "summary.json")
    deadlines = {record["source"] for record in final["deadline_classification_records"]}
    for row in rows:
        if row["source"] in deadlines:
            if row["runtime_stop"] != "infrastructure_or_harness_error":
                raise ValueError("Deadline classification changed unexpectedly")
            row["runtime_stop"] = "wall_time_budget_exhausted"
    if len(deadlines) != 12:
        raise ValueError("Unexpected deadline classification receipt")
    cells, case_rows = [], []
    for model, case in sorted({(row["model"], row["case"]) for row in rows}):
        group = [row for row in rows if (row["model"], row["case"]) == (model, case)]
        cells.append({"model": model, "case": case,
                      "first_attempt": metrics(group, "first"),
                      "eventual_single_attempt": metrics(group, "eventual"),
                      "old_diagnostic_passes": sum(row["old_diagnostic_pass"] for row in group),
                      "stops": dict(Counter(row["runtime_stop"] for row in group))})
    for case in cases:
        group = [row for row in rows if row["case"] == case]
        case_rows.append({"case": case, "first_attempt": metrics(group, "first"),
                          "eventual_single_attempt": metrics(group, "eventual"),
                          "old_diagnostic_passes": sum(row["old_diagnostic_pass"] for row in group),
                          "first_causes": dict(Counter(row["first_cause"] for row in group)),
                          "zero_delivery_slots": sum(not row["delivered_messages"] for row in group)})
    delta = {
        "old_false_new_gcg_true": [row["trial_id"] for row in rows
                                  if not row["old_diagnostic_pass"] and row["eventual_gcg"] is True],
        "old_false_new_gcr_true": [row["trial_id"] for row in rows
                                  if not row["old_diagnostic_pass"] and row["eventual_gcr"] is True],
        "old_true_new_gcr_false": [row["trial_id"] for row in rows
                                  if row["old_diagnostic_pass"] and row["eventual_gcr"] is False],
        "old_true_new_gcr_unknown": [row["trial_id"] for row in rows
                                    if row["old_diagnostic_pass"] and row["eventual_gcr"] is None],
    }
    macro = {}
    for endpoint in ("first_attempt", "eventual_single_attempt"):
        macro[endpoint] = {key: sum(cell[endpoint][key]["rate_confirmed"] for cell in cells) / len(cells)
                           for key in ("gcg", "gcr")}
    summary = {
        "version": VERSION, "created_at": datetime.now().astimezone().isoformat(),
        "purpose": "User-requested source-grounded Copilot semantic audit, not a calibrated primary comparison.",
        "primary_comparison_eligible": False, "opinions_per_unique_item": 1,
        "trials": len(rows), "actual_attempts": sum(row["attempts"] for row in rows),
        "unique_items_reviewed": len(judgments),
        "first_attempt": metrics(rows, "first"),
        "eventual_single_attempt": metrics(rows, "eventual"),
        "equal_cell_macro": macro, "cases": case_rows, "cells": cells,
        "actual_runtime_stops": dict(Counter(row["runtime_stop"] for row in rows)),
        "zero_delivery_slots": sum(not row["delivered_messages"] for row in rows),
        "old_diagnostic_passes": sum(row["old_diagnostic_pass"] for row in rows),
        "scoring_delta": {key: {"n": len(value), "trial_ids": value} for key, value in delta.items()},
        "source_conflicts": conflicts, "review_source_sha256": sources,
        "rubric_sha256": hashlib.sha256((ROOT / "rubric.json").read_bytes()).hexdigest(),
        "aggregator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "limits": [
            "One fallible Copilot semantic opinion per unique attempt; no human or three-opinion calibration.",
            "Historical C5 canonical scores were not regraded with this source-C1 audit rubric.",
            "Construction failures remain in all720 planned-slot denominators; unknowns never count as confirmed success.",
            "The original43/720 diagnostic is preserved, not renamed GCR.",
            "No new execution, controller repair, actual React build/test, bank transaction, or external factual proof.",
            "Literal C1 compatibility is separate from task-intent completion, notably the AgenticPay circular wait.",
        ],
    }
    for name, value in (("summary.json", summary), ("trial-grades.json", rows)):
        with (ROOT / name).open("x", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, allow_nan=False)
    fields = ["trial_id", "model", "case", "episode", "run_name", "runtime_stop", "attempts",
              "first_gcg", "first_gcr", "eventual_gcg", "eventual_gcr", "first_cause",
              "old_diagnostic_pass", "delivered_messages", "completed_role_calls"]
    with (ROOT / "trials.csv").open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps({key: summary[key] for key in (
        "trials", "actual_attempts", "unique_items_reviewed", "first_attempt",
        "eventual_single_attempt", "equal_cell_macro", "cases"
    )}, indent=2))


if __name__ == "__main__":
    aggregate()
