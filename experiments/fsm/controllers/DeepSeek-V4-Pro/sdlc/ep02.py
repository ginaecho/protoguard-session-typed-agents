# SUBMIT
import re
from copy import deepcopy
from typing import Any, Dict, List, Set

# ---------------------------------------------------------------------------
# Phases representing the Merger's decision state space.
# ---------------------------------------------------------------------------
_COLLECT = "COLLECT"          # gathering verdicts for the current round
_APPROVED = "APPROVED"        # final: Merger approved → DevOps may deploy
_REJECTED = "REJECTED"        # final: Merger rejected → DevOps withholds
_CORRECTION = "CORRECTION"    # transient: Merger asks Author to revise

# ---------------------------------------------------------------------------
# Well-known label set used by the wire protocol.
# ---------------------------------------------------------------------------
_START_REVIEW = "start_review"
_OK_NO_VERDICT = "ok_or_no_verdict"
_REQUEST_CORRECTION = "request_correction"
_FINAL_APPROVE = "final_approve"
_FINAL_REJECT = "final_reject"
_DEPLOY_CONFIRMED = "deploy_confirmed"
_WITHHELD_CONFIRMED = "withheld_confirmed"

# All roles present in the scenario.
ALL_ROLES_LIST = [
    "Author", "QualityReviewer", "SecurityReviewer",
    "ArchReviewer", "ResponsibleAIReviewer", "Merger", "DevOps"
]

_REVIEWERS_LIST = [
    "QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"
]


def initial_state(config: dict) -> dict:
    """
    Start in COLLECT with no verdicts and no rounds recorded.
    The Author will notify the four reviewers in any order they choose.
    All sets are stored as lists for JSON serializability.
    """
    return {
        "phase": _COLLECT,
        "verdicts": {},                      # sender -> upper-cased verdict text
        "round_author_notified": [],         # list of reviewers notified in current round
        "round_count": 0,
        "max_messages": config.get("max_messages", 200),
        "branch_hint": config.get("branch_hint", ""),
        "pending_merger_action": None,
        "merger_requested_correction": False,
        "devops_deploy_done": False,
        "devops_withheld_done": False,
    }


# Helper to convert internal list to set for membership checks
def _notified_set(state: dict) -> Set[str]:
    return set(state.get("round_author_notified", []))


def eligible_roles(state: dict) -> List[str]:
    """
    Enumerate roles that can legally propose a message according to the
    business rules embodied in the four review and merge phases.
    """
    phase = state["phase"]
    eligible = []
    notified = _notified_set(state)
    verdicts = state.get("verdicts", {})

    # -----------------------------------------------------------------------
    # COLLECT phase – gather verdicts from the four specialist reviewers.
    # -----------------------------------------------------------------------
    if phase == _COLLECT:
        # Author may send start_review to a reviewer not yet notified this round.
        if len(notified) < 4:
            eligible.append("Author")
        
        # Any reviewer who has been notified but not yet submitted a verdict can act.
        for reviewer in _REVIEWERS_LIST:
            if reviewer in notified and reviewer not in verdicts:
                eligible.append(reviewer)
        
        return eligible

    # -----------------------------------------------------------------------
    # CORRECTION phase – Merger tells Author to revise, then Author re-starts.
    # -----------------------------------------------------------------------
    if phase == _CORRECTION:
        pending = state.get("pending_merger_action")
        correction_sent = state.get("merger_requested_correction", False)
        
        if pending == "correction" and not correction_sent:
            # Merger still needs to send the correction request
            eligible.append("Merger")
        elif correction_sent:
            # Author can now notify reviewers for the new round
            if len(notified) < 4:
                eligible.append("Author")
        
        return eligible

    # -----------------------------------------------------------------------
    # APPROVED phase – Merger informs participants and DevOps deploys.
    # -----------------------------------------------------------------------
    if phase == _APPROVED:
        # DevOps may confirm deployment (once)
        if not state.get("devops_deploy_done", False):
            eligible.append("DevOps")
        
        # Merger can broadcast approval to any participant
        eligible.append("Merger")
        return eligible

    # -----------------------------------------------------------------------
    # REJECTED phase – Merger informs participants; DevOps withholds.
    # -----------------------------------------------------------------------
    if phase == _REJECTED:
        if not state.get("devops_withheld_done", False):
            eligible.append("DevOps")
        
        eligible.append("Merger")
        return eligible

    return eligible


def evaluate(state: dict, message: dict) -> dict:
    """
    Validate and transition the state based on one proposed message.
    Returns {"accepted": bool, "reason": str, "state": next_state}.
    """
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = message.get("payload", "").strip()

    # Basic structural checks.
    if sender not in ALL_ROLES_LIST or receiver not in ALL_ROLES_LIST:
        return {
            "accepted": False,
            "reason": f"Unknown role(s). sender=`{sender}`, receiver=`{receiver}`",
            "state": state,
        }
    if sender == receiver:
        return {
            "accepted": False,
            "reason": "Cannot send a message to yourself.",
            "state": state,
        }
    
    # Permitted labels.
    valid_labels = {
        _START_REVIEW, _OK_NO_VERDICT,
        _REQUEST_CORRECTION, _FINAL_APPROVE, _FINAL_REJECT,
        _DEPLOY_CONFIRMED, _WITHHELD_CONFIRMED,
    }
    if label not in valid_labels:
        return {
            "accepted": False,
            "reason": f"Unknown label `{label}`.",
            "state": state,
        }

    # Verdict prefix check for ok_or_no_verdict messages
    verdict_match = re.match(r"(OK|NO)\b", payload, re.IGNORECASE) if label == _OK_NO_VERDICT else None

    # Make a working deep copy
    ns = deepcopy(state)
    notified = _notified_set(ns)

    # ===================================================================
    # Message-specific rules
    # ===================================================================

    # --- start_review ---------------------------------------------------
    if label == _START_REVIEW:
        if sender != "Author":
            return {
                "accepted": False,
                "reason": "Only the Author can start reviews.",
                "state": state,
            }
        if receiver not in _REVIEWERS_LIST:
            return {
                "accepted": False,
                "reason": "start_review must be sent to a specialist reviewer.",
                "state": state,
            }
        if ns["phase"] not in (_COLLECT, _CORRECTION):
            return {
                "accepted": False,
                "reason": f"Cannot start review in phase {ns['phase']}.",
                "state": state,
            }
        # In CORRECTION, Merger must have already requested correction.
        if ns["phase"] == _CORRECTION and not ns.get("merger_requested_correction", False):
            return {
                "accepted": False,
                "reason": "Merger must request correction before Author starts a new round.",
                "state": state,
            }
        # Idempotency guard
        if receiver in notified:
            return {
                "accepted": False,
                "reason": f"{receiver} already notified this round.",
                "state": state,
            }
        
        # If we are in CORRECTION and this is the first notification, transition to COLLECT
        if ns["phase"] == _CORRECTION:
            ns["phase"] = _COLLECT
            ns["verdicts"] = {}
            ns["round_author_notified"] = [receiver]
            ns["merger_requested_correction"] = False
            ns["pending_merger_action"] = None
            ns["round_count"] = ns.get("round_count", 0) + 1
        else:
            # Just add to notified list
            ns["round_author_notified"] = list(notified) + [receiver]
        
        return {
            "accepted": True,
            "reason": "",
            "state": ns,
        }

    # --- ok_or_no_verdict ------------------------------------------------
    if label == _OK_NO_VERDICT:
        if sender not in _REVIEWERS_LIST:
            return {
                "accepted": False,
                "reason": "Only specialist reviewers can submit verdicts.",
                "state": state,
            }
        if ns["phase"] != _COLLECT:
            return {
                "accepted": False,
                "reason": f"Verdicts only accepted in COLLECT phase, current is {ns['phase']}.",
                "state": state,
            }
        if sender not in notified:
            return {
                "accepted": False,
                "reason": f"{sender} has not been notified by Author this round.",
                "state": state,
            }
        if sender in ns.get("verdicts", {}):
            return {
                "accepted": False,
                "reason": f"{sender} already submitted a verdict this round.",
                "state": state,
            }
        if not verdict_match:
            return {
                "accepted": False,
                "reason": "Verdict payload must start with OK or NO.",
                "state": state,
            }
        
        # Record verdict
        ns["verdicts"][sender] = payload

        # Check if all four are present
        if len(ns["verdicts"]) == 4:
            no_count = sum(
                1 for v in ns["verdicts"].values()
                if re.match(r"NO\b", v, re.IGNORECASE)
            )
            if no_count == 0:
                ns["phase"] = _APPROVED
                ns["pending_merger_action"] = None
            elif no_count == 1:
                ns["phase"] = _CORRECTION
                ns["pending_merger_action"] = "correction"
                ns["round_author_notified"] = []
                ns["merger_requested_correction"] = False
                ns["round_count"] = ns.get("round_count", 0) + 1
            else:  # no_count >= 2
                ns["phase"] = _REJECTED
                ns["pending_merger_action"] = "final_reject"
        
        return {
            "accepted": True,
            "reason": "",
            "state": ns,
        }

    # --- request_correction ----------------------------------------------
    if label == _REQUEST_CORRECTION:
        if sender != "Merger":
            return {
                "accepted": False,
                "reason": "Only the Merger can request correction.",
                "state": state,
            }
        if ns["phase"] != _CORRECTION:
            return {
                "accepted": False,
                "reason": f"Correction request only allowed in CORRECTION phase, current={ns['phase']}.",
                "state": state,
            }
        if ns.get("pending_merger_action") != "correction":
            return {
                "accepted": False,
                "reason": "No pending correction request from the last round verdict count.",
                "state": state,
            }
        if receiver != "Author":
            return {
                "accepted": False,
                "reason": "Correction request must be sent to the Author.",
                "state": state,
            }
        
        # Mark correction as requested, clear pending action
        ns["pending_merger_action"] = None
        ns["merger_requested_correction"] = True
        return {
            "accepted": True,
            "reason": "",
            "state": ns,
        }

    # --- final_approve ---------------------------------------------------
    if label == _FINAL_APPROVE:
        if sender != "Merger":
            return {
                "accepted": False,
                "reason": "Only the Merger can issue a final approval.",
                "state": state,
            }
        if ns["phase"] != _APPROVED:
            return {
                "accepted": False,
                "reason": "Final approval only allowed in APPROVED phase.",
                "state": state,
            }
        # Informational broadcast to any role
        return {
            "accepted": True,
            "reason": "",
            "state": ns,
        }

    # --- final_reject ----------------------------------------------------
    if label == _FINAL_REJECT:
        if sender != "Merger":
            return {
                "accepted": False,
                "reason": "Only the Merger can issue a final rejection.",
                "state": state,
            }
        if ns["phase"] != _REJECTED:
            return {
                "accepted": False,
                "reason": "Final rejection only allowed in REJECTED phase.",
                "state": state,
            }
        # Informational broadcast
        return {
            "accepted": True,
            "reason": "",
            "state": ns,
        }

    # --- deploy_confirmed ------------------------------------------------
    if label == _DEPLOY_CONFIRMED:
        if sender != "DevOps":
            return {
                "accepted": False,
                "reason": "Only DevOps can confirm deployment.",
                "state": state,
            }
        if ns["phase"] != _APPROVED:
            return {
                "accepted": False,
                "reason": "Deployment only allowed after approval.",
                "state": state,
            }
        if ns.get("devops_deploy_done", False):
            return {
                "accepted": False,
                "reason": "DevOps already confirmed deployment.",
                "state": state,
            }
        ns["devops_deploy_done"] = True
        return {
            "accepted": True,
            "reason": "",
            "state": ns,
        }

    # --- withheld_confirmed ----------------------------------------------
    if label == _WITHHELD_CONFIRMED:
        if sender != "DevOps":
            return {
                "accepted": False,
                "reason": "Only DevOps can confirm withheld deployment.",
                "state": state,
            }
        if ns["phase"] != _REJECTED:
            return {
                "accepted": False,
                "reason": "Withholding only follows rejection.",
                "state": state,
            }
        if ns.get("devops_withheld_done", False):
            return {
                "accepted": False,
                "reason": "DevOps already confirmed withholding.",
                "state": state,
            }
        ns["devops_withheld_done"] = True
        return {
            "accepted": True,
            "reason": "",
            "state": ns,
        }

    return {
        "accepted": False,
        "reason": "Unhandled message combination.",
        "state": state,
    }


def is_terminal(state: dict) -> dict:
    """
    A run is complete when all obligatory terminal messages have been sent
    and no further actions are mandated by the business rules.
    """
    phase = state["phase"]

    # APPROVED branch: DevOps must confirm deployment
    if phase == _APPROVED:
        if state.get("devops_deploy_done", False):
            return {"complete": True, "outcome": "APPROVED_AND_DEPLOYED"}
        return {"complete": False, "outcome": ""}

    # REJECTED branch: DevOps must confirm withholding
    if phase == _REJECTED:
        if state.get("devops_withheld_done", False):
            return {"complete": True, "outcome": "REJECTED_AND_WITHHELD"}
        return {"complete": False, "outcome": ""}

    # COLLECT or CORRECTION – still working
    return {"complete": False, "outcome": ""}


def action_request(state: dict, role: str) -> str:
    """
    Synthesise an instruction for the role, naming the exact receiver(s) and
    label(s) that evaluate will accept now, along with the business content
    the payload must contain.
    """
    notified = _notified_set(state)
    unnotified = sorted(set(_REVIEWERS_LIST) - notified)
    phase = state["phase"]
    verdicts = state.get("verdicts", {})

    # =====================================================================
    # Author
    # =====================================================================
    if role == "Author":
        if phase == _CORRECTION and not state.get("merger_requested_correction", False):
            return (
                "Wait for Merger to send you a request_correction before starting the "
                "next review round."
            )
        if phase in (_COLLECT, _CORRECTION):
            if unnotified:
                return (
                    f"Notify {unnotified[0]} that the current revision is ready for review. "
                    f"Send label `{_START_REVIEW}` to exactly that reviewer. The payload is "
                    f"your cover note; the artifact is supplied by the environment."
                )
            return "All reviewers have been notified this round. Wait for their verdicts."
        if phase == _APPROVED:
            return "The change has been approved. No further Author actions are required."
        if phase == _REJECTED:
            return "The release has been rejected. No further Author actions are required."
        return "No action available at this time."

    # =====================================================================
    # Specialist reviewers
    # =====================================================================
    if role in _REVIEWERS_LIST:
        if phase != _COLLECT:
            return "Wait for the Author to start a new review round."
        if role not in notified:
            return "Wait for the Author to notify you that the artifact is ready."
        if role in verdicts:
            return "You have already submitted your verdict for this round. Wait for the Merger's decision."
        return (
            f"Inspect the immutable artifact provided by the review environment. "
            f"Report your verdict by sending label `{_OK_NO_VERDICT}` to Merger. "
            f"The payload MUST start with OK or NO followed by a concrete reason from the artifact."
        )

    # =====================================================================
    # Merger
    # =====================================================================
    if role == "Merger":
        pending = state.get("pending_merger_action")
        
        if phase == _CORRECTION and pending == "correction" and not state.get("merger_requested_correction", False):
            return (
                f"Exactly one NO verdict was received in the last round. Send label "
                f"`{_REQUEST_CORRECTION}` to Author with an explanation requesting a new revision."
            )
        if phase == _APPROVED:
            return (
                f"The change has been approved (all verdicts OK). Inform participants by sending "
                f"label `{_FINAL_APPROVE}` to any role (e.g., DevOps or Author). The payload "
                f"should announce the approval decision."
            )
        if phase == _REJECTED:
            return (
                f"The release has been rejected (2+ NO verdicts). Inform participants by sending "
                f"label `{_FINAL_REJECT}` to any role (e.g., DevOps or Author). The payload "
                f"should announce the rejection decision."
            )
        if phase == _COLLECT:
            missing = sorted(set(_REVIEWERS_LIST) - set(verdicts.keys()))
            if missing:
                return f"Waiting for verdicts from: {', '.join(missing)}."
            return "All verdicts are in; the controller will automatically move to the appropriate phase."
        if phase == _CORRECTION and state.get("merger_requested_correction", False):
            return "Correction has been requested. Wait for Author to start the new review round."
        return "No pending Merger action at this time."

    # =====================================================================
    # DevOps
    # =====================================================================
    if role == "DevOps":
        if phase == _APPROVED and not state.get("devops_deploy_done", False):
            return (
                f"The change has been approved for release. Deploy the change and confirm "
                f"by sending label `{_DEPLOY_CONFIRMED}` to Merger. Describe the successful deployment."
            )
        if phase == _APPROVED and state.get("devops_deploy_done", False):
            return "Deployment has already been confirmed. No further action needed."
        if phase == _REJECTED and not state.get("devops_withheld_done", False):
            return (
                f"The release has been rejected. Withhold deployment and confirm by sending "
                f"label `{_WITHHELD_CONFIRMED}` to Merger. Describe that deployment was withheld."
            )
        if phase == _REJECTED and state.get("devops_withheld_done", False):
            return "Withholding has already been confirmed. No further action needed."
        if phase in (_COLLECT, _CORRECTION):
            return "The review process is still ongoing. Wait for the Merger's final decision."
        return "No action available at this time."

    return "No action available for this role at this time."
