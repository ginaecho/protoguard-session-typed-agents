"""E3 steps 2-4: check each translated workflow and line the result up with how the workflow ran.

Run from the repository root:  python <this file>
For every folder in runs/translations/ it records:
  class      no_fixed_order   the translator said the workflow enforces no order that can be written
             dead_end         the translator found a state where nobody may send and the task is not finished
             nuscr_rejected   a protocol was written and nuScr rejects it (well-formedness or projection)
             nuscr_accepted   a protocol was written and nuScr accepts it
  coverage   share of the messages the workflow really delivered in its trials whose sender, receiver and
             label are a message of the translated protocol (a low value means a poor translation)
  GCR        successes of that workflow's own trials
Writes runs/translation-results.csv and REPORT.md in the experiment folder.
"""
import collections
import csv
import json
import re
import sys
from pathlib import Path

REPO = Path.cwd()
sys.path.insert(0, str(REPO))
from stjp_core.compiler.nuscr_compiler import NuscrCompiler  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scribble_normalize  # noqa: E402

HERE = Path(__file__).resolve().parent
EXPERIMENT = HERE.parent.parent
RUNS = HERE.parent / "runs"
TASK = {"finance": "finance", "agenticpay": "agenticpay_settlement", "react18": "react18_migration",
        "sdlc": "sdlc_release_gate_concurrent_withhold_v3"}
norm = lambda s: re.sub(r"[^a-z0-9]", "", str(s).lower())  # noqa: E731


def protocol_messages(text):
    return {(m.group(2), m.group(3), norm(m.group(1)))
            for m in re.finditer(r"(\w+)\s*\([^)]*\)\s*from\s+(\w+)\s+to\s+(\w+)\s*;", text)}


def fsm_trials(model, task, episode):
    """(delivered messages, GCR successes, trials) of one C1-FSM controller."""
    delivered = []
    for path in (EXPERIMENT / "fsm" / "runs" / model / task / episode / "trials").glob("*/attempt-*/events.jsonl"):
        for line in path.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            if record.get("kind") == "delivered":
                e = record["event"]
                delivered.append((e["sender"], e["receiver"], norm(e["label"])))
    return delivered


def native_trials(framework, task):
    delivered, gcr, n = [], 0, 0
    for path in (EXPERIMENT / "maf_langraph" / "runs" / task / framework).glob("*/*/result.json"):
        for e in json.loads(path.read_text(encoding="utf-8"))["events"]:
            delivered.append((e["sender"], e["receiver"], norm(e["label"])))
    for row in csv.DictReader(open(EXPERIMENT / "maf_langraph" / "runs" / "grades.csv", encoding="utf-8")):
        if row["case"] == TASK[task] and row["key"].split("/")[1] == framework:
            n += 1
            gcr += row["GCR"] == "True"
    return delivered, gcr, n


def fsm_grades():
    path = REPO / "runs" / "20261110_fsm_v2_audit" / "report-trials-v2.json"
    if not path.exists():
        return {}
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows = rows["trials"] if isinstance(rows, dict) else rows
    out = collections.defaultdict(lambda: [0, 0])
    short = {v: k for k, v in TASK.items()}
    for t in rows:
        key = (t["model"], short[t["case"]], "ep%02d" % int(str(t["episode"]).split("-")[-1]))
        out[key][0] += bool(t["gcr"])
        out[key][1] += 1
    return out


def main():
    compiler, grades, rows = NuscrCompiler(), fsm_grades(), []
    for folder in sorted((RUNS / "translations").iterdir()):
        notes_path = folder / "notes.json"
        if not notes_path.exists():
            continue
        try:
            notes = json.loads(notes_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            notes = {}
        parts = folder.name.split("__")
        if parts[0] == "fsm":
            configuration, model, task, episode = "C1-FSM", parts[1], parts[2], parts[3]
            delivered = fsm_trials(model, task, episode)
            gcr, n = grades.get((model, task, episode), [None, None])
        else:
            configuration, model, task, episode = {"maf": "C1-MAF", "langgraph": "C1-LangGraph"}[parts[0]], "all four", parts[2], ""
            delivered, gcr, n = native_trials(parts[0], task)
        protocol = folder / "protocol.scr"
        text = protocol.read_text(encoding="utf-8") if protocol.exists() else ""
        messages = protocol_messages(text)
        verdict, diagnostic = "", ""
        if notes.get("translatable") is False or not text:
            klass = "no_fixed_order"
        elif not messages or notes.get("reachable_end") is False:
            klass = "dead_end"
        else:
            name = re.search(r"global protocol (\w+)", text).group(1)
            roles = re.findall(r"role (\w+)", text[text.index("global protocol"):].split("{", 1)[0])
            checked = protocol
            try:   # nuScr does not read messages after a choice; move them into the branches first
                rewritten_text, moved = scribble_normalize.normalize(text)
                if moved:
                    checked = folder / "protocol.normalized.scr"
                    checked.write_text(rewritten_text, encoding="utf-8")
            except Exception:
                pass
            ok, diagnostic = compiler.validate(checked)
            if ok:
                for role in roles:
                    try:
                        compiler.project_local_type(checked, name, role)
                    except RuntimeError as error:
                        ok, diagnostic = False, str(error)
                        break
            # a protocol nuScr cannot parse is a fault of the translation, not a verdict on the design
            unreadable = (not ok) and re.search(r"Parser error|not implemented|Lexer error|Unbound|not bound", diagnostic)
            klass = "nuscr_accepted" if ok else ("translation_unreadable" if unreadable else "nuscr_rejected")
            if klass == "nuscr_rejected" and "Duplicate label" in diagnostic:
                # two branches begin with the same label; the controller tells them apart by the payload
                klass = "nuscr_rejected_same_label"
        if messages and klass != "dead_end" and notes.get("reachable_end") is False:
            klass = "dead_end"
        covered = sum(m in messages for m in delivered)
        rows.append({"workflow": folder.name, "configuration": configuration, "author_model": model if parts[0] == "fsm" else "gpt-5.4",
                     "task": task, "episode": episode, "class": klass,
                     "protocol_messages": len(messages), "delivered_messages": len(delivered),
                     "coverage": "" if not delivered or not messages else round(covered / len(delivered), 3),
                     "GCR": "" if gcr is None else gcr, "trials": "" if n is None else n,
                     "nuscr_diagnostic": re.sub(r"\s+", " ", diagnostic)[:240],
                     "translator_reason": str(notes.get("stuck_state") or notes.get("reason") or "")[:240]})
        print(folder.name, klass, rows[-1]["coverage"], rows[-1]["GCR"], rows[-1]["trials"], flush=True)
    with open(RUNS / "translation-results.csv", "w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    L = ["# Translation and nuScr check of the LLM-written workflows\n",
         f"Workflows checked: {len(rows)}. Each cell counts workflows; GCR is successes over trials of those workflows.\n",
         "|Configuration|Class|Workflows|Their trials|GCR successes|Median coverage of delivered messages|",
         "|---|---|---:|---:|---:|---:|"]
    for configuration in ("C1-FSM", "C1-MAF", "C1-LangGraph"):
        for klass in ("nuscr_accepted", "nuscr_rejected", "nuscr_rejected_same_label", "dead_end", "no_fixed_order", "translation_unreadable"):
            g = [r for r in rows if r["configuration"] == configuration and r["class"] == klass]
            if not g:
                continue
            cov = sorted(r["coverage"] for r in g if r["coverage"] != "")
            L.append(f"|{configuration}|{klass}|{len(g)}|{sum(r['trials'] or 0 for r in g)}|{sum(r['GCR'] or 0 for r in g)}|"
                     f"{cov[len(cov) // 2] if cov else 'N/A'}|")
    (HERE.parent / "REPORT.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
