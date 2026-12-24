"""Protocol-governed execution: the scheduler, the pre-delivery gate, and the turn loop.

This is the loop of the paper's runtime (Section 4.2 and Appendix G). One role is called
per turn. The call returns a proposal; the gate tests it on a copy of the monitors; only an
accepted message is delivered and advances the protocol. All control decisions are code.
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from typing import Callable

from .case import CONFIGS, Case
from .monitor import SessionMonitor, TraceEvent

# ask(role, system_prompt, view) -> (reply text, prompt tokens, completion tokens)
Ask = Callable[[str, str, str], tuple[str, int, int]]


@dataclass
class Attempt:
    """What happened in one attempt."""
    events: list = field(default_factory=list)       # delivered messages, in order
    blocked: list = field(default_factory=list)      # proposals the gate refused
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    stopped: str = ""        # terminal | complete | stalled | max_messages | no_enabled_sender


def build_view(role: str, history: list[dict], hint: str | None) -> str:
    """The turn text of a role: the messages it sent or received, then the question."""
    mine = [e for e in history if role in (e["sender"], e["receiver"])]
    lines = [f"You are: {role}"]
    if not mine:
        lines.append("Session history (your view): (no messages yet)")
    else:
        lines.append("Session history (your view):")
        for i, e in enumerate(mine, 1):
            payload = f"({e['payload']})" if e["payload"] else "()"
            lines.append(f"  {i}. {e['sender']} -> {e['receiver']} : {e['label']}{payload}")
    if hint:
        lines.append(f"\n(Hint: {hint}.)")
    lines.append("\nWhat is your next action? Reply with a single JSON object.")
    return "\n".join(lines)


def parse_action(text: str) -> dict:
    """The JSON action in a reply, with or without a code fence or prose around it."""
    text = (text or "").strip()
    if text.startswith("```"):
        text = "\n".join(l for l in text.split("\n") if not l.startswith("```")).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError(f"no JSON object in the reply: {text[:160]!r}")
    action = json.loads(text[start:end + 1])
    if not isinstance(action, dict):
        raise ValueError("the reply is not a JSON object")
    return action


def probe(session: SessionMonitor, event: TraceEvent):
    """Would this message break any contract? Tested on copies: the live state never changes."""
    for monitor in session.monitors.values():
        violation = copy.deepcopy(monitor).process_event(event)
        if violation is not None:
            return violation
    return None


def enabled_text(monitor) -> str:
    """Tell a role what its contract allows now, when it is its turn to send."""
    sends = monitor.enabled_sends()
    if not sends:
        return ""
    actions = "; ".join(f"SEND {t.label} to {t.peer}" for t in sends)
    return ("Protocol status: your contract currently enables: "
            f"{actions}. There is no incoming message to wait for; choose one "
            "of these sends now.")


def rejection_text(event: TraceEvent, violation, monitor) -> str:
    """The diagnostic a role reads on its next turn after the gate refused its proposal."""
    text = (f"CONTRACT MONITOR - your previous action ({event.label} to {event.receiver}) was REJECTED "
            f"and NOT delivered.\nReason: {violation.message}")
    if monitor.enabled_sends():
        return text + f"\nExpected here: {violation.expected}\nChoose one enabled contract-compliant SEND now."
    waiting = "; ".join(
        f"RECEIVE {t.label} from {t.peer}"
        for t in monitor.efsm.transitions_from(monitor.current_state) if t.direction == "receive")
    return (text + "\nNo SEND is legal for you now. Return WAIT and do not retry the rejected action. "
            f"You are waiting for: {waiting or 'a peer action that advances your local contract'}.")


class ReviewMaterial:
    """SDLC only: shows a reviewer the change under review once the Author has submitted to it.
    A revision moves the team to the next version of the change."""

    REVIEWERS = ("QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer")

    def __init__(self, scenario: dict):
        self.id, self.rounds = scenario["id"], scenario["rounds"]
        self.round, self.submitted = 0, set()

    def observe(self, event: dict) -> None:
        label = event["label"].split("(", 1)[0]
        if event["sender"] == "Author" and event["receiver"] in self.REVIEWERS and label == "Submit":
            self.submitted.add(event["receiver"])
        elif event["sender"] == "Merger" and event["receiver"] == "Author":
            text = f"{label} {event['payload']}".lower()
            revise = (label == "ReviseAuthor" or re.search(r"\brevise\b", text)
                      or "return for correction" in text or "revision required" in text)
            if revise and self.round + 1 < len(self.rounds):
                self.round += 1
                self.submitted.clear()

    def text_for(self, role: str) -> str:
        if role not in self.submitted:
            return ""
        artifact = self.rounds[self.round]
        return ("REVIEW ENVIRONMENT - IMMUTABLE ARTIFACT\n"
                f"Scenario: {self.id}\n"
                f"Revision: {self.round + 1}\n"
                f"SHA-256: {artifact['sha256']}\n\n"
                f"{artifact['text']}\n\n"
                f"Judge only the {role} evidence relevant to your role. Begin "
                "your verdict payload with OK or NO and cite a concrete artifact "
                "fact. This artifact is authoritative; do not rely on the "
                "Author's description.\n\n")


def run_attempt(case: Case, config: str, ask: Ask, *, hint: str | None = None,
                scenario: dict | None = None, log: Callable[[str], None] = lambda line: None) -> Attempt:
    """Run the team once under one configuration (C1 to C5)."""
    settings = CONFIGS[config]
    session = case.monitor() if settings["observe"] else None
    material = ReviewMaterial(scenario) if scenario else None
    prompts = {role: case.prompt(config, role) for role in case.roles}
    result, queue, feedback = Attempt(), list(case.roles), {}
    idle, saw_terminal = 0, False
    idle_limit = 2 * len(case.roles)     # consecutive turns without a delivered message

    def refuse(event, violation):
        feedback[event.sender] = rejection_text(event, violation, session.monitors[event.sender])
        result.blocked.append({"step": event.step, "sender": event.sender, "receiver": event.receiver,
                               "label": event.label, "reason": violation.message})
        log(f"      blocked  {event.sender} -> {event.receiver or '-'} : {event.label}   [{violation.violation_type}]")

    while len(result.events) < case.meta["max_messages"]:
        # ---- scheduler: C5 calls only roles with an enabled send, the others take turns
        if settings["schedule"]:
            if session.all_accepting():
                result.stopped = "terminal" if saw_terminal else "complete"
                break
            role = next((r for r in queue if session.monitors[r].enabled_sends()), None)
            if role is None:
                result.stopped = "no_enabled_sender"
                break
        else:
            role = queue[0]
        queue.remove(role)
        queue.append(role)

        view = build_view(role, result.events, hint if not result.events and role == case.roles[0] else None)
        if material:
            view = material.text_for(role) + view
        if settings["gate"]:
            status = enabled_text(session.monitors[role])
            view = f"{status}\n\n{view}" if status else view
            if role in feedback:
                view = f"{feedback.pop(role)}\n\n{view}"

        reply, used_in, used_out = ask(role, prompts[role], view)
        result.calls += 1
        result.prompt_tokens += used_in
        result.completion_tokens += used_out

        event = _propose(role, reply, len(result.events) + 1)
        if settings["gate"] and event is not None:
            violation = _early_wait(session, event) if event.label == "WAIT" else probe(session, event)
            if violation is not None:
                refuse(event, violation)
                event = None
        if event is None or event.label == "WAIT":
            idle += 1
            if idle > idle_limit:
                result.stopped = "stalled"
                break
            continue

        # ---- delivery: commit the message and advance the live monitors
        note = None
        if session:
            violation = None if settings["gate"] else probe(session, event)
            note = violation and violation.message
            session.process_event(event)
        idle = 0
        message = {"step": event.step, "sender": role, "receiver": event.receiver,
                   "label": event.label, "payload": event.payload, "violation": note}
        result.events.append(message)
        if material:
            material.observe(message)
        log(f"  {event.step:3d}  {role} -> {event.receiver} : {event.label}"
            + ("   [breaks the protocol, delivered]" if note else ""))
        saw_terminal = saw_terminal or event.label in case.terminal_labels
        if saw_terminal and (session is None or session.all_accepting()):
            result.stopped = "terminal"
            break
    result.stopped = result.stopped or "max_messages"
    return result


def _propose(role: str, reply: str, step: int) -> TraceEvent | None:
    """The message a reply proposes; a WAIT event; or None if there is no usable action."""
    try:
        action = parse_action(reply)
    except ValueError:
        return None
    label, receiver = str(action.get("label") or ""), action.get("send_to")
    if label == "WAIT":
        return TraceEvent(sender=role, receiver="", label="WAIT", step=step)
    if not receiver:
        return None
    return TraceEvent(sender=role, receiver=str(receiver), label=label,
                      payload=str(action.get("payload", "")), step=step)


def _early_wait(session: SessionMonitor, event: TraceEvent):
    """A role may not wait while its contract has a send enabled and nothing to wait for."""
    from .monitor import Violation
    monitor = session.monitors[event.sender]
    expected = [f"SEND {t.label} to {t.peer}" for t in monitor.enabled_sends()]
    if not expected:
        return None
    return Violation(role=event.sender, violation_type="off_protocol", step=event.step, event=event,
                     state=monitor.current_state, expected=expected,
                     message=f"Role {event.sender} returned WAIT while its contract enabled " + "; ".join(expected))
