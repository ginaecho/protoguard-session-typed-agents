# SUBMIT
from __future__ import annotations
from collections import OrderedDict
import copy

# ------------------------------------------------
# Phase constants (plain strings for JSON serializability)
# ------------------------------------------------

PHASE_AUTHOR_NOTIFY = "author_notify"
PHASE_WAIT_VERDICTS = "wait_verdicts"
PHASE_MERGER_DECIDE = "merger_decide"
PHASE_RELEASE = "release"
PHASE_REJECT = "reject"

# ------------------------------------------------
# initial_state
# ------------------------------------------------

def initial_state(config):
    """Return the initial coordination state for the SDLC release gate."""
    return {
        "phase": PHASE_AUTHOR_NOTIFY,
        "round": 1,
        "author_notified": [],           # reviewers Author has notified this round (ordered)
        "reviewers": [
            "QualityReviewer",
            "SecurityReviewer",
            "ArchReviewer",
            "ResponsibleAIReviewer",
        ],
        "verdicts": {},                  # {reviewer: verdict_payload_text} for current round
        "merger_decision": None,         # will be set to "approve", "revise", or "reject"
        "merger_informed": [],           # participants Merger has already sent a decision message to
        "devops_done": False,
        "final_outcome": None,           # "approved_and_deployed", "rejected_and_withheld", or None
    }

# ------------------------------------------------
# eligible_roles
# ------------------------------------------------

def eligible_roles(state):
    """Return the roles that can legally propose a message now."""
    if state.get("final_outcome") is not None:
        return []

    phase = state["phase"]

    if phase == PHASE_AUTHOR_NOTIFY:
        if len(state["author_notified"]) < 4:
            return ["Author"]
        return []

    if phase == PHASE_WAIT_VERDICTS:
        pending = [r for r in state["reviewers"] if r not in state["verdicts"]]
        if pending:
            return pending
        return ["Merger"]

    if phase == PHASE_MERGER_DECIDE:
        return ["Merger"]

    if phase == PHASE_RELEASE:
        return ["DevOps"]

    if phase == PHASE_REJECT:
        return ["DevOps"]

    return []

# ------------------------------------------------
# evaluate
# ------------------------------------------------

def evaluate(state, message):
    """
    Validate and apply an incoming message.
    Returns {"accepted": bool, "reason": str, "state": next_state}.
    """
    snd = message["sender"]
    rec = message["receiver"]
    lbl = message["label"]
    pl = message.get("payload", "") or ""

    def reject(reason):
        return {"accepted": False, "reason": reason, "state": state}

    def accept(new_state):
        return {"accepted": True, "reason": "ok", "state": new_state}

    phase = state["phase"]
    ns = copy.deepcopy(state)

    # ------------------------
    # PHASE: AUTHOR_NOTIFY
    # ------------------------
    if phase == PHASE_AUTHOR_NOTIFY and snd == "Author":
        if rec not in ns["reviewers"]:
            return reject(f"Invalid reviewer target: {rec}. Must be one of {ns['reviewers']}.")
        if rec in ns["author_notified"]:
            return reject(f"{rec} has already been notified in this round.")
        if lbl not in ("notify", "notify_revision", "start_review"):
            return reject(
                f"Unexpected label '{lbl}' from Author. Use notify, notify_revision, or start_review."
            )
        ns["author_notified"] = list(ns["author_notified"]) + [rec]
        if len(ns["author_notified"]) == 4:
            ns["phase"] = PHASE_WAIT_VERDICTS
        return accept(ns)

    # ------------------------
    # PHASE: WAIT_VERDICTS
    # ------------------------
    if phase == PHASE_WAIT_VERDICTS and snd in ns["reviewers"]:
        if rec != "Merger":
            return reject(f"Reviewer {snd} must send their verdict to Merger, not {rec}.")
        if lbl not in ("verdict", "review_result", "review"):
            return reject(
                f"Unexpected label '{lbl}' from reviewer. Use verdict, review_result, or review."
            )
        if snd in ns["verdicts"]:
            return reject(f"{snd} has already submitted a verdict this round.")
        clean = pl.strip()
        upper = clean.upper()
        if not (upper.startswith("OK") or upper.startswith("NO")):
            return reject("Verdict payload must start with OK or NO followed by a concrete fact.")
        ns["verdicts"][snd] = clean
        if len(ns["verdicts"]) == 4:
            ns["phase"] = PHASE_MERGER_DECIDE
        return accept(ns)

    # ------------------------
    # PHASE: MERGER_DECIDE
    # ------------------------
    if phase == PHASE_MERGER_DECIDE and snd == "Merger":
        # On first Merger message, compute the decision
        if ns["merger_decision"] is None:
            no_count = sum(
                1 for v in ns["verdicts"].values() if v.strip().upper().startswith("NO")
            )
            if no_count == 0:
                ns["merger_decision"] = "approve"
            elif no_count == 1:
                ns["merger_decision"] = "revise"
            else:
                ns["merger_decision"] = "reject"

        decision = ns["merger_decision"]

        valid_recipients = set(ns["reviewers"] + ["Author", "DevOps"])
        if rec not in valid_recipients:
            return reject(f"Merger cannot send to {rec}. Allowed: {sorted(valid_recipients)}")

        if lbl not in ("decision", "inform", "approve", "reject", "revise", "instruction"):
            return reject(
                f"Unexpected label '{lbl}' from Merger. Use decision, inform, approve, reject, revise, or instruction."
            )

        if rec not in ns["merger_informed"]:
            ns["merger_informed"] = list(ns["merger_informed"]) + [rec]

        # Transition based on who was just informed
        if rec == "DevOps":
            if decision == "approve":
                ns["phase"] = PHASE_RELEASE
            elif decision == "reject":
                ns["phase"] = PHASE_REJECT
            # For "revise", DevOps is informed but the phase does not become RELEASE/REJECT;
            # Author must be informed to start a new round.
        elif rec == "Author" and decision == "revise":
            # Start a new full review round
            ns["phase"] = PHASE_AUTHOR_NOTIFY
            ns["round"] += 1
            ns["author_notified"] = []
            ns["verdicts"] = {}
            ns["merger_decision"] = None
            ns["merger_informed"] = []

        return accept(ns)

    # ------------------------
    # PHASE: RELEASE
    # ------------------------
    if phase == PHASE_RELEASE and snd == "DevOps":
        if rec != "Merger":
            return reject("DevOps must confirm release to Merger.")
        if lbl not in ("confirm_release", "deployed", "confirm"):
            return reject(
                f"Unexpected label '{lbl}' from DevOps. Use confirm_release, deployed, or confirm."
            )
        ns["devops_done"] = True
        ns["final_outcome"] = "approved_and_deployed"
        return accept(ns)

    # ------------------------
    # PHASE: REJECT
    # ------------------------
    if phase == PHASE_REJECT and snd == "DevOps":
        if rec != "Merger":
            return reject("DevOps must confirm withhold to Merger.")
        if lbl not in ("confirm_withhold", "withheld", "confirm"):
            return reject(
                f"Unexpected label '{lbl}' from DevOps. Use confirm_withhold, withheld, or confirm."
            )
        ns["devops_done"] = True
        ns["final_outcome"] = "rejected_and_withheld"
        return accept(ns)

    # Fallback
    return reject(
        f"Message not allowed in current phase '{phase}': "
        f"sender={snd}, receiver={rec}, label={lbl}"
    )

# ------------------------------------------------
# is_terminal
# ------------------------------------------------

def is_terminal(state):
    """Return whether the protocol has completed and the final outcome."""
    outcome = state.get("final_outcome")
    if outcome is not None:
        return {"complete": True, "outcome": outcome}
    return {"complete": False, "outcome": "in_progress"}

# ------------------------------------------------
# action_request
# ------------------------------------------------

def action_request(state, role):
    """Provide coordination guidance to the selected role."""

    phase = state["phase"]

    # ── Author ──────────────────────────────────────────
    if role == "Author":
        if phase == PHASE_AUTHOR_NOTIFY:
            remaining = [r for r in state["reviewers"] if r not in state["author_notified"]]
            if remaining:
                target = remaining[0]
                return (
                    f"Notify {target} that revision round {state['round']} is ready for review. "
                    f"Send a message to '{target}' with label 'notify_revision'. "
                    f"The payload should state round {state['round']} and instruct {target} "
                    f"to inspect the immutable artifact provided by the review environment."
                )
            return "All reviewers have been notified. Wait for verdicts."
        return "No action for Author right now. Wait for the Merger's decision."

    # ── Reviewers ───────────────────────────────────────
    if role in state["reviewers"]:
        if phase == PHASE_WAIT_VERDICTS and role not in state["verdicts"]:
            specialty_hint = {
                "QualityReviewer": "tests, error paths, maintainability, and quality",
                "SecurityReviewer": "unauthenticated admin endpoints, security blockers",
                "ArchReviewer": "dependency cycles, architecture blockers",
                "ResponsibleAIReviewer": "protected attributes, automated eligibility, fairness, auditability",
            }.get(role, "your specialty")
            return (
                f"Submit your review verdict for round {state['round']}. "
                f"Send a message to 'Merger' with label 'verdict'. "
                f"Start your payload with 'OK' or 'NO' and cite a concrete fact from the artifact "
                f"that relates to {specialty_hint}."
            )
        return "Wait for the Author to start your next review or for the Merger's final decision."

    # ── Merger ──────────────────────────────────────────
    if role == "Merger":
        if phase == PHASE_MERGER_DECIDE:
            decision = state["merger_decision"]
            if decision is None:
                # No decision computed yet; the first Merger message will trigger it
                return (
                    "All four verdicts have been received. Count the NO verdicts from the payloads: "
                    "0 NOs → approve the release; 1 NO → request a full revision round from the Author; "
                    "2+ NOs → reject the release. "
                    "Send your decision to participants one at a time. Start with DevOps (for approve/reject) "
                    "or Author (for revise). Use label 'inform' or 'decision' and mention the round number."
                )
            # Decision already computed; Merger should inform remaining participants
            informed = set(state.get("merger_informed", []))
            if decision == "revise":
                targets = ["Author"] + state["reviewers"] + ["DevOps"]
            else:
                targets = ["DevOps"] + state["reviewers"] + ["Author"]
            remaining_targets = [t for t in targets if t not in informed]
            if remaining_targets:
                next_target = remaining_targets[0]
                return (
                    f"Inform {next_target} about the Merger decision ({decision}) for round {state['round']}. "
                    f"Send to '{next_target}' with label 'inform' or 'decision'. "
                    f"Payload: clearly state the decision and round number."
                )
            return "All participants have been informed. No further action for Merger."
        return "Wait until all four verdicts have been submitted."

    # ── DevOps ──────────────────────────────────────────
    if role == "DevOps":
        if phase == PHASE_RELEASE:
            return (
                "The Merger has approved the release. Deploy the artifact and confirm to Merger. "
                "Send to 'Merger' with label 'confirm_release' or 'deployed'. "
                "Payload: confirm that deployment succeeded."
            )
        if phase == PHASE_REJECT:
            return (
                "The Merger has rejected the release. Withhold deployment and confirm to Merger. "
                "Send to 'Merger' with label 'confirm_withhold' or 'withheld'. "
                "Payload: confirm the artifact was NOT deployed."
            )
        return "Wait for the Merger's final decision before acting."

    return "No action available at this time."
