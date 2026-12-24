"""Frozen selective FSM reruns and fail-closed, 720-slot evidence lineage."""
import argparse
import asyncio
from collections import Counter
import hashlib
import json
from pathlib import Path
import time
from types import SimpleNamespace

TASKS = {"finance": "finance", "agenticpay": "agenticpay_settlement",
         "react18": "react18_migration", "sdlc": "sdlc_release_gate_concurrent_withhold_v3"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)


def build_plan(root, expected=720):
    slots = []
    for path in sorted(root.glob("*/*/ep*/trials/*/result.json")):
        model, task, episode, _, name, _ = path.relative_to(root).parts
        value = read(path)
        reasons = []
        if any(a["outcome"] == "runtime_budget_exhausted" for a in value["attempt_results"]):
            reasons.append("runtime_budget")
        if value["usage_complete"] is not True:
            reasons.append("incomplete_usage")
        case = TASKS[task]
        ep = "episode-" + episode[2:]
        slots.append({"key": [model, case, ep, name], "reasons": reasons,
                      "original_relative": path.parent.relative_to(root).as_posix(),
                      "original_sha256": sha(path),
                      "runtime_relative": f"{model}/{case}/{ep}/runs/{name}",
                      "source_tree": ("full5a" if model == "DeepSeek-V4-Flash" else "full5b")
                                     if task == "sdlc" else "full4"})
    keys = [tuple(s["key"]) for s in slots]
    if len(slots) != expected or len(set(keys)) != expected:
        raise ValueError(f"Expected {expected} unique baseline slots, got {len(slots)}/{len(set(keys))}")
    return {"version": "c1-fsm-selective-uncapped-v1", "configured": expected,
            "selection": "any prior runtime-budget stop OR incomplete saved usage; not success-selected",
            "runtime_max_tokens": None, "controllers": "frozen; no repair or reauthoring",
            "selected": sum(bool(s["reasons"]) for s in slots), "slots": slots}


def validate_judgments(problems, expected, actual):
    if any(problems.values()):
        raise ValueError("Judgment validation failed; publication refused")
    if set(expected) != set(actual):
        raise ValueError("Judgment coverage mismatch; publication refused")


def combine(plan, baseline, replacements, *, evidence_only=False):
    rows = []
    for slot in plan["slots"]:
        original = baseline / slot["original_relative"] / "result.json"
        if sha(original) != slot["original_sha256"]:
            raise ValueError(f"Original result changed: {original}")
        generation = "replacement" if slot["reasons"] else "original"
        result = replacements / slot["runtime_relative"] / "result.json" if slot["reasons"] else original
        if not result.exists():
            raise ValueError(f"Missing replacement: {result}")
        value = read(result)
        original_value = read(original)
        for field in ("model", "case", "scenario", "repetition", "artifact_sha256"):
            if value[field] != original_value[field]:
                raise ValueError(f"Replacement {field} binding differs: {result}")
        if slot["reasons"] and (value["usage_complete"] is not True or
                               value["outcome"] == "infrastructure_or_harness_error"):
            if not evidence_only:
                raise ValueError(f"Replacement needs reconciliation, not publication: {result}")
        rows.append({**slot, "selected_generation": generation, "result_path": str(result.resolve()),
                     "result_sha256": sha(result), "usage_complete": value["usage_complete"],
                     "outcome": value["outcome"], "grading_status": "requires_current_evidence_judgment",
                     "superseded_evidence": str(original.resolve()) if slot["reasons"] else None})
    if len(rows) != plan["configured"] or len({tuple(s["key"]) for s in rows}) != plan["configured"]:
        raise ValueError("Combined slots have gaps or duplicates")
    return {"version": plan["version"], "configured": plan["configured"], "slots": rows,
            "outcomes": dict(Counter(r["outcome"] for r in rows)),
            "cost_policy": "Report selected execution AND all acquisition/retry/superseded spend separately.",
            "safety_policy": "Review every attempt, including infrastructure and superseded partial traces.",
            "comparison": "Selective replacement dataset; 640 retained slots were not reacquired uncapped.",
            "unresolved_evidence_slots": [s["key"] for s in rows if not s["usage_complete"]
                                          or s["outcome"] == "infrastructure_or_harness_error"],
            "evidence_only": evidence_only,
            "publication_ready": False}


async def dispatch(selected, worker, *, workers, workers_per_model):
    bound = asyncio.Semaphore(workers)
    models = {slot["key"][0] for slot in selected}
    per_model = {model: asyncio.Semaphore(workers_per_model) for model in models}

    async def one(slot):
        # Acquire the model slot first so its queue cannot occupy global workers.
        async with per_model[slot["key"][0]], bound:
            await worker(slot)

    await asyncio.gather(*(one(slot) for slot in selected))


async def run(args):
    from .fsm_campaign import QUOTA, trial
    from .transport import DeploymentPool

    plan = read(args.plan)
    selected = [s for s in plan["slots"] if s["reasons"]]
    if len(selected) != plan["selected"] or len({tuple(s["key"]) for s in selected}) != len(selected):
        raise ValueError("Invalid selected-slot inventory")
    if args.out.exists() and (args.out / "selection.json").exists():
        if read(args.out / "selection.json") != plan:
            raise ValueError("Frozen selection changed")
    else:
        write(args.out / "selection.json", plan)
    execution = {
        "version": plan["version"], "selected_slots": len(selected),
        "runtime_max_tokens": None, "max_output_tokens": 2048,
        "active_seconds_per_attempt": 1200, "max_calls": "4 * case delivered-message cap",
        "workers": args.workers, "concurrency": args.concurrency, "image": args.image,
        "workers_per_model": args.workers_per_model,
        "selection_sha256": sha(args.plan), "material_sha256": sha(args.material),
        "input_manifest_sha256": sha(args.inputs / "input-manifest.json"),
        "source_sha256": {p.name: sha(p) for p in Path(__file__).parent.glob("*.py")},
        "grading": "independent grading required; controller termination is not success",
    }
    execution_path = args.out / "execution.json"
    if execution_path.exists():
        if read(execution_path) != execution:
            raise ValueError("Execution configuration changed")
    else:
        write(execution_path, execution)
    materials = read(args.material)
    pools = {m: DeploymentPool(concurrency=args.concurrency, requests_per_minute=QUOTA[m][1],
                              tokens_per_minute=QUOTA[m][0]) for m in {s["key"][0] for s in selected}}
    runtime = SimpleNamespace(image=args.image, runtime_out=args.out, runtime_max_tokens=None)
    results = []
    # Verify every frozen source before making the first paid call.
    for slot in selected:
        model, case, episode, name = slot["key"]
        folder = args.source_base / slot["source_tree"] / model / case / episode
        artifact = read(folder / "author-result.json")
        if not artifact["native_ready"] or sha(folder / artifact["selected_source"]) != artifact["source_sha256"]:
            raise ValueError(f"Frozen controller changed or not runnable: {folder}")
        old = read(folder / "runs" / name / "result.json")
        if sha(folder / "runs" / name / "result.json") != slot["original_sha256"]:
            raise ValueError(f"Original VM slot differs from local baseline: {folder / name}")
        if old["artifact_sha256"] != artifact["source_sha256"]:
            raise ValueError("Original source binding differs")
    print(json.dumps({"kind": "preflight_passed", "selected": len(selected),
                      "runtime_max_tokens": None}), flush=True)

    async def one(slot):
        model, case, episode, name = slot["key"]
        folder = args.source_base / slot["source_tree"] / model / case / episode
        artifact = read(folder / "author-result.json")
        original = read(folder / "runs" / name / "result.json")
        result = await trial(runtime, args.inputs, folder, artifact, model, case,
                             original["scenario"], original["repetition"], pools[model], materials)
        results.append(result)
        print(json.dumps({"kind": "replacement_complete", "key": slot["key"],
                          "outcome": result["outcome"], "tokens": result["tokens"],
                          "usage_complete": result["usage_complete"]}), flush=True)

    await dispatch(selected, one, workers=args.workers, workers_per_model=args.workers_per_model)
    write(args.out / f"completed-{int(time.time())}.json",
          {"slots": len(results), "runtime_tokens": sum(r["tokens"] for r in results),
           "usage_incomplete": sum(not r["usage_complete"] for r in results),
           "outcomes": dict(Counter(r["outcome"] for r in results))})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--baseline", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("combine")
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--baseline", type=Path, required=True)
    p.add_argument("--replacements", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("run")
    for name in ("plan", "source-base", "inputs", "material", "out"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--image", required=True)
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--workers-per-model", type=int, default=8)
    p.add_argument("--concurrency", type=int, default=4)
    p.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "plan":
        write(args.out, build_plan(args.baseline))
    elif args.command == "combine":
        write(args.out, combine(read(args.plan), args.baseline, args.replacements))
    else:
        if not args.live or min(args.workers, args.workers_per_model, args.concurrency) < 1:
            parser.error("--live and positive worker/concurrency values are required")
        asyncio.run(run(args))


if __name__ == "__main__":
    main()
