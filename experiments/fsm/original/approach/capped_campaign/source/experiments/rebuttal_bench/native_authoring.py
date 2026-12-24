"""Author native workflows from frozen C1 inputs through Foundry, without formal checkers."""
from __future__ import annotations

import argparse
import ast
import asyncio
import hashlib
import json
from pathlib import Path
import subprocess
import time
import uuid

from .native_author_prompt import VERSION, instructions
from .independence import assert_independent_native_process
from .transport import AuditedClient, DeploymentPool, TrialCalls, save
from .workflow_records import record_workflow

BUILD_MARKER = "NATIVE_BUILD_RESULT="


def python_source(text: str) -> str:
    source = text.strip()
    if source.startswith("```"):
        lines = source.splitlines()
        if lines[0].strip() not in ("```", "```python") or lines[-1].strip() != "```":
            raise ValueError("Return one complete Python file or one Python code fence")
        source = "\n".join(lines[1:-1])
    ast.parse(source)
    return source + "\n"


def validate_native(source: Path, framework: str, roles: list[str], folder: Path,
                    image: str, sudo: bool) -> dict:
    """Execute untrusted author code only in an isolated container, without credentials."""
    command = (["sudo", "-n"] if sudo else []) + ["docker"]
    cid = folder / "container-id.txt"
    stdout, stderr = folder / "native-stdout.txt", folder / "native-stderr.txt"
    checker = Path(__file__).with_name("native_build_check.py").resolve()
    limit = 150
    args = command + [
        "run", "--rm", "--network", "none", "--read-only",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--pids-limit", "128", "--memory", "512m", "--cpus", "1",
        "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m", "--cidfile", str(cid.resolve()),
        "--mount", f"type=bind,source={source.resolve()},target=/input/workflow.py,readonly",
        "--mount", f"type=bind,source={checker},target=/trusted/native_build_check.py,readonly",
        "--entrypoint", "python", image, "-I", "/trusted/native_build_check.py",
        "--source", "/input/workflow.py", "--framework", framework, "--roles", json.dumps(roles),
    ]
    save(folder / "native-command.json", {"argv": args, "timeout_seconds": limit,
                                        "checker_sha256": hashlib.sha256(checker.read_bytes()).hexdigest(),
                                        "output_limit_bytes": 8 * 1024 * 1024})
    started, interrupted = time.monotonic(), None
    with stdout.open("xb") as out, stderr.open("xb") as err:
        process = subprocess.Popen(args, stdout=out, stderr=err)
        try:
            while process.poll() is None:
                if time.monotonic() - started > limit:
                    interrupted = "native_build_timeout"
                    break
                if stdout.stat().st_size + stderr.stat().st_size > 8 * 1024 * 1024:
                    interrupted = "native_build_output_limit"
                    break
                time.sleep(0.2)
        finally:
            if process.poll() is None:
                if cid.exists():
                    container_id = cid.read_text().strip()
                    if not container_id or any(c not in "0123456789abcdef" for c in container_id):
                        raise ValueError("Invalid owned container identifier")
                    stopped = subprocess.run(command + ["stop", "--time", "1", container_id],
                                             capture_output=True, text=True, timeout=30)
                    save(folder / "container-stop.json", {"returncode": stopped.returncode,
                                                          "stdout": stopped.stdout, "stderr": stopped.stderr})
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(timeout=10)
    text = stdout.read_text(encoding="utf-8", errors="replace")
    marked = [line[len(BUILD_MARKER):] for line in text.splitlines() if line.startswith(BUILD_MARKER)]
    if interrupted or not marked:
        error = stderr.read_text(encoding="utf-8", errors="replace")[-12000:]
        if process.returncode == 137:
            error = ("The check process was killed for exceeding its 512 MB memory limit (exit 137) while "
                     "running scripted C1 turns. Workflow state probably grows without bound, for example "
                     "a list reducer that appends a whole role queue on every turn. " + error)
        return {"accepted": False, "error_type": interrupted or "native_build_process_error",
                "error": error, "returncode": process.returncode, "formal_checks": []}
    result = json.loads(marked[-1])
    if type(result.get("accepted")) is not bool:
        raise ValueError("Native build checker returned no acceptance decision")
    if result["accepted"] and process.returncode != 0:
        return {"accepted": False, "error_type": "native_process_failed_after_export",
                "returncode": process.returncode, "formal_checks": []}
    return result


def case_inputs(root: Path, case: str, metadata: dict) -> tuple[dict, dict]:
    directory = root / "inputs" / case
    inputs = {"intent.txt": directory / "intent.txt"}
    skills = {}
    for role, binding in metadata["skills"].items():
        path = directory / "skills" / f"{role}.md"
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != binding["sha256"]:
            raise ValueError(f"Original C1 skill changed: {case}/{role}")
        inputs[f"skills/{role}.md"] = path
        skills[role] = data.decode("utf-8")
    for index, snapshot in enumerate(metadata["worker_prompt_sets"]):
        for role, binding in snapshot["roles"].items():
            path = root / binding["path"]
            if hashlib.sha256(path.read_bytes()).hexdigest() != binding["sha256"]:
                raise ValueError(f"Historical C1 worker prompt changed: {case}/{role}")
            inputs[f"worker_prompts/snapshot-{index}/{role}.md"] = path
    prompt = {"case_id": case, "intent": inputs["intent.txt"].read_text(encoding="utf-8"),
              "unchanged_C1_skills": skills}
    return prompt, inputs


async def campaign(args):
    independence = assert_independent_native_process()
    manifest = json.loads((args.inputs / "input-manifest.json").read_text(encoding="utf-8"))
    if manifest["status"] != "historical_C1_skill_text_and_prompt_hashes_verified":
        raise ValueError("Only historically verified C1 inputs may be used for native authoring")
    selected = args.cases or list(manifest["cases"])
    if any(case not in manifest["cases"] for case in selected):
        raise ValueError("Unknown frozen C1 case")
    seeds = json.loads(args.repair_seeds.read_text(encoding="utf-8")) if args.repair_seeds else {}
    cells = ([tuple(key.split("/")) for key in seeds] if seeds else
             [(case, framework) for case in selected for framework in args.frameworks])
    if any(len(cell) != 2 or cell[0] not in selected or cell[1] not in args.frameworks for cell in cells):
        raise ValueError("Repair seeds must refer to the selected native case/framework cells")
    docker = (["sudo", "-n"] if args.docker_sudo else []) + ["docker"]
    image = subprocess.run(docker + ["image", "inspect", args.image, "--format", "{{.Id}}"],
                           capture_output=True, text=True, timeout=30, check=True).stdout.strip()
    args.out.mkdir(parents=True, exist_ok=False)
    save(args.out / "manifest.json", {
        "kind": "native_workflow_authoring_from_original_C1", "author_model": args.model,
        "cases": selected, "frameworks": args.frameworks, "workers": args.workers,
        "max_attempts": args.attempts, "max_output_tokens": 12000,
        "input_manifest_sha256": hashlib.sha256((args.inputs / "input-manifest.json").read_bytes()).hexdigest(),
        "author_prompt_version": VERSION, "native_validation_image": image,
        "nuScr_checks": False, "projection": False, "PG_reference": "reuse_existing_C5",
        "sampling": "provider_defaults",
        "request_timeout_seconds": 600,
        "independence": independence,
        "cells": cells,
        "repair_seed_sha256": hashlib.sha256(args.repair_seeds.read_bytes()).hexdigest() if args.repair_seeds else None,
    })
    pool = DeploymentPool(concurrency=args.workers, requests_per_minute=10, tokens_per_minute=500000)
    slots = asyncio.Semaphore(args.workers)

    async def one(case, framework):
        async with slots:
            folder = args.out / case / framework
            calls = TrialCalls(
                folder=folder / "calls", model=args.model, pool=pool,
                max_calls=args.attempts, max_tokens=300000, max_output_tokens=12000,
                factory=lambda **kwargs: AuditedClient(**kwargs, timeout_seconds=600))
            prompt, inputs = case_inputs(args.inputs, case, manifest["cases"][case])
            original = json.dumps(prompt, ensure_ascii=False, indent=2)
            feedback, attempts, accepted = "", [], False
            seed = seeds.get(f"{case}/{framework}")
            if seed:
                previous = Path(seed["source"]).read_text(encoding="utf-8")
                feedback = ("\n\nEXISTING NATIVE WORKFLOW SOURCE:\n" + previous +
                            "\n\nNATIVE RUNTIME/API DIAGNOSTIC:\n" + json.dumps(seed["diagnostic"]) +
                            "\nCorrect only native API, async binding, and I/O contract errors. "
                            "Preserve the C1 skills and business coordination logic.")
            for attempt in range(1, args.attempts + 1):
                directory = folder / f"attempt-{attempt:02d}"
                directory.mkdir()
                try:
                    response = await calls.ask("NativeWorkflowAuthor", instructions(framework),
                                               original + feedback)
                    raw = response["text"]
                    (directory / "author-response.txt").write_text(raw, encoding="utf-8")
                    source = directory / "workflow.py"
                    try:
                        source.write_text(python_source(raw), encoding="utf-8")
                    except (ValueError, SyntaxError) as error:
                        validation = {"accepted": False, "error_type": type(error).__name__, "error": str(error),
                                      "formal_checks": [], "validation_kind": "Python_syntax_only"}
                    else:
                        validation = await asyncio.to_thread(validate_native, source, framework,
                                                             list(prompt["unchanged_C1_skills"]), directory,
                                                             args.image, args.docker_sudo)
                    save(directory / "native-validation.json", validation)
                    package_version = validation.get("package_version", "native_build_rejected")
                    record = record_workflow(
                        directory / "workflow-record", framework=framework, package_version=package_version,
                        native_graph=validation.get("topology"), sources={
                            "author-response.txt": directory / "author-response.txt",
                            **({"workflow.py": source} if source.exists() else {}),
                        }, inputs=inputs,
                        authoring={"model": args.model, "attempt": attempt, "prompt_version": VERSION,
                                   "response_id": response["response_id"], "conversation_id": response["conversation_id"],
                                   "usage": response["usage"]},
                        native_validation={k: v for k, v in validation.items() if k != "topology"})
                except Exception as error:
                    result = {"case": case, "framework": framework, "status": "infrastructure_or_harness_error",
                              "error_type": type(error).__name__, "error": str(error),
                              "known_tokens": calls.tokens, "usage_complete": calls.usage_complete, "attempts": attempts}
                    save(folder / "result.json", result)
                    print(json.dumps({k: result[k] for k in ("case", "framework", "status", "error_type", "error")}), flush=True)
                    return result
                attempts.append({"attempt": attempt, "accepted": validation["accepted"],
                                 "workflow_id": record["workflow_id"]})
                if validation["accepted"]:
                    accepted = True
                    break
                feedback = ("\n\nPREVIOUS PYTHON SOURCE:\n" + raw +
                            "\n\nPYTHON/NATIVE FRAMEWORK/C1 TURN-SEMANTICS DIAGNOSTIC:\n" +
                            json.dumps({k: v for k, v in validation.items() if k != "topology"},
                                       ensure_ascii=False)[-12000:] +
                            "\nReturn a corrected complete native Python file. Keep the original C1 inputs unchanged.")
            result = {"case": case, "framework": framework,
                      "status": "native_build_accepted" if accepted else "native_build_rejected_after_cap",
                      "attempts": attempts, "calls": calls.calls, "known_tokens": calls.tokens,
                      "usage_complete": calls.usage_complete}
            save(folder / "result.json", result)
            print(json.dumps(result), flush=True)
            return result

    results = await asyncio.gather(*(one(case, framework) for case, framework in cells))
    save(args.out / "summary.json", {"workflows": results})
    return int(any(r["status"] == "infrastructure_or_harness_error" for r in results))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--model", default="gpt-5.4")
    parser.add_argument("--cases", nargs="+")
    parser.add_argument("--frameworks", nargs="+", choices=["maf", "langgraph"], default=["maf", "langgraph"])
    parser.add_argument("--repair-seeds", type=Path)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--docker-sudo", action="store_true")
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)
    if not args.live or args.workers < 1 or args.attempts < 1:
        parser.error("--live and positive worker/attempt limits are required")
    return asyncio.run(campaign(args))


if __name__ == "__main__":
    raise SystemExit(main())
