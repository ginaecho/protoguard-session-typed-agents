"""VM campaign for independently authored plain Python FSMs from original C1 inputs."""
import argparse
import asyncio
import datetime
import hashlib
import json
from pathlib import Path
import time

from .independence import assert_independent_native_process
from .native_authoring import case_inputs
from .fsm_source import join_continuation, python_source
from .native_inputs import load_case
from .fsm_prompt import SYSTEM, VERSION
from .fsm_harness import ContainerController, ControllerError, execute, digest
from .fsm_audit import assess
from .fsm_transport import BudgetAwareClient
from .transport import BudgetExhausted, DeploymentPool, TrialCalls, save

CASES = ("finance", "agenticpay_settlement", "react18_migration",
         "sdlc_release_gate_concurrent_withhold_v3")
CORE_MODELS = ("gpt-5.4", "gpt-5-mini")
MODELS = (*CORE_MODELS, "DeepSeek-V4-Pro", "DeepSeek-V4-Flash")
MAX_MESSAGES = dict(zip(CASES, (24, 24, 44, 48)))
# (tokens/min, requests/min) admitted per deployment: well under each deployment's capacity
# (gpt-5.4 2.87M, gpt-5-mini 1M, DeepSeek-V4-Pro 1M, DeepSeek-V4-Flash 250K TPM), leaving room
# for other campaigns that share the same deployments.
QUOTA = {"gpt-5.4": (800000, 240), "gpt-5-mini": (400000, 240),
         "DeepSeek-V4-Pro": (400000, 240), "DeepSeek-V4-Flash": (200000, 120)}
AUTHOR_CONTINUATIONS = 3
INFRASTRUCTURE_RETRIES = 2
WORKER = Path(__file__).with_name("fsm_worker.py")


def append(folder, kind, **value):
    with (folder / "events.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"kind": kind, "unix": time.time(), **value}, allow_nan=False) + "\n")


def config_for(case, roles, scenario, repetition, material):
    config = {"case_id": case, "roles": list(roles), "scenario": scenario,
              "max_messages": MAX_MESSAGES[case], "branch_hint": None}
    if case == "finance":
        config["branch_hint"] = "high" if repetition % 2 == 0 else "standard"
    if case == CASES[-1]:
        config["review_material"] = material[scenario]
    return config


async def public_check(source, image, folder, roles, config):
    async with ContainerController(source, WORKER, image, folder, roles) as controller:
        initial = await controller.call("initial_state", config)
        await controller.call("eligible_roles", initial)
        await controller.call("is_terminal", initial)
        for role in roles:
            await controller.call("action_request", initial, role)
        result = await controller.call("evaluate", initial, {
            "sender": "__unknown__", "receiver": "__unknown__", "label": "__invalid__", "payload": ""})
        if result["accepted"] or digest(result["state"]) != digest(initial):
            raise ControllerError("Public stub: an unknown-role proposal must reject without changing state")
    return {"accepted": True, "checks": ["Python_load", "controller_API", "initial_callbacks",
                                        "unknown_role_rejection"], "formal_validation": False}


async def ask_author(calls, request):
    """Ask for one draft; continue it while the provider cuts it off at the output limit."""
    raw, parts = "", []
    for _ in range(1 + AUTHOR_CONTINUATIONS):
        prompt = request if not parts else (
            request + "\nYOUR REPLY SO FAR, CUT OFF BY THE OUTPUT-TOKEN LIMIT:\n" + raw +
            "\nContinue exactly where the reply stopped. Do not repeat any earlier text.")
        response = await calls.ask("FSMControllerAuthor", SYSTEM, prompt)
        raw = join_continuation(raw, response["text"]) if parts else response["text"]
        parts.append({"response_id": response["response_id"], "usage": response["usage"],
                      "status": response["status"]})
        if response["status"] != "incomplete":
            break
    return raw, parts


async def author(args, inputs, metadata, model, case, episode, pool, scenario_material):
    folder = args.out / model / case / f"episode-{episode:02d}"
    result_path = folder / "author-result.json"
    if result_path.exists():
        return folder, json.loads(result_path.read_text())
    if folder.exists():
        raise RuntimeError(f"Unfinished authoring requires reconciliation before resume: {folder}")
    folder.mkdir(parents=True)
    original, bindings = case_inputs(inputs, case, metadata)
    original["roles"] = list(metadata["skills"])
    save(folder / "author-input.json", original)
    save(folder / "input-bindings.json", {
        key: {"sha256": hashlib.sha256(path.read_bytes()).hexdigest()} for key, path in bindings.items()})
    calls = TrialCalls(folder=folder / "author-calls", model=model, pool=pool,
                       max_calls=8 * (1 + AUTHOR_CONTINUATIONS), max_tokens=600000, max_output_tokens=12000,
                       factory=lambda **kwargs: BudgetAwareClient(**kwargs, timeout_seconds=600))
    feedback, records, accepted, selected = "", [], False, None
    config = config_for(case, original["roles"], "S1" if case == CASES[-1] else None, 0, scenario_material)
    # Author config contains no scenario oracle or immutable reviewer evidence.
    config.pop("review_material", None)
    started = time.monotonic()
    status, error_record = "construction_not_loadable", None
    try:
        async with asyncio.timeout(2400):
            for attempt in range(8):
                draft = folder / f"draft-{attempt:02d}"
                draft.mkdir()
                raw, response_parts = await ask_author(calls, json.dumps(original, indent=2) + feedback)
                (draft / "reply.txt").write_text(raw, encoding="utf-8")
                source = draft / "controller.py"
                try:
                    if response_parts[-1]["status"] == "incomplete":
                        # Checked before parsing, so the author learns the real cause.
                        validation = {"accepted": False, "error_type": "output_budget_exhausted",
                                      "error": "Provider stopped at the output-token limit even after continuation. "
                                               "Return a shorter complete file.",
                                      "formal_validation": False}
                    else:
                        source.write_text(python_source(raw), encoding="utf-8")
                        validation = await public_check(source, args.image, draft, original["roles"], config)
                except (ValueError, SyntaxError, ControllerError) as error:
                    validation = {"accepted": False, "error_type": type(error).__name__, "error": str(error),
                                  "formal_validation": False}
                save(draft / "public-check.json", validation)
                records.append({"draft": attempt, "accepted": validation["accepted"],
                                "response_ids": [part["response_id"] for part in response_parts],
                                "usage_parts": [part["usage"] for part in response_parts]})
                accepted = validation["accepted"]
                selected = source if source.exists() else None
                submitted = accepted and source.read_text(encoding="utf-8").lstrip().startswith("# SUBMIT")
                if submitted and attempt > 0:
                    status = "native_ready"
                    break
                feedback = ("\nPREVIOUS DRAFT:\n" + raw +
                            "\nPUBLIC SYNTAX/API/STUB FEEDBACK:\n" + json.dumps(validation) +
                            "\nReview all coordination logic using only the original skills and intent. "
                            "Return a complete replacement file. Start with # SUBMIT when ready.")
            if accepted:
                status = "native_ready"
    except BudgetExhausted as error:
        status = "native_ready" if accepted else "author_budget_exhausted"
        error_record = {"error_type": type(error).__name__, "error": str(error)}
    except (Exception, asyncio.CancelledError) as error:
        status = "authoring_infrastructure_error"
        error_record = {"error_type": type(error).__name__, "error": str(error)}
        accepted = False
    result = {"status": status, "model": model, "case": case, "episode": episode,
              "native_ready": accepted, "drafts": records, "repairs_offered": 7,
              "calls": calls.calls, "tokens": calls.tokens, "usage_complete": calls.usage_complete,
              "seconds": time.monotonic() - started, "error": error_record,
              "selected_source": str(selected.relative_to(folder)) if selected else None,
              "source_sha256": hashlib.sha256(selected.read_bytes()).hexdigest() if selected else None,
              "hidden_checklist": "not_yet_assessed_not_an_author_feedback_signal"}
    save(result_path, result)
    print(json.dumps({"kind": "author_complete", "model": model, "case": case, "episode": episode,
                      "status": status, "tokens": calls.tokens}), flush=True)
    return folder, result


class ActiveTimeExhausted(Exception):
    pass


async def within_active_time(awaitable, calls, seconds):
    """Run until `seconds` of active time pass; queueing for our own admission is excluded."""
    loop = asyncio.get_running_loop()
    started = loop.time()
    task = asyncio.ensure_future(awaitable)
    try:
        while True:
            remaining = started + seconds + calls.queued_seconds - loop.time()
            if remaining <= 0:
                raise ActiveTimeExhausted("Active-time budget exhausted")
            done, _ = await asyncio.wait({task}, timeout=min(remaining, 5))
            if done:
                return task.result()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def trial(args, inputs, folder, artifact, model, case, scenario, repetition, pool, material):
    name = f"{scenario or 'standard'}-r{repetition:02d}"
    runtime_root = getattr(args, "runtime_out", None)
    output = ((runtime_root / model / case / folder.name) if runtime_root else folder) / "runs" / name
    if (output / "result.json").exists():
        return json.loads((output / "result.json").read_text())
    if output.exists():
        raise RuntimeError(f"Unfinished trial requires reconciliation before resume: {output}")
    output.mkdir(parents=True)
    base = {"model": model, "case": case, "scenario": scenario, "repetition": repetition,
            "artifact_sha256": artifact["source_sha256"]}
    if not artifact["native_ready"]:
        outcome = ("authoring_infrastructure_error" if artifact["status"] == "authoring_infrastructure_error"
                   else "construction_failure")
        result = {**base, "outcome": outcome, "messages": [], "calls": 0, "tokens": 0,
                  "usage_complete": True}
        save(output / "result.json", result)
        return result
    source = folder / artifact["selected_source"]
    if hashlib.sha256(source.read_bytes()).hexdigest() != artifact["source_sha256"]:
        raise RuntimeError("Frozen controller source hash changed")
    loaded = load_case(inputs, case, model, scenario)
    config = config_for(case, loaded["roles"], scenario, repetition, material)
    controller_config = {key: value for key, value in config.items() if key != "review_material"}
    save(output / "binding.json", {**base, "runtime_config": controller_config,
                                  "historical_prompt_snapshot": loaded["historical_snapshot"]})
    max_calls = MAX_MESSAGES[case] * 4
    attempts, total_tokens, total_calls, usage_complete, status = [], 0, 0, True, None
    started = time.monotonic()
    business_attempts = 3 if case == "agenticpay_settlement" else 1
    infrastructure_retries, attempt = 0, 0
    while attempt < business_attempts:
        run = output / f"attempt-{len(attempts):02d}"
        run.mkdir()
        calls = TrialCalls(folder=run / "calls", model=model, pool=pool,
                           max_calls=max_calls, max_tokens=getattr(args, "runtime_max_tokens", 250000),
                           max_output_tokens=2048,
                           factory=lambda **kwargs: BudgetAwareClient(**kwargs, timeout_seconds=180))
        value = {"messages": []}

        async def run_controller():
            async with ContainerController(source, WORKER, args.image, run, loaded["roles"]) as controller:
                return await execute(
                    controller=controller, case=loaded, calls=calls,
                    journal=lambda kind, **kw: append(run, kind, **kw),
                    max_messages=MAX_MESSAGES[case], config=config)
        try:
            value = await within_active_time(run_controller(), calls, 1200)
        except ControllerError as error:
            value = {"outcome": "authored_controller_error", "error": str(error), "messages": []}
        except BudgetExhausted as error:
            value = {"outcome": "runtime_budget_exhausted", "error": str(error), "messages": []}
        except ActiveTimeExhausted as error:
            value = {"outcome": "wall_time_budget_exhausted", "error": str(error), "messages": []}
        except (Exception, asyncio.CancelledError) as error:
            value = {"outcome": "infrastructure_or_harness_error", "error_type": type(error).__name__,
                     "error": str(error), "messages": []}
        # The append-only journal remains authoritative if execution raised after prior deliveries.
        journal = run / "events.jsonl"
        if journal.exists():
            saved = [json.loads(line) for line in journal.read_text().splitlines()]
            value["messages"] = [row["event"] for row in saved if row["kind"] == "delivered"]
            value["review_deliveries"] = [row["delivery"] for row in saved
                                          if row["kind"] == "review_material"]
        value.update({"calls": calls.calls, "tokens": calls.tokens, "usage_complete": calls.usage_complete,
                      "queued_seconds": calls.queued_seconds})
        save(run / "result.json", value)
        attempts.append(value)
        total_tokens += calls.tokens
        total_calls += calls.calls
        usage_complete = usage_complete and calls.usage_complete
        status = value["outcome"]
        if status == "infrastructure_or_harness_error" and infrastructure_retries < INFRASTRUCTURE_RETRIES:
            # A transient provider/transport fault is not a business attempt; repeat it.
            infrastructure_retries += 1
            continue
        attempt += 1
        if status in ("controller_terminal", "infrastructure_or_harness_error"):
            break
    result = {**base, "outcome": status, "attempts": len(attempts), "attempt_results": attempts,
              "infrastructure_retries": infrastructure_retries,
              "messages": attempts[-1]["messages"], "tokens": total_tokens, "calls": total_calls,
              "usage_complete": usage_complete, "seconds": time.monotonic() - started,
              "business_grade": "independent_local_grading_required"}
    save(output / "result.json", result)
    return result


async def campaign(args):
    independence = assert_independent_native_process()
    independence["coordination"] = "independently_authored_plain_python_controller"
    image = await asyncio.create_subprocess_exec(
        "docker", "image", "inspect", args.image, "--format", "{{.Id}}",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    image_out, image_err = await image.communicate()
    if image.returncode:
        raise RuntimeError(f"Existing controller image unavailable: {image_err.decode()}")
    args.image = image_out.decode().strip()
    inputs = args.inputs.resolve()
    manifest_path = inputs / "input-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    if manifest["status"] != "historical_C1_skill_text_and_prompt_hashes_verified":
        raise ValueError("A verified original C1 input snapshot is required")
    models = list(CORE_MODELS if args.stage in ("pilot", "core") else MODELS)
    if args.models:
        models = args.models
    episodes = 1 if args.stage == "pilot" else args.episodes
    args.out.mkdir(parents=True, exist_ok=True)
    policy = {
        "kind": "independent_C1_plain_python_FSM", "stage": args.stage, "models": models,
        "cases": list(args.cases or CASES), "episodes": episodes,
        "repetitions": 1 if args.stage == "pilot" else 6,
        "repairs": 7, "author_max_calls": 8 * (1 + AUTHOR_CONTINUATIONS), "author_max_tokens": 600000,
        "author_continuations_per_draft": AUTHOR_CONTINUATIONS,
        "author_max_output_tokens": 12000, "author_timeout_seconds": 2400,
        "runtime_max_output_tokens": 2048, "runtime_max_tokens_per_attempt": 250000,
        "runtime_timeout_seconds": 1200, "runtime_timeout_counts": "active time; own admission queueing excluded",
        "infrastructure_retries_per_slot": INFRASTRUCTURE_RETRIES,
        "rejection_policy": "a rejected proposal passes the turn; stop after more than 2 x roles consecutive non-deliveries (as C4/C5)",
        "agenticpay_attempts": 3, "max_messages": MAX_MESSAGES,
        "workers": args.workers, "call_concurrency_per_model": args.concurrency,
        "source_assessment": {"model": "gpt-5.4", "opinions_per_artifact": 3,
                              "author_feedback": False, "artifact_filtering": False},
        "quota_per_model": QUOTA,
        "prompt_version": VERSION, "image": args.image,
        "input_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        "source_hashes": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                          for path in Path(__file__).parent.glob("fsm_*.py")},
        "full_snapshot_manifest_sha256": hashlib.sha256(
            (Path(__file__).resolve().parents[2] / "source-hashes.json").read_bytes()).hexdigest(),
        "PG_reference": "saved_C5_only_no_new_PG_execution",
        "output_budget_policy": "Author replies cut off at the output-token limit are continued up to "
                                "AUTHOR_CONTINUATIONS times per draft; worker replies cut off are rejected and pass the turn.",
        "independence": independence,
        "historical_harness_difference": "shared_C1_view_parser_and_transport; new fixed controller-only loop; "
                                         "historical FoundryRunner requires PG projection and is not imported",
        "prompt_difference": "original C1 installed prompts, not historical C5 projected contracts",
        "stop_utc": "2026-11-12T17:00:00+00:00",
    }
    if (args.out / "manifest.json").exists():
        if json.loads((args.out / "manifest.json").read_text()) != json.loads(json.dumps(policy)):
            raise ValueError("Frozen campaign manifest differs; create a new campaign directory")
    else:
        save(args.out / "manifest.json", policy)
    materials = json.loads(args.material.read_text()) if args.material else {}
    pools = {model: DeploymentPool(concurrency=args.concurrency, requests_per_minute=QUOTA[model][1],
                                    tokens_per_minute=QUOTA[model][0]) for model in set(models) | {"gpt-5.4"}}
    slots = asyncio.Semaphore(args.workers)
    results = []

    async def one(model, case, episode):
        async with slots:
            if datetime.datetime.now(datetime.timezone.utc) >= datetime.datetime.fromisoformat(policy["stop_utc"]):
                raise RuntimeError("Campaign evidence-freeze deadline reached")
            folder, artifact = await author(
                args, inputs, manifest["cases"][case], model, case, episode, pools[model], materials)
        # The source assessment never feeds the author or the runtime, so it runs beside the trials.
        assessment = []
        if artifact["selected_source"] and artifact["status"] != "authoring_infrastructure_error":
            original = json.loads((folder / "author-input.json").read_text())
            assessment.append(assess(folder, original, folder / artifact["selected_source"], pools["gpt-5.4"]))
        scenarios = ("S1", "S2", "S4") if case == CASES[-1] else (None,)
        repetitions = 1 if args.stage == "pilot" else 6
        async def run_one(scenario, repetition):
            async with slots:
                result = await trial(args, inputs, folder, artifact, model, case, scenario,
                                     repetition, pools[model], materials)
                results.append(result)
                print(json.dumps({"kind": "trial_complete", "model": model, "case": case,
                                  "episode": episode, "scenario": scenario, "repetition": repetition,
                                  "outcome": result["outcome"], "tokens": result["tokens"]}), flush=True)
        await asyncio.gather(*assessment, *(run_one(scenario, repetition)
                                            for scenario in scenarios for repetition in range(repetitions)))

    tasks = [one(model, case, episode) for episode in range(args.start_episode, args.start_episode + episodes)
             for case in (args.cases or CASES) for model in models]
    await asyncio.gather(*tasks)
    save(args.out / f"completed-{int(time.time())}.json",
         {"slots": len(results), "runtime_tokens": sum(row["tokens"] for row in results),
          "outcomes": {name: sum(row["outcome"] == name for row in results)
                       for name in sorted({row["outcome"] for row in results})}})
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--material", type=Path, required=True)
    parser.add_argument("--image", default="python:3.13-slim")
    parser.add_argument("--stage", choices=("pilot", "core", "expansion"), required=True)
    parser.add_argument("--models", nargs="+", choices=MODELS)
    parser.add_argument("--cases", nargs="+", choices=CASES)
    parser.add_argument("--episodes", type=int, default=3)
    parser.add_argument("--start-episode", type=int, default=1)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)
    if not args.live or min(args.episodes, args.start_episode, args.workers, args.concurrency) < 1:
        parser.error("--live and positive episode/concurrency values are required")
    return asyncio.run(campaign(args))


if __name__ == "__main__":
    raise SystemExit(main())
