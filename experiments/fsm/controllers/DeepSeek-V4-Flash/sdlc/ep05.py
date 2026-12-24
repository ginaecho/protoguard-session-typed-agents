# SUBMIT
import json
from typing import Any, Dict, List, Optional
from copy import deepcopy

def initial_state(config: Dict[str, Any]) -> Any:
    return {
        "phase": "review_round",
        "review_round": 0,
        "notified_reviewers": [],
        "verdicts": {},
        "decision": None,
        "merger_notified": False,
        "devops_acted": False,
        "all_reviewers_notified": False,
        "final_outcome": None,
    }

def _get_reviewers() -> List[str]:
    return ["QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"]

def _all_roles() -> List[str]:
    return ["Author", "QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer", "Merger", "DevOps"]

def _deep_copy_state(state: Any) -> Any:
    if isinstance(state, dict):
        result = {}
        for k, v in state.items():
            result[k] = _deep_copy_state(v)
        return result
    elif isinstance(state, list):
        return [_deep_copy_state(item) for item in state]
    else:
        return deepcopy(state)

def _get_or_load_state(state: Any) -> dict:
    if isinstance(state, dict):
        return state
    return json.loads(state)

def eligible_roles(state: Any) -> List[str]:
    s = _get_or_load_state(state)
    phase = s["phase"]
    
    if phase == "completed":
        return []
    
    # Author can notify remaining reviewers (one at a time)
    reviewer_set = set(_get_reviewers())
    notified_set = set(s.get("notified_reviewers", []))
    remaining = list(reviewer_set - notified_set)
    
    if phase == "review_round":
        eligible = []
        
        # Author can send notifications if not all notified
        if remaining and not s.get("all_reviewers_notified", False):
            eligible.append("Author")
        
        # Reviewers who haven't voted this round
        current_round = s["review_round"]
        for r in _get_reviewers():
            verdict = s.get("verdicts", {}).get(r)
            needs_review = (
                verdict is None or 
                verdict.get("round", -1) < current_round
            )
            if needs_review and s.get("all_reviewers_notified", False):
                eligible.append(r)
        
        # Merger can act when all verdicts are in
        all_voted = True
        for r in _get_reviewers():
            if r not in s.get("verdicts", {}):
                all_voted = False
            elif r in s.get("verdicts", {}):
                if s["verdicts"][r].get("round", -1) != current_round:
                    all_voted = False
        
        if all_voted and len(s.get("verdicts", {})) >= 4 and not s.get("merger_notified", False):
            eligible.append("Merger")
        
        return list(set(eligible))
    
    if phase == "decision":
        eligible = []
        decision = s.get("decision")
        
        if not s.get("merger_notified", False) and decision is not None:
            eligible.append("Merger")
        
        if s.get("merger_notified", False):
            if decision == "correction_requested":
                eligible.append("Author")
            elif decision in ["approved", "rejected"] and not s.get("devops_acted", False):
                eligible.append("DevOps")
        
        return list(set(eligible))
    
    return []

def evaluate(state: Any, message: Dict[str, Any]) -> Dict[str, Any]:
    s = _get_or_load_state(state)
    # Deep copy only if it's a dict
    if isinstance(s, dict):
        s = _deep_copy_state(s)
    
    msg_sender = message.get("sender", "")
    msg_receiver = message.get("receiver", "")
    msg_label = message.get("label", "")
    msg_payload = message.get("payload", "")
    
    # Basic validation
    if msg_sender not in _all_roles():
        return {"accepted": False, "reason": f"Unknown sender: {msg_sender}", "state": state}
    if msg_receiver not in _all_roles():
        return {"accepted": False, "reason": f"Unknown receiver: {msg_receiver}", "state": state}
    
    if s["phase"] == "completed":
        return {"accepted": False, "reason": "Workflow already completed", "state": state}
    
    # Author sends start_review to reviewers
    if msg_sender == "Author":
        if s["phase"] not in ["review_round", "decision"]:
            return {"accepted": False, "reason": "Author can only send notifications during review round", "state": state}
        
        if s["phase"] == "decision":
            if s.get("decision") != "correction_requested":
                return {"accepted": False, "reason": "Can only start new round after correction requested", "state": state}
            if not s.get("merger_notified", False):
                return {"accepted": False, "reason": "Must wait for Merger to communicate correction request", "state": state}
            # Reset for new round
            s["phase"] = "review_round"
            s["notified_reviewers"] = []
            s["all_reviewers_notified"] = False
            s["merger_notified"] = False
            # Keep decision for reference but clear old verdicts
            s["verdicts"] = {}
        
        if msg_receiver not in _get_reviewers():
            return {"accepted": False, "reason": f"Author must notify a reviewer, got {msg_receiver}", "state": state}
        
        if msg_label != "start_review":
            return {"accepted": False, "reason": f"Author must use label start_review, got {msg_label}", "state": state}
        
        if msg_receiver in s.get("notified_reviewers", []):
            return {"accepted": False, "reason": f"{msg_receiver} already notified this round", "state": state}
        
        s["notified_reviewers"].append(msg_receiver)
        if len(s["notified_reviewers"]) == 4:
            s["all_reviewers_notified"] = True
        
        return {"accepted": True, "reason": f"Review started for {msg_receiver}", "state": s}
    
    # Reviewers send verdicts
    if msg_sender in _get_reviewers():
        if s["phase"] != "review_round":
            return {"accepted": False, "reason": "Reviewers can only vote during review_round", "state": state}
        
        if not s.get("all_reviewers_notified", False):
            return {"accepted": False, "reason": "Not all reviewers notified yet", "state": state}
        
        if msg_label != "verdict":
            return {"accepted": False, "reason": f"Reviewer must use label verdict, got {msg_label}", "state": state}
        
        if msg_receiver != "Merger":
            return {"accepted": False, "reason": "Reviewers must send verdict to Merger", "state": state}
        
        current_round = s["review_round"]
        existing = s.get("verdicts", {}).get(msg_sender)
        if existing is not None and existing.get("round", -1) == current_round:
            return {"accepted": False, "reason": f"{msg_sender} already voted this round", "state": state}
        
        if not isinstance(msg_payload, str) or len(msg_payload) < 3:
            return {"accepted": False, "reason": "Verdict must start with OK or NO followed by space and fact", "state": state}
        
        if not msg_payload.startswith("OK ") and not msg_payload.startswith("NO "):
            return {"accepted": False, "reason": "Verdict must start with OK or NO followed by a space", "state": state}
        
        if "verdicts" not in s:
            s["verdicts"] = {}
        
        s["verdicts"][msg_sender] = {
            "is_ok": msg_payload.startswith("OK "),
            "payload": msg_payload,
            "round": current_round
        }
        
        # Check if all voted this round
        all_voted = True
        for r in _get_reviewers():
            if r not in s.get("verdicts", {}):
                all_voted = False
            elif r in s.get("verdicts", {}):
                if s["verdicts"][r].get("round", -1) != current_round:
                    all_voted = False
        
        if all_voted and len(s.get("verdicts", {})) >= 4:
            no_count = 0
            for r in _get_reviewers():
                if r in s["verdicts"] and not s["verdicts"][r]["is_ok"]:
                    no_count += 1
            
            if no_count == 0:
                s["decision"] = "approved"
                s["phase"] = "decision"
            elif no_count == 1:
                s["decision"] = "correction_requested"
                s["phase"] = "decision"
            else:
                s["decision"] = "rejected"
                s["phase"] = "decision"
        
        return {"accepted": True, "reason": f"{msg_sender} verdict recorded", "state": s}
    
    # Merger communicates decision
    if msg_sender == "Merger":
        if s["phase"] not in ["review_round", "decision"]:
            return {"accepted": False, "reason": "Merger can only act during appropriate phase", "state": state}
        
        if s["phase"] == "review_round":
            return {"accepted": False, "reason": "Merger must wait for all verdicts", "state": state}
        
        if s.get("merger_notified", False):
            return {"accepted": False, "reason": "Merger already communicated the decision", "state": state}
        
        decision = s.get("decision")
        if decision is None:
            return {"accepted": False, "reason": "No decision computed yet", "state": state}
        
        if msg_label not in ["approved", "correction_requested", "rejected"]:
            return {"accepted": False, "reason": f"Merger must use appropriate label, got {msg_label}", "state": state}
        
        if msg_label != decision:
            return {"accepted": False, "reason": f"Merger label {msg_label} doesn't match decision {decision}", "state": state}
        
        # For correction_requested, must go to Author
        if decision == "correction_requested" and msg_receiver != "Author":
            return {"accepted": False, "reason": "Correction request must be sent to Author", "state": state}
        
        if decision in ["approved", "rejected"]:
            # Must inform everyone
            pass  # Any receiver is fine for notification
        
        s["merger_notified"] = True
        
        if decision == "correction_requested":
            # Keep phase as decision until Author acts
            pass
        
        return {"accepted": True, "reason": f"Merger communicated {decision}", "state": s}
    
    # DevOps acts on final decision
    if msg_sender == "DevOps":
        if s["phase"] != "decision":
            return {"accepted": False, "reason": "DevOps can only act during decision phase", "state": state}
        
        if s.get("devops_acted", False):
            return {"accepted": False, "reason": "DevOps already acted", "state": state}
        
        decision = s.get("decision")
        if decision is None:
            return {"accepted": False, "reason": "No decision made yet", "state": state}
        
        if decision == "correction_requested":
            return {"accepted": False, "reason": "DevOps should not act during correction cycle", "state": state}
        
        if decision == "approved" and msg_label != "deploy":
            return {"accepted": False, "reason": "DevOps must deploy after approval", "state": state}
        
        if decision == "rejected" and msg_label != "withhold":
            return {"accepted": False, "reason": "DevOps must withhold after rejection", "state": state}
        
        if decision == "approved" and msg_receiver not in _all_roles():
            return {"accepted": False, "reason": "Must inform valid role about deploy", "state": state}
        
        if decision == "rejected" and msg_receiver not in _all_roles():
            return {"accepted": False, "reason": "Must inform valid role about withhold", "state": state}
        
        s["devops_acted"] = True
        s["phase"] = "completed"
        s["final_outcome"] = "deployed" if msg_label == "deploy" else "rejected_withheld"
        
        return {"accepted": True, "reason": f"DevOps executed {msg_label}", "state": s}
    
    return {"accepted": False, "reason": f"Unknown sender {msg_sender}", "state": state}

def is_terminal(state: Any) -> Dict[str, str]:
    s = _get_or_load_state(state)
    if s.get("phase") == "completed":
        return {"complete": True, "outcome": s.get("final_outcome", "completed")}
    return {"complete": False, "outcome": "in_progress"}

def action_request(state: Any, role: str) -> str:
    s = _get_or_load_state(state)
    
    if role == "Author":
        if s["phase"] == "completed":
            return "Workflow completed. No action needed."
        
        if s["phase"] == "decision" and s.get("decision") == "correction_requested" and s.get("merger_notified", False):
            return "Send start_review to QualityReviewer to begin new review round with revised artifact."
        
        if s.get("all_reviewers_notified", False):
            return "All reviewers notified. Wait for their verdicts."
        
        if s["phase"] == "review_round":
            remaining = [r for r in _get_reviewers() if r not in s.get("notified_reviewers", [])]
            if remaining:
                return f"Send start_review to {remaining[0]}. Notify that current revision is ready for review."
        
        return "Wait for review round to start."
    
    if role in _get_reviewers():
        if s["phase"] == "completed":
            return "Workflow completed. No action needed."
        
        if s["phase"] != "review_round":
            return "Wait for a new review round to start."
        
        if not s.get("all_reviewers_notified", False):
            return "Wait for Author to notify all reviewers before submitting verdict."
        
        current_round = s["review_round"]
        existing = s.get("verdicts", {}).get(role)
        if existing is not None and existing.get("round", -1) == current_round:
            return "Already voted this round. Wait for Merger."
        
        return "Send verdict to Merger. Start with OK or NO followed by space and factual observation from artifact."
    
    if role == "Merger":
        if s["phase"] == "completed":
            return "Workflow completed. No action needed."
        
        if s["phase"] != "decision" or s.get("decision") is None:
            return "Wait for all four verdicts to arrive."
        
        if s.get("merger_notified", False):
            return "Already communicated the decision."
        
        decision = s["decision"]
        if decision == "approved":
            return "Send approved to all participants. Inform everyone change is approved for release."
        elif decision == "correction_requested":
            return "Send correction_requested to Author. Inform that exactly one NO requires new review round."
        elif decision == "rejected":
            return "Send rejected to all participants. Inform everyone release is rejected."
        
        return "Wait for decision."
    
    if role == "DevOps":
        if s["phase"] == "completed":
            return "Workflow completed. No action needed."
        
        if s["phase"] != "decision":
            return "Wait for decision phase."
        
        if s.get("devops_acted", False):
            return "Already acted on decision."
        
        decision = s.get("decision")
        if decision is None:
            return "Wait for Merger to communicate decision."
        
        if not s.get("merger_notified", False):
            return "Wait for Merger to communicate decision."
        
        if decision == "approved":
            return "Send deploy to all participants. Execute deployment."
        elif decision == "rejected":
            return "Send withhold to all participants. Withhold deployment."
        elif decision == "correction_requested":
            return "Wait for next review round. Do not deploy."
        
        return "Wait for Merger's decision."
    
    return "No action available for this role."
