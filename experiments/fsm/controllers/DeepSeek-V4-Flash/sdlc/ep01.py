# SUBMIT
import json
import copy
from collections import defaultdict
from typing import Any

def initial_state(config):
    return {
        "round": 0,
        "author_submitted": False,
        "verdicts": {},
        "merger_decided": False,
        "merger_decision": None,
        "devops_confirmed": False,
        "in_revision": False,
        "branch_hint": config.get("branch_hint", "unknown"),
        "consecutive_rejects": 0
    }

def eligible_roles(state):
    if state["devops_confirmed"]:
        return []
    
    if state["merger_decided"]:
        if not state["devops_confirmed"]:
            return ["DevOps"]
        return []
    
    round_num = state["round"]
    current_verdicts = {r: v for r, v in state["verdicts"].items() if v["round"] == round_num}
    
    if not state["author_submitted"]:
        return ["Author"]
    
    reviewers = ["QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"]
    remaining_reviewers = [r for r in reviewers if r not in current_verdicts]
    
    if remaining_reviewers:
        return remaining_reviewers
    
    if state["in_revision"]:
        return ["Author"]
    
    if not state["merger_decided"]:
        return ["Merger"]
    
    return []

def evaluate(state, message):
    new_state = copy.deepcopy(state)
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload", "")
    
    if not sender or not receiver or not label:
        return {"accepted": False, "reason": "Missing required fields: sender, receiver, label", "state": state}
    
    valid_roles = {"Author", "QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer", "Merger", "DevOps"}
    if sender not in valid_roles:
        return {"accepted": False, "reason": f"Unknown sender: {sender}", "state": state}
    
    if receiver not in valid_roles:
        return {"accepted": False, "reason": f"Unknown receiver: {receiver}", "state": state}
    
    if sender == receiver:
        return {"accepted": False, "reason": "Self-messages not allowed", "state": state}
    
    elig = eligible_roles(state)
    if sender not in elig:
        return {"accepted": False, "reason": f"Role {sender} is not eligible now. Eligible: {elig}", "state": state}
    
    round_num = new_state["round"]
    current_verdicts = {r: v for r, v in new_state["verdicts"].items() if v["round"] == round_num}
    reviewer_set = {"QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"}
    
    if sender == "Author":
        if label == "start_review":
            if new_state["author_submitted"] and not new_state["in_revision"]:
                return {"accepted": False, "reason": "Already submitted. Wait for Merger decision.", "state": state}
            
            if new_state["in_revision"] or new_state["round"] == 0:
                new_state["round"] += 1
                new_state["author_submitted"] = True
                new_state["in_revision"] = False
                new_state["verdicts"] = {r: v for r, v in new_state["verdicts"].items() if v["round"] < round_num}
                return {"accepted": True, "reason": "Review round started", "state": new_state}
            
            return {"accepted": False, "reason": "Cannot start review in current state", "state": state}
        else:
            return {"accepted": False, "reason": f"Author can only send start_review, got: {label}", "state": state}
    
    if sender in reviewer_set:
        if label != "verdict":
            return {"accepted": False, "reason": f"Reviewer must send verdict label, got: {label}", "state": state}
        
        if sender in current_verdicts:
            return {"accepted": False, "reason": f"Already received verdict from {sender} this round", "state": state}
        
        if not (payload.startswith("OK ") or payload.startswith("NO ")):
            return {"accepted": False, "reason": "Payload must start with 'OK ' or 'NO ' then a space and reason", "state": state}
        
        ok = payload.startswith("OK ")
        new_state["verdicts"][sender] = {"ok": ok, "reason": payload, "round": round_num}
        return {"accepted": True, "reason": f"Verdict accepted from {sender}", "state": new_state}
    
    if sender == "Merger":
        if label not in ("approve", "revise", "reject"):
            return {"accepted": False, "reason": f"Merger must send approve, revise, or reject; got: {label}", "state": state}
        
        if new_state["merger_decided"]:
            return {"accepted": False, "reason": "Merger already decided", "state": state}
        
        if len(current_verdicts) < 4:
            return {"accepted": False, "reason": "Not all four verdicts received. Cannot decide yet.", "state": state}
        
        no_count = sum(1 for v in current_verdicts.values() if not v["ok"])
        
        if label == "approve":
            if no_count != 0:
                return {"accepted": False, "reason": f"Cannot approve: {no_count} NO verdicts exist", "state": state}
            new_state["merger_decided"] = True
            new_state["merger_decision"] = "approve"
            return {"accepted": True, "reason": "Approval decision recorded", "state": new_state}
        
        if label == "revise":
            if no_count != 1:
                return {"accepted": False, "reason": f"Revise requires exactly 1 NO; got {no_count}", "state": state}
            new_state["in_revision"] = True
            new_state["author_submitted"] = False
            return {"accepted": True, "reason": "Revision requested for a new round", "state": new_state}
        
        if label == "reject":
            if no_count < 2:
                return {"accepted": False, "reason": f"Reject requires 2+ NO verdicts; got {no_count}", "state": state}
            new_state["merger_decided"] = True
            new_state["merger_decision"] = "reject"
            return {"accepted": True, "reason": "Rejection decision recorded", "state": new_state}
    
    if sender == "DevOps":
        if label not in ("deploy", "withhold"):
            return {"accepted": False, "reason": f"DevOps must send deploy or withhold; got: {label}", "state": state}
        
        if not new_state["merger_decided"]:
            return {"accepted": False, "reason": "Merger has not decided yet", "state": state}
        
        if new_state["devops_confirmed"]:
            return {"accepted": False, "reason": "DevOps already confirmed", "state": state}
        
        if new_state["merger_decision"] == "approve":
            if label != "deploy":
                return {"accepted": False, "reason": "Merger approved; must deploy", "state": state}
        elif new_state["merger_decision"] == "reject":
            if label != "withhold":
                return {"accepted": False, "reason": "Merger rejected; must withhold", "state": state}
        else:
            return {"accepted": False, "reason": "Unexpected merger state", "state": state}
        
        new_state["devops_confirmed"] = True
        return {"accepted": True, "reason": "DevOps confirmation recorded", "state": new_state}
    
    return {"accepted": False, "reason": f"Unknown sender: {sender}", "state": state}

def is_terminal(state):
    if state["devops_confirmed"]:
        return {"complete": True, "outcome": state["merger_decision"]}
    return {"complete": False, "outcome": "in_progress"}

def action_request(state, role):
    if role == "Author":
        if state["in_revision"]:
            return "Send 'start_review' to one reviewer (e.g., QualityReviewer) to begin the next review round with the revised artifact."
        if not state["author_submitted"]:
            return "Notify all four reviewers that the change is ready. Send 'start_review' to one reviewer (e.g., QualityReviewer). The environment supplies the artifact."
        return "Wait for the current review round to complete."
    
    if role == "QualityReviewer":
        if state["author_submitted"] and (role not in state["verdicts"] or state["verdicts"][role].get("round") != state["round"]):
            return "Send 'verdict' to Merger. Begin payload with 'OK ' or 'NO ' and cite a concrete fact from the artifact."
        return "Wait for Author to start your review."
    
    if role == "SecurityReviewer":
        if state["author_submitted"] and (role not in state["verdicts"] or state["verdicts"][role].get("round") != state["round"]):
            return "Send 'verdict' to Merger. Begin payload with 'OK ' or 'NO ' and cite a concrete fact from the artifact."
        return "Wait for Author to start your review."
    
    if role == "ArchReviewer":
        if state["author_submitted"] and (role not in state["verdicts"] or state["verdicts"][role].get("round") != state["round"]):
            return "Send 'verdict' to Merger. Begin payload with 'OK ' or 'NO ' and cite a concrete fact from the artifact."
        return "Wait for Author to start your review."
    
    if role == "ResponsibleAIReviewer":
        if state["author_submitted"] and (role not in state["verdicts"] or state["verdicts"][role].get("round") != state["round"]):
            return "Send 'verdict' to Merger. Begin payload with 'OK ' or 'NO ' and cite a concrete fact from the artifact."
        return "Wait for Author to start your review."
    
    if role == "Merger":
        if state["author_submitted"]:
            round_num = state["round"]
            current_verdicts = {r: v for r, v in state["verdicts"].items() if v.get("round") == round_num}
            if len(current_verdicts) == 4:
                no_count = sum(1 for v in current_verdicts.values() if not v["ok"])
                if no_count == 0:
                    return "All four reviewers reported OK. Send 'approve' to DevOps to release."
                elif no_count == 1:
                    return "Exactly one NO verdict. Send 'revise' to Author to start a new round with the corrected artifact."
                else:
                    return "Two or more NO verdicts. Send 'reject' to DevOps and end without deploying."
        return "Wait for all four reviewer verdicts."
    
    if role == "DevOps":
        if state["merger_decided"]:
            if state["merger_decision"] == "approve":
                return "Merger approved. Send 'deploy' to Author confirming release."
            elif state["merger_decision"] == "reject":
                return "Merger rejected. Send 'withhold' to Author confirming deployment was withheld."
        return "Wait for Merger's decision."
    
    return "Unknown role."
