# SUBMIT
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Domain constants
# ---------------------------------------------------------------------------

REVIEWERS = [
    "QualityReviewer",
    "SecurityReviewer",
    "ArchReviewer",
    "ResponsibleAIReviewer",
]

VERDICT_PATTERN = re.compile(r"\A\s*(OK|NO)\b", re.IGNORECASE)


def _parse_verdict(payload: str) -> Optional[str]:
    """Return 'OK' or 'NO' from the start of the payload, or None."""
    m = VERDICT_PATTERN.match(payload)
    return m.group(1).upper() if m else None


# ---------------------------------------------------------------------------
# State helpers - all state is plain dict, no objects with setattr
# ---------------------------------------------------------------------------

def _make_initial_state_dict() -> Dict[str, Any]:
    return {
        "revision": 1,
        "round_phase": "author_notify",  # author_notify | reviewing | merger_waiting | done
        "notified": [],  # list of reviewers the Author has notified this round
        "verdicts": {},  # reviewer -> "OK" | "NO"
        "merger_collected": False,  # Merger has processed verdicts for this round
        "merger_action": None,  # None | "approve" | "reject" | "revise"
        "final_outcome": None,  # None | "approve_release" | "reject_release"
        "devops_done": False,
    }


def _copy_state(state: Dict[str, Any]) -> Dict[str, Any]:
    """Deep copy the state dict."""
    return {
        "revision": state["revision"],
        "round_phase": state["round_phase"],
        "notified": list(state["notified"]),
        "verdicts": dict(state["verdicts"]),
        "merger_collected": state["merger_collected"],
        "merger_action": state["merger_action"],
        "final_outcome": state["final_outcome"],
        "devops_done": state["devops_done"],
    }


# ---------------------------------------------------------------------------
# Controller API
# ---------------------------------------------------------------------------

def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """Return fresh state for the start of the case."""
    return _make_initial_state_dict()


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """Return distinct roles allowed to propose a message now."""
    # Terminal check
    if state["final_outcome"] is not None:
        if not state["devops_done"]:
            return ["DevOps"]
        return []

    # Merger broadcast phase
    if state["merger_action"] is not None:
        return ["Merger"]

    phase = state["round_phase"]

    if phase == "author_notify":
        if len(state["notified"]) < 4:
            return ["Author"]
        return []

    if phase == "reviewing":
        eligible = [r for r in REVIEWERS if r not in state["verdicts"]]
        return eligible

    if phase == "merger_waiting":
        return ["Merger"]

    return []


def evaluate(
    state: Dict[str, Any], message: Dict[str, str]
) -> Dict[str, Any]:
    """Validate proposed message and return next state or rejection."""
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = message.get("payload", "")

    roles_set = {*REVIEWERS, "Author", "Merger", "DevOps"}

    # Basic envelope checks
    if sender not in roles_set or receiver not in roles_set:
        return {
            "accepted": False,
            "reason": f"Unknown role: sender={sender}, receiver={receiver}",
            "state": state,
        }
    if sender == receiver:
        return {
            "accepted": False,
            "reason": "Self-send not allowed.",
            "state": state,
        }

    # Eligibility guard
    elig = eligible_roles(state)
    if sender not in elig:
        return {
            "accepted": False,
            "reason": f"{sender} is not eligible to act now. Eligible: {elig}",
            "state": state,
        }

    ns = _copy_state(state)

    # ----- Post-final outcome -----
    if ns["final_outcome"] is not None:
        if sender != "DevOps":
            return {
                "accepted": False,
                "reason": "Final outcome already reached.",
                "state": state,
            }
        if ns["devops_done"]:
            return {
                "accepted": False,
                "reason": "DevOps already confirmed.",
                "state": state,
            }
        if ns["final_outcome"] == "approve_release":
            if receiver != "DevOps" or label != "deploy":
                return {
                    "accepted": False,
                    "reason": "DevOps must deploy with label=deploy to DevOps.",
                    "state": state,
                }
            if not re.search(r"(?i)release|deploy", payload):
                return {
                    "accepted": False,
                    "reason": "Payload must confirm deployment.",
                    "state": state,
                }
            ns["devops_done"] = True
        elif ns["final_outcome"] == "reject_release":
            if receiver != "DevOps" or label != "withhold":
                return {
                    "accepted": False,
                    "reason": "DevOps must withhold with label=withhold to DevOps.",
                    "state": state,
                }
            if not re.search(r"(?i)withhold|withheld", payload):
                return {
                    "accepted": False,
                    "reason": "Payload must confirm withholding.",
                    "state": state,
                }
            ns["devops_done"] = True
        return {"accepted": True, "reason": "Accepted.", "state": ns}

    # ----- Merger broadcast phase -----
    if ns["merger_action"] is not None:
        if sender != "Merger":
            return {
                "accepted": False,
                "reason": "Merger broadcast in progress.",
                "state": state,
            }

        if ns["merger_action"] == "revise":
            if label != "notify":
                return {
                    "accepted": False,
                    "reason": "Merger must use 'notify' to signal revision.",
                    "state": state,
                }
            if receiver not in {*REVIEWERS, "Author"}:
                return {
                    "accepted": False,
                    "reason": "Revision notification only for reviewers and Author.",
                    "state": state,
                }
            if receiver == "Author":
                ns["revision"] += 1
                ns["round_phase"] = "author_notify"
                ns["notified"] = []
                ns["verdicts"] = {}
                ns["merger_collected"] = False
                ns["merger_action"] = None
            return {
                "accepted": True,
                "reason": "Revision notification delivered.",
                "state": ns,
            }

        if ns["merger_action"] == "approve":
            if receiver == "DevOps":
                if label != "release":
                    return {
                        "accepted": False,
                        "reason": "Approve must use 'release' to DevOps.",
                        "state": state,
                    }
                ns["final_outcome"] = "approve_release"
                ns["merger_action"] = None
            else:
                if label != "notify":
                    return {
                        "accepted": False,
                        "reason": "Merger must use 'notify' for participants.",
                        "state": state,
                    }
                if receiver not in {*REVIEWERS, "Author"}:
                    return {
                        "accepted": False,
                        "reason": "Invalid receiver for notification.",
                        "state": state,
                    }
            return {"accepted": True, "reason": "Message delivered.", "state": ns}

        if ns["merger_action"] == "reject":
            if receiver == "DevOps":
                if label != "withhold":
                    return {
                        "accepted": False,
                        "reason": "Reject must use 'withhold' to DevOps.",
                        "state": state,
                    }
                ns["final_outcome"] = "reject_release"
                ns["merger_action"] = None
            else:
                if label != "notify":
                    return {
                        "accepted": False,
                        "reason": "Merger must use 'notify' for participants.",
                        "state": state,
                    }
                if receiver not in {*REVIEWERS, "Author"}:
                    return {
                        "accepted": False,
                        "reason": "Invalid receiver for notification.",
                        "state": state,
                    }
            return {"accepted": True, "reason": "Message delivered.", "state": ns}

        return {
            "accepted": False,
            "reason": "Unexpected merger broadcast state.",
            "state": state,
        }

    # ----- Main phases -----
    phase = ns["round_phase"]

    if phase == "author_notify":
        if sender != "Author":
            return {
                "accepted": False,
                "reason": "Only Author can start review round.",
                "state": state,
            }
        if receiver not in REVIEWERS:
            return {
                "accepted": False,
                "reason": f"Author must notify a reviewer, got {receiver}.",
                "state": state,
            }
        if label != "review_start":
            return {
                "accepted": False,
                "reason": "Author must use label 'review_start'.",
                "state": state,
            }
        if receiver in ns["notified"]:
            return {
                "accepted": False,
                "reason": f"{receiver} already notified this round.",
                "state": state,
            }
        ns["notified"].append(receiver)
        if len(ns["notified"]) == 4:
            ns["round_phase"] = "reviewing"
        return {"accepted": True, "reason": "Reviewer notified.", "state": ns}

    if phase == "reviewing":
        if sender not in REVIEWERS:
            return {
                "accepted": False,
                "reason": "Only reviewers may speak in this phase.",
                "state": state,
            }
        if receiver != "Merger":
            return {
                "accepted": False,
                "reason": "Verdicts must be sent to Merger.",
                "state": state,
            }
        if label != "verdict":
            return {
                "accepted": False,
                "reason": "Reviewers must use label 'verdict'.",
                "state": state,
            }
        if sender in ns["verdicts"]:
            return {
                "accepted": False,
                "reason": f"{sender} already gave a verdict this round.",
                "state": state,
            }
        verdict = _parse_verdict(payload)
        if verdict is None:
            return {
                "accepted": False,
                "reason": "Payload must start with OK or NO.",
                "state": state,
            }
        ns["verdicts"][sender] = verdict
        if len(ns["verdicts"]) == 4:
            ns["round_phase"] = "merger_waiting"
        return {"accepted": True, "reason": "Verdict recorded.", "state": ns}

    if phase == "merger_waiting":
        if sender != "Merger":
            return {
                "accepted": False,
                "reason": "Only Merger may act here.",
                "state": state,
            }
        if label != "collect_verdict":
            return {
                "accepted": False,
                "reason": "Merger must use 'collect_verdict'.",
                "state": state,
            }
        if receiver != "Merger":
            return {
                "accepted": False,
                "reason": "Merger must collect verdicts to self.",
                "state": state,
            }
        if len(ns["verdicts"]) != 4:
            return {
                "accepted": False,
                "reason": "Not all verdicts received yet.",
                "state": state,
            }
        ns["merger_collected"] = True
        no_count = sum(1 for v in ns["verdicts"].values() if v == "NO")
        if no_count == 0:
            ns["merger_action"] = "approve"
        elif no_count == 1:
            ns["merger_action"] = "revise"
        else:
            ns["merger_action"] = "reject"
        ns["round_phase"] = "done"
        return {"accepted": True, "reason": "Merger decision recorded.", "state": ns}

    return {"accepted": False, "reason": "Invalid phase/send combination.", "state": state}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """Return whether the SDLC is complete and the outcome."""
    if state["final_outcome"] is not None and state["devops_done"]:
        if state["final_outcome"] == "approve_release":
            return {"complete": True, "outcome": "approved_and_deployed"}
        if state["final_outcome"] == "reject_release":
            return {"complete": True, "outcome": "rejected_and_withheld"}
    return {"complete": False, "outcome": "in_progress"}


def action_request(state: Dict[str, Any], role: str) -> str:
    """Return coordination guidance for the given role."""
    # Terminal phase
    if state["final_outcome"] is not None:
        if not state["devops_done"] and role == "DevOps":
            if state["final_outcome"] == "approve_release":
                return (
                    "Send a message to 'DevOps' with label 'deploy'. "
                    "Payload must confirm the release was deployed. "
                    "Cite the actual deployment result."
                )
            if state["final_outcome"] == "reject_release":
                return (
                    "Send a message to 'DevOps' with label 'withhold'. "
                    "Payload must confirm deployment is withheld. "
                    "Cite the actual withholding result."
                )
        return "No actions needed; process is complete."

    # Merger broadcast phase
    if state["merger_action"] is not None and role == "Merger":
        if state["merger_action"] == "approve":
            return (
                "Notify DevOps to deploy: send to 'DevOps' with label 'release'. "
                "Payload must state approval and request release. "
                "You may also notify other participants with label 'notify'."
            )
        if state["merger_action"] == "reject":
            return (
                "Notify DevOps to withhold: send to 'DevOps' with label 'withhold'. "
                "Payload must state rejection and request withholding. "
                "You may also notify other participants with label 'notify'."
            )
        if state["merger_action"] == "revise":
            return (
                "Notify Author of required revision: send to 'Author' with label 'notify'. "
                "Payload must explain revision is needed (exactly one NO). "
                "You may also notify reviewers."
            )
        return "Follow the merger instructions."

    # Author notification phase
    if state["round_phase"] == "author_notify" and role == "Author":
        missing = [r for r in REVIEWERS if r not in state["notified"]]
        if missing:
            target = missing[0]
            return (
                f"Notify {target} revision {state['revision']} is ready. "
                f"Send to '{target}' with label 'review_start'. "
                "Payload must state the revision is ready for review; do NOT include the artifact."
            )
        return "All reviewers already notified this round."

    # Reviewing phase
    if state["round_phase"] == "reviewing" and role in REVIEWERS:
        if role in state["verdicts"]:
            return "You already gave a verdict this round."
        return (
            f"Review revision {state['revision']}. "
            "Send verdict to 'Merger' with label 'verdict'. "
            "Payload MUST start with 'OK' or 'NO' followed by a concrete fact from the artifact."
        )

    # Merger waiting phase
    if state["round_phase"] == "merger_waiting" and role == "Merger":
        return (
            "All verdicts ready. Send to 'Merger' with label 'collect_verdict'. "
            "Payload can be brief (e.g., 'collecting verdicts')."
        )

    return "No action currently required. Wait for your turn."
