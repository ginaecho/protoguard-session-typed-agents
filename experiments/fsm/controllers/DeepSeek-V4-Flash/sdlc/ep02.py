# SUBMIT

"""
Coordination controller for SDLC release gate with concurrent reviews.
Implements: Author submits artifact -> 4 concurrent reviewers -> Merger counts NOs ->
approve (zero NOs) / revise (one NO) / reject (two+ NOs) -> DevOps deploys or withholds.
"""

import json
from typing import Any, Dict, List, Set


def _deep_copy(state: dict) -> dict:
    return json.loads(json.dumps(state))


def initial_state(config: dict) -> Any:
    """Initialize the workflow state."""
    return {
        "phase": "INIT",
        "round": 0,
        "verdicts": {},
        "decision": None,
        "notified_reviewers": [],
        "devops_acted": False,
        "message_count": 0,
    }


def _phase(state: dict) -> str:
    return state.get("phase", "INIT")


def _reviewers() -> List[str]:
    return ["QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"]


def _all_verdicts_in(state: dict) -> bool:
    verdicts = state.get("verdicts", {})
    return all(r in verdicts for r in _reviewers())


def _count_nos(state: dict) -> int:
    verdicts = state.get("verdicts", {})
    return sum(1 for v in verdicts.values() if v.get("verdict") == "NO")


def eligible_roles(state: dict) -> List[str]:
    """Return which roles can act now."""
    phase = _phase(state)
    verdicts = state.get("verdicts", {})
    notified = set(state.get("notified_reviewers", []))
    
    if phase == "INIT":
        return ["Author"]
    
    elif phase == "AWAITING_REVIEWS":
        eligible = []
        for r in _reviewers():
            if r not in verdicts and r in notified:
                eligible.append(r)
        return eligible
    
    elif phase == "AWAITING_MERGER":
        if _all_verdicts_in(state):
            return ["Merger"]
        return []
    
    elif phase == "AWAITING_DEVOPS":
        if state.get("decision") in ("APPROVED", "REJECTED"):
            if not state.get("devops_acted"):
                return ["DevOps"]
        return []
    
    elif phase == "TERMINAL":
        return []
    
    return []


def evaluate(state: dict, message: dict) -> dict:
    """Validate and process a message."""
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label", "")
    payload = message.get("payload", "")
    
    if not all([sender, receiver, label, payload]):
        return {"accepted": False, "reason": "Missing required field: sender, receiver, label, payload", "state": state}
    
    phase = _phase(state)
    verdicts = state.get("verdicts", {})
    notified = set(state.get("notified_reviewers", []))
    
    # Author actions
    if sender == "Author":
        if phase == "INIT":
            if receiver in _reviewers() and label == "start_review":
                new_state = _deep_copy(state)
                n_list = list(set(new_state.get("notified_reviewers", [])))
                if receiver not in n_list:
                    n_list.append(receiver)
                new_state["notified_reviewers"] = n_list
                if new_state.get("round") == 0:
                    new_state["round"] = 1
                new_state["phase"] = "AWAITING_REVIEWS"
                return {"accepted": True, "reason": "Author notified reviewer", "state": new_state}
            return {"accepted": False, "reason": "Author must notify a reviewer with label 'start_review'", "state": state}
        return {"accepted": False, "reason": "Author can only act in INIT phase", "state": state}
    
    # Reviewer actions
    if sender in _reviewers():
        if phase != "AWAITING_REVIEWS":
            return {"accepted": False, "reason": f"Phase is {phase}, not AWAITING_REVIEWS", "state": state}
        
        if sender not in notified:
            return {"accepted": False, "reason": f"{sender} not yet notified by Author", "state": state}
        
        if sender in verdicts:
            return {"accepted": False, "reason": f"{sender} already voted this round", "state": state}
        
        if receiver != "Merger":
            return {"accepted": False, "reason": "Reviewer must send verdict to Merger", "state": state}
        
        if label != "verdict":
            return {"accepted": False, "reason": "Reviewer must use label 'verdict'", "state": state}
        
        payload_upper = payload.strip().upper()
        if not (payload_upper.startswith("OK") or payload_upper.startswith("NO")):
            return {"accepted": False, "reason": "Payload must start with OK or NO", "state": state}
        
        verdict = "OK" if payload_upper.startswith("OK") else "NO"
        new_state = _deep_copy(state)
        new_state["verdicts"][sender] = {"verdict": verdict, "reason": payload}
        
        if _all_verdicts_in(new_state):
            new_state["phase"] = "AWAITING_MERGER"
        
        return {"accepted": True, "reason": f"{sender} verdict recorded", "state": new_state}
    
    # Merger actions
    if sender == "Merger":
        if phase != "AWAITING_MERGER":
            return {"accepted": False, "reason": f"Phase is {phase}, not AWAITING_MERGER", "state": state}
        
        if not _all_verdicts_in(state):
            return {"accepted": False, "reason": "Not all verdicts collected", "state": state}
        
        nos = _count_nos(state)
        new_state = _deep_copy(state)
        
        if nos == 0:
            if label == "approve" and receiver == "DevOps":
                new_state["decision"] = "APPROVED"
                new_state["phase"] = "AWAITING_DEVOPS"
                return {"accepted": True, "reason": "Release approved", "state": new_state}
            return {"accepted": False, "reason": "Merger must use label 'approve' to DevOps when zero NOs", "state": state}
        
        elif nos == 1:
            if label == "revise" and receiver == "Author":
                new_state["decision"] = "REVISE"
                new_state["round"] += 1
                new_state["verdicts"] = {}
                new_state["notified_reviewers"] = []
                new_state["phase"] = "INIT"
                return {"accepted": True, "reason": "Revision requested, new round started", "state": new_state}
            return {"accepted": False, "reason": "Merger must use label 'revise' to Author with one NO", "state": state}
        
        else:
            if label == "reject" and receiver == "DevOps":
                new_state["decision"] = "REJECTED"
                new_state["phase"] = "AWAITING_DEVOPS"
                return {"accepted": True, "reason": "Release rejected", "state": new_state}
            return {"accepted": False, "reason": "Merger must use label 'reject' to DevOps with 2+ NOs", "state": state}
    
    # DevOps actions
    if sender == "DevOps":
        if phase != "AWAITING_DEVOPS":
            return {"accepted": False, "reason": f"Phase is {phase}, not AWAITING_DEVOPS", "state": state}
        
        if state.get("devops_acted"):
            return {"accepted": False, "reason": "DevOps already acted", "state": state}
        
        decision = state.get("decision")
        new_state = _deep_copy(state)
        
        if decision == "APPROVED":
            if label == "deploy" and receiver == "Merger":
                new_state["devops_acted"] = True
                new_state["phase"] = "TERMINAL"
                return {"accepted": True, "reason": "Deployment confirmed", "state": new_state}
            return {"accepted": False, "reason": "DevOps must use label 'deploy' to Merger for approval", "state": state}
        
        elif decision == "REJECTED":
            if label == "withhold" and receiver == "Merger":
                new_state["devops_acted"] = True
                new_state["phase"] = "TERMINAL"
                return {"accepted": True, "reason": "Release withheld", "state": new_state}
            return {"accepted": False, "reason": "DevOps must use label 'withhold' to Merger for rejection", "state": state}
        
        return {"accepted": False, "reason": f"Unknown decision {decision}", "state": state}
    
    return {"accepted": False, "reason": f"Unknown sender {sender}", "state": state}


def is_terminal(state: dict) -> dict:
    """Check if workflow complete."""
    phase = _phase(state)
    if phase == "TERMINAL" and state.get("devops_acted"):
        decision = state.get("decision", "")
        outcome = f"RELEASE_{decision}" if decision else "INCOMPLETE"
        return {"complete": True, "outcome": outcome}
    return {"complete": False, "outcome": "IN_PROGRESS"}


def action_request(state: dict, role: str) -> str:
    """Guide the role on what to do next."""
    phase = _phase(state)
    notified = set(state.get("notified_reviewers", []))
    reviewers = _reviewers()
    
    if role == "Author":
        if phase == "INIT":
            remaining = [r for r in reviewers if r not in notified]
            if remaining:
                next_r = remaining[0]
                return f"Send 'start_review' to {next_r} to begin the review round. The review environment provides the artifact directly."
            return "All reviewers notified. Wait for verdicts or revision request."
        return "Wait for revision request from Merger."
    
    elif role in reviewers:
        if phase == "AWAITING_REVIEWS" and role in notified:
            return "Send 'verdict' to Merger with payload starting with 'OK' or 'NO'. Cite a concrete fact from the artifact."
        return "Wait for notification from Author to begin review."
    
    elif role == "Merger":
        if phase == "AWAITING_MERGER":
            nos = _count_nos(state)
            if nos == 0:
                return "All verdicts OK. Send 'approve' to DevOps to approve the release."
            elif nos == 1:
                return "Exactly one NO verdict. Send 'revise' to Author to request a new review round."
            else:
                return f"Two or more NO verdicts ({nos} total). Send 'reject' to DevOps to reject the release."
        return "Wait for all reviewer verdicts to arrive."
    
    elif role == "DevOps":
        if phase == "AWAITING_DEVOPS":
            decision = state.get("decision")
            if decision == "APPROVED":
                return "Send 'deploy' to Merger to confirm the release deployment."
            elif decision == "REJECTED":
                return "Send 'withhold' to Merger to confirm release was withheld."
        return "Wait for final release instruction from Merger."
    
    return "No action available at this time."
