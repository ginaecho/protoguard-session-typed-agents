"""Reconcile immutable archives in sequence, without slow per-call filesystem reads."""
from collections import Counter, defaultdict
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
BASE = REPO / "docs" / "benchmark" / "analysis" / "experiment" / "fsm"
TASKS = {"finance": "finance", "agenticpay": "agenticpay_settlement",
         "react18": "react18_migration", "sdlc": "sdlc_release_gate_concurrent_withhold_v3"}


def main():
    plan = json.loads((ROOT / "selection.json").read_text())
    slots = {tuple(s["key"]): s for s in plan["slots"]}
    selected = {k: v for k, v in slots.items() if v["reasons"]}
    handoff = json.loads((ROOT / "vm-export" / "handoff.json").read_text())
    preserved = {tuple(s["key"]) for s in handoff["kept_completed"]}
    unique = {}
    intents = set()
    metrics = defaultdict(Counter)
    results = {}
    clocks = {}

    def consume(name, data, generation, key, tail):
        counts = metrics[(generation, key)]
        if tail == "result.json":
            result = json.loads(data)
            results[(generation, key)] = result
            counts["result_sha256"] = hashlib.sha256(data).hexdigest()
        if len(tail.split("/")) != 4 or not tail.startswith("attempt-") or "/calls/call-" not in tail:
            return
        parts = tail.split("/")
        if parts[-1] == "intent.json":
            identity = ("replacement-r1" if generation == "replacement-r2" and key in preserved else generation,
                        key, parts[0], parts[2])
            intents.add(identity)
            counts["call_intents"] += 1
        elif parts[-1] == "response.json":
            response = json.loads(data)
            model, case = key[:2]
            assert response["model"] == model
            u = response["usage"]
            values = [u["input_tokens"], u["output_tokens"], u["total_tokens"],
                      u["input_tokens_details"]["cached_tokens"]]
            assert all(type(v) is int and v >= 0 for v in values)
            assert values[0] + values[1] == values[2] and values[3] <= values[0]
            use = dict(zip(("input", "output", "total", "cached"), values))
            counts.update(use)
            counts["responses"] += 1
            rid = response["response_id"]
            if rid in unique:
                assert unique[rid]["usage"] == use
                assert unique[rid]["model"] == model and unique[rid]["case"] == case
                if generation not in unique[rid]["generations"]:
                    unique[rid]["generations"].append(generation)
            else:
                unique[rid] = {"model": model, "case": case, "usage": use,
                               "generations": [generation], "source": name}

    def raw_tar(data, generation, prefix=""):
        with tarfile.open(fileobj=io.BytesIO(data), mode="r|xz") as archive:
            for entry in archive:
                if not entry.isfile():
                    continue
                name = entry.name
                relative = name[len(prefix):] if prefix and name.startswith(prefix) else name
                if relative == "previous-r1.tar.xz":
                    raw_tar(archive.extractfile(entry).read(), "replacement-r1",
                            "selective-uncapped-20261110-r1/")
                    continue
                if relative == "results/execution.json":
                    clocks[generation + "_execution_artifact_unix"] = entry.mtime
                if relative.startswith("results/completed-") and relative.endswith(".json"):
                    clocks[generation + "_completion_artifact_unix"] = entry.mtime
                parts = PurePosixPath(relative).parts
                if len(parts) < 7 or parts[0] != "results" or parts[4] != "runs":
                    continue
                key = (parts[1], parts[2], parts[3], parts[5])
                if key not in selected:
                    raise ValueError(f"Unexpected replacement slot: {key}")
                tail = "/".join(parts[6:])
                if tail == "result.json" or tail.endswith(("/response.json", "/intent.json")):
                    consume(name, archive.extractfile(entry).read(), generation, key, tail)

    with zipfile.ZipFile(BASE / "runs.zip") as archive:
        for info in archive.infolist():
            parts = PurePosixPath(info.filename).parts
            if len(parts) < 7 or parts[0] != "runs" or parts[4] != "trials":
                continue
            key = (parts[1], TASKS[parts[2]], "episode-" + parts[3][2:], parts[5])
            tail = "/".join(parts[6:])
            if tail == "result.json" or tail.endswith(("/response.json", "/intent.json")):
                data = archive.read(info)
                if tail == "result.json" and hashlib.sha256(data).hexdigest() != slots[key]["original_sha256"]:
                    raise ValueError(f"Baseline result hash changed: {key}")
                consume(info.filename, data, "baseline", key, tail)
    print("baseline stream verified", flush=True)
    raw_tar((ROOT / "evidence.tar.xz").read_bytes(), "replacement-r2")
    print("both replacement streams read", flush=True)
    recovery = json.loads((ROOT / "provider-recovery-export" / "vm-export" / "reconciliation" /
                           "all-generation-recovery.json").read_text())
    for rid, response in recovery["provider_responses"].items():
        if rid in unique:
            continue
        pending = next(p for p in recovery["pending_calls"] if rid in p.get("provider_candidates", []))
        parts = PurePosixPath(pending["path"]).parts
        model = next(m for m in {k[0] for k in slots} if m in parts)
        case = next(c for c in set(TASKS.values()) if c in parts)
        u = response["usage"]
        counts = {"input": u["input_tokens"], "output": u["output_tokens"],
                  "total": u["total_tokens"], "cached": u["input_tokens_details"]["cached_tokens"]}
        assert counts["input"] + counts["output"] == counts["total"]
        unique[rid] = {"model": model, "case": case, "usage": counts,
                       "generations": ["recovered-provider-receipt"], "source": pending["path"]}
    rows = []
    for key, slot in slots.items():
        generation = "replacement-r2" if slot["reasons"] else "baseline"
        result = results[(generation, key)]
        counts = metrics[(generation, key)]
        assert counts["total"] == result["tokens"], key
        assert counts["call_intents"] == result["calls"], key
        if generation == "replacement-r2" and key in preserved:
            assert metrics[("replacement-r1", key)]["result_sha256"] == counts["result_sha256"]
        rows.append({"key": list(key), "generation": generation,
                     **{k: counts[k] for k in ("input", "output", "total", "cached", "responses", "call_intents")},
                     "result_sha256": counts["result_sha256"], "usage_complete": result["usage_complete"],
                     "seconds": result.get("seconds", 0), "outcome": result["outcome"],
                     "queued_seconds": sum(a.get("queued_seconds", 0) for a in result.get("attempt_results", [])),
                     "attempts": result.get("attempts", 0),
                     "infrastructure_retries": result.get("infrastructure_retries", 0)})
    assert len(rows) == 720
    assert sum(m["total"] for (g, k), m in metrics.items() if g == "baseline") == 43331662
    assert sum(m["total"] for (g, k), m in metrics.items() if g == "replacement-r2") == 82918059
    assert sum(m["responses"] for (g, k), m in metrics.items() if g == "replacement-r2") == 5573
    acquisition = defaultdict(Counter)
    for receipt in unique.values():
        acquisition[receipt["model"]].update(receipt["usage"])
        acquisition[receipt["model"]]["responses"] += 1
    value = {"selected_dataset": rows, "unique_acquisition_receipts": unique,
             "acquisition_by_model": {m: dict(v) for m, v in acquisition.items()},
             "unique_call_intents": len(intents), "artifact_timestamps": clocks,
             "recovery_summary": recovery["summary"],
             "policy": "No archived or recovered response changes delivered events. Unknown provider spend stays unknown."}
    path = ROOT / "final-offline-metrics.json"
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, separators=(",", ":"))
    print(json.dumps({"selected_trials": len(rows), "selected_recorded_tokens": sum(r["total"] for r in rows),
                      "selected_responses": sum(r["responses"] for r in rows),
                      "acquisition_recorded_tokens": sum(v["usage"]["total"] for v in unique.values()),
                      "acquisition_recorded_responses": len(unique),
                      "usage_incomplete_slots": sum(not r["usage_complete"] for r in rows),
                      "artifact_timestamps": clocks}))


if __name__ == "__main__":
    main()
