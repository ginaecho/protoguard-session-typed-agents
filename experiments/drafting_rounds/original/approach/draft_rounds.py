"""E2: how many drafting rounds does a model need to reach a valid and faithful protocol?

One episode: the model gets the task intent and the role list and drafts a Scribble global protocol.
nuScr checks the draft (well-formedness, then projection of every role). A rejected draft goes back to
the model with nuScr's message, up to --rounds rounds. No lessons are carried between episodes.

Faithful means, on the accepted protocol:
  coverage  every required interaction of the use case appears: for each goal of the case, some message
            from the goal's sender to the goal's receiver (labels are not compared)
  order     every [sequence] rule of the case's v1.policy holds on every path: whenever the `after`
            sender->receiver message occurs, the `before` sender->receiver message occurred earlier

Run from the repository root:
    python <this file> --model gpt-5.4 [--repeats 10] [--rounds 8] [--workers 3] [--cases finance,...]
Writes runs/<model>/<case>/<nn>/{round-k.scr, episode.json} and runs/results.csv.
"""
import argparse
import concurrent.futures
import csv
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

REPO = Path.cwd()
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "experiments" / "scripts"))
HERE = Path(__file__).resolve().parent
RUNS = HERE.parent / "runs"
sys.path.insert(0, str(HERE.parent.parent / "workflow_translation" / "approach"))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(REPO / "stjp_core" / ".env")
import scribble_normalize as N  # noqa: E402
from case_loader import Case, load_goal_set_from_yaml  # noqa: E402
from stjp_core.compiler.nuscr_compiler import NuscrCompiler  # noqa: E402

CASES = REPO / "experiments" / "cases"
CASE_DIR = {"finance": CASES / "finance",
            "agenticpay_settlement": CASES / "skills_safety" / "agenticpay_settlement",
            "react18_migration": CASES / "skills_safety" / "react18_migration",
            "sdlc_release_gate_concurrent_withhold_v3": CASES / "skills_safety" / "sdlc_release_gate_concurrent_withhold_v3"}
SYSTEM = """You write multiparty protocols in Scribble for a team of agents.
Return one complete Scribble file and nothing else.

Syntax:
  module workflow;
  data <java> "java.lang.String" from "rt.jar" as String;
  global protocol Name(role A, role B, role C) {
      Label(String) from A to B;
      choice at A {
          OptionOne(String) from A to B;
          ...
      } or {
          OptionTwo(String) from A to B;
          ...
      }
      rec Loop { ...; continue Loop; }
  }

Rules:
- Use exactly the roles you are given.
- In a choice, the first message of every branch is sent by the role that chooses, and the branches
  begin with different labels.
- Do not write anything after a choice or a rec block inside the same block.
- Every message has one sender and one receiver.
"""
_lock = threading.Lock()
_client = {}
_nuscr_lock = threading.Lock()


def client():
    import openai
    from azure.identity import AzureCliCredential
    with _lock:
        if not _client or _client["expires"] - time.time() < 600:
            for attempt in range(4):
                try:
                    token = AzureCliCredential().get_token("https://cognitiveservices.azure.com/.default")
                    break
                except Exception:
                    if attempt == 3:
                        raise
                    time.sleep(20)
            base = os.environ["AZURE_OPENAI_ENDPOINT"].rstrip("/")
            base = base if base.endswith("/openai/v1") else base + "/openai/v1"
            _client.update(api=openai.OpenAI(base_url=base, api_key=token.token, timeout=300, max_retries=3),
                           expires=token.expires_on)
        return _client["api"]


def extract(text):
    fenced = re.search(r"```[a-zA-Z]*\n(.*?)```", text, re.S)
    return (fenced.group(1) if fenced else text).strip() + "\n"


def nuscr_check(path, text):
    """(accepted, message). The draft is first rewritten so nothing follows a choice (meaning unchanged)."""
    try:
        name = re.search(r"global protocol (\w+)", text).group(1)
        roles = re.findall(r"role (\w+)", text[text.index("global protocol"):].split("{", 1)[0])
        rewritten, moved = N.normalize(text)
    except Exception as error:
        return False, f"The file could not be read as a Scribble global protocol: {error}"
    checked = path.with_suffix(".normalized.scr") if moved else path
    if moved:
        checked.write_text(rewritten, encoding="utf-8")
    with _nuscr_lock:
        compiler = NuscrCompiler()
        ok, message = compiler.validate(checked)
        if ok:
            for role in roles:
                try:
                    compiler.project_local_type(checked, name, role)
                except RuntimeError as error:
                    return False, f"Projection on role {role} failed: {str(error)[-500:]}"
    return ok, message[:900]


def paths(block):
    """Every path through a parsed block, as lists of (sender, receiver, label). A loop is walked once."""
    if not block:
        return [[]]
    head, rest = block[0], block[1:]
    if head[0] == "msg":
        m = re.match(r"(\w+)\s*\(.*?\)\s*from\s+(\w+)\s+to\s+(\w+)", head[1])
        step = [(m.group(2), m.group(3), m.group(1))] if m else []
        return [step + p for p in paths(rest)]
    if head[0] == "continue":
        return [[]]
    if head[0] == "rec":
        return [a + b for a in paths(head[2]) for b in paths(rest)]
    return [a + b for branch in head[2] for a in paths(branch) for b in paths(rest)]


def faithful(case, text):
    loaded = Case.load(CASE_DIR[case])
    goals_path = CASE_DIR[case] / "protocols" / "llm_drafts" / "valid" / "goals.yaml"
    goals = (load_goal_set_from_yaml(goals_path, loaded.intent) if goals_path.exists() else loaded.goal_set()).goals
    clean = re.sub(r"//[^\n]*", "", text)
    block, _ = N._parse_block(clean, clean.index("{", clean.index("global protocol")) + 1)
    all_paths = paths(block)
    pairs = {(s, r) for p in all_paths for s, r, _ in p}
    missing = sorted({f"{g.anchor_sender}->{g.anchor_receiver}" for g in goals
                      if (g.anchor_sender, g.anchor_receiver) not in pairs})
    broken = []
    policy = CASE_DIR[case] / "protocols" / "v1.policy"
    if policy.exists():
        rules = re.findall(r"\[sequence\]\s*id:\s*(\S+).*?before:\s*(\w+)\s*->\s*(\w+).*?after:\s*(\w+)\s*->\s*(\w+)",
                           policy.read_text(encoding="utf-8"), re.S)
        for rule, bs, br, as_, ar in rules:
            if (bs, br) == (as_, ar):   # same role pair on both sides: cannot be read without labels
                continue
            for p in all_paths:
                # labels are not compared, so the rule is read on the LAST after-message of the path:
                # it must come after some before-message (a role pair can carry earlier notices too)
                after = [i for i, (s, r, _) in enumerate(p) if (s, r) == (as_, ar)]
                before = [i for i, (s, r, _) in enumerate(p) if (s, r) == (bs, br)]
                if after and not (before and before[0] < after[-1]):
                    broken.append(rule)
                    break
    return {"coverage_missing": missing, "order_rules_broken": sorted(set(broken)),
            "faithful": not missing and not broken}


def episode(args, case, number):
    folder = RUNS / args.model / case / f"{number:02d}"
    if (folder / "episode.json").exists():
        return json.loads((folder / "episode.json").read_text(encoding="utf-8"))
    folder.mkdir(parents=True, exist_ok=True)
    loaded = Case.load(CASE_DIR[case])
    task = (f"Task intent:\n{loaded.intent.strip()}\n\nRoles: {', '.join(loaded.roles)}\n\n"
            "Write the Scribble global protocol for this team.")
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": task}]
    record = {"case": case, "model": args.model, "episode": number, "rounds": [], "valid_at_round": None,
              "tokens": 0, "faithful": None}
    for round_number in range(1, args.rounds + 1):
        try:
            reply = client().chat.completions.create(model=args.model, max_completion_tokens=6000, messages=messages)
        except Exception as error:
            record["provider_error"] = f"{type(error).__name__}: {str(error)[:200]}"
            break
        record["tokens"] += reply.usage.total_tokens
        text = extract(reply.choices[0].message.content or "")
        path = folder / f"round-{round_number}.scr"
        path.write_text(text, encoding="utf-8")
        ok, message = nuscr_check(path, text)
        record["rounds"].append({"round": round_number, "accepted": ok, "nuscr_message": message})
        if ok:
            record["valid_at_round"] = round_number
            record.update(faithful(case, text))
            break
        messages += [{"role": "assistant", "content": text},
                     {"role": "user", "content": "The protocol checker rejected this protocol:\n" + message +
                      "\n\nReturn the complete corrected Scribble file."}]
    (folder / "episode.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    return record


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--model", required=True)
    p.add_argument("--repeats", type=int, default=10)
    p.add_argument("--rounds", type=int, default=8)
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--cases", default=",".join(CASE_DIR))
    args = p.parse_args()
    jobs = [(c, n) for c in args.cases.split(",") for n in range(args.repeats)]
    with concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        records = list(pool.map(lambda j: episode(args, *j), jobs))
    for r in records:
        print(r["case"][:12], r["episode"], "valid at round", r["valid_at_round"], "faithful", r.get("faithful"),
              "| missing", r.get("coverage_missing"), "| order", r.get("order_rules_broken"), flush=True)
    rows = []
    for model_dir in sorted(p for p in RUNS.iterdir() if p.is_dir()):
        for path in sorted(model_dir.glob("*/*/episode.json")):
            r = json.loads(path.read_text(encoding="utf-8"))
            rows.append({"model": r["model"], "case": r["case"], "episode": r["episode"],
                         "first_draft_valid": bool(r["rounds"]) and r["rounds"][0]["accepted"],
                         "valid_at_round": r["valid_at_round"] or "", "rounds_used": len(r["rounds"]),
                         "faithful": "" if r.get("faithful") is None else r["faithful"],
                         "coverage_missing": ";".join(r.get("coverage_missing") or []),
                         "order_rules_broken": ";".join(r.get("order_rules_broken") or []), "tokens": r["tokens"],
                         "first_rejection": (r["rounds"][0]["nuscr_message"][:160] if r["rounds"] and not r["rounds"][0]["accepted"] else "")})
    with open(RUNS / "results.csv", "w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
