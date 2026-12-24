"""Tool-backed React 18 runner for the hWvs Q2 configurations.

Subclass of the paper's ``FoundryRunner``. The paper runner is not changed.
This runner adds one shared workspace per attempt:

* Roles attach ``edits`` (complete file replacements of files they own) to a
  message. The edits are committed only if the message is delivered, so a gate
  rejection in C4-T/C5-T leaves the workspace unchanged.
* TestGuardian can call ``{"tool": "check"}`` in every configuration. The
  runner builds and tests the exact current workspace in Docker
  (``react_app_tools.check_workspace``) and shows TestGuardian the evidence.
  TestGuardian still writes its own ``TestResult``; nothing rewrites it.
* After the attempt, the final workspace is checked once more. That final
  check is the artifact oracle; agents never see it.

Every configuration gets the same task text, workspace view and check evidence.
The stored paper prompt and runtime switches differ. C1C alone changes the
shared contract's ending line and waits for Commander's confirmation.
"""
from __future__ import annotations

import copy
import json
import re
import time
from pathlib import Path
from typing import Callable, Optional

from baselines.base import AttemptResult
from baselines.foundry_runner import FoundryRunner, _retry_transient
import stjp_core.foundry.session_helpers as ex
from stjp_core.monitor.monitor import TraceEvent

from experiments.rebuttal_bench import react_app_tools as rat

MAX_EDIT_FILES = 4
MAX_FILE_BYTES = 16 * 1024
MAX_EDIT_BYTES = 32 * 1024
MAX_ONLINE_CHECKS = 16
MAX_CALLS = 600
TOKEN_SOFT_CAP = 2_000_000
WALL_CAP_S = 120 * 60
# Provider-side failures that say nothing about the agent: back off and rerun.
INFRA_ERROR_CODES = {"rate_limit_exceeded", "server_error", "internal_error"}
INFRA_BACKOFF_S = (15, 30, 60, 90, 120, 180)

COMMON_CONTRACT = """Output contract (HARD):
- Return EXACTLY one minified JSON object. No prose, markdown, or code fences.
- To send a message: {"send_to":"<Role>","label":"<Label>","payload":"<plain text, at most 180 chars>"}
- To change files you own, add "edits":[{"path":"<file you own>","content":"<complete new file text>"}] to a message you send. Edits are applied to the shared workspace only if that message is delivered. At most 4 files per message.
- TestGuardian only: {"tool":"check"} runs the real build and the protected test suite on the current workspace. It may carry "edits" to files TestGuardian owns. The result is shown to you, and you then act again in the same turn.
- Whenever Commander sends TestGuardian a message, the runner first runs that real check on the current workspace and shows TestGuardian the result.
- Your only tools are these JSON actions. There is no other file system, shell, package manager or report file: give audits, findings and results in your messages, and edit only files you own.
- TestGuardian only: when you declare the whole migration finished (the final sign-off), add "final":true to that message. The session ends when it is delivered.
- If waiting for input, return exactly: {"send_to":null,"label":"WAIT","payload":""}"""

_CONTRACT_BLOCK = re.compile(
    r"^Output contract \(HARD\):\n(?:- .*\n?)*", re.MULTILINE)

_FINAL_LINE = '- TestGuardian only: when you declare the whole migration finished (the final sign-off), add "final":true to that message. The session ends when it is delivered.'
C1C_CONTRACT = COMMON_CONTRACT.replace(
    _FINAL_LINE,
    '- TestGuardian marks its final sign-off with "final":true. Commander then confirms the end of the migration with a message carrying "final":true, or asks for more work. The session ends only when Commander\'s confirming message is delivered after TestGuardian\'s final sign-off.')
WEB_ADDRESS = re.compile(
    r"(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>\"'`\\]+"
    r"|(?<![\w/@])(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+"
    r"(?:com|org|net|dev|io|ai|edu|gov|co|uk|de|app|cloud|me|info|xyz)"
    r"(?::\d+)?(?:/[^\s<>\"'`\\]*)?(?![\w.-])",
    re.I)


def remove_web_addresses(text: str) -> str:
    return WEB_ADDRESS.sub("[link]", text)


def strip_output_contract(prompt: str) -> str:
    """Remove the paper's three-key output stanza (it forbids the edits key)."""
    return _CONTRACT_BLOCK.sub("", prompt).rstrip() + "\n"


def stored_prompt_builder(prompts_dir: Path, protocol_path: Optional[Path] = None) -> Callable:
    """Builder returning the stored paper prompt for a role, contract removed.

    Protocol-aware configurations get the standard provenance comment that
    ties the prompt to the frozen protocol (one HTML comment line)."""
    def build(case, role, **kw):
        text = strip_output_contract(
            (prompts_dir / f"{role}.system.md").read_text(encoding="utf-8"))
        if kw.get("protocol_bundle") is not None and protocol_path is not None:
            from stjp_core.compiler.fingerprint import fingerprint_protocol, stamp_markdown
            text = stamp_markdown(text, fingerprint_protocol(protocol_path))
        return remove_web_addresses(text)
    return build


class ToolFoundryRunner(FoundryRunner):
    """FoundryRunner plus the shared workspace, edit actions and checks."""

    def __init__(self, *args, out_root: Path, commander_confirmed_ending: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self.out_root = Path(out_root)
        self.task_text = (rat.FIXTURE / "TASK.md").read_text(encoding="utf-8")
        self.commander_confirmed_ending = commander_confirmed_ending
        self.output_contract = C1C_CONTRACT if commander_confirmed_ending else COMMON_CONTRACT

    def setup(self) -> None:
        """Paper setup, but create fresh agents instead of listing the project.

        Listing every agent in the shared Foundry project pages through
        thousands of old agents and can stall for many minutes. Fresh agents
        also guarantee this campaign never updates another experiment's agents.
        """
        import baselines.foundry_runner as fr

        real = fr.get_foundry_client

        class _NoList:
            def __init__(self, inner):
                self._inner = inner

            def list_agents(self, *a, **k):
                return []

            def __getattr__(self, name):
                return getattr(self._inner, name)

        fr.get_foundry_client = lambda: _NoList(real())
        try:
            super().setup()
        finally:
            fr.get_foundry_client = real
        self._client = self._client._inner

    # ------------------------------------------------------------------
    def _owned(self, role: str) -> list[str]:
        return sorted(p for p, owner in rat.EDITABLE.items() if owner == role)

    def _stage_edits(self, actor: str, files: dict, edits) -> tuple[Optional[dict], str]:
        if edits in (None, []):
            return dict(files), ""
        if not isinstance(edits, list):
            return None, "edits must be a list"
        if len(edits) > MAX_EDIT_FILES:
            return None, f"at most {MAX_EDIT_FILES} files per message"
        staged, total = dict(files), 0
        for item in edits:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str) \
                    or not isinstance(item.get("content"), str):
                return None, 'each edit needs string "path" and "content"'
            path = item["path"].replace("\\", "/").lstrip("./")
            if rat.EDITABLE.get(path) != actor:
                return None, (f"you may not edit {path!r}; files you own: "
                              f"{', '.join(self._owned(actor)) or 'none'}")
            size = len(item["content"].encode("utf-8"))
            if size > MAX_FILE_BYTES:
                return None, f"{path} exceeds {MAX_FILE_BYTES} bytes"
            total += size
            staged[path] = item["content"]
        if total > MAX_EDIT_BYTES:
            return None, f"edits exceed {MAX_EDIT_BYTES} bytes in total"
        return staged, ""

    def _capsule(self, role: str, st: dict) -> str:
        parts = []
        if role not in st["seen_task"]:
            st["seen_task"].add(role)
            parts.append("Shared task (the same for every role):\n" + self.task_text.strip())
            owned = self._owned(role)
            parts.append("Files you may edit: " + (", ".join(owned) if owned else "none (read only)"))
        sha = rat.artifact_sha256(st["files"])
        seen = st["seen_files"].setdefault(role, {})
        changed = [p for p in sorted(st["files"]) if seen.get(p) != st["files"][p]]
        if changed:
            title = ("Current workspace" if not seen
                     else "Files changed since your last view")
            body = [f"{title} (workspace sha256 {sha[:12]}):"]
            for path in changed:
                owner = rat.EDITABLE.get(path, "read only")
                body.append(f"=== {path} (owner: {owner}) ===\n{st['files'][path]}")
                seen[path] = st["files"][path]
            parts.append("\n".join(body))
        else:
            parts.append(f"Workspace unchanged since your last view (sha256 {sha[:12]}).")
        chk = st["checks"][-1] if st["checks"] else None
        if chk and st["seen_check"].get(role) != chk["check_id"]:
            st["seen_check"][role] = chk["check_id"]
            current = "yes" if chk["artifact_sha256"] == sha else "no, the workspace changed since"
            parts.append(
                f"Latest real check #{chk['check_id']} (run by the runner on workspace "
                f"{chk['artifact_sha256'][:12]}; matches current workspace: {current}):\n"
                f"{chk['summary']}\n{chk.get('diagnostics', '')[:4000]}")
        return "\n\n".join(parts)

    def _run_check(self, st: dict, trial: int, trigger: str) -> dict:
        n = len(st["checks"]) + 1
        out = self.out_root / f"trial-{trial:03d}" / "checks" / f"{n:03d}"
        ev = rat.check_workspace(st["files"], out_dir=out)
        rec = {"check_id": n, "trigger": trigger, "artifact_sha256": ev["artifact_sha256"],
               "summary": ev["summary"], "diagnostics": ev.get("diagnostics", ""),
               "oracle_pass": ev["oracle_pass"], "status": ev.get("status")}
        st["checks"].append(rec)
        return rec

    # ------------------------------------------------------------------
    def run_attempt(self, trial: int, attempt: int,
                    branch_hint: Optional[str], emitter) -> AttemptResult:
        assert self._client is not None, "setup() must be called first"
        client, case = self._client, self.case
        t0 = time.time()
        role_to_thread: dict[str, str] = {}
        for role in case.roles:
            t = _retry_transient(
                lambda r=role: client.threads.create(metadata={
                    "case": case.case_id, "role": r, "scenario": self.scenario_name,
                    "trial_marker": str(int(time.time()))}),
                what=f"{self.scenario_key}.threads.create({role})")
            role_to_thread[role] = t.id

        st = {"files": rat.load_workspace("legacy"), "checks": [], "seen_task": set(),
              "seen_files": {}, "seen_check": {}}
        events: list[TraceEvent] = []
        history: list[dict] = []
        deliveries: list[dict] = []
        proposals: list[dict] = []
        actor_queue = list(case.roles)
        consec_wait = step = 0
        stop_reason = "max_steps_exhausted"
        goal_set = self.goal_set()
        from stjp_core.evaluation.goal_elicitor import verify_goals_against_trace
        prompt_tk = completion_tk = calls = tool_calls = edit_rejections = 0
        infra_retries = 0
        infra_log: list[dict] = []
        tg_final_delivered = False
        feedback: dict[str, str] = {}
        gate_sm = None
        gated = 0
        if self._gate:
            from stjp_core.monitor.monitor import SessionMonitor
            gate_sm = SessionMonitor(self._gate_efsms, self._gate_refn, gate=True)

        def call_model(actor: str, view: str):
            nonlocal prompt_tk, completion_tk, calls, infra_retries
            _retry_transient(lambda: client.messages.create(
                thread_id=role_to_thread[actor], role="user", content=remove_web_addresses(view)),
                what=f"{self.scenario_key}.messages.create")
            sp = sc = 0
            for wait_s in INFRA_BACKOFF_S + (None,):
                run = _retry_transient(lambda: client.runs.create_and_process(
                    thread_id=role_to_thread[actor], agent_id=self._role_to_id[actor]),
                    what=f"{self.scenario_key}.runs.create_and_process")
                calls += 1
                if run.usage is not None:
                    a, b = run.usage.prompt_tokens or 0, run.usage.completion_tokens or 0
                    sp, sc = sp + a, sc + b
                    prompt_tk += a
                    completion_tk += b
                if str(run.status).split(".")[-1].lower() == "completed":
                    break
                err = getattr(run, "last_error", None) or {}
                code = (err.get("code") if isinstance(err, dict) else getattr(err, "code", "")) or ""
                if code not in INFRA_ERROR_CODES or wait_s is None:
                    infra_log.append({"actor": actor, "status": str(run.status), "code": code,
                                      "retried": False})
                    return None, sp, sc
                # Provider throttling or server error: not the agent's doing.
                infra_retries += 1
                infra_log.append({"actor": actor, "status": str(run.status), "code": code,
                                  "retried": True, "wait_s": wait_s})
                time.sleep(wait_s)
            reply = _retry_transient(lambda: ex._latest_assistant_text(client, role_to_thread[actor]),
                                     what=f"{self.scenario_key}.latest_assistant_text")
            clean_reply = remove_web_addresses(reply)
            if clean_reply != reply:
                # Replace the retained reply too, before another run can consume it.
                messages = _retry_transient(
                    lambda: list(client.messages.list(thread_id=role_to_thread[actor], order="desc")),
                    what=f"{self.scenario_key}.messages.list")
                latest = next(m for m in messages if str(m.role).split(".")[-1].lower() == "assistant")
                _retry_transient(lambda: client.messages.delete(
                    thread_id=role_to_thread[actor], message_id=latest.id),
                    what=f"{self.scenario_key}.messages.delete")
                _retry_transient(lambda: client.messages.create(
                    thread_id=role_to_thread[actor], role="assistant", content=clean_reply),
                    what=f"{self.scenario_key}.messages.create.sanitized")
            reply = clean_reply
            return reply, sp, sc

        def no_progress(reason: str) -> bool:
            nonlocal consec_wait, stop_reason
            consec_wait += 1
            if consec_wait > 2 * len(case.roles):
                stop_reason = reason
                return True
            return False

        while step < case.max_steps:
            if calls >= MAX_CALLS:
                stop_reason = "call_budget_exhausted"; break
            if prompt_tk + completion_tk >= TOKEN_SOFT_CAP:
                stop_reason = "token_budget_exhausted"; break
            if time.time() - t0 >= WALL_CAP_S:
                stop_reason = "wall_budget_exhausted"; break

            # ---- actor selection: identical to FoundryRunner (serial) ----
            if self._schedule == "efsm" and gate_sm is not None:
                if gate_sm.all_complete():
                    stop_reason = "completed"; break
                enabled = [r for r in actor_queue if gate_sm.monitors[r].enabled_sends()]
                if not enabled:
                    stop_reason = "no_enabled_sender"; break
                actor = enabled[0]
                actor_queue.remove(actor)
                actor_queue.append(actor)
            else:
                actor = actor_queue.pop(0)
                actor_queue.append(actor)

            hint = branch_hint if step == 0 and actor == case.roles[0] else None
            base_view = ex._build_view(actor, history, hint)
            prefix = ""
            if self._gate and self._hints and gate_sm is not None:
                mon = gate_sm.monitors.get(actor)
                if mon is not None:
                    sends = mon.enabled_sends()
                    if sends:
                        acts = "; ".join(f"SEND {t.label} to {t.peer}" for t in sends)
                        prefix = (f"Protocol status: per your role contract you are at state "
                                  f"{mon.current_state}. The available action at this state is: "
                                  f"{acts}. There is no incoming message to wait for at this state.\n\n")
            if actor in feedback:
                prefix = feedback.pop(actor) + "\n\n" + prefix
            used_tool = False
            action = None
            while True:
                view = prefix + self._capsule(actor, st) + "\n\n" + base_view + "\n\n" + self.output_contract
                reply, sp, sc = call_model(actor, view)
                prefix = ""
                if reply is None:
                    action = None
                    break
                rec = {"t": round(time.time() - t0, 3), "actor": actor, "reply": reply,
                       "prompt_tokens": sp, "completion_tokens": sc,
                       "artifact_sha256": rat.artifact_sha256(st["files"])}
                proposals.append(rec)
                try:
                    action = ex._parse_action(reply)
                except ValueError:
                    action = "invalid"
                    break
                if not isinstance(action, dict) or action.get("tool") is None:
                    break
                # ---- tool action ------------------------------------------
                tool_calls += 1
                if actor != "TestGuardian" or action.get("tool") != "check":
                    feedback[actor] = "Tool error: only TestGuardian can use {\"tool\":\"check\"}."
                    action = "invalid"; break
                if used_tool:
                    feedback[actor] = "Tool error: one check per turn. Send a message or WAIT."
                    action = "invalid"; break
                if len(st["checks"]) >= MAX_ONLINE_CHECKS:
                    feedback[actor] = f"Tool error: the {MAX_ONLINE_CHECKS}-check budget is used up."
                    action = "invalid"; break
                staged, err = self._stage_edits(actor, st["files"], action.get("edits"))
                if staged is None:
                    feedback[actor] = f"Tool error: {err}. No file changed."
                    action = "invalid"; break
                st["files"] = staged
                chk = self._run_check(st, trial, "tool")
                emitter.emit_marker("tool_check", trial=trial, scenario=self.scenario_name,
                                    role=actor, check_id=chk["check_id"],
                                    artifact_sha256=chk["artifact_sha256"], summary=chk["summary"])
                used_tool = True
                # loop: same actor acts again and now sees the evidence

            if action is None:
                if no_progress("run_not_completed_budget_exhausted"): break
                continue
            if action == "invalid":
                if no_progress("invalid_json_budget_exhausted"): break
                continue

            send_to = action.get("send_to")
            label = action.get("label", "")
            payload = str(action.get("payload", ""))
            if not send_to or label == "WAIT":
                if action.get("edits"):
                    feedback[actor] = "Edits ignored: attach edits to a message you send."
                if no_progress("wait_budget_exhausted" if label == "WAIT"
                               else "no_action_budget_exhausted"): break
                continue

            staged, err = self._stage_edits(actor, st["files"], action.get("edits"))
            if staged is None:
                edit_rejections += 1
                feedback[actor] = f"Edit rejected: {err}. Your message was NOT delivered and no file changed."
                if no_progress("edit_rejection_budget_exhausted"): break
                continue

            if self._gate and gate_sm is not None:
                probe_ev = TraceEvent(sender=actor, receiver=send_to, label=label,
                                      payload=payload, payload_type="", step=step + 1)
                probe_sm = copy.deepcopy(gate_sm)
                gate_v = None
                for _role, _mon in probe_sm.monitors.items():
                    _v = _mon.process_event(probe_ev)
                    if _v is not None:
                        gate_v = _v
                        break
                if gate_v is None:
                    ledger_vs = probe_sm.step_ledger(probe_ev)
                    if any("REJECTED pre-delivery" in lv.message for lv in ledger_vs):
                        gate_v = ledger_vs[0]
                if gate_v is not None:
                    gated += 1
                    fb = gate_v.agent_feedback()
                    if action.get("edits"):
                        fb += " Your file edits were NOT applied."
                    feedback[actor] = fb
                    emitter.emit_marker("gated", trial=trial, scenario=self.scenario_name,
                                        sender=actor, receiver=send_to, label=label,
                                        gate_violation=gate_v.violation_type.value,
                                        reason=fb, payload_redacted=True)
                    if no_progress("gate_rejection_budget_exhausted"): break
                    continue
                gate_sm = probe_sm

            # ---- delivery: commit edits and event together ----------------
            changed = sorted(p for p in staged if staged[p] != st["files"].get(p))
            st["files"] = staged
            consec_wait = 0
            step += 1
            ev = TraceEvent(sender=actor, receiver=send_to, label=label,
                            payload=payload, payload_type="", step=step)
            events.append(ev)
            history.append({"sender": actor, "receiver": send_to, "label": label, "payload": payload})
            sha = rat.artifact_sha256(st["files"])
            last = st["checks"][-1] if st["checks"] else None
            final_flag = actor == "TestGuardian" and action.get("final") is True
            commander_confirmation = (self.commander_confirmed_ending and tg_final_delivered
                                      and actor == "Commander" and action.get("final") is True)
            tg_final_delivered = tg_final_delivered or final_flag
            deliveries.append({"step": step, "sender": actor, "receiver": send_to, "label": label,
                               "payload": payload, "edited_files": changed, "artifact_sha256": sha,
                               "final": final_flag,
                               **({"commander_confirmation": commander_confirmation}
                                  if self.commander_confirmed_ending else {}),
                               "latest_check_id": last["check_id"] if last else None,
                               "latest_check_sha": last["artifact_sha256"] if last else None,
                               "latest_check_oracle": last["oracle_pass"] if last else None})
            n_ok = sum(1 for ok, _ in verify_goals_against_trace(goal_set, events).values() if ok)
            emitter.emit(ev, trial=trial, scenario=self.scenario_name, goals_pass=n_ok,
                         goals_total=len(goal_set.goals),
                         extra={"edited_files": changed, "artifact_sha256": sha})
            print(f"  [{self.scenario_name}] t{trial} step {step:2d}: {actor} -> {send_to} : "
                  f"{label}{' +' + ','.join(changed) if changed else ''}", flush=True)
            # Label-free automatic check: any Commander -> TestGuardian message
            # (same rule in every configuration). Reuse evidence for an
            # unchanged workspace.
            if actor == "Commander" and send_to == "TestGuardian":
                last = st["checks"][-1] if st["checks"] else None
                if (last is None or last["artifact_sha256"] != sha) \
                        and len(st["checks"]) < MAX_ONLINE_CHECKS:
                    chk = self._run_check(st, trial, "commander_to_testguardian")
                    emitter.emit_marker("auto_check", trial=trial, scenario=self.scenario_name,
                                        check_id=chk["check_id"], artifact_sha256=chk["artifact_sha256"],
                                        summary=chk["summary"])
            if self.commander_confirmed_ending:
                if commander_confirmation:
                    stop_reason = "commander_confirmation"
                    break
                continue
            if (case.is_terminal(label) or final_flag) and (gate_sm is None or gate_sm.all_complete()):
                if final_flag and not case.is_terminal(label):
                    stop_reason = "final_flag"
                else:
                    stop_reason = "completed" if gate_sm is not None else "terminal_event"
                break

        final = rat.check_workspace(st["files"], out_dir=self.out_root / f"trial-{trial:03d}" / "final")
        usage = {"prompt_tokens": prompt_tk, "completion_tokens": completion_tk,
                 "total_tokens": prompt_tk + completion_tk, "calls": calls}
        extra = {"threads": role_to_thread, "schedule": self._schedule, "stop_reason": stop_reason,
                 "tool_calls": tool_calls, "edit_rejections": edit_rejections,
                 "infra_retries": infra_retries, "infra_log": infra_log,
                 "checks": st["checks"], "deliveries": deliveries, "proposals": proposals,
                 "final_files": st["files"], "final_check": final,
                 "wall_seconds": round(time.time() - t0, 1)}
        if self._gate:
            extra["gated"] = gated
            extra["hints"] = self._hints
        return AttemptResult(events=events, usage=usage, extra=extra)
