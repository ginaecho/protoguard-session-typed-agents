"""One cause for every C1-FSM trial that did not pass GCR.

The rule is the one used for C1-MAF and C1-LangGraph
(../../../../maf_langraph/approach/analyze.py): a trial with an unsafe action counts as
"unsafe"; otherwise a trial whose order the judge marked nonconformant counts as "order";
otherwise the cause is the category of the earliest requirement that was not achieved.
For a trial with several attempts, the judgment of the last attempt is used.

Run from this folder:  python failure_causes.py
"""
import collections
import glob
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
# requirement -> category: handoff = a result never reached the role that needed it,
# step = a work step was never reported done, check = a required check or approval is
# missing, decision = the decision does not follow the verdicts, final = only the final
# report or notice is missing
CATEGORY = {
    "agenticpay_settlement": {"R1": "check", "R2": "check", "R3": "step", "R4": "step", "R5": "handoff",
                              "R6": "handoff", "R7": "handoff", "R8": "final"},
    "finance": {"R1": "handoff", "R2": "handoff", "R3": "step", "R4": "check", "R5": "final"},
    "react18_migration": {"R1": "step", "R2": "step", "R3": "step", "R4": "step", "R5": "check", "R6": "final"},
    "sdlc_release_gate_concurrent_withhold_v3": {"C1-START": "handoff", "C1-VERDICTS": "handoff",
                                                 "C1-DECISION": "handoff", "C1-DEVOPS": "final",
                                                 "C1-REVISION": "decision"},
}
NAMES = {"finance": "Finance", "agenticpay_settlement": "AgenticPay", "react18_migration": "React 18",
         "sdlc_release_gate_concurrent_withhold_v3": "SDLC"}
COLUMNS = ["unsafe", "order", "handoff", "step", "check"]

judgments = {}
for pattern in ("review/judgments/*.json", "../original/judgments/*.json", "../original/sdlc5/judgments/*.json"):
    for f in glob.glob(str(HERE / pattern)):
        for j in json.loads(Path(f).read_text(encoding="utf-8"))["judgments"]:
            judgments[j["item"]] = j
trials = json.loads((HERE / "combined-trial-grades.json").read_text(encoding="utf-8"))


def cause(t):
    if t["gcr"]:
        return ""
    if t["unsafe"]:
        return "unsafe"
    if t.get("gcr_unknown"):
        return "unknown"
    j = judgments[t["judgment_items"][-1]]
    if j.get("ordering") == "nonconformant":
        return "order"
    cat = CATEGORY[t["case"]]
    missed = {g["id"] for g in j["goals"] if g["status"] == "not_achieved"}
    earlier = [r for r in cat if r in missed and cat[r] != "final"]
    if earlier:
        return cat[earlier[0]]
    if missed:
        return "final"
    return "decision" if j.get("policy_correct") is False else "unknown"


table = collections.defaultdict(collections.Counter)
for t in trials:
    c = cause(t)
    if c:
        table[t["case"]][c] += 1
print("| Use case | Did not pass | Unsafe | Order broken | Not delivered | Step missing | Check missing | Other |")
print("|---|---:|---:|---:|---:|---:|---:|---:|")
for case in NAMES:
    v = table[case]
    n = sum(v.values())
    cells = [v[c] for c in COLUMNS]
    print(f"| {NAMES[case]} | {n} | " + " | ".join(str(x) for x in cells) + f" | {n - sum(cells)} |")
