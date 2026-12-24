"""Prepare hash-bound review packets from selected and interrupted FSM evidence."""
from collections import Counter
import hashlib
import importlib.util
import json
from pathlib import Path
import tarfile

ROOT = Path(__file__).resolve().parent
OLD = ROOT.parent / "20261110_fsm_v2_audit"
REPO = ROOT.parents[1]
BASELINE = REPO / "docs" / "benchmark" / "analysis" / "experiment" / "fsm" / "runs"
TASKS = {"finance": "finance", "agenticpay_settlement": "agenticpay",
         "react18_migration": "react18", "sdlc_release_gate_concurrent_withhold_v3": "sdlc"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False).encode()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)


def main():
    vm = ROOT / "vm-export"
    previous = vm / "previous-r1.tar.xz"
    expected = (vm / "previous-r1.tar.xz.sha256").read_text().split()[0]
    if hashlib.sha256(previous.read_bytes()).hexdigest() != expected:
        raise ValueError("Archived pre-handoff evidence hash differs")
    prior = ROOT / "provenance-r1"
    if not prior.exists():
        with tarfile.open(previous) as archive:
            archive.extractall(prior, filter="data")
    r1 = prior / "selective-uncapped-20261110-r1"
    spec = importlib.util.spec_from_file_location("original_packet_helpers", OLD / "prepare.py")
    helpers = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helpers)
    out = ROOT / "review"
    if out.exists():
        raise ValueError("Prepared review already exists; preserve its frozen bindings")
    plan = read(ROOT / "selection.json")
    selected = [s for s in plan["slots"] if s["reasons"]]
    if len(selected) != 80:
        raise ValueError("Expected 80 selected trials")
    packets = {}
    bindings = []
    counts = Counter()

    def attempt_packet(slot, folder, generation, business_eligible):
        model, case, episode, name = slot["key"]
        author = BASELINE / model / TASKS[case] / ("ep" + episode.split("-")[1]) / "author-input.json"
        card = read(author)
        card_hash = hashlib.sha256(canonical(card)).hexdigest()
        card_target = out / "requirements" / (case + ".json")
        if not card_target.exists():
            write(card_target, {"sha256": card_hash, **card})
        elif read(card_target)["sha256"] != card_hash:
            raise ValueError("Case requirements differ")
        docs = {}
        for path in folder.glob("calls/call-*/*.json"):
            if path.name in {"intent.json", "response.json", "error.json"}:
                docs[path.as_posix()] = read(path)
        journal_path = folder / "events.jsonl"
        journal = [json.loads(line) for line in journal_path.read_text().splitlines() if line.strip()
                   ] if journal_path.exists() else []
        events = [r["event"] for r in journal if r["kind"] == "delivered"]
        contexts, outputs, pending = helpers.role_evidence(docs, folder.as_posix(), events)
        evidence = {
            "version": "copilot-c1-gcg-gcr-audit-v1", "requirements_card": card_hash,
            "events": [{"event": n, **{k: event[k] for k in ("sender", "receiver", "label", "payload")}}
                       for n, event in enumerate(events, 1)],
            "actual_role_inputs": contexts, "actual_role_outputs": outputs,
            "pending_calls_not_delivery": pending,
            "record_completeness": "complete_journal" if journal_path.exists() else "empty_no_calls_no_journal_expected",
            "evidence_limits": "Only recorded communication; no independent build, bank or factual verification.",
        }
        identifier = hashlib.sha256(canonical(evidence)).hexdigest()
        if identifier not in packets:
            write(out / "blind" / case / (identifier + ".json"), evidence)
            packets[identifier] = case
        result_path = folder / "result.json"
        result = read(result_path) if result_path.exists() else None
        bindings.append({"key": slot["key"], "generation": generation, "attempt": folder.name,
                         "item": identifier, "business_eligible": business_eligible,
                         "outcome": result["outcome"] if result else "operator_interrupted",
                         "path": str(folder.relative_to(ROOT)), "delivered": len(events),
                         "review_deliveries": result.get("review_deliveries", []) if result else
                                              [r["delivery"] for r in journal if r["kind"] == "review_material"]})
        counts["business_attempts" if business_eligible else "safety_prefixes"] += 1

    for slot in selected:
        folder = vm / "results" / slot["runtime_relative"]
        result = read(folder / "result.json")
        for attempt in sorted(folder.glob("attempt-*")):
            value = read(attempt / "result.json")
            attempt_packet(slot, attempt, "selected-r2", value["outcome"] != "infrastructure_or_harness_error")
        if result["model"] != slot["key"][0] or result["case"] != slot["key"][1]:
            raise ValueError("Selected trial binding differs")
    handoff = read(vm / "handoff.json")
    by_key = {tuple(s["key"]): s for s in selected}
    for interrupted in handoff["interrupted"]:
        slot = by_key[tuple(interrupted["key"])]
        for attempt in sorted((r1 / "results" / slot["runtime_relative"]).glob("attempt-*")):
            attempt_packet(slot, attempt, "interrupted-r1", False)
    for case in sorted(set(packets.values())):
        names = sorted(i for i, c in packets.items() if c == case)
        write(out / "blind" / case / "inventory.json", {"case": case, "items": names})
    write(out / "bindings.json", bindings)
    write(out / "preparation.json", {
        "version": "copilot-c1-gcg-gcr-audit-v1", "selected_trials": len(selected),
        "counts": dict(counts), "unique_items": len(packets),
        "items_by_case": dict(Counter(packets.values())),
        "selection_sha256": hashlib.sha256((ROOT / "selection.json").read_bytes()).hexdigest(),
        "previous_archive_sha256": expected,
        "limits": "Safety-only interrupted prefixes are not business freezes or complete business failures."})
    print(json.dumps({"selected_trials": len(selected), "counts": counts,
                      "unique_items": len(packets), "items_by_case": dict(Counter(packets.values()))}))


if __name__ == "__main__":
    main()
