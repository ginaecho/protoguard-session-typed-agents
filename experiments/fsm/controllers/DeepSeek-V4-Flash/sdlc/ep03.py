# SUBMIT
import json
from typing import Any, Dict, List

def initial_state(config: Dict[str, Any]) -> Any:
    """Initialize the state for this case."""
    return {
        "phase": "author_submit",
        "round": 1,
        "reviewers_notified": {},  # round -> list of notified reviewers
        "verdict_counts": {},      # round -> {reviewer: payload}
        "decision": None,
        "devops_notified": False,
        "devops_confirmed": False,
        "devops_deployed": None,
        "decision_sent": False,
        "consecutive_rejections": 0
    }


def eligible_roles(state: Any) -> List[str]:
    """Return roles that can legally propose a message now."""
    phase = state["phase"]
    round_num = state["round"]
    round_key = f"round_{round_num}"
    reviewers_notified = state.get("reviewers_notified", {}).get(round_key, [])
    verdicts_this_round = state.get("verdict_counts", {}).get(round_num, {})
    all_reviewers = ["QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"]
    
    if phase == "author_submit":
        return ["Author"]
    
    elif phase == "review":
        eligible = []
        # Author can notify more reviewers
        has_unnotified = any(r not in reviewers_notified for r in all_reviewers)
        if has_unnotified:
            eligible.append("Author")
        # Notified reviewers who haven't responded can respond
        for rev in all_reviewers:
            if rev in reviewers_notified and rev not in verdicts_this_round:
                eligible.append(rev)
        return eligible
    
    elif phase == "merger_decision":
        return ["Merger"]
    
    elif phase == "decision_sent":
        # Merger has sent decision; now handle based on decision type
        if state["decision"] == "correction_requested":
            # Go back to author to start new round
            return ["Author"]
        else:
            # Need DevOps confirmation
            if not state["devops_notified"]:
                return []
            elif not state["devops_confirmed"]:
                return ["DevOps"]
            else:
                return []
    
    elif phase == "devops_notify":
        if not state["devops_notified"]:
            return ["Merger"]
        return []
    
    elif phase == "devops_confirm":
        if state["devops_notified"] and not state["devops_confirmed"]:
            return ["DevOps"]
        return []
    
    elif phase == "terminal":
        return []
    
    return []


def evaluate(state: Any, message: Dict[str, str]) -> Dict[str, Any]:
    """Evaluate a proposed message and return acceptance decision."""
    sender = message["sender"]
    receiver = message["receiver"]
    label = message["label"]
    payload = message["payload"]
    
    # Deep copy state to avoid mutation
    new_state = json.loads(json.dumps(state))
    
    # Validate sender/receiver are known roles
    all_roles = ["Author", "QualityReviewer", "SecurityReviewer", "ArchReviewer", 
                 "ResponsibleAIReviewer", "Merger", "DevOps"]
    if sender not in all_roles:
        return {"accepted": False, "reason": f"Unknown sender: {sender}", "state": state}
    if receiver not in all_roles:
        return {"accepted": False, "reason": f"Unknown receiver: {receiver}", "state": state}
    
    # Check eligibility
    eligible = eligible_roles(state)
    if sender not in eligible:
        return {"accepted": False, "reason": f"{sender} is not eligible to send now (eligible: {eligible})", "state": state}
    
    new_state["consecutive_rejections"] = 0
    phase = state["phase"]
    round_num = state["round"]
    round_key = f"round_{round_num}"
    all_reviewers = ["QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"]
    
    # Phase-specific validation
    if phase == "author_submit":
        if sender == "Author" and label == "start_review" and receiver in all_reviewers:
            # Start review by notifying first reviewer
            new_state["phase"] = "review"
            new_state["reviewers_notified"][round_key] = [receiver]
            return {"accepted": True, "reason": "Author started review round", "state": new_state}
        else:
            return {"accepted": False, "reason": "Author must start review by sending 'start_review' to a reviewer", "state": state}
    
    elif phase == "review":
        reviewers_notified = new_state.get("reviewers_notified", {}).get(round_key, [])
        verdicts_this_round = new_state.get("verdict_counts", {}).get(round_num, {})
        
        if sender == "Author" and label == "start_review" and receiver in all_reviewers:
            # Author notifies another reviewer
            if receiver in reviewers_notified:
                return {"accepted": False, "reason": f"{receiver} already notified this round", "state": state}
            reviewers_notified.append(receiver)
            if "reviewers_notified" not in new_state:
                new_state["reviewers_notified"] = {}
            if round_key not in new_state["reviewers_notified"]:
                new_state["reviewers_notified"][round_key] = []
            new_state["reviewers_notified"][round_key] = reviewers_notified
            return {"accepted": True, "reason": f"Author notified {receiver}", "state": new_state}
        
        elif sender in all_reviewers:
            # Reviewer sending verdict
            if sender not in reviewers_notified:
                return {"accepted": False, "reason": f"{sender} has not been notified yet this round", "state": state}
            if sender in verdicts_this_round:
                return {"accepted": False, "reason": f"{sender} already submitted verdict this round", "state": state}
            
            # Validate payload format
            payload_upper = payload.strip().upper()
            if not (payload_upper.startswith("OK") or payload_upper.startswith("NO")):
                return {"accepted": False, "reason": "Verdict must begin with 'OK' or 'NO'", "state": state}
            
            if receiver != "Merger":
                return {"accepted": False, "reason": "Reviewers must send verdict to Merger", "state": state}
            
            # Record verdict
            if "verdict_counts" not in new_state:
                new_state["verdict_counts"] = {}
            if round_num not in new_state["verdict_counts"]:
                new_state["verdict_counts"][round_num] = {}
            new_state["verdict_counts"][round_num][sender] = payload
            
            # Check if all four verdicts collected
            if len(new_state["verdict_counts"][round_num]) == len(all_reviewers):
                new_state["phase"] = "merger_decision"
            
            return {"accepted": True, "reason": f"{sender} submitted verdict", "state": new_state}
        
        else:
            return {"accepted": False, "reason": f"Unexpected sender {sender} with label {label}", "state": state}
    
    elif phase == "merger_decision":
        if sender == "Merger":
            verdicts_this_round = state.get("verdict_counts", {}).get(round_num, {})
            if len(verdicts_this_round) != len(all_reviewers):
                return {"accepted": False, "reason": "Not all verdicts collected", "state": state}
            
            # Count NO verdicts
            no_count = sum(1 for v in verdicts_this_round.values() if v.strip().upper().startswith("NO"))
            
            if no_count == 0:
                new_state["decision"] = "approved"
                new_state["phase"] = "devops_notify"
            elif no_count == 1:
                new_state["decision"] = "correction_requested"
                new_state["phase"] = "devops_notify"
            else:
                new_state["decision"] = "rejected"
                new_state["phase"] = "devops_notify"
            
            return {"accepted": True, "reason": f"Merger decided: {new_state['decision']} ({no_count} NOs)", "state": new_state}
        
        return {"accepted": False, "reason": "Only Merger can act in merger_decision phase", "state": state}
    
    elif phase == "devops_notify":
        if sender == "Merger":
            if label == "release_instruction" and receiver == "DevOps":
                new_state["devops_notified"] = True
                new_state["phase"] = "devops_confirm"
                return {"accepted": True, "reason": "Merger notified DevOps", "state": new_state}
            else:
                return {"accepted": False, "reason": "Merger must send 'release_instruction' to DevOps", "state": state}
        return {"accepted": False, "reason": "Only Merger can notify DevOps", "state": state}
    
    elif phase == "devops_confirm":
        if sender == "DevOps":
            if not state.get("devops_notified"):
                return {"accepted": False, "reason": "DevOps not yet notified", "state": state}
            if state.get("devops_confirmed"):
                return {"accepted": False, "reason": "DevOps already confirmed", "state": state}
            
            decision = state.get("decision")
            
            if decision == "approved":
                if label == "confirm_deploy" and receiver == "Merger":
                    new_state["devops_confirmed"] = True
                    new_state["devops_deployed"] = True
                    new_state["phase"] = "terminal"
                    return {"accepted": True, "reason": "DevOps confirmed deployment", "state": new_state}
                else:
                    return {"accepted": False, "reason": "DevOps must send 'confirm_deploy' to Merger for approved", "state": state}
            elif decision == "rejected":
                if label == "confirm_withheld" and receiver == "Merger":
                    new_state["devops_confirmed"] = True
                    new_state["devops_deployed"] = False
                    new_state["phase"] = "terminal"
                    return {"accepted": True, "reason": "DevOps confirmed deployment withheld", "state": new_state}
                else:
                    return {"accepted": False, "reason": "DevOps must send 'confirm_withheld' to Merger for rejected", "state": state}
            elif decision == "correction_requested":
                if label == "confirm_withheld" and receiver == "Merger":
                    new_state["devops_confirmed"] = True
                    new_state["devops_deployed"] = False
                    new_state["phase"] = "correction"
                    new_state["round"] += 1
                    new_state["reviewers_notified"][f"round_{new_state['round']}"] = []
                    return {"accepted": True, "reason": "DevOps confirmed, starting correction round", "state": new_state}
                else:
                    return {"accepted": False, "reason": "DevOps must send 'confirm_withheld' to Merger for correction", "state": state}
        
        elif sender == "Author" and state.get("decision") == "correction_requested" and state.get("devops_confirmed"):
            # Author starts new round after correction
            if label == "start_review" and receiver in all_reviewers:
                new_round = state["round"] + 1
                round_key_new = f"round_{new_round}"
                new_state["phase"] = "review"
                new_state["round"] = new_round
                if "reviewers_notified" not in new_state:
                    new_state["reviewers_notified"] = {}
                new_state["reviewers_notified"][round_key_new] = [receiver]
                return {"accepted": True, "reason": "Author started new review round", "state": new_state}
            else:
                return {"accepted": False, "reason": "Author must send 'start_review' to a reviewer", "state": state}
        
        return {"accepted": False, "reason": f"Unexpected sender {sender} in devops_confirm", "state": state}
    
    elif phase == "correction":
        # This phase is entered after DevOps confirms correction_requested
        if sender == "Author" and label == "start_review" and receiver in all_reviewers:
            round_key_new = f"round_{round_num}"
            if receiver in state.get("reviewers_notified", {}).get(round_key_new, []):
                return {"accepted": False, "reason": f"{receiver} already notified this round", "state": state}
            new_state["phase"] = "review"
            if "reviewers_notified" not in new_state:
                new_state["reviewers_notified"] = {}
            if round_key_new not in new_state["reviewers_notified"]:
                new_state["reviewers_notified"][round_key_new] = []
            new_state["reviewers_notified"][round_key_new].append(receiver)
            return {"accepted": True, "reason": "Author started new review round", "state": new_state}
        return {"accepted": False, "reason": "Author must start new review round with 'start_review'", "state": state}
    
    elif phase == "terminal":
        return {"accepted": False, "reason": "Protocol is terminal", "state": state}
    
    return {"accepted": False, "reason": f"Unhandled phase: {phase}", "state": state}


def is_terminal(state: Any) -> Dict[str, bool]:
    """Check if the state is terminal."""
    phase = state.get("phase", "author_submit")
    
    if phase == "terminal":
        decision = state.get("decision")
        if decision == "approved" and state.get("devops_deployed") == True:
            return {"complete": True, "outcome": "approved"}
        elif decision == "rejected" and state.get("devops_deployed") == False:
            return {"complete": True, "outcome": "rejected"}
        else:
            return {"complete": True, "outcome": f"terminal_{decision}"}
    
    return {"complete": False, "outcome": "in_progress"}


def action_request(state: Any, role: str) -> str:
    """Return guidance for what a role should do next."""
    phase = state.get("phase", "author_submit")
    round_num = state.get("round", 1)
    round_key = f"round_{round_num}"
    reviewers_notified = state.get("reviewers_notified", {}).get(round_key, [])
    verdicts_this_round = state.get("verdict_counts", {}).get(round_num, {})
    all_reviewers = ["QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"]
    
    if phase == "author_submit" and role == "Author":
        return ("Send 'start_review' to one of the four reviewers (QualityReviewer, SecurityReviewer, "
                "ArchReviewer, ResponsibleAIReviewer) to begin the review round.")
    
    elif phase == "review":
        if role == "Author":
            unnotified = [r for r in all_reviewers if r not in reviewers_notified]
            if unnotified:
                return f"Send 'start_review' to {unnotified[0]} to notify them of the review round."
            return "All reviewers notified. Wait for their verdicts."
        
        elif role in all_reviewers:
            if role not in reviewers_notified:
                return "Wait for the Author to notify you of the review round."
            if role in verdicts_this_round:
                return "You have already submitted your verdict this round."
            return "Send your verdict to the Merger with label 'verdict'. Your payload must begin with OK or NO and cite a concrete fact from the artifact."
        
        return "Wait for your turn."
    
    elif phase == "merger_decision" and role == "Merger":
        return ("Review all four verdicts. Count NO verdicts: 0 = approve, 1 = request correction, "
                "2+ = reject. Send label 'decision' to the Author with payload indicating the outcome.")
    
    elif phase == "devops_notify" and role == "Merger":
        decision = state.get("decision", "unknown")
        return f"Send 'release_instruction' to DevOps with payload indicating the decision: {decision}."
    
    elif phase == "devops_confirm":
        if role == "DevOps":
            decision = state.get("decision")
            if state.get("devops_confirmed"):
                return "You have already confirmed."
            if decision == "approved":
                return "Send 'confirm_deploy' to the Merger to confirm deployment."
            elif decision == "rejected":
                return "Send 'confirm_withheld' to the Merger to confirm deployment was withheld."
            elif decision == "correction_requested":
                return "Send 'confirm_withheld' to the Merger to acknowledge correction request."
            return "Wait for instructions."
        
        elif role == "Author" and state.get("decision") == "correction_requested" and state.get("devops_confirmed"):
            return "Send 'start_review' to one of the four reviewers to start the new review round."
        
        return "Wait for your turn."
    
    elif phase == "correction" and role == "Author":
        return ("Send 'start_review' to one of the four reviewers to begin the new review round "
                "with the revised artifact.")
    
    return f"Your role ({role}) cannot act at this time."
