"""Read-only provider reconciliation. Never create an agent, conversation or response."""
import importlib.util
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "vm-export" / "src" / "packages" / "protoguard-maf" / "src" / "protoguard_maf" / "foundry.py"


def main():
    spec = importlib.util.spec_from_file_location("frozen_foundry_get_only", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    os.environ["AZURE_AI_PROJECT_ENDPOINT"] = "https://<resource>.services.ai.azure.com/api/projects/<project>"
    client = module.FoundryClient(model="DeepSeek-V4-Flash", http_attempts=1, timeout_seconds=60)
    out = ROOT / "reconciliation"
    out.mkdir(exist_ok=True)
    for path in sorted((ROOT / "vm-export" / "results").glob(
            "*/sdlc_release_gate_concurrent_withhold_v3/episode-03/runs/*/attempt-*/calls/call-*/error.json")):
        error = json.loads(path.read_text())
        if error["error_type"] != "TimeoutError":
            continue
        folder = path.parent
        intent = json.loads((folder / "intent.json").read_text())
        calls = [json.loads(p.read_text()) for p in folder.glob("http-*.before.json")]
        inference = [c for c in calls if c["method"] == "POST" and c["route"].endswith("/responses")]
        if len(inference) != 1:
            raise ValueError("Ambiguous original inference route")
        base = inference[0]["route"].removesuffix("/responses")
        route = base + "/conversations/" + intent["conversation_id"] + "/items?limit=100"
        name = path.parents[3].name + "-" + folder.name + "-conversation-items.json"
        target = out / name
        if target.exists():
            print("preserved existing lookup", name)
            continue
        try:
            response = client._request(route, "GET")
            value = {"method": "GET", "route": route, "original_call": str(folder.relative_to(ROOT)),
                     "response": response}
        except module.FoundryHTTPError as fault:
            value = {"method": "GET", "route": route, "original_call": str(folder.relative_to(ROOT)),
                     "error": str(fault), "status": fault.status}
        with target.open("x", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2)
        print(name, "status", value.get("status", "ok"))
        if "response" in value:
            response = value["response"]
            print("response keys", list(response))
            print("item schemas", [(i.get("type"), list(i)) for i in response.get("data", [])])


if __name__ == "__main__":
    main()
