"""Load only verified historical C1 worker inputs for native execution."""
import hashlib
import json
from pathlib import Path

MODEL_SNAPSHOT = {"gpt-5-mini": 0, "gpt-5.4": 1, "DeepSeek-V4-Pro": 2, "DeepSeek-V4-Flash": 3}
SCENARIO_SNAPSHOT = {"S1": 0, "S2": 1, "S4": 2}


def load_case(root: Path, case: str, model: str, scenario: str | None = None) -> dict:
    manifest = json.loads((root / "input-manifest.json").read_text(encoding="utf-8"))
    if manifest["status"] != "historical_C1_skill_text_and_prompt_hashes_verified":
        raise ValueError("Historical C1 verification is required")
    metadata = manifest["cases"][case]
    snapshots = metadata["worker_prompt_sets"]
    if len(snapshots) == 1:
        index = 0
    elif case == "react18_migration":
        index = MODEL_SNAPSHOT[model]
    elif case == "sdlc_release_gate_concurrent_withhold_v3":
        if scenario not in SCENARIO_SNAPSHOT:
            raise ValueError("SDLC requires its original S1, S2, or S4 scenario")
        index = SCENARIO_SNAPSHOT[scenario]
    else:
        raise ValueError("No declared historical C1 prompt selection rule")
    chosen = snapshots[index]
    prompts = {}
    for role, binding in chosen["roles"].items():
        path = root / binding["path"]
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("C1 prompt path escapes its snapshot")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != binding["sha256"]:
            raise ValueError(f"Historical C1 prompt drift: {role}")
        prompt = data.decode("utf-8")
        limit = chosen["metadata"].get("install_limit")
        if chosen["metadata"].get("install_truncates") and limit is not None and len(prompt) > limit:
            raise ValueError("Historical prompt exceeds its install limit; resolve the installed-byte audit first")
        prompts[role] = prompt
    for role, binding in metadata["skills"].items():
        data = (root / "inputs" / case / "skills" / f"{role}.md").read_bytes()
        if hashlib.sha256(data).hexdigest() != binding["sha256"]:
            raise ValueError(f"Original C1 skill drift: {role}")
    return {"case": case, "roles": tuple(prompts), "system_prompts": prompts,
            "intent": (root / "inputs" / case / "intent.txt").read_text(encoding="utf-8"),
            "historical_snapshot": chosen["snapshot"], "input_metadata": metadata}
