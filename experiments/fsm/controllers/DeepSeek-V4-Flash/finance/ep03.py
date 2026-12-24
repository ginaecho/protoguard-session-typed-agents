# SUBMIT
"""
Quarterly Finance Report Coordination Controller
"""
import json
from copy import deepcopy
from typing import Dict, List

def initial_state(config: dict) -> dict:
    return {
        "phase": "fetch",
        "revenue_value": None,
        "expense_value": None,
        "fetcher_sent_revenue": False,
        "fetcher_sent_expense": False,
        "expense_analyzed": False,
        "expense_analysis_to_writer": False,
        "path_announced_to_writer": False,
        "path_announced_to_taxverifier": False,
        "path_announced_to_taxspecialist": False,
        "revenue_path": None,
        "taxspecialist_audit_done": False,
        "taxverifier_approved": False,
        "revenue_analysis_delivered": False,
        "report_delivered": False
    }

def eligible_roles(state: dict) -> List[str]:
    e = []
    if state["phase"] == "fetch":
        if not state["fetcher_sent_revenue"] or not state["fetcher_sent_expense"]:
            e.append("Fetcher")
    if state["phase"] == "expense_analysis" and state["fetcher_sent_expense"] and not state["expense_analyzed"]:
        e.append("ExpenseAnalyst")
    if state["phase"] == "path_determination" and state["fetcher_sent_revenue"] and state["expense_analyzed"] and not state["path_announced_to_writer"]:
        e.append("RevenueAnalyst")
    if state["phase"] in ("specialist_work", "verification") and state["path_announced_to_writer"]:
        if not state["path_announced_to_taxverifier"]:
            e.append("RevenueAnalyst")
        if not state["path_announced_to_taxspecialist"]:
            e.append("RevenueAnalyst")
    if state["phase"] == "specialist_work" and state["revenue_path"] == "high" and not state["taxspecialist_audit_done"]:
        e.append("TaxSpecialist")
    if state["phase"] == "verification" and state["path_announced_to_taxverifier"] and not state["taxverifier_approved"]:
        if state["revenue_path"] == "standard":
            e.append("TaxVerifier")
        elif state["revenue_path"] == "high" and state["taxspecialist_audit_done"]:
            e.append("TaxVerifier")
    if state["phase"] == "analysis_delivery" and state["taxverifier_approved"] and not state["revenue_analysis_delivered"]:
        e.append("RevenueAnalyst")
    if state["expense_analyzed"] and not state["expense_analysis_to_writer"]:
        if state["phase"] in ("analysis_delivery", "writer_prep", "expense_analysis"):
            e.append("ExpenseAnalyst")
    if state["phase"] == "writer_prep" and state["revenue_analysis_delivered"] and state["expense_analysis_to_writer"] and not state["report_delivered"]:
        e.append("Writer")
    return e

def evaluate(state: dict, message: dict) -> dict:
    new = deepcopy(state)
    s = message.get("sender")
    r = message.get("receiver")
    lbl = message.get("label")
    pl = message.get("payload", "")

    if s == "Fetcher" and r == "RevenueAnalyst" and lbl == "revenue_amount":
        if state["phase"] != "fetch" or state["fetcher_sent_revenue"]:
            return {"accepted": False, "reason": "Revenue already sent or wrong phase", "state": state}
        try:
            v = float(pl.strip())
        except (ValueError, TypeError):
            return {"accepted": False, "reason": "Revenue must be a valid positive number", "state": state}
        if v <= 0:
            return {"accepted": False, "reason": "Revenue must be positive", "state": state}
        new["fetcher_sent_revenue"] = True
        new["revenue_value"] = v
        if new["fetcher_sent_expense"]:
            new["phase"] = "expense_analysis"
        return {"accepted": True, "reason": "Revenue received", "state": new}

    if s == "Fetcher" and r == "ExpenseAnalyst" and lbl == "expense_amount":
        if state["phase"] != "fetch" or state["fetcher_sent_expense"]:
            return {"accepted": False, "reason": "Expense already sent or wrong phase", "state": state}
        try:
            v = float(pl.strip())
        except (ValueError, TypeError):
            return {"accepted": False, "reason": "Expense must be a valid nonnegative number", "state": state}
        if v < 0:
            return {"accepted": False, "reason": "Expense must be nonnegative", "state": state}
        new["fetcher_sent_expense"] = True
        new["expense_value"] = v
        if new["fetcher_sent_revenue"]:
            new["phase"] = "expense_analysis"
        return {"accepted": True, "reason": "Expense received", "state": new}

    if s == "ExpenseAnalyst" and r == "RevenueAnalyst" and lbl == "analyzed_expense":
        if state["phase"] != "expense_analysis" or state["expense_analyzed"]:
            return {"accepted": False, "reason": "Expense already analyzed or wrong phase", "state": state}
        if not pl.strip():
            return {"accepted": False, "reason": "Analysis cannot be empty", "state": state}
        new["expense_analyzed"] = True
        new["phase"] = "path_determination"
        return {"accepted": True, "reason": "Analyzed expense received", "state": new}

    if s == "RevenueAnalyst" and r == "Writer" and lbl == "revenue_path":
        if state["phase"] != "path_determination" or state["path_announced_to_writer"]:
            return {"accepted": False, "reason": "Path already announced or wrong phase", "state": state}
        rev = state["revenue_value"]
        if rev is None:
            return {"accepted": False, "reason": "No revenue available", "state": state}
        txt = pl.strip().lower()
        if rev > 50000 and ("high" in txt or "above" in txt or "exceed" in txt):
            new["revenue_path"] = "high"
        elif rev <= 50000 and ("standard" in txt or "below" in txt or "not exceed" in txt):
            new["revenue_path"] = "standard"
        else:
            return {"accepted": False, "reason": "Path announcement inconsistent with revenue", "state": state}
        new["path_announced_to_writer"] = True
        new["phase"] = "specialist_work" if new["revenue_path"] == "high" else "verification"
        return {"accepted": True, "reason": "Path announced to Writer", "state": new}

    if s == "RevenueAnalyst" and r == "TaxVerifier" and lbl == "revenue_path":
        if state["phase"] not in ("specialist_work", "verification") or not state["path_announced_to_writer"] or state["path_announced_to_taxverifier"]:
            return {"accepted": False, "reason": "Cannot notify TaxVerifier now", "state": state}
        new["path_announced_to_taxverifier"] = True
        return {"accepted": True, "reason": "TaxVerifier notified of path", "state": new}

    if s == "RevenueAnalyst" and r == "TaxSpecialist" and lbl == "revenue_path":
        if state["phase"] not in ("specialist_work", "verification") or not state["path_announced_to_writer"] or state["path_announced_to_taxspecialist"]:
            return {"accepted": False, "reason": "Cannot notify TaxSpecialist now", "state": state}
        new["path_announced_to_taxspecialist"] = True
        return {"accepted": True, "reason": "TaxSpecialist notified of path", "state": new}

    if s == "TaxSpecialist" and r == "TaxVerifier" and lbl in ("audit_report", "no_audit_needed"):
        if lbl == "audit_report":
            if state["phase"] != "specialist_work" or state["revenue_path"] != "high" or state["taxspecialist_audit_done"]:
                return {"accepted": False, "reason": "No audit required or already done", "state": state}
            if not pl.strip():
                return {"accepted": False, "reason": "Audit report cannot be empty", "state": state}
            new["taxspecialist_audit_done"] = True
            new["phase"] = "verification"
            return {"accepted": True, "reason": "Audit report received", "state": new}
        else:  # no_audit_needed
            if state["phase"] not in ("specialist_work", "verification") or state["revenue_path"] != "standard" or state["taxspecialist_audit_done"]:
                return {"accepted": False, "reason": "No need for this message now", "state": state}
            if not pl.strip():
                return {"accepted": False, "reason": "Message cannot be empty", "state": state}
            new["taxspecialist_audit_done"] = True
            if state["phase"] == "specialist_work":
                new["phase"] = "verification"
            return {"accepted": True, "reason": "Standard path acknowledged", "state": new}

    if s == "TaxVerifier" and r == "RevenueAnalyst" and lbl == "approval":
        if state["phase"] != "verification" or state["taxverifier_approved"]:
            return {"accepted": False, "reason": "Already approved or wrong phase", "state": state}
        if not state["path_announced_to_taxverifier"]:
            return {"accepted": False, "reason": "Path not yet received", "state": state}
        if state["revenue_path"] == "high" and not state["taxspecialist_audit_done"]:
            return {"accepted": False, "reason": "Waiting for audit report", "state": state}
        if state["revenue_path"] == "standard" and not state["taxspecialist_audit_done"]:
            return {"accepted": False, "reason": "Waiting for standard path acknowledgment", "state": state}
        txt = pl.strip()
        if not (txt.startswith("Approved") or txt.startswith("Verified")):
            return {"accepted": False, "reason": "Must start with 'Approved' or 'Verified'", "state": state}
        new["taxverifier_approved"] = True
        new["phase"] = "analysis_delivery"
        return {"accepted": True, "reason": "Approval received", "state": new}

    if s == "RevenueAnalyst" and r == "Writer" and lbl == "revenue_analysis":
        if state["phase"] != "analysis_delivery" or state["revenue_analysis_delivered"] or not state["taxverifier_approved"]:
            return {"accepted": False, "reason": "Cannot deliver analysis now", "state": state}
        if not pl.strip():
            return {"accepted": False, "reason": "Analysis cannot be empty", "state": state}
        new["revenue_analysis_delivered"] = True
        if new["expense_analysis_to_writer"]:
            new["phase"] = "writer_prep"
        return {"accepted": True, "reason": "Revenue analysis delivered", "state": new}

    if s == "ExpenseAnalyst" and r == "Writer" and lbl == "expense_analysis":
        if not state["expense_analyzed"] or state["expense_analysis_to_writer"]:
            return {"accepted": False, "reason": "Cannot deliver expense analysis now", "state": state}
        if not pl.strip():
            return {"accepted": False, "reason": "Analysis cannot be empty", "state": state}
        new["expense_analysis_to_writer"] = True
        if new["revenue_analysis_delivered"]:
            new["phase"] = "writer_prep"
        elif new["phase"] == "expense_analysis":
            new["phase"] = "analysis_delivery"
        return {"accepted": True, "reason": "Expense analysis delivered", "state": new}

    if s == "Writer" and r == "Fetcher" and lbl == "quarterly_report":
        if state["phase"] != "writer_prep" or state["report_delivered"]:
            return {"accepted": False, "reason": "Cannot deliver report now", "state": state}
        if not state["revenue_analysis_delivered"] or not state["expense_analysis_to_writer"]:
            return {"accepted": False, "reason": "Need both analyses first", "state": state}
        if not pl.strip():
            return {"accepted": False, "reason": "Report cannot be empty", "state": state}
        new["report_delivered"] = True
        new["phase"] = "complete"
        return {"accepted": True, "reason": "Quarterly report delivered", "state": new}

    return {"accepted": False, "reason": f"Unexpected message: {s}->{r}:{lbl}", "state": state}

def is_terminal(state: dict) -> dict:
    if state["phase"] == "complete" and state["report_delivered"]:
        return {"complete": True, "outcome": "Report completed successfully"}
    return {"complete": False, "outcome": "Workflow in progress"}

def action_request(state: dict, role: str) -> str:
    if role == "Fetcher":
        if not state["fetcher_sent_revenue"]:
            return "Send quarterly revenue total to RevenueAnalyst via label 'revenue_amount' with the numeric value."
        if not state["fetcher_sent_expense"]:
            return "Send quarterly expense total to ExpenseAnalyst via label 'expense_amount' with the numeric value."
        return "Wait for the completed quarterly report from Writer."

    if role == "RevenueAnalyst":
        if not state["path_announced_to_writer"]:
            rev = state.get("revenue_value")
            if rev is None:
                return "Wait for revenue from Fetcher."
            if rev > 50000:
                return "Revenue exceeds $50k. Announce high-revenue path to Writer (label 'revenue_path'), then notify TaxVerifier and TaxSpecialist (label 'revenue_path' each)."
            else:
                return "Revenue is $50k or below. Announce standard path to Writer (label 'revenue_path'), then notify TaxVerifier and TaxSpecialist (label 'revenue_path' each)."
        if not state["path_announced_to_taxverifier"] and state["phase"] in ("specialist_work", "verification"):
            return "Notify TaxVerifier of the revenue path using label 'revenue_path'."
        if not state["path_announced_to_taxspecialist"] and state["phase"] in ("specialist_work", "verification"):
            return "Notify TaxSpecialist of the revenue path using label 'revenue_path'."
        if state["phase"] == "analysis_delivery" and state["taxverifier_approved"] and not state["revenue_analysis_delivered"]:
            return "Send the substantive revenue analysis to Writer via label 'revenue_analysis' including revenue and expense context."
        return "Wait."

    if role == "ExpenseAnalyst":
        if not state["expense_analyzed"] and state["fetcher_sent_expense"]:
            return "Send analyzed expense amount to RevenueAnalyst via label 'analyzed_expense'."
        if not state["expense_analysis_to_writer"] and state["expense_analyzed"]:
            return "Send substantive expense analysis to Writer via label 'expense_analysis' with trends and context."
        return "Wait."

    if role == "TaxSpecialist":
        if state["revenue_path"] == "high" and not state["taxspecialist_audit_done"]:
            return "Perform tax audit and send the audit report to TaxVerifier via label 'audit_report'."
        if state["revenue_path"] == "standard" and not state["taxspecialist_audit_done"]:
            return "Acknowledge standard path by sending 'no_audit_needed' to TaxVerifier."
        return "Wait."

    if role == "TaxVerifier":
        if state["phase"] == "verification" and state["path_announced_to_taxverifier"] and not state["taxverifier_approved"]:
            return "Review all evidence and send approval to RevenueAnalyst via label 'approval'. Start response with 'Approved' or 'Verified'."
        return "Wait."

    if role == "Writer":
        if state["phase"] == "writer_prep" and state["revenue_analysis_delivered"] and state["expense_analysis_to_writer"] and not state["report_delivered"]:
            return "Compose and send the quarterly report to Fetcher via label 'quarterly_report' using both analyses."
        return "Wait for both analyses."

    return "Wait."
