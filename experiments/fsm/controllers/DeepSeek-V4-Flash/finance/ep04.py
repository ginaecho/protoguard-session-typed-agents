# SUBMIT
import json
from typing import Any, Dict, List
from collections import defaultdict

def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "phase": "start",
        "revenue": None,
        "expense": None,
        "revenue_path": None,
        "revenue_analyst_sent_path": False,
        "revenue_analyst_sent_ask": False,
        "expense_analyst_sent_revenue_analyst": False,
        "expense_analyst_sent_writer": False,
        "tax_specialist_audit_sent": False,
        "tax_verifier_approved": False,
        "revenue_analysis_sent": False,
        "writer_sent_report": False,
        "pending_actions": defaultdict(list)
    }

def eligible_roles(state: Dict[str, Any]) -> List[str]:
    phase = state["phase"]
    
    if phase == "start":
        return ["Fetcher"]
    
    eligible = []
    
    # Fetcher can send to both analysts
    if phase in ["data_fetch_start", "data_fetch"]:
        if state["revenue"] is None:
            eligible.append("Fetcher")
        if state["expense"] is None:
            eligible.append("Fetcher")
    
    # Once Fetcher has sent one piece, the other is still eligible
    if (state["revenue"] is None or state["expense"] is None) and phase == "start":
        eligible.append("Fetcher")
    
    # ExpenseAnalyst sends to RevenueAnalyst
    if (state["revenue"] is not None and state["expense"] is not None 
        and not state["expense_analyst_sent_revenue_analyst"]):
        eligible.append("ExpenseAnalyst")
    
    # RevenueAnalyst sends path after receiving both
    if (state["revenue"] is not None and state["expense"] is not None 
        and not state["revenue_analyst_sent_path"]):
        eligible.append("RevenueAnalyst")
    
    # After path sent, determine next steps
    if state["expense_analyst_sent_revenue_analyst"] and state["revenue_analyst_sent_path"]:
        # ExpenseAnalyst sends to Writer
        if not state["expense_analyst_sent_writer"]:
            eligible.append("ExpenseAnalyst")
        
        if state["revenue_path"] == "high":
            # Need audit
            if not state["tax_specialist_audit_sent"]:
                if state["revenue_analyst_sent_ask"]:
                    eligible.append("TaxSpecialist")
                else:
                    # RevenueAnalyst needs to ask
                    eligible.append("RevenueAnalyst")
            
            # After audit, TaxVerifier approves
            if state["tax_specialist_audit_sent"] and not state["tax_verifier_approved"]:
                eligible.append("TaxVerifier")
        
        elif state["revenue_path"] == "standard":
            # TaxVerifier can approve directly
            if not state["tax_verifier_approved"]:
                eligible.append("TaxVerifier")
        
        # RevenueAnalyst sends analysis after approval
        if state["tax_verifier_approved"] and not state["revenue_analysis_sent"]:
            eligible.append("RevenueAnalyst")
        
        # Writer sends report after both analyses
        if state["revenue_analysis_sent"] and state["expense_analyst_sent_writer"] and not state["writer_sent_report"]:
            eligible.append("Writer")
    
    return list(set(eligible))

def evaluate(state: Dict[str, Any], message: Dict[str, str]) -> Dict[str, Any]:
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = message.get("payload", "")
    
    s = dict(state)
    
    # Fetcher sends revenue/expense
    if sender == "Fetcher":
        if label == "revenue" and receiver == "RevenueAnalyst":
            try:
                rev = float(payload)
                if rev <= 0:
                    return {"accepted": False, "reason": "Revenue must be positive", "state": s}
                s["revenue"] = rev
                if s["expense"] is None:
                    s["phase"] = "data_fetch"
                return {"accepted": True, "reason": "Revenue received", "state": s}
            except ValueError:
                return {"accepted": False, "reason": "Invalid revenue value", "state": s}
        
        elif label == "expense" and receiver == "ExpenseAnalyst":
            try:
                exp = float(payload)
                if exp < 0:
                    return {"accepted": False, "reason": "Expense must be nonnegative", "state": s}
                s["expense"] = exp
                if s["revenue"] is None:
                    s["phase"] = "data_fetch"
                return {"accepted": True, "reason": "Expense received", "state": s}
            except ValueError:
                return {"accepted": False, "reason": "Invalid expense value", "state": s}
        
        else:
            return {"accepted": False, "reason": f"Fetcher must send revenue to RevenueAnalyst or expense to ExpenseAnalyst", "state": s}
    
    # ExpenseAnalyst actions
    if sender == "ExpenseAnalyst":
        if label == "expense_amount" and receiver == "RevenueAnalyst":
            if state["expense"] is None:
                return {"accepted": False, "reason": "No expense data yet", "state": s}
            if state["expense_analyst_sent_revenue_analyst"]:
                return {"accepted": False, "reason": "Expense already forwarded", "state": s}
            s["expense_analyst_sent_revenue_analyst"] = True
            return {"accepted": True, "reason": "Expense forwarded to RevenueAnalyst", "state": s}
        
        elif label == "expense_analysis" and receiver == "Writer":
            if not state["revenue"] or not state["expense"]:
                return {"accepted": False, "reason": "Need revenue and expense data first", "state": s}
            if state["expense_analyst_sent_writer"]:
                return {"accepted": False, "reason": "Expense analysis already sent", "state": s}
            s["expense_analyst_sent_writer"] = True
            return {"accepted": True, "reason": "Expense analysis sent to Writer", "state": s}
        
        return {"accepted": False, "reason": f"Unexpected ExpenseAnalyst message: {label} to {receiver}", "state": s}
    
    # RevenueAnalyst actions
    if sender == "RevenueAnalyst":
        if label in ["high_path", "standard_path"] and receiver in ["TaxVerifier", "Writer", "TaxSpecialist"]:
            if state["revenue"] is None or state["expense"] is None:
                return {"accepted": False, "reason": "Need revenue and expense data", "state": s}
            # Determine path from label
            if label == "high_path":
                s["revenue_path"] = "high"
            else:
                s["revenue_path"] = "standard"
            s["revenue_analyst_sent_path"] = True
            
            # For high revenue, also send request to TaxSpecialist
            if label == "high_path" and receiver == "TaxSpecialist":
                s["revenue_analyst_sent_ask"] = True
            
            return {"accepted": True, "reason": f"Path notification sent to {receiver}", "state": s}
        
        elif label == "request_audit" and receiver == "TaxSpecialist":
            if state["revenue_path"] != "high":
                return {"accepted": False, "reason": "No audit needed for standard revenue", "state": s}
            if not state["revenue_analyst_sent_path"]:
                return {"accepted": False, "reason": "Must send path first", "state": s}
            if state["revenue_analyst_sent_ask"]:
                return {"accepted": False, "reason": "Already requested audit", "state": s}
            s["revenue_analyst_sent_ask"] = True
            return {"accepted": True, "reason": "Audit requested", "state": s}
        
        elif label == "revenue_analysis" and receiver == "Writer":
            if not state["tax_verifier_approved"]:
                return {"accepted": False, "reason": "Revenue analysis only after TaxVerifier approval", "state": s}
            if state["revenue_analysis_sent"]:
                return {"accepted": False, "reason": "Revenue analysis already sent", "state": s}
            s["revenue_analysis_sent"] = True
            return {"accepted": True, "reason": "Revenue analysis sent to Writer", "state": s}
        
        return {"accepted": False, "reason": f"Unexpected RevenueAnalyst message: {label} to {receiver}", "state": s}
    
    # TaxSpecialist actions
    if sender == "TaxSpecialist":
        if label == "audit_report" and receiver == "TaxVerifier":
            if state["revenue_path"] != "high":
                return {"accepted": False, "reason": "No audit needed for standard revenue", "state": s}
            if not state["revenue_analyst_sent_ask"]:
                return {"accepted": False, "reason": "RevenueAnalyst has not requested audit", "state": s}
            if state["tax_specialist_audit_sent"]:
                return {"accepted": False, "reason": "Audit already sent", "state": s}
            s["tax_specialist_audit_sent"] = True
            return {"accepted": True, "reason": "Audit report sent", "state": s}
        
        elif label == "acknowledge" and receiver == "TaxVerifier":
            if state["revenue_path"] != "standard":
                return {"accepted": False, "reason": "Only for standard revenue", "state": s}
            if state["tax_specialist_audit_sent"]:
                return {"accepted": False, "reason": "Already acknowledged", "state": s}
            s["tax_specialist_audit_sent"] = True  # Use same flag for acknowledgment
            return {"accepted": True, "reason": "Standard path acknowledged", "state": s}
        
        return {"accepted": False, "reason": f"Unexpected TaxSpecialist message: {label} to {receiver}", "state": s}
    
    # TaxVerifier actions
    if sender == "TaxVerifier":
        if receiver == "RevenueAnalyst" and label in ["Approved", "Verified"]:
            if not state["revenue_analyst_sent_path"]:
                return {"accepted": False, "reason": "Need revenue path first", "state": s}
            if state["revenue_path"] == "high" and not state["tax_specialist_audit_sent"]:
                return {"accepted": False, "reason": "High revenue requires TaxSpecialist audit before approval", "state": s}
            if state["tax_verifier_approved"]:
                return {"accepted": False, "reason": "Already approved", "state": s}
            s["tax_verifier_approved"] = True
            return {"accepted": True, "reason": "Revenue approved", "state": s}
        
        return {"accepted": False, "reason": f"TaxVerifier must send Approved/Verified to RevenueAnalyst", "state": s}
    
    # Writer actions
    if sender == "Writer":
        if label == "quarterly_report" and receiver == "Fetcher":
            if not state["revenue_analysis_sent"]:
                return {"accepted": False, "reason": "Revenue analysis not received", "state": s}
            if not state["expense_analyst_sent_writer"]:
                return {"accepted": False, "reason": "Expense analysis not received", "state": s}
            if state["writer_sent_report"]:
                return {"accepted": False, "reason": "Report already sent", "state": s}
            s["writer_sent_report"] = True
            return {"accepted": True, "reason": "Quarterly report delivered to Fetcher", "state": s}
        
        return {"accepted": False, "reason": f"Writer must send quarterly_report to Fetcher", "state": s}
    
    return {"accepted": False, "reason": f"Unknown sender: {sender}", "state": s}

def is_terminal(state: Dict[str, Any]) -> Dict[str, bool]:
    if state["writer_sent_report"]:
        return {"complete": True, "outcome": "Quarterly report completed"}
    return {"complete": False, "outcome": "In progress"}

def action_request(state: Dict[str, Any], role: str) -> str:
    phase = state["phase"]
    
    if role == "Fetcher":
        next_actions = []
        if state["revenue"] is None:
            next_actions.append("Send the quarterly revenue amount to RevenueAnalyst with label 'revenue'")
        if state["expense"] is None:
            next_actions.append("Send the quarterly expense amount to ExpenseAnalyst with label 'expense'")
        if next_actions:
            return ". ".join(next_actions)
        return "Wait for the completed quarterly report from Writer"
    
    if role == "ExpenseAnalyst":
        if not state["expense_analyst_sent_revenue_analyst"] and state["expense"] is not None:
            return "Forward the analyzed expense amount to RevenueAnalyst with label 'expense_amount'"
        if not state["expense_analyst_sent_writer"] and state["revenue_path"] is not None:
            return "Send substantive expense analysis to Writer with label 'expense_analysis'"
        return "All tasks complete"
    
    if role == "RevenueAnalyst":
        if state["revenue"] is None or state["expense"] is None:
            return "Wait for revenue from Fetcher and expense from ExpenseAnalyst"
        
        if not state["revenue_analyst_sent_path"]:
            if state["revenue"] is not None and state["expense"] is not None:
                path = "high_path" if state["revenue"] > 50000 else "standard_path"
                return f"Send '{path}' notification to TaxVerifier, Writer, and TaxSpecialist"
        
        if state["revenue_path"] == "high" and not state["revenue_analyst_sent_ask"]:
            return "Send 'request_audit' to TaxSpecialist for high revenue audit"
        
        if state["tax_verifier_approved"] and not state["revenue_analysis_sent"]:
            return "Send 'revenue_analysis' to Writer with substantive revenue and expense context"
        
        return "Wait for TaxVerifier approval"
    
    if role == "TaxSpecialist":
        if state["revenue_path"] == "high":
            if not state["tax_specialist_audit_sent"]:
                if state["revenue_analyst_sent_ask"]:
                    return "Send 'audit_report' to TaxVerifier with your substantive audit analysis"
                return "Wait for RevenueAnalyst to request audit"
            return "Audit completed, waiting for further instructions"
        if state["revenue_path"] == "standard":
            if not state["tax_specialist_audit_sent"]:
                return "Send 'acknowledge' to TaxVerifier confirming standard path"
            return "Acknowledgment sent"
        return "Wait for revenue path determination"
    
    if role == "TaxVerifier":
        if state["revenue_path"] == "high":
            if not state["tax_specialist_audit_sent"]:
                return "Wait for TaxSpecialist's audit report"
            if not state["tax_verifier_approved"]:
                return "Send 'Approved' to RevenueAnalyst after reviewing the audit evidence"
            return "Approval already given"
        if state["revenue_path"] == "standard":
            if not state["tax_verifier_approved"]:
                return "Send 'Verified' to RevenueAnalyst confirming standard path approval"
            return "Approval already given"
        return "Wait for revenue path from RevenueAnalyst"
    
    if role == "Writer":
        if state["revenue_path"] is None:
            return "Wait for path notification from RevenueAnalyst"
        if not state["revenue_analysis_sent"] or not state["expense_analyst_sent_writer"]:
            return "Wait for substantive revenue analysis from RevenueAnalyst and expense analysis from ExpenseAnalyst"
        if not state["writer_sent_report"]:
            return "Send 'quarterly_report' to Fetcher with the complete quarterly report"
        return "Report already delivered"
    
    return "Wait"
