"""Would workflows that an LLM wrote as code pass static validation?

An LLM wrote down the message order that each controller enforces (instructions: TRANSLATE.md).
This script checks every result with nuScr and counts, without calling a model:

    accepted         nuScr accepts the protocol
    rejected         nuScr rejects it
    dead end         the controller has a state where no role may send and the task is not finished
    no fixed order   the controller enforces no order that can be written as a protocol
    unreadable       the written protocol has a syntax fault, so it says nothing about the controller

    python experiments/workflow_translation/check.py

results.csv holds the recorded class of every workflow with nuScr's diagnostic and the translator's reason.
"""
import csv
import json
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1])]
from protoguard import compiler  # noqa: E402


def classify(folder: Path) -> str:
    notes = json.loads((folder / "notes.json").read_text(encoding="utf-8"))
    protocol = folder / "protocol.scr"
    if notes.get("translatable") is False or not protocol.exists():
        return "no fixed order"
    if notes.get("reachable_end") is False:
        return "dead end"
    moved = folder / "protocol.normalized.scr"      # the same protocol in the tail form that nuScr reads
    try:
        compiler.project(moved if moved.exists() else protocol)
        return "accepted"
    except compiler.InvalidProtocol as error:
        unreadable = re.search(r"Parser error|not implemented|Lexer error|Unbound|not bound", str(error))
        return "unreadable" if unreadable else "rejected"


def main() -> None:
    folders = sorted(p for p in (HERE / "translations").iterdir() if p.is_dir())
    with ThreadPoolExecutor(4) as pool:
        classes = dict(zip((f.name for f in folders), pool.map(classify, folders)))
    with open(HERE / "results.csv", encoding="utf-8") as file:
        recorded = {row["workflow"]: row for row in csv.DictReader(file)}
    names = ["accepted", "rejected", "dead end", "no fixed order", "unreadable"]

    def table(title, rows):
        print(f"\n{title}\n{'':<14}" + "".join(f"{n:>16}" for n in names))
        for name, members in rows:
            count = Counter(classes[m] for m in members)
            print(f"{name:<14}" + "".join(f"{count[n]:>16}" for n in names))

    def of(configuration, benchmarks):
        return [w for w, row in recorded.items() if row["configuration"] == configuration and row["benchmark"] in benchmarks]
    every = ("finance", "agenticpay", "react18", "sdlc")
    table("The 80 controllers of C1-FSM", [(b, of("C1-FSM", [b])) for b in every]
          + [("with a branch", of("C1-FSM", ["finance", "react18", "sdlc"]))])
    table("8 fixed framework workflows written by GPT-5.4 (an earlier set-up, not the C1-MAF and C1-LangGraph baselines)",
          [(c, of(c, every)) for c in ("C1-MAF", "C1-LangGraph")])
    differ = [w for w in recorded if classes.get(w) != recorded[w]["class"]]
    print(f"\n{len(recorded) - len(differ)} of {len(recorded)} classes are the same as in results.csv"
          + (f"; different: {', '.join(differ)}" if differ else ""))


if __name__ == "__main__":
    main()
