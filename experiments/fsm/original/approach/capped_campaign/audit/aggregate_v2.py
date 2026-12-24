"""Validate C1-FSM v2 Copilot judgments (v1 rules) and aggregate single-attempt GCG/GCR per trial."""
from collections import Counter, defaultdict
import hashlib, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "20261107_fsm_c1_audit"))
from aggregate import canonical, read, conjunction, disjunction, validate_judgment  # noqa: E402  (v1 rules, unchanged)

VERSION = "copilot-c1-gcg-gcr-audit-v1"


def load_case(case, judgment_files, inventory_files, base=ROOT):
    reports = [read(base / "judgments" / name) for name in judgment_files]
    expected = set()
    for name in inventory_files:
        expected |= set(read(base / "blind" / case / name)["items"])
    requirements = {r["id"]: r for r in reports[0]["requirements"]}
    card = read(base / "requirements" / f"{case}.json")
    card_id = card.pop("sha256")
    if hashlib.sha256(canonical(card)).hexdigest() != card_id:
        raise ValueError("Frozen requirement card changed")
    judgments, problems = {}, []
    for report in reports:
        if report["version"] != VERSION or report["case"] != case or report["requirements"] != reports[0]["requirements"]:
            raise ValueError(f"Inconsistent case report: {case}")
        for judgment in report["judgments"]:
            evidence = read(base / "blind" / case / f"{judgment['item']}.json")
            if hashlib.sha256(canonical(evidence)).hexdigest() != judgment["item"] or evidence["requirements_card"] != card_id:
                raise ValueError("Evidence/card binding changed")
            try:
                validate_judgment(judgment, requirements, evidence)
            except ValueError as error:
                problems.append({"item": judgment["item"], "error": str(error)})
            if judgment["item"] in judgments:
                raise ValueError("Duplicate judgment")
            judgments[judgment["item"]] = judgment
    if set(judgments) != expected:
        raise ValueError(f"Coverage mismatch for {case}: {len(set(judgments))} vs {len(expected)}")
    return judgments, problems, reports[0]["source_conflicts"]


def trial_rows(binding, judgments, cases):
    by_trial = defaultdict(list)
    for attempt in binding["attempts"]:
        by_trial[attempt["trial_id"]].append(attempt)
    rows = []
    for trial in binding["trials"]:
        if trial["case"] not in cases:
            continue
        attempts = sorted(by_trial[trial["trial_id"]], key=lambda r: r["attempt"])
        votes = [judgments[a["item"]] for a in attempts]
        first = votes[0] if votes else {"gcg": False, "gcr": False, "cause": "no_business_attempt"}
        rows.append({"trial_id": trial["trial_id"], "source": trial["source"], "model": trial["model"],
                     "case": trial["case"], "episode": trial["episode"], "run_name": trial["run_name"],
                     "runtime_stop": trial["outcome"], "attempts": len(votes),
                     "infrastructure_attempts": len(trial["infrastructure_attempts"]),
                     "first_gcg": first["gcg"], "first_gcr": first["gcr"],
                     "eventual_gcg": disjunction([v["gcg"] for v in votes]),
                     "eventual_gcr": disjunction([v["gcr"] for v in votes]),
                     "first_cause": first["cause"],
                     "policy_correct": [v["policy_correct"] for v in votes],
                     "literal_c1": [v["literal_c1_adherence"] for v in votes],
                     "delivered_messages": sum(a["delivered_messages"] for a in attempts),
                     "items": [a["item"] for a in attempts]})
    return rows


if __name__ == "__main__":
    plan = json.loads(sys.argv[1])  # {case: [[judgment files], [inventory files]]}
    base = ROOT / sys.argv[3] if len(sys.argv) > 3 else ROOT  # e.g. sdlc5 (SDLC rerun)
    bindings = sys.argv[4:] or ["private-bindings.json"]
    binding = {"trials": [], "attempts": []}
    for name in bindings:
        part = read(base / name)
        binding["trials"] += part["trials"]; binding["attempts"] += part["attempts"]
    judgments, problems, conflicts = {}, {}, {}
    for case, (files, inventories) in plan.items():
        found, issues, conflict = load_case(case, files, inventories, base)
        judgments.update(found); problems[case] = issues; conflicts[case] = conflict
    rows = trial_rows(binding, judgments, set(plan))
    out = {"rows": rows, "validation_problems": problems, "source_conflicts": conflicts}
    (ROOT / sys.argv[2]).write_text(json.dumps(out, indent=1), encoding="utf-8")
    for case in plan:
        group = [r for r in rows if r["case"] == case]
        print(case, "trials", len(group), "GCG", sum(r["eventual_gcg"] is True for r in group),
              "GCR", sum(r["eventual_gcr"] is True for r in group), "invalid judgments", len(problems[case]))
        for p in problems[case][:5]: print("   ", p)
