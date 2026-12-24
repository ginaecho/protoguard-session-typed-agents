"""Assemble an immutable selective revision without rewriting the baseline."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import zipfile

from .fsm_replacement import combine, read, sha, write


def assemble(plan, baseline, original_zip, replacements, destination, *, evidence_only=False):
    combined = combine(plan, baseline, replacements, evidence_only=evidence_only)
    if destination.exists() or destination.with_name(destination.name + ".partial").exists():
        raise ValueError("Revision destination already exists; reconcile it before retrying")
    selected = {tuple(s["key"]): s for s in combined["slots"] if s["reasons"]}
    replaced_prefixes = {"runs/" + s["original_relative"] + "/" for s in selected.values()}
    staging = destination.with_name(destination.name + ".partial")
    staging.mkdir(parents=True)
    hashes = {}
    usage = defaultdict(Counter)
    curated = re.compile(r"(?:binding\.json|result\.json|attempt-\d+/(?:events\.jsonl|result\.json))$")
    original_manifest = read(baseline / "zip-member-sha256.json")

    def add(target_zip, name, data, small=False):
        if name in hashes:
            raise ValueError(f"Duplicate packaged member: {name}")
        if PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts:
            raise ValueError(f"Unsafe packaged member: {name}")
        hashes[name] = hashlib.sha256(data).hexdigest()
        target_zip.writestr(name, data)
        if "/trials/" in name and "/calls/call-" in name:
            trial_name = name.split("/attempt-", 1)[0]
            if name.endswith("/intent.json"):
                usage[trial_name]["call_intents"] += 1
            elif name.endswith("/response.json"):
                receipt = json.loads(data)["usage"]
                prompt, completion, total = [receipt[k] for k in
                                              ("input_tokens", "output_tokens", "total_tokens")]
                cached = receipt["input_tokens_details"]["cached_tokens"]
                if (any(type(n) is not int or n < 0 for n in (prompt, completion, total, cached))
                        or prompt + completion != total or cached > prompt):
                    raise ValueError(f"Invalid provider usage: {name}")
                usage[trial_name].update({"prompt_tokens": prompt, "completion_tokens": completion,
                                         "cached_tokens": cached, "total_tokens": total,
                                         "saved_responses": 1})
        if small:
            path = staging / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    old_tokens, replacement_tokens = 0, 0
    with zipfile.ZipFile(original_zip) as old, zipfile.ZipFile(
            staging / "runs.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=6) as target:
        if set(old.namelist()) != set(original_manifest) or len(old.namelist()) != len(original_manifest):
            raise ValueError("Baseline ZIP member coverage changed")
        for info in old.infolist():
            data = old.read(info)
            if hashlib.sha256(data).hexdigest() != original_manifest[info.filename]:
                raise ValueError(f"Baseline ZIP hash changed: {info.filename}")
            if any(info.filename.startswith(prefix) for prefix in replaced_prefixes):
                continue
            local = baseline / PurePosixPath(info.filename).relative_to("runs")
            add(target, info.filename, data, small=local.is_file())
        for key, slot in selected.items():
            model, case, episode, name = key
            source = replacements / slot["runtime_relative"]
            original = baseline / slot["original_relative"] / "result.json"
            old_tokens += read(original)["tokens"]
            replacement_tokens += read(source / "result.json")["tokens"]
            for path in sorted(source.rglob("*")):
                if path.is_file():
                    relative = path.relative_to(source).as_posix()
                    name = "runs/" + slot["original_relative"] + "/" + relative
                    add(target, name, path.read_bytes(), small=bool(curated.fullmatch(relative)))
        # The canonical selected controller is available both zipped and unzipped.
        for path in sorted(baseline.glob("*/*/ep*/controller.py")):
            add(target, "runs/" + path.relative_to(baseline).as_posix(), path.read_bytes(), small=True)
    actual = list((staging / "runs").glob("*/*/ep*/trials/*/result.json"))
    if len(actual) != combined["configured"]:
        raise ValueError(f"Packaged trial coverage mismatch: {len(actual)}")
    for slot in combined["slots"]:
        path = staging / "runs" / slot["original_relative"] / "result.json"
        if sha(path) != slot["result_sha256"]:
            raise ValueError(f"Packaged selected result differs: {path}")
        result = read(path)
        counts = usage["runs/" + slot["original_relative"]]
        if counts["total_tokens"] != result["tokens"] or counts["call_intents"] != result["calls"]:
            raise ValueError(f"Packaged receipts and runtime totals disagree: {path}")
        slot["usage"] = {key: counts[key] for key in (
            "prompt_tokens", "completion_tokens", "cached_tokens", "total_tokens",
            "saved_responses", "call_intents")}
        slot["wall_seconds"] = result["seconds"]
        slot["queued_seconds"] = sum(a["queued_seconds"] for a in result["attempt_results"])
        slot["queue_excluded_seconds"] = slot["wall_seconds"] - slot["queued_seconds"]
        slot["result_path"] = "runs/" + slot["original_relative"] + "/result.json"
        if slot["superseded_evidence"]:
            slot["superseded_evidence"] = "../../runs/" + slot["original_relative"] + "/result.json"
    write(staging / "runs" / "zip-member-sha256.json", hashes)
    with zipfile.ZipFile(staging / "runs.zip") as archive:
        if set(archive.namelist()) != set(hashes) or archive.testzip() is not None:
            raise ValueError("Final ZIP member coverage or CRC check failed")
    write(staging / "combined-manifest.json", combined)
    write(staging / "acquisition.json", {
        "superseded_recorded_tokens": old_tokens, "replacement_recorded_tokens": replacement_tokens,
        "replacement_slots": len(selected),
        "warning": "Original incomplete usage remains incomplete. Rerunning does not recover missing spend.",
        "safety": "Original superseded and infrastructure-prefix evidence must remain in the acquisition audit.",
        "grading_status": "Replacement attempts require new independent judgments; old scores cannot transfer."})
    for name in ("selection.json", "execution.json"):
        if (replacements / name).exists():
            shutil.copyfile(replacements / name, staging / name)
    staging.rename(destination)
    return combined


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("plan", "baseline", "original-zip", "replacements", "destination"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--evidence-only", action="store_true",
                        help="Archive unresolved slots with explicit flags; never mark publication-ready")
    args = parser.parse_args(argv)
    combined = assemble(read(args.plan), args.baseline, args.original_zip, args.replacements,
                        args.destination, evidence_only=args.evidence_only)
    print(json.dumps({"slots": combined["configured"], "publication_ready": combined["publication_ready"]}))


if __name__ == "__main__":
    main()
