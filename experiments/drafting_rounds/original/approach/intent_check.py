"""E2: does an accepted draft do what the task intent asks?

The check uses only requirements that the intent text states. It does not compare a draft with the
paper's protocol, so a draft may route messages differently and still pass. It reads every path of the
accepted protocol (a loop is walked once). Message labels are not compared, except rule S4.

Finance (intent: fetched revenue and expense data; revenue above $50,000 requires a TaxSpecialist audit;
TaxVerifier approves every revenue analysis; Writer receives both analyses before the final report)
  F1  on every path Fetcher sends to RevenueAnalyst and to ExpenseAnalyst
  F2  on every path TaxVerifier receives a message and later sends one, before Writer's last message
  F3  on every path Writer receives a message from ExpenseAnalyst and one from RevenueAnalyst, TaxVerifier
      or TaxSpecialist before Writer's last message, and Writer's last message is the last of the path
  F4  the protocol has more than one path, and on some path TaxSpecialist receives a message and later sends one

SDLC (intent: four independent reviews after the Author submits; Merger waits for all four verdicts;
zero NO = approval, exactly one NO = a full revised review round, two or more NO = rejection)
  S1  on every path Author sends a message before any reviewer sends to Merger
  S2  on every path each of the four reviewers sends to Merger, and Merger sends to DevOps or Author only
      after all four (messages Merger sends before the first verdict are not counted)
  S3  some path returns to the start of the review round, and at least two different paths do not
  S4  only where the reviewers' verdict labels end in OK or NO: a path returns to the review round
      exactly when one reviewer said NO

Run from the repository root:  python <this file>
Writes runs/intent-check.csv and REPORT.md in the experiment folder.
"""
import collections
import csv
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNS = HERE.parent / "runs"
sys.path.insert(0, str(HERE.parent.parent / "workflow_translation" / "approach"))
import scribble_normalize as N  # noqa: E402

REVIEWERS = ("QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer")
NAMES = {"finance": "Finance", "agenticpay_settlement": "AgenticPay", "react18_migration": "React 18",
         "sdlc_release_gate_concurrent_withhold_v3": "SDLC"}


def paths(block):
    """Every path as (list of (sender, receiver, label), returns_to_loop_start)."""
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
        if looped:
            out.append((steps, True))
        else:
            out += [(steps + more, again) for more, again in paths(rest)]
    return out


def index(steps, test):
    return [i for i, step in enumerate(steps) if test(*step)]


def finance(all_paths):
    failed = set()
    for steps, _ in all_paths:
        writer_out = index(steps, lambda s, r, l: s == "Writer")
        last = writer_out[-1] if writer_out else -1
        if not (index(steps, lambda s, r, l: (s, r) == ("Fetcher", "RevenueAnalyst"))
                and index(steps, lambda s, r, l: (s, r) == ("Fetcher", "ExpenseAnalyst"))):
            failed.add("F1")
        got = index(steps, lambda s, r, l: r == "TaxVerifier")
        sent = index(steps, lambda s, r, l: s == "TaxVerifier")
        if not (got and sent and got[0] < sent[-1] < last):
            failed.add("F2")
        expense = index(steps, lambda s, r, l: (s, r) == ("ExpenseAnalyst", "Writer"))
        revenue = index(steps, lambda s, r, l: r == "Writer" and s in ("RevenueAnalyst", "TaxVerifier", "TaxSpecialist"))
        if not (expense and revenue and expense[0] < last and revenue[0] < last and last == len(steps) - 1):
            failed.add("F3")
    audited = False
    for steps, _ in all_paths:
        got = index(steps, lambda s, r, l: r == "TaxSpecialist")
        sent = index(steps, lambda s, r, l: s == "TaxSpecialist")
        audited = audited or bool(got and sent and got[0] < sent[-1])
    if len(all_paths) < 2 or not audited:
        failed.add("F4")
    return failed


def sdlc(all_paths):
    failed = set()
    for steps, looped in all_paths:
        verdicts = {rv: index(steps, lambda s, r, l, rv=rv: (s, r) == (rv, "Merger")) for rv in REVIEWERS}
        if not all(verdicts.values()):
            failed.add("S2")
            continue
        first_verdict = min(v[0] for v in verdicts.values())
        all_in = max(v[0] for v in verdicts.values())
        if not index(steps[:first_verdict], lambda s, r, l: s == "Author"):
            failed.add("S1")
        if index(steps[first_verdict:all_in], lambda s, r, l: s == "Merger" and r in ("DevOps", "Author")):
            failed.add("S2")
        labels = [steps[v[0]][2] for v in verdicts.values()]
        if all(re.search(r"(OK|NO)$", label) for label in labels):
            if looped != (sum(label.endswith("NO") for label in labels) == 1):
                failed.add("S4")
    ends = {tuple(steps) for steps, looped in all_paths if not looped}
    if not any(looped for _, looped in all_paths) or len(ends) < 2:
        failed.add("S3")
    return failed


def main():
    rows = []
    for path in sorted(RUNS.glob("*/*/*/episode.json")):
        r = json.loads(path.read_text(encoding="utf-8"))
        row = {"model": r["model"], "case": r["case"], "episode": r["episode"],
               "first_draft_accepted": bool(r["rounds"]) and r["rounds"][0]["accepted"],
               "accepted_at_round": r["valid_at_round"] or "", "rounds_used": len(r["rounds"]),
               "provider_fault": "provider_error" in r, "intent_rules_failed": "", "meets_intent": "",
               "same_role_pairs_as_paper_protocol": "" if r.get("faithful") is None else r["faithful"],
               "tokens": r["tokens"]}
        if r["valid_at_round"] and r["case"] in ("finance", "sdlc_release_gate_concurrent_withhold_v3"):
            text = re.sub(r"//[^\n]*", "", (path.parent / f"round-{r['valid_at_round']}.scr").read_text(encoding="utf-8"))
            block, _ = N._parse_block(text, text.index("{", text.index("global protocol")) + 1)
            failed = (finance if r["case"] == "finance" else sdlc)(paths(block))
            row.update(intent_rules_failed=";".join(sorted(failed)), meets_intent=not failed)
        rows.append(row)
    with open(RUNS / "intent-check.csv", "w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    L = ["# Drafting rounds until nuScr accepts\n",
         "Each row is 10 drafting episodes of one model on one use case, with at most 8 rounds per episode. "
         "Every count is episodes out of 10. The intent column is filled for Finance and SDLC only.\n",
         "|Model|Use case|First draft accepted|Accepted within 8 rounds|Rounds needed by the accepted ones|"
         "Accepted and meets the intent rules|Accepted and same role pairs as the paper's protocol|Tokens|",
         "|---|---|---:|---:|---|---:|---:|---:|"]
    groups = collections.defaultdict(list)
    for row in rows:
        groups[(row["model"], row["case"])].append(row)
    for (model, case), g in sorted(groups.items(), key=lambda kv: (kv[0][0], list(NAMES).index(kv[0][1]))):
        rounds = sorted(int(x["accepted_at_round"]) for x in g if x["accepted_at_round"])
        intent = sum(x["meets_intent"] is True for x in g) if case in ("finance", "sdlc_release_gate_concurrent_withhold_v3") else "not checked"
        L.append(f"|{model}|{NAMES[case]}|{sum(x['first_draft_accepted'] for x in g)}|{len(rounds)}|"
                 f"{', '.join(map(str, rounds))}|{intent}|{sum(x['same_role_pairs_as_paper_protocol'] is True for x in g)}|"
                 f"{sum(x['tokens'] for x in g):,}|")
    L += ["", "## Share of episodes accepted by each round\n",
          "Each cell is the share of episodes in which nuScr had accepted a draft by that round. Round 1 is the "
          "first draft, with no feedback. \"All four use cases\" counts the 40 episodes of that model together.\n"]
    for model in sorted({row["model"] for row in rows}):
        mine = [row for row in rows if row["model"] == model]
        L += [f"**{model}**\n",
              "|Use case|Episodes|Round 1|Within 2 rounds|Within 3 rounds|Within 4 rounds|Within 8 rounds|",
              "|---|---:|---:|---:|---:|---:|---:|"]
        for label, g in [(NAMES[c], [x for x in mine if x["case"] == c]) for c in NAMES] + [("**All four use cases**", mine)]:
            done = [int(x["accepted_at_round"]) for x in g if x["accepted_at_round"]]
            L.append(f"|{label}|{len(g)}|" + "|".join(f"{100 * sum(d <= k for d in done) / len(g):g}%" for k in (1, 2, 3, 4, 8)) + "|")
        L.append("")
    (HERE.parent / "REPORT.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))
    for row in rows:
        if row["intent_rules_failed"]:
            print(row["model"], NAMES[row["case"]], row["episode"], "fails", row["intent_rules_failed"])


if __name__ == "__main__":
    main()
