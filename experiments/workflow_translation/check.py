"""Would the 80 LLM-written C1-FSM controllers pass static validation?

An LLM wrote down the message order that each controller enforces (instructions: TRANSLATE.md).
This script checks every result with nuScr and counts, without calling a model:

    accepted         nuScr accepts the protocol
    rejected         nuScr rejects it
    dead end         the controller has a state where no role may send and the task is not finished
    no fixed order   the controller enforces no order that can be written as a protocol
    unreadable       the written protocol has a syntax fault, so it says nothing about the controller

    python experiments/workflow_translation/check.py
"""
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
    folders = sorted((HERE / "translations").glob("fsm__*"))
    with ThreadPoolExecutor(4) as pool:
        classes = list(pool.map(classify, folders))
    count = Counter((f.name.split("__")[2], c) for f, c in zip(folders, classes))
    names = ["accepted", "rejected", "dead end", "no fixed order", "unreadable"]
    print(f"{'':<12}" + "".join(f"{n:>16}" for n in names))
    for benchmark in ("finance", "agenticpay", "react18", "sdlc"):
        print(f"{benchmark:<12}" + "".join(f"{count[benchmark, n]:>16}" for n in names))


if __name__ == "__main__":
    main()
