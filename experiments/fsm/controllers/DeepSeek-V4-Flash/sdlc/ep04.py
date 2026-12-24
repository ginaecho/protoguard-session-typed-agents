# SUBMIT
import json
from copy import deepcopy

def initial_state(config):
    return {
        "phase": "author_submit",
        "round": 0,
        "verdicts": {},
        "notified_reviewers": [],
        "delivered_verdicts": [],
        "no_count": 0,
        "merger_decision": None,
        "merger_announced": False,
        "devops_acted": False,
        "final_outcome": None
    }

def eligible_roles(state):
    phase = state["phase"]
    roles = []
    
    if phase == "author_submit":
        reviewers = ["QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"]
        for r in reviewers:
            if r not in state["notified_reviewers"]:
                roles.append("Author")
                break
                
    elif phase == "review_in_progress":
        reviewers = ["QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"]
        for r in reviewers:
            if r not in state["delivered_verdicts"]:
                roles.append(r)
        if len(state["delivered_verdicts"]) == 4:
            roles.append("Merger")
            
    elif phase == "merger_correct":
        if not state["notified_reviewers"] and state["round"] > 0:
            roles.append("Author")
        else:
            reviewers = ["QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"]
            for r in reviewers:
                if r not in state["delivered_verdicts"]:
                    roles.append(r)
            if len(state["delivered_verdicts"]) == 4 and not state["merger_announced"]:
                roles.append("Merger")
                
    elif phase == "devops_execution":
        if not state["devops_acted"]:
            roles.append("DevOps")
            
    return roles

def _reset_round(state):
    state["notified_reviewers"] = []
    state["delivered_verdicts"] = []
    state["verdicts"] = {}
    state["no_count"] = 0
    state["merger_announced"] = False

def evaluate(state, message):
    s = deepcopy(state)
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload", "")
    
    if not all([sender, receiver, label]):
        return {"accepted": False, "reason": "Missing sender, receiver, or label", "state": state}
    
    valid_roles = ["Author", "QualityReviewer", "SecurityReviewer", "ArchReviewer", 
                   "ResponsibleAIReviewer", "Merger", "DevOps"]
    if sender not in valid_roles or receiver not in valid_roles:
        return {"accepted": False, "reason": "Invalid role name", "state": state}
    
    phase = s["phase"]
    
    # Author starts review round
    if sender == "Author":
        if phase not in ("author_submit", "merger_correct"):
            return {"accepted": False, "reason": "Author can only act in submission or correction phases", "state": state}
        
        if receiver not in ["QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"]:
            return {"accepted": False, "reason": "Author must notify reviewers", "state": state}
        
        if label != "start_review":
            return {"accepted": False, "reason": "Must use start_review label", "state": state}
        
        if receiver in s["notified_reviewers"]:
            return {"accepted": False, "reason": f"{receiver} already notified this round", "state": state}
        
        # Transition to new round if correction phase
        if phase == "merger_correct":
            s["round"] += 1
            _reset_round(s)
            s["phase"] = "author_submit"
            s["merger_decision"] = None
        
        s["notified_reviewers"].append(receiver)
        
        if len(s["notified_reviewers"]) == 4:
            if s["round"] == 0:
                s["round"] = 1
            s["phase"] = "review_in_progress"
        
        return {"accepted": True, "reason": "Notification sent", "state": s}
    
    # Reviewers submit verdicts
    if sender in ["QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"]:
        if phase not in ("review_in_progress", "merger_correct"):
            return {"accepted": False, "reason": "Reviewers can only act during review phases", "state": state}
        
        if receiver != "Merger":
            return {"accepted": False, "reason": "Reviewers must send verdict to Merger", "state": state}
        
        if label != "verdict":
            return {"accepted": False, "reason": "Must use verdict label", "state": state}
        
        if sender in s["delivered_verdicts"]:
            return {"accepted": False, "reason": "Already submitted verdict this round", "state": state}
        
        if not (payload.startswith("OK") or payload.startswith("NO")):
            return {"accepted": False, "reason": "Payload must start with OK or NO", "state": state}
        
        verdict = "OK" if payload.startswith("OK") else "NO"
        s["verdicts"][sender] = {"verdict": verdict, "reason": payload}
        s["delivered_verdicts"].append(sender)
        
        if verdict == "NO":
            s["no_count"] += 1
        
        if len(s["delivered_verdicts"]) == 4:
            if phase == "merger_correct":
                # Allow Merger to act in same phase
                pass
            else:
                s["phase"] = "review_in_progress"  # Still review phase, Merger becomes eligible
        
        return {"accepted": True, "reason": f"Verdict from {sender} recorded", "state": s}
    
    # Merger decides
    if sender == "Merger":
        if len(s["delivered_verdicts"]) != 4:
            return {"accepted": False, "reason": "Not all verdicts received", "state": state}
        
        if s["merger_announced"]:
            return {"accepted": False, "reason": "Decision already announced", "state": state}
        
        no_count = s["no_count"]
        
        if label not in ("decision_approve", "decision_correct", "decision_reject"):
            return {"accepted": False, "reason": "Invalid decision label", "state": state}
        
        if label == "decision_approve" and no_count != 0:
            return {"accepted": False, "reason": "Cannot approve with NO verdicts", "state": state}
        elif label == "decision_correct" and no_count != 1:
            return {"accepted": False, "reason": "Must have exactly one NO to request correction", "state": state}
        elif label == "decision_reject" and no_count < 2:
            return {"accepted": False, "reason": "Need 2+ NO to reject", "state": state}
        
        s["merger_announced"] = True
        
        if label == "decision_approve":
            s["merger_decision"] = "approve"
            s["phase"] = "devops_execution"
            s["final_outcome"] = "released"
        elif label == "decision_correct":
            s["merger_decision"] = "correct"
            s["phase"] = "merger_correct"
            # Keep round, reset for correction round
            _reset_round(s)
            s["round"] += 0  # Same round number, new revision
        elif label == "decision_reject":
            s["merger_decision"] = "reject"
            s["phase"] = "devops_execution"
            s["final_outcome"] = "withheld"
        
        return {"accepted": True, "reason": f"Merger decision: {label}", "state": s}
    
    # DevOps executes
    if sender == "DevOps":
        if phase != "devops_execution":
            return {"accepted": False, "reason": "DevOps can only act in execution phase", "state": state}
        
        if s["devops_acted"]:
            return {"accepted": False, "reason": "Already acted", "state": state}
        
        if s["merger_decision"] == "approve":
            if label != "deploy":
                return {"accepted": False, "reason": "Must deploy on approval", "state": state}
            s["devops_acted"] = True
        elif s["merger_decision"] == "reject":
            if label != "withhold":
                return {"accepted": False, "reason": "Must withhold on rejection", "state": state}
            s["devops_acted"] = True
            s["final_outcome"] = "withheld"
        else:
            return {"accepted": False, "reason": "No valid decision to execute", "state": state}
        
        return {"accepted": True, "reason": "Execution confirmed", "state": s}
    
    return {"accepted": False, "reason": "Unknown sender role", "state": state}

def is_terminal(state):
    if state.get("devops_acted"):
        return {"complete": True, "outcome": state.get("final_outcome", "unknown")}
    return {"complete": False, "outcome": "in_progress"}

def action_request(state, role):
    phase = state["phase"]
    
    if role == "Author":
        if phase in ("author_submit", "merger_correct"):
            reviewers = ["QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"]
            for r in reviewers:
                if r not in state["notified_reviewers"]:
                    return f"Send start_review to {r}"
        return "Waiting for correction request"
    
    elif role in ["QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"]:
        if role not in state["delivered_verdicts"]:
            return "Send verdict to Merger starting with OK or NO and citing evidence"
        return "Already submitted verdict"
    
    elif role == "Merger":
        if len(state["delivered_verdicts"]) == 4:
            no_count = state["no_count"]
            if no_count == 0:
                return "Send decision_approve"
            elif no_count == 1:
                return "Send decision_correct"
            else:
                return "Send decision_reject"
        return f"Waiting for verdicts: {len(state['delivered_verdicts'])}/4"
    
    elif role == "DevOps":
        if state.get("merger_decision") == "approve":
            return "Send deploy"
        elif state.get("merger_decision") == "reject":
            return "Send withhold"
        return "Waiting for merger decision"
    
    return "No action available"
