# SUBMIT
import json
from copy import deepcopy

def initial_state(config):
    return {
        "rev_fetched": False,
        "exp_fetched": False,
        "rev_amt": None,
        "exp_amt": None,
        "exp_to_ra": False,
        "exp_to_w": False,
        "path_set": False,
        "path": None,
        "tv_notified": False,
        "w_notified": False,
        "ts_notified": False,
        "all_notified": False,
        "audit_received": False,
        "ts_done": False,
        "approval_given": False,
        "rev_analysis_done": False,
        "report_done": False
    }

def eligible_roles(s):
    eligible = []
    if not s["rev_fetched"] or not s["exp_fetched"]:
        eligible.append("Fetcher")
    if s["exp_fetched"] and (not s["exp_to_ra"] or not s["exp_to_w"]):
        eligible.append("ExpenseAnalyst")
    if s["rev_fetched"] and s["exp_to_ra"] and not s["all_notified"]:
        eligible.append("RevenueAnalyst")
    if s["all_notified"]:
        if s["path"] == "high" and not s["ts_done"]:
            eligible.append("TaxSpecialist")
        elif s["path"] == "standard" and not s["ts_done"]:
            eligible.append("TaxSpecialist")
    if s["ts_done"] and not s["approval_given"]:
        eligible.append("TaxVerifier")
    if s["approval_given"] and not s["rev_analysis_done"]:
        eligible.append("RevenueAnalyst")
    if s["rev_analysis_done"] and s["exp_to_w"] and not s["report_done"]:
        eligible.append("Writer")
    return list(dict.fromkeys(eligible))

def evaluate(s, msg):
    sender = msg["sender"]
    rcvr = msg["receiver"]
    lbl = msg["label"]
    payload = msg.get("payload", "")
    valid_roles = {"Fetcher", "RevenueAnalyst", "ExpenseAnalyst", "Writer", "TaxVerifier", "TaxSpecialist"}
    if sender not in valid_roles:
        return {"accepted": False, "reason": f"Unknown sender: {sender}", "state": s}
    if rcvr not in valid_roles:
        return {"accepted": False, "reason": f"Unknown receiver: {rcvr}", "state": s}
    if sender not in eligible_roles(s):
        return {"accepted": False, "reason": f"{sender} not eligible to send now", "state": s}
    ns = deepcopy(s)
    if sender == "Fetcher":
        if rcvr == "RevenueAnalyst" and lbl == "revenue_amount" and not ns["rev_fetched"]:
            try:
                amt = float(payload)
                if amt <= 0:
                    return {"accepted": False, "reason": "Revenue must be positive", "state": s}
                ns["rev_fetched"] = True
                ns["rev_amt"] = amt
                return {"accepted": True, "reason": "Revenue received", "state": ns}
            except (ValueError, TypeError):
                return {"accepted": False, "reason": "Revenue must be a positive number", "state": s}
        if rcvr == "ExpenseAnalyst" and lbl == "expense_amount" and not ns["exp_fetched"]:
            try:
                amt = float(payload)
                if amt < 0:
                    return {"accepted": False, "reason": "Expense must be nonnegative", "state": s}
                ns["exp_fetched"] = True
                ns["exp_amt"] = amt
                return {"accepted": True, "reason": "Expense received", "state": ns}
            except (ValueError, TypeError):
                return {"accepted": False, "reason": "Expense must be a number", "state": s}
        return {"accepted": False, "reason": "Fetcher cannot send this message now", "state": s}
    if sender == "ExpenseAnalyst":
        if rcvr == "RevenueAnalyst" and lbl == "analyzed_expense" and not ns["exp_to_ra"]:
            if not ns["exp_fetched"]:
                return {"accepted": False, "reason": "Expense not yet fetched", "state": s}
            ns["exp_to_ra"] = True
            return {"accepted": True, "reason": "Analyzed expense sent to RevenueAnalyst", "state": ns}
        if rcvr == "Writer" and lbl == "expense_analysis" and not ns["exp_to_w"]:
            if not ns["exp_fetched"]:
                return {"accepted": False, "reason": "Expense not yet fetched", "state": s}
            ns["exp_to_w"] = True
            return {"accepted": True, "reason": "Expense analysis sent to Writer", "state": ns}
        return {"accepted": False, "reason": "ExpenseAnalyst cannot send this message now", "state": s}
    if sender == "RevenueAnalyst":
        if lbl == "revenue_path" and not ns["all_notified"]:
            if not ns["rev_fetched"] or not ns["exp_to_ra"]:
                return {"accepted": False, "reason": "Need both revenue and analyzed expense", "state": s}
            expected_path = "high" if ns["rev_amt"] is not None and ns["rev_amt"] > 50000 else "standard"
            if payload not in ("high", "standard"):
                return {"accepted": False, "reason": "Path must be 'high' or 'standard'", "state": s}
            if payload != expected_path:
                return {"accepted": False, "reason": f"Path must be '{expected_path}' based on revenue amount", "state": s}
            if not ns["path_set"]:
                ns["path"] = payload
                ns["path_set"] = True
            if rcvr == "TaxVerifier" and not ns["tv_notified"]:
                ns["tv_notified"] = True
            elif rcvr == "Writer" and not ns["w_notified"]:
                ns["w_notified"] = True
            elif rcvr == "TaxSpecialist" and not ns["ts_notified"]:
                ns["ts_notified"] = True
            else:
                return {"accepted": False, "reason": f"{rcvr} already notified of path", "state": s}
            if ns["tv_notified"] and ns["w_notified"] and ns["ts_notified"]:
                ns["all_notified"] = True
            return {"accepted": True, "reason": f"Path '{payload}' sent to {rcvr}", "state": ns}
        if lbl == "revenue_analysis" and rcvr == "Writer" and ns["approval_given"] and not ns["rev_analysis_done"]:
            ns["rev_analysis_done"] = True
            return {"accepted": True, "reason": "Revenue analysis sent to Writer", "state": ns}
        return {"accepted": False, "reason": "RevenueAnalyst cannot send this message now", "state": s}
    if sender == "TaxSpecialist":
        if rcvr == "TaxVerifier" and not ns["ts_done"]:
            if ns["path"] == "high":
                if lbl != "audit_report":
                    return {"accepted": False, "reason": "High revenue requires audit_report label", "state": s}
                ns["audit_received"] = True
                ns["ts_done"] = True
                return {"accepted": True, "reason": "Audit report accepted", "state": ns}
            elif ns["path"] == "standard":
                if lbl != "no_audit_needed":
                    return {"accepted": False, "reason": "Standard path requires no_audit_needed label", "state": s}
                ns["ts_done"] = True
                return {"accepted": True, "reason": "Standard path acknowledged", "state": ns}
        return {"accepted": False, "reason": "TaxSpecialist cannot send this message now", "state": s}
    if sender == "TaxVerifier":
        if rcvr == "RevenueAnalyst" and not ns["approval_given"] and ns["ts_done"]:
            if lbl not in ("approval", "verified"):
                return {"accepted": False, "reason": "Label must be 'approval' or 'verified'", "state": s}
            payload_str = str(payload)
            if not (payload_str.startswith("Approved") or payload_str.startswith("Verified")):
                return {"accepted": False, "reason": "Payload must start with 'Approved' or 'Verified'", "state": s}
            ns["approval_given"] = True
            return {"accepted": True, "reason": "Approval accepted", "state": ns}
        return {"accepted": False, "reason": "TaxVerifier cannot send this message now", "state": s}
    if sender == "Writer":
        if rcvr == "Fetcher" and lbl == "quarterly_report" and ns["rev_analysis_done"] and ns["exp_to_w"] and not ns["report_done"]:
            ns["report_done"] = True
            return {"accepted": True, "reason": "Quarterly report delivered", "state": ns}
        return {"accepted": False, "reason": "Writer cannot send this message now", "state": s}
    return {"accepted": False, "reason": "Unknown message pattern", "state": s}

def is_terminal(s):
    if s["report_done"]:
        return {"complete": True, "outcome": "Quarterly report successfully delivered"}
    if not eligible_roles(s):
        return {"complete": True, "outcome": "Deadlock - no role can proceed"}
    return {"complete": False, "outcome": "In progress"}

def action_request(s, role):
    if role == "Fetcher":
        if not s["rev_fetched"]:
            return "Send 'revenue_amount' to RevenueAnalyst with the positive quarterly revenue total"
        if not s["exp_fetched"]:
            return "Send 'expense_amount' to ExpenseAnalyst with the nonnegative expense total"
        return "Wait for the quarterly report from Writer"
    if role == "ExpenseAnalyst":
        if not s["exp_to_ra"]:
            return "Send 'analyzed_expense' to RevenueAnalyst with the numeric analyzed expense amount"
        if not s["exp_to_w"]:
            return "Send 'expense_analysis' to Writer with the substantive expense analysis including amount, trends, and context"
        return "Your work is complete"
    if role == "RevenueAnalyst":
        if not s["rev_fetched"] or not s["exp_to_ra"]:
            return "Wait for revenue from Fetcher and analyzed expense from ExpenseAnalyst"
        if not s["all_notified"]:
            recipients = []
            if not s["tv_notified"]:
                recipients.append("TaxVerifier")
            if not s["w_notified"]:
                recipients.append("Writer")
            if not s["ts_notified"]:
                recipients.append("TaxSpecialist")
            path = "high" if s["rev_amt"] and s["rev_amt"] > 50000 else "standard"
            return f"Send 'revenue_path' with '{path}' to {', '.join(recipients)} identifying which path applies"
        if s["approval_given"] and not s["rev_analysis_done"]:
            return "Send 'revenue_analysis' to Writer with the substantive revenue analysis including revenue and expense context"
        return "Wait for TaxVerifier's approval before sending the final analysis to Writer"
    if role == "TaxSpecialist":
        if s["path"] == "high" and not s["ts_done"]:
            return "Send 'audit_report' to TaxVerifier with the substantive audit findings for the high revenue"
        if s["path"] == "standard" and not s["ts_done"]:
            return "Send 'no_audit_needed' to TaxVerifier acknowledging the standard revenue path"
        return "Your work is complete"
    if role == "TaxVerifier":
        if s["path"] == "high" and not s["audit_received"]:
            return "Wait for TaxSpecialist's audit report before approving"
        if s["path"] == "standard" and not s["ts_done"]:
            return "Wait for TaxSpecialist's acknowledgment before approving"
        if not s["approval_given"]:
            return "Send 'approval' or 'verified' to RevenueAnalyst with payload starting with 'Approved' or 'Verified'"
        return "Your work is complete"
    if role == "Writer":
        if not s["rev_analysis_done"]:
            return "Wait for RevenueAnalyst's substantive revenue analysis (approved by TaxVerifier)"
        if not s["exp_to_w"]:
            return "Wait for ExpenseAnalyst's substantive expense analysis"
        if not s["report_done"]:
            return "Send 'quarterly_report' to Fetcher with the composed quarterly report from both analyses and branch context"
        return "Your work is complete"
    return "Wait"
