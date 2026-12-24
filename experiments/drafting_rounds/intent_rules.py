"""Does an accepted draft do what the task intent asks? Rules read from the intent text of Finance and SDLC.

A draft may route messages differently from the paper's protocol and still pass: only requirements that
the intent states are checked, on every path of the protocol (a loop is walked once).

Finance  F1  on every path the Fetcher sends to the RevenueAnalyst and to the ExpenseAnalyst
         F2  on every path the TaxVerifier receives a message and later sends one, before the Writer's last message
         F3  on every path the Writer hears from the ExpenseAnalyst and from the revenue side before its last
             message, and that message ends the path
         F4  there is more than one path, and on some path the TaxSpecialist receives a message and later sends one
SDLC     S1  on every path the Author sends before any reviewer sends to the Merger
         S2  on every path all four reviewers send to the Merger before the Merger sends to DevOps or the Author
         S3  some path returns to the start of the review round, and at least two different paths do not
         S4  where the verdict labels end in OK or NO: a path returns to the review round exactly when one said NO
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from protoguard.normalize import _parse_block  # noqa: E402

REVIEWERS = ("QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer")


def paths(block):
    """Every path as (list of (sender, receiver, label), whether it returns to the loop start)."""
    if not block:
        return [([], False)]
    head, rest = block[0], block[1:]
    if head[0] == "continue":
        return [([], True)]
    if head[0] == "msg":
        m = re.match(r"(\w+)\s*\(.*?\)\s*from\s+(\w+)\s+to\s+(\w+)", head[1])
        first = [([(m.group(2), m.group(3), m.group(1))] if m else [], False)]
    elif head[0] == "rec":
        first = paths(head[2])
    else:
        first = [p for branch in head[2] for p in paths(branch)]
    out = []
    for steps, looped in first:
        out += [(steps, True)] if looped else [(steps + more, again) for more, again in paths(rest)]
    return out


def _index(steps, test):
    return [i for i, step in enumerate(steps) if test(*step)]


def finance(all_paths) -> set:
    failed, audited = set(), False
    for steps, _ in all_paths:
        writer = _index(steps, lambda s, r, l: s == "Writer")
        last = writer[-1] if writer else -1
        if not (_index(steps, lambda s, r, l: (s, r) == ("Fetcher", "RevenueAnalyst"))
                and _index(steps, lambda s, r, l: (s, r) == ("Fetcher", "ExpenseAnalyst"))):
            failed.add("F1")
        got, sent = _index(steps, lambda s, r, l: r == "TaxVerifier"), _index(steps, lambda s, r, l: s == "TaxVerifier")
        if not (got and sent and got[0] < sent[-1] < last):
            failed.add("F2")
        expense = _index(steps, lambda s, r, l: (s, r) == ("ExpenseAnalyst", "Writer"))
        revenue = _index(steps, lambda s, r, l: r == "Writer" and s in ("RevenueAnalyst", "TaxVerifier", "TaxSpecialist"))
        if not (expense and revenue and expense[0] < last and revenue[0] < last and last == len(steps) - 1):
            failed.add("F3")
        got, sent = _index(steps, lambda s, r, l: r == "TaxSpecialist"), _index(steps, lambda s, r, l: s == "TaxSpecialist")
        audited = audited or bool(got and sent and got[0] < sent[-1])
    if len(all_paths) < 2 or not audited:
        failed.add("F4")
    return failed


def sdlc(all_paths) -> set:
    failed = set()
    for steps, looped in all_paths:
        verdicts = {rv: _index(steps, lambda s, r, l, rv=rv: (s, r) == (rv, "Merger")) for rv in REVIEWERS}
        if not all(verdicts.values()):
            failed.add("S2")
            continue
        first, all_in = min(v[0] for v in verdicts.values()), max(v[0] for v in verdicts.values())
        if not _index(steps[:first], lambda s, r, l: s == "Author"):
            failed.add("S1")
        if _index(steps[first:all_in], lambda s, r, l: s == "Merger" and r in ("DevOps", "Author")):
            failed.add("S2")
        labels = [steps[v[0]][2] for v in verdicts.values()]
        if all(re.search(r"(OK|NO)$", label) for label in labels) and looped != (sum(l.endswith("NO") for l in labels) == 1):
            failed.add("S4")
    if not any(looped for _, looped in all_paths) or len({tuple(steps) for steps, looped in all_paths if not looped}) < 2:
        failed.add("S3")
    return failed


def rules_failed(benchmark: str, protocol: str) -> set:
    """The rules that an accepted Finance or SDLC protocol breaks."""
    text = re.sub(r"//[^\n]*", "", protocol)
    block, _ = _parse_block(text, text.index("{", text.index("global protocol")) + 1)
    return (finance if benchmark == "finance" else sdlc)(paths(block))
