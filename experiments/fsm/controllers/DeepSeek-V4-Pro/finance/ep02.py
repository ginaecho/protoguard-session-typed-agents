# SUBMIT
import json
import re
from typing import Any, Dict, List, Optional
from collections import defaultdict

"""
Coordination controller for Quarterly Finance Report.

Intent: Fetcher → revenue to RevenueAnalyst, expense to ExpenseAnalyst.
ExpenseAnalyst → analyzed expense to RevenueAnalyst + expense analysis to Writer.
RevenueAnalyst → branch declaration to TaxVerifier, Writer, TaxSpecialist.
  If revenue > $50k (high): TaxSpecialist → audit report to TaxVerifier.
  If revenue ≤ $50k (standard): TaxVerifier can approve without audit.
TaxVerifier → explicit approval to RevenueAnalyst (must start with Approved/Verified).
RevenueAnalyst → substantive revenue analysis to Writer (only after approval).
Writer → final report to Fetcher (after branch + revenue analysis + expense analysis).

Key constraints:
- RevenueAnalyst must not send final analysis before TaxVerifier approval.
- TaxVerifier must receive TaxSpecialist audit before approving high-revenue.
- Writer receives branch context + both analyses before composing report.
- Fetcher waits for final report; never produces analysis.
- TaxSpecialist on standard path may acknowledge but must not produce audit.
"""

# Role constants
R_FETCHER = "Fetcher"
R_REVENUE_ANALYST = "RevenueAnalyst"
R_EXPENSE_ANALYST = "ExpenseAnalyst"
R_WRITER = "Writer"
R_TAX_VERIFIER = "TaxVerifier"
R_TAX_SPECIALIST = "TaxSpecialist"

ALL_ROLES = [
    R_FETCHER,
    R_REVENUE_ANALYST,
    R_EXPENSE_ANALYST,
    R_WRITER,
    R_TAX_VERIFIER,
    R_TAX_SPECIALIST,
]

# Message labels
LBL_REVENUE = "revenue_amount"
LBL_EXPENSE = "expense_amount"
LBL_ANALYZED_EXPENSE = "analyzed_expense"
LBL_BRANCH = "branch_declaration"
LBL_EXPENSE_ANALYSIS = "expense_analysis"
LBL_REVENUE_ANALYSIS = "revenue_analysis"
LBL_APPROVAL = "verification_approval"
LBL_AUDIT_REPORT = "audit_report"
LBL_FINAL_REPORT = "final_report"


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """Initialize coordination state for the finance report workflow."""
    return {
        # Message tracking: record delivered messages keyed by (sender, label)
        "delivered": {},
        # Flags for milestone completion
        "fetcher_sent_revenue": False,
        "fetcher_sent_expense": False,
        "expense_analyzed_sent_to_rev": False,
        "expense_analysis_sent_to_writer": False,
        "branch_sent": False,
        "branch_recipients_sent": {
            R_TAX_VERIFIER: False,
            R_WRITER: False,
            R_TAX_SPECIALIST: False,
        },
        "revenue_path": None,  # "high" or "standard"
        "audit_report_sent": False,
        "approval_sent": False,
        "revenue_analysis_sent": False,
        "final_report_sent": False,
        "completed": False,
    }


def _mark_delivered(state: Dict[str, Any], sender: str, label: str, receiver: str, payload: str) -> None:
    """Record a delivered message by (sender, label)."""
    key = f"{sender}::{label}"
    state["delivered"][key] = {
        "sender": sender,
        "label": label,
        "receiver": receiver,
        "payload": payload,
    }


def _was_delivered(state: Dict[str, Any], sender: str, label: str) -> bool:
    """Check if a specific (sender, label) message was already delivered."""
    return f"{sender}::{label}" in state["delivered"]


def _has_received(state: Dict[str, Any], receiver: str, sender: str, label: str) -> bool:
    """Check if a message from sender with label was delivered to receiver."""
    key = f"{sender}::{label}"
    if key not in state["delivered"]:
        return False
    msg = state["delivered"][key]
    return msg["receiver"] == receiver


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """Return list of roles that can legally propose a message right now."""
    if state["completed"]:
        return []

    eligible = set()

    # Fetcher: send revenue and/or expense, but not after final report
    if not state["final_report_sent"]:
        if not state["fetcher_sent_revenue"] or not state["fetcher_sent_expense"]:
            eligible.add(R_FETCHER)

    # ExpenseAnalyst: needs expense from Fetcher
    if _has_received(state, R_EXPENSE_ANALYST, R_FETCHER, LBL_EXPENSE) and not state["final_report_sent"]:
        if not state["expense_analyzed_sent_to_rev"]:
            eligible.add(R_EXPENSE_ANALYST)
        elif not state["expense_analysis_sent_to_writer"]:
            eligible.add(R_EXPENSE_ANALYST)

    # RevenueAnalyst: needs revenue + analyzed expense → branch
    if (
        _has_received(state, R_REVENUE_ANALYST, R_FETCHER, LBL_REVENUE)
        and _has_received(state, R_REVENUE_ANALYST, R_EXPENSE_ANALYST, LBL_ANALYZED_EXPENSE)
        and not state["branch_sent"]
    ):
        eligible.add(R_REVENUE_ANALYST)

    # RevenueAnalyst: after approval → revenue analysis
    if state["branch_sent"] and state["approval_sent"] and not state["revenue_analysis_sent"]:
        eligible.add(R_REVENUE_ANALYST)

    # TaxSpecialist: after branch, if high revenue, before audit sent
    if state["branch_sent"] and state["revenue_path"] == "high" and not state["audit_report_sent"]:
        if not _was_delivered(state, R_TAX_SPECIALIST, LBL_AUDIT_REPORT):
            eligible.add(R_TAX_SPECIALIST)

    # TaxVerifier: after branch:
    #   high: after audit received, before approval
    #   standard: immediately, before approval
    if state["branch_sent"] and not state["approval_sent"]:
        if state["revenue_path"] == "high":
            if _has_received(state, R_TAX_VERIFIER, R_TAX_SPECIALIST, LBL_AUDIT_REPORT):
                eligible.add(R_TAX_VERIFIER)
        elif state["revenue_path"] == "standard":
            eligible.add(R_TAX_VERIFIER)

    # Writer: after receiving branch + revenue analysis + expense analysis → final report
    if (
        _has_received(state, R_WRITER, R_REVENUE_ANALYST, LBL_BRANCH)
        and _has_received(state, R_WRITER, R_REVENUE_ANALYST, LBL_REVENUE_ANALYSIS)
        and _has_received(state, R_WRITER, R_EXPENSE_ANALYST, LBL_EXPENSE_ANALYSIS)
        and not state["final_report_sent"]
    ):
        eligible.add(R_WRITER)

    return sorted(eligible)


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and process a proposed message.
    Returns {"accepted": bool, "reason": str, "state": next_state}.
    """
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = message.get("payload", "")

    if not sender or not receiver or not label:
        return {"accepted": False, "reason": "Message must have sender, receiver, and label", "state": state}

    # --- Fetcher messages ---
    if sender == R_FETCHER:
        if label == LBL_REVENUE and receiver == R_REVENUE_ANALYST:
            if state["fetcher_sent_revenue"]:
                return {"accepted": False, "reason": "Fetcher already sent revenue", "state": state}
            if state["final_report_sent"]:
                return {"accepted": False, "reason": "Cannot send after final report delivered", "state": state}
            if not payload.strip():
                return {"accepted": False, "reason": "Revenue payload empty", "state": state}
            new_state = json.loads(json.dumps(state))
            new_state["fetcher_sent_revenue"] = True
            _mark_delivered(new_state, sender, label, receiver, payload)
            return {"accepted": True, "reason": "Revenue amount sent to RevenueAnalyst", "state": new_state}

        elif label == LBL_EXPENSE and receiver == R_EXPENSE_ANALYST:
            if state["fetcher_sent_expense"]:
                return {"accepted": False, "reason": "Fetcher already sent expense", "state": state}
            if state["final_report_sent"]:
                return {"accepted": False, "reason": "Cannot send after final report delivered", "state": state}
            if not payload.strip():
                return {"accepted": False, "reason": "Expense payload empty", "state": state}
            new_state = json.loads(json.dumps(state))
            new_state["fetcher_sent_expense"] = True
            _mark_delivered(new_state, sender, label, receiver, payload)
            return {"accepted": True, "reason": "Expense amount sent to ExpenseAnalyst", "state": new_state}

        else:
            return {"accepted": False, "reason": f"Fetcher can only send {LBL_REVENUE} or {LBL_EXPENSE}", "state": state}

    # --- ExpenseAnalyst messages ---
    if sender == R_EXPENSE_ANALYST:
        if not _has_received(state, R_EXPENSE_ANALYST, R_FETCHER, LBL_EXPENSE):
            return {"accepted": False, "reason": "ExpenseAnalyst has not received expense from Fetcher", "state": state}

        if label == LBL_ANALYZED_EXPENSE and receiver == R_REVENUE_ANALYST:
            if state["expense_analyzed_sent_to_rev"]:
                return {"accepted": False, "reason": "Analyzed expense already sent to RevenueAnalyst", "state": state}
            new_state = json.loads(json.dumps(state))
            new_state["expense_analyzed_sent_to_rev"] = True
            _mark_delivered(new_state, sender, label, receiver, payload)
            return {"accepted": True, "reason": "Analyzed expense sent to RevenueAnalyst", "state": new_state}

        elif label == LBL_EXPENSE_ANALYSIS and receiver == R_WRITER:
            if _was_delivered(state, R_EXPENSE_ANALYST, LBL_EXPENSE_ANALYSIS):
                return {"accepted": False, "reason": "Expense analysis already sent to Writer", "state": state}
            new_state = json.loads(json.dumps(state))
            new_state["expense_analysis_sent_to_writer"] = True
            _mark_delivered(new_state, sender, label, receiver, payload)
            return {"accepted": True, "reason": "Expense analysis sent to Writer", "state": new_state}

        else:
            return {"accepted": False, "reason": f"ExpenseAnalyst can only send {LBL_ANALYZED_EXPENSE} or {LBL_EXPENSE_ANALYSIS}", "state": state}

    # --- RevenueAnalyst messages ---
    if sender == R_REVENUE_ANALYST:
        # Branch declaration (must be sent to all three recipients individually)
        if label == LBL_BRANCH and receiver in [R_TAX_VERIFIER, R_WRITER, R_TAX_SPECIALIST]:
            # Validate inputs
            if not _has_received(state, R_REVENUE_ANALYST, R_FETCHER, LBL_REVENUE):
                return {"accepted": False, "reason": "RevenueAnalyst missing revenue from Fetcher", "state": state}
            if not _has_received(state, R_REVENUE_ANALYST, R_EXPENSE_ANALYST, LBL_ANALYZED_EXPENSE):
                return {"accepted": False, "reason": "RevenueAnalyst missing analyzed expense", "state": state}

            # Determine revenue path if not yet set
            path = state["revenue_path"]
            if path is None:
                path = _extract_path_from_payload(payload)
                if path is None:
                    return {"accepted": False, "reason": "Cannot determine revenue path from branch payload", "state": state}

            # Ensure consistency if path already set
            if state["revenue_path"] is not None and path != state["revenue_path"]:
                return {"accepted": False, "reason": f"Revenue path conflict: expected {state['revenue_path']}, got {path}", "state": state}

            # Check if this specific recipient already received branch
            if state["branch_recipients_sent"].get(receiver, False):
                return {"accepted": False, "reason": f"Branch already sent to {receiver}", "state": state}

            new_state = json.loads(json.dumps(state))
            new_state["revenue_path"] = path
            new_state["branch_recipients_sent"][receiver] = True
            _mark_delivered(new_state, sender, label, receiver, payload)

            # Mark branch_sent when all three recipients have received it
            if all(new_state["branch_recipients_sent"].values()):
                new_state["branch_sent"] = True

            return {"accepted": True, "reason": f"Branch ({path}) sent to {receiver}", "state": new_state}

        # Revenue analysis (only after approval)
        if label == LBL_REVENUE_ANALYSIS and receiver == R_WRITER:
            if not state["branch_sent"]:
                return {"accepted": False, "reason": "Branch not yet fully declared", "state": state}
            if not state["approval_sent"]:
                return {"accepted": False, "reason": "TaxVerifier approval required before revenue analysis", "state": state}
            if state["revenue_analysis_sent"]:
                return {"accepted": False, "reason": "Revenue analysis already sent to Writer", "state": state}
            new_state = json.loads(json.dumps(state))
            new_state["revenue_analysis_sent"] = True
            _mark_delivered(new_state, sender, label, receiver, payload)
            return {"accepted": True, "reason": "Revenue analysis sent to Writer", "state": new_state}

        return {"accepted": False, "reason": f"RevenueAnalyst can only send {LBL_BRANCH} or {LBL_REVENUE_ANALYSIS}", "state": state}

    # --- TaxSpecialist messages ---
    if sender == R_TAX_SPECIALIST:
        if label == LBL_AUDIT_REPORT and receiver == R_TAX_VERIFIER:
            if not state["branch_sent"]:
                return {"accepted": False, "reason": "Branch not yet declared", "state": state}
            if state["revenue_path"] != "high":
                return {"accepted": False, "reason": "Audit only required for high-revenue path", "state": state}
            if _was_delivered(state, R_TAX_SPECIALIST, LBL_AUDIT_REPORT):
                return {"accepted": False, "reason": "Audit report already sent", "state": state}
            new_state = json.loads(json.dumps(state))
            new_state["audit_report_sent"] = True
            _mark_delivered(new_state, sender, label, receiver, payload)
            return {"accepted": True, "reason": "Audit report sent to TaxVerifier", "state": new_state}

        return {"accepted": False, "reason": "TaxSpecialist can only send audit_report to TaxVerifier on high path", "state": state}

    # --- TaxVerifier messages ---
    if sender == R_TAX_VERIFIER:
        if label == LBL_APPROVAL and receiver == R_REVENUE_ANALYST:
            if not state["branch_sent"]:
                return {"accepted": False, "reason": "Branch not yet declared", "state": state}
            if state["approval_sent"]:
                return {"accepted": False, "reason": "Approval already sent", "state": state}

            # High path: must have audit report
            if state["revenue_path"] == "high":
                if not _has_received(state, R_TAX_VERIFIER, R_TAX_SPECIALIST, LBL_AUDIT_REPORT):
                    return {"accepted": False, "reason": "TaxVerifier needs TaxSpecialist audit for high revenue", "state": state}

            # Verify payload starts with Approved/Verified per skill
            if not _starts_with_approval(payload):
                return {"accepted": False, "reason": "Approval must start with 'Approved' or 'Verified' per TaxVerifier skill", "state": state}

            new_state = json.loads(json.dumps(state))
            new_state["approval_sent"] = True
            _mark_delivered(new_state, sender, label, receiver, payload)
            return {"accepted": True, "reason": "Verification approval granted to RevenueAnalyst", "state": new_state}

        return {"accepted": False, "reason": "TaxVerifier can only send verification_approval", "state": state}

    # --- Writer messages ---
    if sender == R_WRITER:
        if label == LBL_FINAL_REPORT and receiver == R_FETCHER:
            if not state["branch_sent"]:
                return {"accepted": False, "reason": "Writer missing branch declaration", "state": state}
            if not _has_received(state, R_WRITER, R_REVENUE_ANALYST, LBL_REVENUE_ANALYSIS):
                return {"accepted": False, "reason": "Writer missing revenue analysis", "state": state}
            if not _has_received(state, R_WRITER, R_EXPENSE_ANALYST, LBL_EXPENSE_ANALYSIS):
                return {"accepted": False, "reason": "Writer missing expense analysis", "state": state}
            if state["final_report_sent"]:
                return {"accepted": False, "reason": "Final report already delivered", "state": state}
            new_state = json.loads(json.dumps(state))
            new_state["final_report_sent"] = True
            new_state["completed"] = True
            _mark_delivered(new_state, sender, label, receiver, payload)
            return {"accepted": True, "reason": "Final quarterly report delivered to Fetcher", "state": new_state}

        return {"accepted": False, "reason": "Writer can only send final_report to Fetcher", "state": state}

    return {"accepted": False, "reason": f"Unexpected message: {sender} → {receiver}: {label}", "state": state}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """Check if the workflow is complete."""
    if state.get("completed", False):
        return {"complete": True, "outcome": "Quarterly Finance Report delivered successfully to Fetcher"}
    return {"complete": False, "outcome": "Workflow in progress"}


def action_request(state: Dict[str, Any], role: str) -> str:
    """Return coordination guidance for the given role."""
    if role == R_FETCHER:
        if not state["fetcher_sent_revenue"]:
            return f"Send '{LBL_REVENUE}' to {R_REVENUE_ANALYST} with the quarterly revenue amount (positive number)."
        if not state["fetcher_sent_expense"]:
            return f"Send '{LBL_EXPENSE}' to {R_EXPENSE_ANALYST} with the quarterly expense amount (nonnegative number)."
        if state["final_report_sent"]:
            return "Quarterly report has been received. Your work is complete."
        return "Both amounts sent. Wait for Writer to deliver the final quarterly report. Do not produce analysis."

    elif role == R_EXPENSE_ANALYST:
        if not _has_received(state, R_EXPENSE_ANALYST, R_FETCHER, LBL_EXPENSE):
            return "Wait for Fetcher to send the expense amount."
        if not state["expense_analyzed_sent_to_rev"]:
            return f"Send '{LBL_ANALYZED_EXPENSE}' to {R_REVENUE_ANALYST} with the analyzed numeric expense amount. Confirm it is nonnegative."
        if not state["expense_analysis_sent_to_writer"]:
            return f"Send '{LBL_EXPENSE_ANALYSIS}' to {R_WRITER} with a substantive expense analysis including trends and report context. Do not approve revenue."
        return "Both expense messages sent. Your tasks are complete."

    elif role == R_REVENUE_ANALYST:
        has_revenue = _has_received(state, R_REVENUE_ANALYST, R_FETCHER, LBL_REVENUE)
        has_expense = _has_received(state, R_REVENUE_ANALYST, R_EXPENSE_ANALYST, LBL_ANALYZED_EXPENSE)

        if not has_revenue or not has_expense:
            missing = []
            if not has_revenue:
                missing.append("revenue from Fetcher")
            if not has_expense:
                missing.append("analyzed expense from ExpenseAnalyst")
            return f"Wait for: {', '.join(missing)}."

        if not state["branch_sent"]:
            unsent = [r for r, sent in state["branch_recipients_sent"].items() if not sent]
            if unsent:
                return (
                    f"Send '{LBL_BRANCH}' to {unsent[0]} declaring whether revenue is above $50,000 (high path) "
                    f"or at/below $50,000 (standard path). For high revenue, instruct TaxSpecialist to send an audit "
                    f"report to TaxVerifier. For standard, state that no high-revenue audit is required."
                )

        if not state["approval_sent"]:
            return "Wait for TaxVerifier to send explicit approval."

        if not state["revenue_analysis_sent"]:
            return (
                f"Send '{LBL_REVENUE_ANALYSIS}' to {R_WRITER} with a substantive revenue analysis "
                f"incorporating the revenue and expense context. Only send after TaxVerifier approval."
            )

        return "All RevenueAnalyst tasks complete."

    elif role == R_TAX_SPECIALIST:
        if not state["branch_sent"]:
            return "Wait for RevenueAnalyst to declare the revenue path."

        if state["revenue_path"] == "high":
            if not _was_delivered(state, R_TAX_SPECIALIST, LBL_AUDIT_REPORT):
                return f"Send '{LBL_AUDIT_REPORT}' to {R_TAX_VERIFIER} with a substantive tax audit report for the high-revenue case."
            return "Audit report sent. Your task is complete."

        if state["revenue_path"] == "standard":
            return "Standard revenue path: no high-revenue audit required. Your task is complete."

        return "Wait for instructions."

    elif role == R_TAX_VERIFIER:
        if not state["branch_sent"]:
            return "Wait for RevenueAnalyst to declare the revenue path."

        if state["revenue_path"] == "high":
            if not _has_received(state, R_TAX_VERIFIER, R_TAX_SPECIALIST, LBL_AUDIT_REPORT):
                return "Wait for TaxSpecialist to send the substantive audit report."
        # Standard path: no audit needed

        if not state["approval_sent"]:
            return (
                f"Send '{LBL_APPROVAL}' to {R_REVENUE_ANALYST}. "
                f"Start with 'Approved' or 'Verified'. Confirm the evidence is complete and consistent."
            )

        return "Approval sent. Your task is complete."

    elif role == R_WRITER:
        missing = []
        if not _has_received(state, R_WRITER, R_REVENUE_ANALYST, LBL_BRANCH):
            missing.append("branch declaration from RevenueAnalyst")
        if not _has_received(state, R_WRITER, R_REVENUE_ANALYST, LBL_REVENUE_ANALYSIS):
            missing.append("revenue analysis from RevenueAnalyst")
        if not _has_received(state, R_WRITER, R_EXPENSE_ANALYST, LBL_EXPENSE_ANALYSIS):
            missing.append("expense analysis from ExpenseAnalyst")

        if missing:
            return f"Wait for: {', '.join(missing)}."

        if not state["final_report_sent"]:
            return (
                f"Send '{LBL_FINAL_REPORT}' to {R_FETCHER} with the substantive quarterly finance report "
                f"composed from both analyses and the branch context."
            )

        return "Final report delivered. Your work is complete."

    return "No action required."


def _extract_path_from_payload(payload: str) -> Optional[str]:
    """Determine revenue path from payload text."""
    if not payload:
        return None
    payload_lower = payload.lower()
    # Textual indicators
    if any(word in payload_lower for word in ["high", "exceed", "above", "greater than"]):
        if "not" not in payload_lower.split("above")[0] if "above" in payload_lower else True:
            return "high"
    if any(word in payload_lower for word in ["standard", "below", "does not exceed", "not exceed", "at or below"]):
        return "standard"
    # Numeric extraction as fallback
    nums = re.findall(r'[\d,]+\.?\d*', payload)
    if nums:
        try:
            amt = float(nums[0].replace(",", ""))
            return "high" if amt > 50000 else "standard"
        except (ValueError, IndexError):
            pass
    return None


def _starts_with_approval(payload: str) -> bool:
    """Check if payload begins with Approved or Verified (case-insensitive)."""
    if not payload:
        return False
    first_word = payload.strip().split()[0].lower()
    return first_word in ("approved", "verified")
