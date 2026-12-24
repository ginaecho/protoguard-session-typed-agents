"""E3 step 1: have the Copilot CLI write each LLM-written workflow as a Scribble global protocol.

Run from the repository root:  python <this file> [--workers 4] [--only <substring>]
Reads   the 80 C1-FSM controllers  (experiment/fsm/runs/<model>/<task>/epNN/controller.py)
        the 8 framework workflows   (experiment/maf_langraph/approach/workflows/<task>/<framework>/workflow.py)
Writes  runs/translations/<name>/{protocol.scr, notes.json, copilot.log}.
Each translation runs in its own empty folder that holds only a copy of the workflow file.
"""
import argparse
import concurrent.futures
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXPERIMENT = HERE.parent.parent
RUNS = HERE.parent / "runs"
PROMPT = (HERE / "TRANSLATE.md").read_text(encoding="utf-8")


def sources():
    out = {}
    for path in sorted((EXPERIMENT / "fsm" / "runs").glob("*/*/ep*/controller.py")):
        model, task, episode = path.parts[-4:-1]
        out[f"fsm__{model}__{task}__{episode}"] = path
    for path in sorted((EXPERIMENT / "maf_langraph" / "approach" / "workflows").glob("*/*/workflow.py")):
        task, framework = path.parts[-3:-1]
        out[f"{framework}__gpt-5.4__{task}"] = path
    return out


def translate(item):
    name, source = item
    target = RUNS / "translations" / name
    if (target / "notes.json").exists():
        return name, "already done"
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="e3_") as work:
        shutil.copy(source, Path(work) / "workflow.py")
        result = subprocess.run(["copilot", "-p", PROMPT, "--model", "auto", "--allow-all-tools"], cwd=work,
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1200,
                                shell=False)
        target.mkdir(parents=True, exist_ok=True)
        (target / "copilot.log").write_text((result.stdout or "") + "\n" + (result.stderr or ""), encoding="utf-8")
        for file in ("protocol.scr", "notes.json"):
            if (Path(work) / file).exists():
                shutil.copy(Path(work) / file, target / file)
    status = "ok" if (target / "notes.json").exists() else "no notes written"
    return name, f"{status} in {time.time() - started:.0f}s"


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--only", default="")
    args = p.parse_args()
    todo = [(k, v) for k, v in sources().items() if args.only in k]
    print(len(todo), "workflows", flush=True)
    with concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        for name, status in pool.map(translate, todo):
            print(name, "|", status, flush=True)
