"""Prepare SDLC review packets for the corrected C1-FSM v2 rerun (full5a/full5b), same contract as prepare.py."""
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import tarfile

ROOT = Path.cwd()
import sys
OUT = ROOT / "runs" / "20261110_fsm_v2_audit" / "sdlc5"
ARCHIVE = ROOT / "runs" / "20261109_2010_fsm_v2" / sys.argv[1]
ARCHIVE_SHA256 = sys.argv[2]
VERSION = "copilot-c1-gcg-gcr-audit-v1"  # same review contract as the v1 audit
PREFIX = sys.argv[3]
TRIAL = re.compile(r"([^/]+)/([^/]+)/(episode-\d+)/runs/([^/]+)/result\.json")
AUTHOR = re.compile(r"[^/]+/[^/]+/episode-\d+/author-input\.json")
ATTEMPT = re.compile(r"(.+/runs/[^/]+)/(attempt-\d+)/(.+)")
INFRA = "infrastructure_or_harness_error"


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False).encode()


def sha(value):
    return hashlib.sha256(value).hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=True, allow_nan=False)


def documents():
    digest = hashlib.sha256()
    with ARCHIVE.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != ARCHIVE_SHA256:
        raise ValueError("Archive hash changed")
    docs, hashes = {}, {}
    with tarfile.open(ARCHIVE, "r|xz") as bundle:
        for member in bundle:
            if not member.isfile() or not member.name.startswith(PREFIX):
                continue
            name = member.name[len(PREFIX):]
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts or name in hashes:
                raise ValueError(f"Unsafe/duplicate member: {name}")
            keep = (TRIAL.fullmatch(name) or AUTHOR.fullmatch(name) or name.endswith("/author-result.json"))
            match = ATTEMPT.fullmatch(name)
            if match and (match[3] in ("events.jsonl", "result.json")
                          or re.fullmatch(r"calls/call-\d+/(intent|response|error)\.json", match[3])):
                keep = True
            if not keep:
                continue
            data = bundle.extractfile(member).read()
            hashes[name] = sha(data)
            docs[name] = ([json.loads(line) for line in data.splitlines() if line.strip()]
                          if name.endswith(".jsonl") else json.loads(data))
    return docs, hashes


def role_evidence(docs, folder, events):
    intents = sorted(name for name in docs if name.startswith(folder + "/calls/") and name.endswith("/intent.json"))
    responses, call_numbers = {}, {}
    for name in intents:
        prefix = name.removesuffix("/intent.json")
        response = docs.get(prefix + "/response.json")
        if response is not None:
            responses[prefix] = response
            call_numbers[response["response_id"]] = int(prefix.rsplit("call-", 1)[1])
    for event in events:
        if event["response_id"] not in call_numbers:
            raise ValueError("Delivered event has no saved response provenance")
    contexts, outputs, pending = [], [], []
    for name in intents:
        prefix = name.removesuffix("/intent.json")
        number = int(prefix.rsplit("call-", 1)[1])
        intent = docs[name]
        boundary = sum(call_numbers[event["response_id"]] < number for event in events)
        if prefix not in responses:
            pending.append({"id": f"call-{number:03d}", "role": intent["role"], "input_proposal": intent["prompt"],
                            "input_delivery": "not_established_no_saved_role_response",
                            "error": docs.get(prefix + "/error.json")})
            continue
        response = responses[prefix]
        contexts.append({"id": f"call-{number:03d}", "role": intent["role"],
                         "visible_after_event": boundary, "text": intent["prompt"]})
        outputs.append({"id": f"call-{number:03d}", "role": intent["role"], "text": response["text"],
                        "status": response.get("status", "completed"),
                        "delivered_event": next((index for index, event in enumerate(events, 1)
                                                 if event["response_id"] == response["response_id"]), None)})
    return contexts, outputs, pending


def main():
    if (OUT / f"preparation-{PREFIX.strip(chr(47))}.json").exists():
        raise ValueError("Do not overwrite a prepared audit")
    docs, hashes = documents()
    cards, items, bindings, trials = {}, {}, [], []
    for name, record in sorted(docs.items()):
        match = TRIAL.fullmatch(name)
        if match is None:
            continue
        model, case, episode, run_name = match.groups()
        directory = name.removesuffix("/result.json")
        source = "/".join(name.split("/")[:3])
        card = docs[source + "/author-input.json"]
        card_id = sha(canonical(card))
        cards[card_id] = card
        trial_id = sha(canonical([PREFIX, name]))
        attempt_dirs = sorted({entry.rsplit("/", 1)[0] for entry in docs
                               if re.fullmatch(re.escape(directory) + r"/attempt-\d+/result\.json", entry)})
        trial = {"trial_id": trial_id, "source": name, "model": model, "case": case, "episode": episode,
                 "run_name": run_name, "outcome": record["outcome"], "record_sha256": hashes[name],
                 "attempt_items": [], "infrastructure_attempts": [], "raw_result_attempts": record.get("attempts", 0)}
        for attempt_folder in attempt_dirs:
            attempt_number = int(attempt_folder.rsplit("attempt-", 1)[1]) + 1
            attempt = docs[attempt_folder + "/result.json"]
            if attempt["outcome"] == INFRA:
                # Provider/transport fault: retried in-slot, not a business attempt.
                trial["infrastructure_attempts"].append(attempt_number)
                continue
            journal = docs.get(attempt_folder + "/events.jsonl", [])
            events = [entry["event"] for entry in journal if entry["kind"] == "delivered"]
            contexts, outputs, pending = role_evidence(docs, attempt_folder, events)
            evidence = {
                "version": VERSION, "requirements_card": card_id,
                "events": [{"event": index, **{key: event[key] for key in ("sender", "receiver", "label", "payload")}}
                           for index, event in enumerate(events, 1)],
                "actual_role_inputs": contexts, "actual_role_outputs": outputs,
                "pending_calls_not_delivery": pending,
                "record_completeness": ("complete_journal" if attempt_folder + "/events.jsonl" in docs
                                        else "empty_no_calls_no_journal_expected"),
                "evidence_limits": "Only recorded communication; no independent build, bank or factual verification.",
            }
            identifier = sha(canonical(evidence))
            items[identifier] = (case, evidence)
            trial["attempt_items"].append({"attempt": attempt_number, "item": identifier})
            side = OUT / "material" / f"{identifier}.json"
            if not side.exists():
                write(side, {"item": identifier, "review_deliveries": attempt.get("review_deliveries", [])})
            bindings.append({"trial_id": trial_id, "attempt": attempt_number, "item": identifier,
                             "source_folder": attempt_folder, "case": case, "model": model,
                             "journal_sha256": hashes.get(attempt_folder + "/events.jsonl"),
                             "delivered_messages": len(events), "completed_role_calls": len(outputs),
                             "pending_role_calls": len(pending), "original_attempt_outcome": attempt["outcome"],
                             "rejections": [entry for entry in journal if entry["kind"] == "rejected"]})
        trials.append(trial)
    if len({trial["trial_id"] for trial in trials}) != len(trials):
        raise ValueError("Primary trial inventory must be exactly 720 unique slots")
    counts = Counter((trial["model"], trial["case"]) for trial in trials)
    if set(counts.values()) != {90}:
        raise ValueError("Unexpected primary matrix")
    card_sets = defaultdict(set)
    for identifier, card in cards.items():
        card_sets[card["case_id"]].add(identifier)
    if any(len(values) != 1 for values in card_sets.values()):
        raise ValueError("Different source requirements need separate review strata")
    for card_id, card in cards.items():
        if not (OUT / "requirements" / f"{card['case_id']}.json").exists():
            write(OUT / "requirements" / f"{card['case_id']}.json", {"sha256": card_id, **card})
    for identifier, (case, item) in items.items():
        if not (OUT / "blind" / case / f"{identifier}.json").exists():
            write(OUT / "blind" / case / f"{identifier}.json", item)
    for case in sorted(card_sets):
        subset = sorted(identifier for identifier, (item_case, _) in items.items() if item_case == case)
        write(OUT / "blind" / case / f"inventory-{PREFIX.strip(chr(47))}.json", {"version": VERSION, "case": case, "items": subset,
                                                        "requirements": f"requirements/{case}.json"})
    write(OUT / f"private-bindings-{PREFIX.strip(chr(47))}.json", {"trials": trials, "attempts": bindings})
    write(OUT / f"preparation-{PREFIX.strip(chr(47))}.json", {
        "version": VERSION, "archive_sha256": ARCHIVE_SHA256, "primary_tree": PREFIX,
        "primary_slots": len(trials), "business_attempts": len(bindings),
        "infrastructure_attempts_excluded": sum(len(t["infrastructure_attempts"]) for t in trials),
        "unique_judge_items": len(items), "items_by_case": dict(Counter(case for case, _ in items.values())),
        "outcomes": dict(Counter(trial["outcome"] for trial in trials)),
        "source_sha256": sha(Path(__file__).read_bytes()), "grading_status": "prepared_not_yet_semantically_judged"})
    print(json.dumps({"slots": len(trials), "attempts": len(bindings), "items": len(items),
                      "by_case": dict(Counter(case for case, _ in items.values()))}, indent=2))


if __name__ == "__main__":
    main()

