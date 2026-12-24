"""Verify the frozen audit and reproduce the selective FSM report without network calls."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import zipfile


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def unpack_judgments(root):
    """The judgment folders ship as two zips, to keep paths short. Unpack them once."""
    grading = root / "approach" / "grading"
    for folder in (grading / "original", grading / "current" / "review"):
        packed = folder.with_name(folder.name + ".zip")
        if not folder.exists() and packed.exists():
            with zipfile.ZipFile(packed) as archive:
                archive.extractall(folder)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    unpack_judgments(root)
    validator_path = root / "approach" / "grading" / "shared_validator.py"
    spec = importlib.util.spec_from_file_location("frozen_validator", validator_path)
    validator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(validator)
    original = root / "approach" / "grading" / "original"
    reports = [(original, original / "judgments" / (case + ".json"))
               for case in ("finance", "agenticpay_settlement", "react18_migration")]
    reports += [(original / "sdlc5", p) for p in sorted((original / "sdlc5" / "judgments").glob("*.json"))]
    original_seen = set()
    for base, path in reports:
        report = read(path)
        case = report["case"]
        requirements = {r["id"]: r for r in report["requirements"]}
        card = read(base / "requirements" / (case + ".json"))
        card_hash = card.pop("sha256")
        if hashlib.sha256(validator.canonical(card)).hexdigest() != card_hash:
            raise ValueError(f"Original card changed: {case}")
        for judgment in report["judgments"]:
            item = judgment["item"]
            if item in original_seen:
                raise ValueError("Duplicate original judgment")
            original_seen.add(item)
            evidence = read(base / "blind" / case / (item + ".json"))
            if (hashlib.sha256(validator.canonical(evidence)).hexdigest() != item
                    or evidence["requirements_card"] != card_hash):
                raise ValueError(f"Original evidence changed: {item}")
            validator.validate_judgment(judgment, requirements, evidence)
    expected_original = set()
    for case in ("finance", "agenticpay_settlement", "react18_migration"):
        expected_original.update(read(original / "blind" / case / "inventory.json")["items"])
    case = "sdlc_release_gate_concurrent_withhold_v3"
    for suffix in ("a", "b"):
        expected_original.update(read(original / "sdlc5" / "blind" / case /
                                      f"inventory-full5{suffix}.json")["items"])
    if original_seen != expected_original:
        raise ValueError("Original judgment coverage differs")
    print("Original unique judgments verified:", len(original_seen), flush=True)
    current = root / "approach" / "grading" / "current"
    subprocess.run([sys.executable, str(current / "validate_reviews.py"), "--require-complete"], check=True)
    runtime = root / "approach" / "uncapped_rerun" / "runtime-r2"
    snapshot = read(runtime / "snapshot-sha256.json")
    for name, digest in snapshot.items():
        if hashlib.sha256((runtime / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Runtime snapshot changed: {name}")
    manifest = read(root / "runs" / "combined-manifest.json")
    rows = read(root / "runs" / "combined-trial-grades.json")
    keys = {(r["model"], r["case"], r["episode"], r["run_name"]) for r in rows}
    if len(rows) != 720 or len(keys) != 720 or {tuple(s["key"]) for s in manifest["slots"]} != keys:
        raise ValueError("Combined slots have gaps or duplicates")
    for slot in manifest["slots"]:
        if hashlib.sha256((root / slot["result_path"]).read_bytes()).hexdigest() != slot["result_sha256"]:
            raise ValueError(f"Selected raw result changed: {slot['key']}")
    if sum(not r["usage_complete"] for r in rows) != len(manifest["unresolved_evidence_slots"]):
        raise ValueError("Unresolved usage flags differ")
    if manifest["publication_ready"] is not False or manifest["complete_provider_spend_verified"] is not False:
        raise ValueError("Unresolved spend was incorrectly certified")
    if read(root / "runs" / "combined-summary.json") != read(current / "combined-summary.json"):
        raise ValueError("Published summary and reproduction input differ")
    if read(root / "runs" / "combined-trial-grades.json") != read(current / "combined-trial-grades.json"):
        raise ValueError("Published per-trial grades differ")
    subprocess.run([sys.executable, str(current / "build_summary.py"), "--verify"], check=True)
    subprocess.run([sys.executable, str(current / "goal_coverage.py"), "--verify"], check=True)
    print("Verified 720 slots, fresh grading, reproducible tables and explicit unresolved-spend flags.")


if __name__ == "__main__":
    main()
