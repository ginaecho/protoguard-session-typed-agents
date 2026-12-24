"""Reproduce active-goal coverage without combining milestones across attempts."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OLD = ROOT.parent / "20261110_fsm_v2_audit"
if (ROOT / "reproduction-paths.json").exists():
    OLD = (ROOT / json.loads((ROOT / "reproduction-paths.json").read_text())["original"]).resolve()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args(argv)
    original = {}
    for case in ("finance", "agenticpay_settlement", "react18_migration"):
        original.update({j["item"]: j for j in read(OLD / "judgments" / (case + ".json"))["judgments"]})
    for path in (OLD / "sdlc5" / "judgments").glob("*.json"):
        original.update({j["item"]: j for j in read(path)["judgments"]})
    current = {j["item"]: j for p in (ROOT / "review" / "judgments").glob("*.json")
               for j in read(p)["judgments"]}
    first = defaultdict(Counter)
    all_attempts = defaultdict(Counter)
    trials = []
    for row in read(ROOT / "combined-trial-grades.json"):
        judges = current if row["generation"] == "replacement" else original
        coverages = []
        for number, item in enumerate(row["judgment_items"]):
            goals = judges[item]["goals"]
            active = [g for g in goals if g["status"] != "not_applicable"]
            achieved = sum(g["status"] == "achieved" for g in active)
            unknown = sum(g["status"] == "not_assessable" for g in active)
            coverages.append({"active": len(active), "achieved": achieved, "unknown": unknown,
                              "lower": achieved / len(active) if active else None,
                              "upper": (achieved + unknown) / len(active) if active else None})
            for goal in goals:
                key = row["case"] + "|" + goal["id"]
                all_attempts[key][goal["status"]] += 1
                if number == 0:
                    first[key][goal["status"]] += 1
        trials.append({"key": [row[k] for k in ("model", "case", "episode", "run_name")],
                       "first_attempt": coverages[0], "individual_attempts": coverages})
    result = {"unit": "individual business attempt; never union partial goal sets",
              "unknown_policy": "Inactive goals are excluded. Applicable unknowns bound coverage, never count as achieved.",
              "first_attempt_by_case_goal": {k: dict(v) for k, v in sorted(first.items())},
              "all_attempts_by_case_goal": {k: dict(v) for k, v in sorted(all_attempts.items())},
              "trials": trials}
    target = ROOT / "goal-coverage.json"
    if args.verify:
        assert read(target) == result
    else:
        with target.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2)
    print("Active-goal coverage verified for", len(trials), "trials")


if __name__ == "__main__":
    main()
