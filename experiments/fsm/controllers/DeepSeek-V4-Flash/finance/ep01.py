# SUBMIT
import json
import copy
from typing import Any, Dict, List, Optional

def initial_state(config: dict) -> Any:
    return {
        "phase": "start",
        "revenue": None,
        "expense": None,
        "rev_path": None,
        "path_sent_to": {"TaxVerifier": False, "Writer": False, "TaxSpecialist": False},
        "exp_to_rev": False,
        "exp_to_writer": False,
        "rev_analysis_sent": False,
        "audit_rcvd": False,
        "std_ack": False,
        "approved": False,
        "report_done": False
    }

def eligible_roles(state: Any) -> List[str]:
    s = state
    p = s["phase"]
    
    if p == "start":
        return ["Fetcher"]
    if p == "fetcher_pending":
        return ["Fetcher"]
    if p == "analysts_init":
        return ["RevenueAnalyst", "ExpenseAnalyst"]
    if p == "expense_pending":
        return ["ExpenseAnalyst"]
    if p == "path_notify":
        return ["RevenueAnalyst"]
    if p == "wait_audit_or_std":
        return ["TaxSpecialist"]
    if p == "wait_approval":
        return ["TaxVerifier"]
    if p == "send_rev_analysis":
        return ["RevenueAnalyst"]
    if p == "send_writer_analyses":
        eligible = []
        if not s["rev_analysis_sent"] and s["approved"]:
            eligible.append("RevenueAnalyst")
        if not s["exp_to_writer"]:
            eligible.append("ExpenseAnalyst")
        return eligible
    if p == "writer_ready":
        return ["Writer"]
    if p == "completed":
        return []
    return []

def evaluate(state: Any, msg: dict) -> dict:
    s = copy.deepcopy(state)
    sender = msg.get("sender", "")
    rcvr = msg.get("receiver", "")
    label = msg.get("label", "")
    payload = msg.get("payload", "")
    
    if not sender or not rcvr or not label:
        return {"accepted": False, "reason": "Missing required fields", "state": state}
    
    if sender not in eligible_roles(s):
        return {"accepted": False, "reason": f"{sender} is not eligible to act now", "state": state}
    
    if sender == "Fetcher":
        if label == "revenue_amount" and rcvr == "RevenueAnalyst":
            if s["revenue"] is not None:
                return {"accepted": False, "reason": "Revenue already fetched", "state": state}
            try:
                v = float(payload)
            except (ValueError, TypeError):
                return {"accepted": False, "reason": "Revenue must be a numeric value", "state": state}
            if v <= 0:
                return {"accepted": False, "reason": "Revenue must be positive", "state": state}
            s["revenue"] = v
            if s["expense"] is not None:
                s["phase"] = "analysts_init"
            else:
                s["phase"] = "fetcher_pending"
            return {"accepted": True, "reason": "Revenue fetched", "state": s}
        
        if label == "expense_amount" and rcvr == "ExpenseAnalyst":
            if s["expense"] is not None:
                return {"accepted": False, "reason": "Expense already fetched", "state": state}
            try:
                v = float(payload)
            except (ValueError, TypeError):
                return {"accepted": False, "reason": "Expense must be a numeric value", "state": state}
            if v < 0:
                return {"accepted": False, "reason": "Expense must be non-negative", "state": state}
            s["expense"] = v
            if s["revenue"] is not None:
                s["phase"] = "analysts_init"
            else:
                s["phase"] = "fetcher_pending"
            return {"accepted": True, "reason": "Expense fetched", "state": s}
        return {"accepted": False, "reason": "Invalid Fetcher action", "state": state}
    
    if sender == "RevenueAnalyst":
        if label == "path_notification" and rcvr in ("TaxVerifier", "Writer", "TaxSpecialist"):
            if s["revenue"] is None or s["expense"] is None:
                return {"accepted": False, "reason": "Missing revenue or expense data", "state": state}
            rp = "high" if s["revenue"] > 50000 else "standard"
            s["rev_path"] = rp
            if s["path_sent_to"][rcvr]:
                return {"accepted": False, "reason": f"Path already sent to {rcvr}", "state": state}
            s["path_sent_to"][rcvr] = True
            
            if all(s["path_sent_to"].values()):
                if s["exp_to_rev"]:
                    s["phase"] = "wait_audit_or_std" if s["rev_path"] == "high" else "wait_audit_or_std"
                else:
                    s["phase"] = "expense_pending"
            else:
                s["phase"] = "path_notify"
            return {"accepted": True, "reason": f"Path notification to {rcvr}", "state": s}
        
        if label == "ask_audit" and rcvr == "TaxSpecialist":
            if s["rev_path"] != "high":
                return {"accepted": False, "reason": "Not on high revenue path", "state": state}
            if not s["path_sent_to"]["TaxSpecialist"]:
                return {"accepted": False, "reason": "Must notify path first", "state": state}
            s["phase"] = "wait_audit_or_std"
            return {"accepted": True, "reason": "Requested audit", "state": s}
        
        if label == "revenue_analysis" and rcvr == "Writer":
            if not s["approved"]:
                return {"accepted": False, "reason": "Need TaxVerifier approval first", "state": state}
            if s["rev_analysis_sent"]:
                return {"accepted": False, "reason": "Analysis already sent", "state": state}
            if not s["exp_to_rev"]:
                return {"accepted": False, "reason": "Need expense analysis from ExpenseAnalyst", "state": state}
            if not payload or not isinstance(payload, str):
                return {"accepted": False, "reason": "Analysis payload must be non-empty text", "state": state}
            s["rev_analysis_sent"] = True
            if s["exp_to_writer"]:
                s["phase"] = "writer_ready"
            else:
                s["phase"] = "send_writer_analyses"
            return {"accepted": True, "reason": "Revenue analysis sent to Writer", "state": s}
        return {"accepted": False, "reason": "Invalid RevenueAnalyst action", "state": state}
    
    if sender == "ExpenseAnalyst":
        if label == "expense_analysis" and rcvr == "RevenueAnalyst":
            if s["exp_to_rev"]:
                return {"accepted": False, "reason": "Already sent to RevenueAnalyst", "state": state}
            if s["expense"] is None:
                return {"accepted": False, "reason": "No expense data available", "state": state}
            s["exp_to_rev"] = True
            if all(s["path_sent_to"].values()):
                s["phase"] = "wait_audit_or_std"
            else:
                s["phase"] = "path_notify"
            return {"accepted": True, "reason": "Expense sent to RevenueAnalyst", "state": s}
        
        if label == "expense_analysis" and rcvr == "Writer":
            if s["exp_to_writer"]:
                return {"accepted": False, "reason": "Already sent to Writer", "state": state}
            if s["expense"] is None:
                return {"accepted": False, "reason": "No expense data available", "state": state}
            if not s["exp_to_rev"]:
                return {"accepted": False, "reason": "Must send to RevenueAnalyst first for combined analysis", "state": state}
            s["exp_to_writer"] = True
            if s["rev_analysis_sent"]:
                s["phase"] = "writer_ready"
            else:
                s["phase"] = "send_writer_analyses"
            return {"accepted": True, "reason": "Expense sent to Writer", "state": s}
        return {"accepted": False, "reason": "Invalid ExpenseAnalyst action", "state": state}
    
    if sender == "TaxSpecialist":
        if label == "audit_report" and rcvr == "TaxVerifier":
            if s["audit_rcvd"]:
                return {"accepted": False, "reason": "Audit already provided", "state": state}
            if s["rev_path"] is None or s["rev_path"] != "high":
                return {"accepted": False, "reason": "Not on high revenue path", "state": state}
            if not payload or not isinstance(payload, str):
                return {"accepted": False, "reason": "Audit report must be non-empty text", "state": state}
            s["audit_rcvd"] = True
            s["phase"] = "wait_approval"
            return {"accepted": True, "reason": "Audit report provided to TaxVerifier", "state": s}
        
        if label == "acknowledge_standard" and rcvr == "TaxVerifier":
            if s["std_ack"]:
                return {"accepted": False, "reason": "Already acknowledged", "state": state}
            if s["rev_path"] is None or s["rev_path"] != "standard":
                return {"accepted": False, "reason": "Not on standard revenue path", "state": state}
            s["std_ack"] = True
            s["phase"] = "wait_approval"
            return {"accepted": True, "reason": "Standard path acknowledged", "state": s}
        return {"accepted": False, "reason": "Invalid TaxSpecialist action", "state": state}
    
    if sender == "TaxVerifier":
        if label == "approval" and rcvr == "RevenueAnalyst":
            if s["approved"]:
                return {"accepted": False, "reason": "Already approved", "state": state}
            if s["rev_path"] is None:
                return {"accepted": False, "reason": "No revenue path determined", "state": state}
            if s["rev_path"] == "high" and not s["audit_rcvd"]:
                return {"accepted": False, "reason": "Audit report required for high revenue", "state": state}
            if s["rev_path"] == "standard" and not s["std_ack"]:
                return {"accepted": False, "reason": "Standard path acknowledgment required", "state": state}
            if not payload or not isinstance(payload, str):
                return {"accepted": False, "reason": "Approval must be non-empty text", "state": state}
            if not (payload.startswith("Approved") or payload.startswith("Verified")):
                return {"accepted": False, "reason": "Approval must start with 'Approved' or 'Verified'", "state": state}
            s["approved"] = True
            s["phase"] = "send_rev_analysis"
            return {"accepted": True, "reason": "Approval granted by TaxVerifier", "state": s}
        return {"accepted": False, "reason": "Invalid TaxVerifier action", "state": state}
    
    if sender == "Writer":
        if label == "quarterly_report" and rcvr == "Fetcher":
            if s["report_done"]:
                return {"accepted": False, "reason": "Report already delivered", "state": state}
            if not s["rev_analysis_sent"] or not s["exp_to_writer"]:
                return {"accepted": False, "reason": "Missing revenue and/or expense analysis", "state": state}
            if not s["path_sent_to"]["Writer"]:
                return {"accepted": False, "reason": "Need path notification from RevenueAnalyst", "state": state}
            if not payload or not isinstance(payload, str):
                return {"accepted": False, "reason": "Report must be non-empty text", "state": state}
            s["report_done"] = True
            s["phase"] = "completed"
            return {"accepted": True, "reason": "Quarterly report delivered to Fetcher", "state": s}
        return {"accepted": False, "reason": "Invalid Writer action", "state": state}
    
    return {"accepted": False, "reason": f"Unknown sender: {sender}", "state": state}

def is_terminal(state: Any) -> dict:
    s = state
    if s["phase"] != "completed":
        return {"complete": False, "outcome": "in_progress"}
    
    # Verify all required steps completed for the given path
    if not all([s["revenue"] is not None, s["expense"] is not None,
                s["exp_to_rev"], s["exp_to_writer"],
                s["rev_analysis_sent"], s["approved"], s["report_done"],
                s["path_sent_to"]["TaxVerifier"], s["path_sent_to"]["Writer"],
                s["path_sent_to"]["TaxSpecialist"]]):
        return {"complete": True, "outcome": "partial"}
    
    if s["rev_path"] == "high" and not s["audit_rcvd"]:
        return {"complete": True, "outcome": "partial"}
    
    if s["rev_path"] == "standard" and not s["std_ack"]:
        return {"complete": True, "outcome": "partial"}
    
    return {"complete": True, "outcome": "success"}

def action_request(state: Any, role: str) -> str:
    s = state
    
    if role == "Fetcher":
        if s["revenue"] is None:
            return "Send revenue_amount to RevenueAnalyst with the quarterly revenue total (must be a positive number)"
        if s["expense"] is None:
            return "Send expense_amount to ExpenseAnalyst with the quarterly expense total (must be non-negative)"
        return "You have provided both amounts. Await the completed quarterly report."
    
    if role == "RevenueAnalyst":
        pending_notify = [r for r in ["TaxVerifier", "Writer", "TaxSpecialist"] if not s["path_sent_to"][r]]
        if pending_notify:
            return f"Send path_notification to {', '.join(pending_notify)} indicating whether revenue is high or standard path based on fetched amount"
        
        if s["rev_path"] == "high" and not s["audit_rcvd"]:
            return "Send ask_audit to TaxSpecialist requesting the tax audit report for high revenue"
        
        if s["approved"] and not s["rev_analysis_sent"]:
            return "Send revenue_analysis to Writer with substantive revenue analysis including revenue and expense context"
        
        if not s["approved"] and s["exp_to_rev"]:
            return "Await TaxVerifier's explicit approval before sending your revenue analysis"
        
        return "Waiting for expense analysis from ExpenseAnalyst"
    
    if role == "ExpenseAnalyst":
        if not s["exp_to_rev"]:
            return "Send expense_analysis to RevenueAnalyst with the confirmed non-negative expense amount"
        if not s["exp_to_writer"]:
            return "Send expense_analysis to Writer with substantive expense analysis including amounts, trends, and report context"
        return "Both expense analyses sent. No further action needed."
    
    if role == "TaxSpecialist":
        if s["rev_path"] == "high" and not s["audit_rcvd"]:
            return "Send audit_report to TaxVerifier with the substantive tax audit report for high revenue"
        if s["rev_path"] == "standard" and not s["std_ack"]:
            return "Send acknowledge_standard to TaxVerifier confirming no high-revenue audit is needed"
        return "Awaiting indication of the revenue path from RevenueAnalyst"
    
    if role == "TaxVerifier":
        if s["approved"]:
            return "Approval already issued. No further action required."
        if s["rev_path"] is None:
            return "Await path notification from RevenueAnalyst"
        
        if s["rev_path"] == "high":
            if not s["audit_rcvd"]:
                return "Awaiting audit report from TaxSpecialist for high revenue path, then send approval to RevenueAnalyst starting with 'Approved' or 'Verified'"
        else:  # standard
            if not s["std_ack"]:
                return "Awaiting standard path acknowledgment from TaxSpecialist, then send approval to RevenueAnalyst starting with 'Approved' or 'Verified'"
        
        return "Send approval to RevenueAnalyst starting with 'Approved' or 'Verified' and include evidence summary"
    
    if role == "Writer":
        if s["report_done"]:
            return "Report already delivered to Fetcher"
        if not s["path_sent_to"]["Writer"]:
            return "Await path notification from RevenueAnalyst analyzing revenue versus threshold"
        
        if not s["rev_analysis_sent"] and not s["exp_to_writer"]:
            return "Await both substantive revenue analysis from RevenueAnalyst and expense analysis from ExpenseAnalyst"
        if not s["rev_analysis_sent"]:
            return "Await substantive revenue analysis from RevenueAnalyst (sent after TaxVerifier approval)"
        if not s["exp_to_writer"]:
            return "Await substantive expense analysis from ExpenseAnalyst"
        
        return "Send quarterly_report to Fetcher with the completed substantive quarterly report from both analyses and the branch context"
    
    return "No action available for this role"
