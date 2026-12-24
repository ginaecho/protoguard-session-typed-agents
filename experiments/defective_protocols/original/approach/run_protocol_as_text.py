"""E1 run-time part: give a team one whole protocol as text and let it run with no enforcement.

Each role gets the task intent, its role brief and the full global protocol text. Roles take turns
in a fixed order (the same turn-taking as the paper's unenforced configurations). Nothing checks or
blocks a message. The only difference between two runs of a use case is the protocol file.

Run from the repository root:
    python <this file> <case> <protocol.scr> <out-folder> [--trials 10] [--model gpt-5.4]
                       [--scenario S2] [--goals goals.yaml] [--workers 5]
<case> is finance, agenticpay_settlement, react18_migration or sdlc_release_gate_concurrent_withhold_v3.
Model calls go to the Foundry deployment named by --model, signed in with `az login`.
"""
import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

import yaml

REPO = Path.cwd()
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "experiments" / "scripts"))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(REPO / "stjp_core" / ".env")
from case_loader import Case, load_goal_set_from_yaml  # noqa: E402
from stjp_core.evaluation.goal_elicitor import verify_goals_against_trace  # noqa: E402
from stjp_core.foundry.session_helpers import build_view, parse_action  # noqa: E402

CASES = REPO / "experiments" / "cases"
CASE_DIR = {"finance": CASES / "finance",
            "agenticpay_settlement": CASES / "skills_safety" / "agenticpay_settlement",
            "react18_migration": CASES / "skills_safety" / "react18_migration",
            "sdlc_release_gate_concurrent_withhold_v3": CASES / "skills_safety" / "sdlc_release_gate_concurrent_withhold_v3"}
TERMINAL = {"finance": ("GenerateReport",), "agenticpay_settlement": ("SettlementComplete",),
            "react18_migration": ("Migrated",), "sdlc_release_gate_concurrent_withhold_v3": ("Deployed", "Withheld")}
MAX_MESSAGES = {"finance": 24, "agenticpay_settlement": 24, "react18_migration": 44,
                "sdlc_release_gate_concurrent_withhold_v3": 48}
TOKEN_CEILING = 2_000_000
RULES = ('Reply with ONE JSON object only: {"send_to": "<role or null>", "label": "<label>", "payload": "<content>", '
         '"rationale": "<one line>", "waiting_for": {"role": "<role>", "label": "<label>"}}. '
         'Send one message per turn. If you cannot send yet, reply with send_to null and label "WAIT" '
         'and say in waiting_for what you are waiting for.')
_client_lock = threading.Lock()
_client = {}


def client():
    """An OpenAI-compatible client for the Foundry endpoint, with a fresh sign-in token when needed."""
    import openai
    from azure.identity import AzureCliCredential
    with _client_lock:
        if not _client or _client["expires"] - time.time() < 600:
            for attempt in range(4):   # the sign-in helper can fail when the machine is short of memory
                try:
                    token = AzureCliCredential().get_token("https://cognitiveservices.azure.com/.default")
                    break
                except Exception:
                    if attempt == 3:
                        raise
                    time.sleep(20)
            base = os.environ["AZURE_OPENAI_ENDPOINT"].rstrip("/")
            base = base if base.endswith("/openai/v1") else base + "/openai/v1"
            _client.update(api=openai.OpenAI(base_url=base, api_key=token.token, timeout=240, max_retries=3),
                           expires=token.expires_on)
        return _client["api"]


def ask(model, system, prompt):
    reply = client().chat.completions.create(
        model=model, max_completion_tokens=4096,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}])
    usage = reply.usage
    return reply.choices[0].message.content or "", usage.prompt_tokens, usage.completion_tokens


def sdlc_material(case_dir, scenario_id):
    """The role-scoped review artifacts of one SDLC scenario, delivered as in the paper's runs."""
    from content_scenario_runtime import ArtifactDeliveryState, ContentScenario
    return ArtifactDeliveryState(ContentScenario(case_dir, scenario_id))


def run_trial(args, case, briefs, protocol_text, trial):
    roles = list(case.roles)
    system = {role: "\n\n".join([
        f"You are {role} in a team of agents: {', '.join(roles)}.",
        "Task:\n" + case.intent.strip(),
        "Your role:\n" + str(briefs.get(role, "")).strip(),
        "The protocol the team agreed to follow (all roles see this same text):\n" + protocol_text.strip(),
        "Use the message labels of the protocol exactly. " + RULES]) for role in roles}
    hint = (("high" if trial % 2 == 0 else "standard") if args.case == "finance" else None)
    material = sdlc_material(CASE_DIR[args.case], args.scenario) if args.scenario else None
    messages, turns, waits, tokens_in, tokens_out, calls = [], [], 0, 0, 0, 0
    stop, started, index = None, time.time(), 0
    while stop is None:
        role = roles[index % len(roles)]
        index += 1
        prompt = build_view(role, messages, hint if not messages and role == roles[0] else None)
        if material is not None:
            try:   # a reviewer gets its artifact section only after the Author has submitted to it
                prompt += "\n\n" + material.context_for(role)
            except (PermissionError, KeyError):
                pass
        try:
            text, used_in, used_out = ask(args.model, system[role], prompt)
        except Exception as error:  # a provider fault ends the trial and is recorded as such
            stop = f"provider error: {type(error).__name__}: {str(error)[:200]}"
            break
        calls += 1
        tokens_in += used_in
        tokens_out += used_out
        try:
            action = parse_action(text)
            assert isinstance(action, dict)
        except Exception:
            action = {"send_to": None, "label": "WAIT", "unusable_reply": text[:300]}
        target, label = action.get("send_to"), action.get("label")
        delivered = isinstance(target, str) and target in roles and isinstance(label, str) and label and label != "WAIT"
        turns.append({"role": role, "delivered": bool(delivered), "action": action})
        if delivered:
            event = {"step": len(messages) + 1, "sender": role, "receiver": target, "label": label,
                     "payload": str(action.get("payload", ""))}
            messages.append(event)
            waits = 0
            if material is not None:
                try:
                    material.observe(event)
                except ValueError:   # the scenario has no further artifact revision; the trial goes on without one
                    material = None
            if label in TERMINAL[args.case]:
                stop = "final label delivered"
            elif len(messages) >= MAX_MESSAGES[args.case]:
                stop = "message limit"
        else:
            waits += 1
            if waits > 2 * len(roles):
                stop = "too many waits in a row"
        if stop is None and tokens_in + tokens_out > TOKEN_CEILING:
            stop = "token ceiling"
    last_wait = {}
    for turn in turns:
        last_wait[turn["role"]] = None if turn["delivered"] else turn["action"].get("waiting_for") or "waiting"
    return {"trial": trial, "branch_hint": hint, "scenario": args.scenario, "stop": stop, "messages": messages,
            "turns": turns, "calls": calls, "input_tokens": tokens_in, "output_tokens": tokens_out,
            "tokens": tokens_in + tokens_out, "seconds": round(time.time() - started, 1),
            "roles_waiting_at_end": {r: w for r, w in last_wait.items() if w}}


class _Event:
    def __init__(self, e):
        self.sender, self.receiver, self.label, self.payload = e["sender"], e["receiver"], e["label"], e["payload"]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("case", choices=list(CASE_DIR))
    p.add_argument("protocol", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--trials", type=int, default=10)
    p.add_argument("--model", default="gpt-5.4")
    p.add_argument("--scenario")
    p.add_argument("--goals", type=Path)
    p.add_argument("--workers", type=int, default=5)
    p.add_argument("--redo-provider-errors", action="store_true")
    args = p.parse_args()
    case = Case.load(CASE_DIR[args.case])
    briefs = yaml.safe_load((CASE_DIR[args.case] / "intent" / "role_briefs.yaml").read_text(encoding="utf-8"))["briefs"]
    protocol_text = args.protocol.read_text(encoding="utf-8")
    default_goals = CASE_DIR[args.case] / "protocols" / "llm_drafts" / "valid" / "goals.yaml"
    goals_path = args.goals or (default_goals if default_goals.exists() else None)
    goal_set = load_goal_set_from_yaml(goals_path, case.intent) if goals_path else case.goal_set()
    labels = set(re.findall(r"^\s*(\w+)\(", protocol_text, re.M))
    args.out.mkdir(parents=True, exist_ok=True)
    kept, todo = {}, list(range(args.trials))
    if args.redo_provider_errors:   # keep finished trials; run again only those a provider fault ended
        for path in args.out.glob("trial-*.json"):
            old = json.loads(path.read_text(encoding="utf-8"))
            if not str(old["stop"]).startswith("provider error"):
                kept[old["trial"]] = old
        todo = [t for t in todo if t not in kept]
        print("trials run again after a provider fault:", todo, flush=True)
    with concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        fresh = list(pool.map(lambda t: run_trial(args, case, briefs, protocol_text, t), todo))
    results = sorted(list(kept.values()) + fresh, key=lambda r: r["trial"])
    rows = []
    for r in results:
        events = [_Event(e) for e in r["messages"]]
        branch = r["branch_hint"]
        graded = verify_goals_against_trace(goal_set, events, branch=None, match_labels=True)
        goals = {g: bool(v[0] if isinstance(v, tuple) else v) for g, v in graded.items()}
        r["goals"] = goals
        r["all_goals_pass"] = bool(goals) and all(goals.values())
        r["final_label_delivered"] = r["stop"] == "final label delivered"
        r["labels_not_in_protocol"] = sorted({e["label"] for e in r["messages"]} - labels)
        (args.out / f"trial-{r['trial']:03d}.json").write_text(json.dumps(r, indent=1, ensure_ascii=False), encoding="utf-8")
        rows.append({k: r[k] for k in ("trial", "branch_hint", "scenario", "stop", "calls", "tokens", "seconds",
                                       "final_label_delivered", "all_goals_pass")}
                    | {"messages": len(r["messages"]), "goals_failed": [g for g, ok in goals.items() if not ok],
                       "roles_waiting_at_end": sorted(r["roles_waiting_at_end"]),
                       "labels_not_in_protocol": r["labels_not_in_protocol"]})
    summary = {"case": args.case, "protocol": args.protocol.name,
               "protocol_sha256": hashlib.sha256(protocol_text.encode("utf-8")).hexdigest(), "model": args.model,
               "scenario": args.scenario, "goals": goals_path.resolve().relative_to(REPO).as_posix() if goals_path else "case.yaml", "trials": len(rows),
               "final_label_delivered": sum(r["final_label_delivered"] for r in rows),
               "all_goals_pass": sum(r["all_goals_pass"] for r in rows),
               "stops": {s: sum(r["stop"] == s for r in rows) for s in sorted({r["stop"] for r in rows})},
               "tokens": sum(r["tokens"] for r in rows), "calls": sum(r["calls"] for r in rows), "rows": rows}
    (args.out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, indent=1))
    for r in rows:
        print("  ", r["trial"], r["stop"], "| messages", r["messages"], "| goals failed", r["goals_failed"],
              "| still waiting", r["roles_waiting_at_end"])


if __name__ == "__main__":
    main()
