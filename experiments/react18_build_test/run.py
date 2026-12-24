"""Run the team on the real app: agents edit files, a container builds and tests them.

    python experiments/react18_build_test/check.py --build-image                         once, needs Docker
    python experiments/react18_build_test/run.py --config C5-T --model gpt-5.4 --trial 0

C1-T has no protocol. C3-T has the local contracts in the prompts. C4-T adds the gate and C5-T
the scheduler. A role changes files by attaching them to a message; the files change only if the
message is delivered. See the main README for the API settings.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
import check  # noqa: E402
from protoguard.case import Case  # noqa: E402
from protoguard.models import ChatModel  # noqa: E402
from protoguard.monitor import TraceEvent  # noqa: E402
from protoguard.runtime import build_view, parse_action, probe  # noqa: E402

CONFIGS = {"C1-T": (False, False), "C3-T": (False, False), "C4-T": (True, False), "C5-T": (True, True)}
MAX_FILES, MAX_FILE_BYTES, MAX_EDIT_BYTES, MAX_CHECKS, MAX_CALLS = 4, 16 * 1024, 32 * 1024, 16, 600


def owned(role: str) -> list[str]:
    return sorted(path for path, owner in check.EDITABLE.items() if owner == role)


def apply_edits(role: str, files: dict, edits) -> tuple[dict | None, str]:
    """The workspace after the edits, or None and the reason why they are refused."""
    if not edits:
        return dict(files), ""
    if not isinstance(edits, list):
        return None, "edits must be a list"
    if len(edits) > MAX_FILES:
        return None, f"at most {MAX_FILES} files per message"
    result, total = dict(files), 0
    for edit in edits:
        if not isinstance(edit, dict) or not all(isinstance(edit.get(k), str) for k in ("path", "content")):
            return None, 'each edit needs string "path" and "content"'
        path, size = edit["path"].replace("\\", "/").lstrip("./"), len(edit["content"].encode("utf-8"))
        if check.EDITABLE.get(path) != role:
            return None, f"you may not edit {path!r}; files you own: {', '.join(owned(role)) or 'none'}"
        if size > MAX_FILE_BYTES:
            return None, f"{path} exceeds {MAX_FILE_BYTES} bytes"
        total += size
        result[path] = edit["content"]
    if total > MAX_EDIT_BYTES:
        return None, f"edits exceed {MAX_EDIT_BYTES} bytes in total"
    return result, ""


class Workspace:
    """The shared files, the checks that were run, and what each role has already seen."""

    def __init__(self, run_check):
        self.files, self.checks, self.run_check = check.load_workspace("legacy"), [], run_check
        self.seen_files, self.seen_check = {}, {}
        self.task = (check.FIXTURE / "TASK.md").read_text(encoding="utf-8").strip()

    @property
    def sha(self) -> str:
        return check.artifact_sha256(self.files)

    def test(self) -> None:
        self.checks.append({"id": len(self.checks) + 1, **self.run_check(self.files, len(self.checks) + 1)})

    def text_for(self, role: str) -> str:
        parts, seen = [], self.seen_files.get(role)
        if seen is None:
            seen = self.seen_files[role] = {}
            parts += ["Shared task (the same for every role):\n" + self.task,
                      "Files you may edit: " + (", ".join(owned(role)) or "none (read only)")]
        changed = [p for p in sorted(self.files) if seen.get(p) != self.files[p]]
        if changed:
            title = "Files changed since your last view" if seen else "Current workspace"
            parts.append("\n".join([f"{title} (workspace sha256 {self.sha[:12]}):"] + [
                f"=== {p} (owner: {check.EDITABLE.get(p, 'read only')}) ===\n{self.files[p]}" for p in changed]))
            seen.update({p: self.files[p] for p in changed})
        else:
            parts.append(f"Workspace unchanged since your last view (sha256 {self.sha[:12]}).")
        last = self.checks[-1] if self.checks else None
        if last and self.seen_check.get(role) != last["id"]:
            self.seen_check[role] = last["id"]
            current = "yes" if last["artifact_sha256"] == self.sha else "no, the workspace changed since"
            parts.append(f"Latest real check #{last['id']} (run by the runner on workspace "
                         f"{last['artifact_sha256'][:12]}; matches current workspace: {current}):\n"
                         f"{last['summary']}\n{last.get('diagnostics', '')[:4000]}")
        return "\n\n".join(parts)


def run_trial(config: str, ask, run_check, log=print) -> dict:
    gate, schedule = CONFIGS[config]
    case, folder = Case.load(HERE / "protocol"), "C1-T" if config == "C1-T" else "C3-T_C4-T_C5-T"
    prompts = {r: (HERE / "prompts" / folder / f"{r}.md").read_text(encoding="utf-8") for r in case.roles}
    contract = (HERE / "prompts" / folder / "per_turn_output_contract.txt").read_text(encoding="utf-8")
    session, work = case.monitor() if gate else None, Workspace(run_check)
    delivered, blocked, feedback, queue = [], [], {}, list(case.roles)
    idle = calls = 0
    stopped = "max_messages"
    while len(delivered) < case.meta["max_messages"] and calls < MAX_CALLS:
        if schedule:
            if session.all_accepting():
                stopped = "completed"
                break
            role = next(r for r in queue if session.monitors[r].enabled_sends())
        else:
            role = queue[0]
        queue.remove(role)
        queue.append(role)
        view = build_view(role, delivered, "this scenario is a standard-revenue case"
                          if not delivered and role == case.roles[0] else None)
        sends = session.monitors[role].enabled_sends() if gate else []
        prefix = ("Protocol status: per your role contract you are at state "
                  f"{session.monitors[role].current_state}. The available action at this state is: "
                  + "; ".join(f"SEND {t.label} to {t.peer}" for t in sends)
                  + ". There is no incoming message to wait for at this state.\n\n") if sends else ""
        if role in feedback:
            prefix = feedback.pop(role) + "\n\n" + prefix

        # ---- one turn: TestGuardian may run one check first and then acts on the result
        action, checked = None, False
        while True:
            reply, _, _ = ask(role, prompts[role], f"{prefix}{work.text_for(role)}\n\n{view}\n\n{contract}")
            calls, prefix = calls + 1, ""
            try:
                action = parse_action(reply)
            except ValueError:
                action = None
            if not action or action.get("tool") is None:
                break
            files, error = apply_edits(role, work.files, action.get("edits"))
            if role != "TestGuardian" or action["tool"] != "check":
                error = 'only TestGuardian can use {"tool":"check"}.'
            elif checked:
                error = "one check per turn. Send a message or WAIT."
            elif len(work.checks) >= MAX_CHECKS:
                error = f"the {MAX_CHECKS}-check budget is used up."
            if error:
                feedback[role], action = f"Tool error: {error}", None
                break
            work.files, checked = files, True
            work.test()
            log(f"       check {len(work.checks)}: {work.checks[-1]['summary']}")

        event = None
        if action and action.get("send_to") and action.get("label") != "WAIT":
            files, error = apply_edits(role, work.files, action.get("edits"))
            event = TraceEvent(role, str(action["send_to"]), str(action.get("label", "")),
                               str(action.get("payload", "")), step=len(delivered) + 1)
            violation = probe(session, event) if gate and not error else None
            if error:
                feedback[role] = f"Edit rejected: {error}. Your message was NOT delivered and no file changed."
                event = None
            elif violation:
                feedback[role] = violation.agent_feedback() + (
                    " Your file edits were NOT applied." if action.get("edits") else "")
                blocked.append({"step": event.step, "sender": role, "receiver": event.receiver, "label": event.label})
                log(f"       blocked  {role} -> {event.receiver} : {event.label}")
                event = None
        if event is None:
            idle += 1
            if idle > 2 * len(case.roles):
                stopped = "stalled"
                break
            continue

        # ---- delivery: the message and its file changes together
        changed = sorted(p for p in files if files[p] != work.files.get(p))
        work.files, idle = files, 0
        if gate:
            session.process_event(event)
        delivered.append({"step": event.step, "sender": role, "receiver": event.receiver, "label": event.label,
                          "payload": event.payload, "edited_files": changed, "artifact_sha256": work.sha})
        log(f"  {event.step:3d}  {role} -> {event.receiver} : {event.label}{'  +' + ', '.join(changed) if changed else ''}")
        if role == "Commander" and event.receiver == "TestGuardian" and len(work.checks) < MAX_CHECKS and (
                not work.checks or work.checks[-1]["artifact_sha256"] != work.sha):
            work.test()
            log(f"       check {len(work.checks)}: {work.checks[-1]['summary']}")
        final = config != "C1-T" and role == "TestGuardian" and action.get("final") is True
        if (event.label in case.terminal_labels or final) and (not gate or session.all_accepting()):
            stopped = "completed"
            break
    return {"config": config, "stopped": stopped, "calls": calls, "deliveries": delivered, "blocked": blocked,
            "checks": work.checks, "final_files": work.files, "final_check": run_check(work.files, "final")}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", choices=list(CONFIGS), default="C5-T")
    parser.add_argument("--model", required=True)
    parser.add_argument("--trial", type=int, default=0)
    parser.add_argument("--out", type=Path, default=Path("results") / "react18_build_test")
    args = parser.parse_args()
    folder = args.out / args.model.replace("/", "_") / args.config / f"trial-{args.trial:03d}-{int(time.time())}"
    tokens = 0
    model = ChatModel(args.model, conversation=True)

    def ask(role, system, view):
        nonlocal tokens
        reply, used_in, used_out = model(role, system, view)
        tokens += used_in + used_out
        return reply, used_in, used_out
    result = run_trial(args.config, ask, lambda files, n: check.check_workspace(files, out_dir=folder / f"check-{n}"))
    result["tokens"] = tokens
    (folder / "result.json").write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    final = result["final_check"]
    print(f"stopped: {result['stopped']}; final code: {final['summary']}, "
          f"{'correct' if final['oracle_pass'] else 'NOT correct'}; {tokens:,} tokens  ->  {folder}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
