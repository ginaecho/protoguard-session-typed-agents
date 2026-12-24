# SUBMIT
import copy
import re
import json
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

# ---------------------------------------------------------------------------
# Controller for Quarterly Finance Report
# ---------------------------------------------------------------------------
# Tracks which messages have been sent and enforces the business rules
# described in the skills and intent.

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _is_positive(val: Any) -> bool:
    """Check if a payload represents a positive number."""
    try:
        cleaned = re.sub(r"[^\d.]", "", str(val))
        return float(cleaned) > 0
    except (ValueError, TypeError):
        return False

def _is_nonnegative(val: Any) -> bool:
    """Check if a payload represents a non-negative number."""
    try:
        cleaned = re.sub(r"[^\d.]", "", str(val))
        return float(cleaned) >= 0
    except (ValueError, TypeError):
        return False

def _extract_approval(text: str) -> bool:
    """Check if text starts with an approval marker."""
    return bool(re.match(r"(?i)^\s*(Approved|Verified)\b", text))

def _path_is_high(text: str) -> Optional[bool]:
    """
    Determine if a branch notice indicates high-revenue path.
    Returns True for high, False for standard, None if unclear.
    """
    low = text.lower()
    if "high-revenue" in low or "high revenue" in low:
        return True
    if "standard" in low or "not exceed" in low or "below" in low or "<= 50000" in low or "≤ 50000" in low:
        return False
    return None

# ---------------------------------------------------------------------------
# Default state template
# ---------------------------------------------------------------------------
def _default_state(branch_hint=None):
    return {
        "branch_hint": branch_hint,
        # Fetcher messages
        "fetcher_to_ra": False,
        "fetcher_to_ea": False,
        # ExpenseAnalyst messages
        "ea_to_ra": False,
        "ea_to_writer": False,
        # RevenueAnalyst branch notice tracking (per-recipient)
        "ra_notified_tv": False,
        "ra_notified_writer": False,
        "ra_notified_ts": False,
        "ra_branch_notice": False,      # True when all three notified
        "ra_branch_high": None,         # True/False/None
        # TaxSpecialist
        "ts_audit_to_tv": False,        # high-revenue path
        "ts_ack": False,                # standard path acknowledgment
        # TaxVerifier
        "tv_approval": False,
        # RevenueAnalyst substantive analysis to Writer (after TV approval)
        "ra_analysis_to_writer": False,
        # Writer final report
        "writer_report_to_fetcher": False,
    }

# ---------------------------------------------------------------------------
# initial_state
# ---------------------------------------------------------------------------
def initial_state(config: dict) -> dict:
    """Return a fresh JSON-serializable state."""
    return _default_state(config.get("branch_hint"))

# ---------------------------------------------------------------------------
# eligible_roles
# ---------------------------------------------------------------------------
def eligible_roles(state: dict) -> list:
    """
    Return distinct role names that can legally propose a message now.
    Roles with multiple independent pending sends appear once; the harness
    rotates among them.
    """
    eligible = set()

    # Fetcher
    if not state["fetcher_to_ra"] or not state["fetcher_to_ea"]:
        eligible.add("Fetcher")

    # ExpenseAnalyst — only after receiving expense amount from Fetcher
    if state["fetcher_to_ea"]:
        if not state["ea_to_ra"] or not state["ea_to_writer"]:
            eligible.add("ExpenseAnalyst")

    # RevenueAnalyst
    # Branch notice: needs Fetcher's revenue AND ExpenseAnalyst's analyzed amount
    if state["fetcher_to_ra"] and state["ea_to_ra"] and not state["ra_branch_notice"]:
        eligible.add("RevenueAnalyst")
    # Substantive analysis to Writer: after TV approval
    if state["tv_approval"] and not state["ra_analysis_to_writer"]:
        eligible.add("RevenueAnalyst")

    # TaxSpecialist — after branch notice
    if state["ra_branch_notice"]:
        if state["ra_branch_high"] is True and not state["ts_audit_to_tv"]:
            eligible.add("TaxSpecialist")
        elif state["ra_branch_high"] is False and not state["ts_ack"]:
            eligible.add("TaxSpecialist")

    # TaxVerifier — after branch notice, plus audit for high path
    if state["ra_branch_notice"] and not state["tv_approval"]:
        if state["ra_branch_high"] is True:
            if state["ts_audit_to_tv"]:
                eligible.add("TaxVerifier")
        else:  # standard path
            eligible.add("TaxVerifier")

    # Writer — needs branch notice, expense analysis, and revenue analysis
    if (state["ra_branch_notice"] and 
        state["ea_to_writer"] and 
        state["ra_analysis_to_writer"] and 
        not state["writer_report_to_fetcher"]):
        eligible.add("Writer")

    return sorted(eligible)

# ---------------------------------------------------------------------------
# evaluate
# ---------------------------------------------------------------------------
def evaluate(state: dict, message: dict) -> dict:
    """
    message = {"sender": str, "receiver": str, "label": str, "payload": str}
    Returns {"accepted": bool, "reason": str, "state": dict}.
    """
    sender = message["sender"]
    receiver = message["receiver"]
    payload = message.get("payload", "")

    def accept(new_state: dict, reason: str = "accepted") -> dict:
        return {"accepted": True, "reason": reason, "state": new_state}

    def reject(reason: str) -> dict:
        return {"accepted": False, "reason": reason, "state": copy.deepcopy(state)}

    # ---- Fetcher ----
    if sender == "Fetcher":
        if receiver == "RevenueAnalyst" and not state["fetcher_to_ra"]:
            if not _is_positive(payload):
                return reject("Payload does not appear to be a positive revenue amount.")
            new_state = copy.deepcopy(state)
            new_state["fetcher_to_ra"] = True
            return accept(new_state, "Revenue amount sent to RevenueAnalyst.")
        if receiver == "ExpenseAnalyst" and not state["fetcher_to_ea"]:
            if not _is_nonnegative(payload):
                return reject("Payload does not appear to be a non-negative expense amount.")
            new_state = copy.deepcopy(state)
            new_state["fetcher_to_ea"] = True
            return accept(new_state, "Expense amount sent to ExpenseAnalyst.")
        return reject("Fetcher cannot send this message now.")

    # ---- ExpenseAnalyst ----
    if sender == "ExpenseAnalyst":
        if not state["fetcher_to_ea"]:
            return reject("ExpenseAnalyst must wait for expense amount from Fetcher.")
        if receiver == "RevenueAnalyst" and not state["ea_to_ra"]:
            if not _is_nonnegative(payload):
                return reject("Analyzed expense amount must be non-negative.")
            new_state = copy.deepcopy(state)
            new_state["ea_to_ra"] = True
            return accept(new_state, "Analyzed expense amount sent to RevenueAnalyst.")
        if receiver == "Writer" and not state["ea_to_writer"]:
            if not payload.strip():
                return reject("Substantive expense analysis must not be empty.")
            new_state = copy.deepcopy(state)
            new_state["ea_to_writer"] = True
            return accept(new_state, "Substantive expense analysis sent to Writer.")
        return reject("ExpenseAnalyst has already sent the required messages.")

    # ---- RevenueAnalyst ----
    if sender == "RevenueAnalyst":
        # Branch notice: three recipients
        if receiver in {"TaxVerifier", "Writer", "TaxSpecialist"} and not state["ra_branch_notice"]:
            if not state["fetcher_to_ra"] or not state["ea_to_ra"]:
                return reject("RevenueAnalyst needs revenue and analyzed expense before branch notice.")
            path = _path_is_high(payload)
            if path is None:
                return reject("Branch notice must clearly specify high-revenue or standard path.")
            # Check consistency if we already have a path from a prior notice
            if state.get("ra_branch_high") is not None and path != state["ra_branch_high"]:
                return reject("Inconsistent path compared to previous branch notice.")

            new_state = copy.deepcopy(state)
            # Record per-recipient notification
            already_notified = False
            if receiver == "TaxVerifier":
                if new_state["ra_notified_tv"]:
                    already_notified = True
                new_state["ra_notified_tv"] = True
            elif receiver == "Writer":
                if new_state["ra_notified_writer"]:
                    already_notified = True
                new_state["ra_notified_writer"] = True
            elif receiver == "TaxSpecialist":
                if new_state["ra_notified_ts"]:
                    already_notified = True
                new_state["ra_notified_ts"] = True

            if already_notified:
                return reject(f"RevenueAnalyst already notified {receiver}.")

            # Set path on first notice
            if new_state["ra_branch_high"] is None:
                new_state["ra_branch_high"] = path

            # Check if all three recipients are now notified
            if new_state["ra_notified_tv"] and new_state["ra_notified_writer"] and new_state["ra_notified_ts"]:
                new_state["ra_branch_notice"] = True

            return accept(new_state, f"Branch notice sent to {receiver}.")

        # Substantive revenue analysis to Writer (after TV approval)
        if receiver == "Writer" and not state["ra_analysis_to_writer"]:
            if not state["tv_approval"]:
                return reject("RevenueAnalyst must wait for TaxVerifier approval before sending revenue analysis.")
            if not payload.strip():
                return reject("Substantive revenue analysis must not be empty.")
            new_state = copy.deepcopy(state)
            new_state["ra_analysis_to_writer"] = True
            return accept(new_state, "Revenue analysis sent to Writer.")

        return reject("RevenueAnalyst cannot send this message now.")

    # ---- TaxSpecialist ----
    if sender == "TaxSpecialist":
        if not state["ra_branch_notice"]:
            return reject("TaxSpecialist must wait for RevenueAnalyst's branch notice.")
        # High-revenue path: audit report to TaxVerifier
        if state["ra_branch_high"] is True and not state["ts_audit_to_tv"]:
            if receiver != "TaxVerifier":
                return reject("Audit report must go to TaxVerifier.")
            if not payload.strip():
                return reject("Substantive audit report must not be empty.")
            new_state = copy.deepcopy(state)
            new_state["ts_audit_to_tv"] = True
            return accept(new_state, "Substantive audit report sent to TaxVerifier.")
        # Standard path: acknowledgment
        if state["ra_branch_high"] is False and not state["ts_ack"]:
            if not payload.strip():
                return reject("Acknowledgment must not be empty.")
            new_state = copy.deepcopy(state)
            new_state["ts_ack"] = True
            return accept(new_state, "Standard-path acknowledgment recorded.")
        return reject("TaxSpecialist has no pending obligation.")

    # ---- TaxVerifier ----
    if sender == "TaxVerifier":
        if not state["ra_branch_notice"]:
            return reject("TaxVerifier must wait for the revenue path notice.")
        if state["tv_approval"]:
            return reject("TaxVerifier already provided approval.")
        # High-revenue path: need audit from TaxSpecialist
        if state["ra_branch_high"] is True and not state["ts_audit_to_tv"]:
            return reject("High-revenue path: awaiting TaxSpecialist audit report.")
        # Must start with Approved or Verified
        if not _extract_approval(payload):
            return reject("Approval must start with 'Approved' or 'Verified'.")
        new_state = copy.deepcopy(state)
        new_state["tv_approval"] = True
        return accept(new_state, "TaxVerifier approval recorded.")

    # ---- Writer ----
    if sender == "Writer":
        if not state["ra_branch_notice"]:
            return reject("Writer must wait for the branch notice.")
        if not state["ea_to_writer"]:
            return reject("Writer needs the substantive expense analysis from ExpenseAnalyst.")
        if not state["ra_analysis_to_writer"]:
            return reject("Writer needs the substantive revenue analysis from RevenueAnalyst.")
        if state["writer_report_to_fetcher"]:
            return reject("Writer already delivered the report.")
        if receiver != "Fetcher":
            return reject("Final report must be delivered to Fetcher.")
        if not payload.strip():
            return reject("Quarterly report must not be empty.")
        new_state = copy.deepcopy(state)
        new_state["writer_report_to_fetcher"] = True
        return accept(new_state, "Quarterly report delivered to Fetcher.")

    return reject("Message not allowed in the current protocol state.")

# ---------------------------------------------------------------------------
# is_terminal
# ---------------------------------------------------------------------------
def is_terminal(state: dict) -> dict:
    """
    Complete when Writer has delivered the final report to Fetcher.
    Deadlock detected if no eligible roles remain and report is not delivered.
    """
    if state.get("writer_report_to_fetcher", False):
        return {"complete": True, "outcome": "Quarterly finance report completed and delivered to Fetcher."}
    if not eligible_roles(state):
        return {"complete": True, "outcome": "Deadlock: no eligible roles remain but report was not delivered."}
    return {"complete": False, "outcome": "In progress."}

# ---------------------------------------------------------------------------
# action_request
# ---------------------------------------------------------------------------
def action_request(state: dict, role: str) -> str:
    """
    Return a coordination instruction telling *role* which receiver(s) and
    label(s) would be accepted now, and the business content the payload must carry.
    """
    if role == "Fetcher":
        pending = []
        if not state["fetcher_to_ra"]:
            pending.append("Send the positive quarterly revenue amount to RevenueAnalyst. Include the numeric value in your payload.")
        if not state["fetcher_to_ea"]:
            pending.append("Send the non-negative quarterly expense amount to ExpenseAnalyst. Include the numeric value in your payload.")
        if pending:
            return "Fetcher, provide the financial data. " + " ".join(pending)
        return "Fetcher, you have no pending tasks. Wait for Writer to deliver the completed quarterly report."

    if role == "ExpenseAnalyst":
        if not state["fetcher_to_ea"]:
            return "ExpenseAnalyst, wait for Fetcher to provide the raw expense amount."
        pending = []
        if not state["ea_to_ra"]:
            pending.append("Send the analyzed numeric expense amount to RevenueAnalyst. The payload must contain the expense number (non-negative).")
        if not state["ea_to_writer"]:
            pending.append("Send a substantive expense analysis to Writer. Describe the expense amount, important trends, and relevant report context.")
        if pending:
            return "ExpenseAnalyst, you now have the raw expense amount. " + " ".join(pending)
        return "ExpenseAnalyst, your contributions are complete."

    if role == "RevenueAnalyst":
        if not state["fetcher_to_ra"] or not state["ea_to_ra"]:
            missing = []
            if not state["fetcher_to_ra"]:
                missing.append("revenue amount from Fetcher")
            if not state["ea_to_ra"]:
                missing.append("analyzed expense amount from ExpenseAnalyst")
            return f"RevenueAnalyst, wait for: {', '.join(missing)}."

        # Branch notice still partially unsent
        if not state["ra_branch_notice"]:
            targets = []
            if not state["ra_notified_tv"]:
                targets.append("TaxVerifier")
            if not state["ra_notified_writer"]:
                targets.append("Writer")
            if not state["ra_notified_ts"]:
                targets.append("TaxSpecialist")
            if targets:
                return (f"RevenueAnalyst, decide the revenue path based on the revenue amount. "
                        f"Revenue above $50,000 is high-revenue; otherwise standard. "
                        f"Notify the following roles of which path applies: {', '.join(targets)}. "
                        f"Clearly state 'high-revenue' or 'standard' in the payload.")

        # After branch notice, check TV approval
        if not state["tv_approval"]:
            return "RevenueAnalyst, wait for TaxVerifier's explicit approval before sending your substantive revenue analysis to Writer."

        if not state["ra_analysis_to_writer"]:
            return ("RevenueAnalyst, TaxVerifier has approved. Now send a substantive revenue analysis to Writer. "
                    "Include the revenue and expense context. Do not deliver the final report.")

        return "RevenueAnalyst, your work is complete."

    if role == "TaxSpecialist":
        if not state["ra_branch_notice"]:
            return "TaxSpecialist, wait for RevenueAnalyst to identify the revenue path."
        if state["ra_branch_high"] is True and not state["ts_audit_to_tv"]:
            return ("TaxSpecialist, revenue exceeds $50,000 (high-revenue path). Perform the tax audit and "
                    "send a substantive audit report to TaxVerifier.")
        if state["ra_branch_high"] is False and not state["ts_ack"]:
            return ("TaxSpecialist, revenue is at or below $50,000 (standard path). Acknowledge that "
                    "no high-revenue audit is required.")
        return "TaxSpecialist, your obligation is fulfilled."

    if role == "TaxVerifier":
        if not state["ra_branch_notice"]:
            return "TaxVerifier, wait for RevenueAnalyst to identify the revenue path."
        if state["tv_approval"]:
            return "TaxVerifier, you have already provided approval."
        if state["ra_branch_high"] is True and not state["ts_audit_to_tv"]:
            return "TaxVerifier, high-revenue path: wait for TaxSpecialist's substantive audit report."
        if state["ra_branch_high"] is False:
            return ("TaxVerifier, the standard path does not require a TaxSpecialist audit. "
                    "Send an explicit approval starting with 'Approved' or 'Verified' confirming "
                    "the evidence is complete and consistent.")
        # High path with audit received
        return ("TaxVerifier, you have the branch notice and TaxSpecialist's audit report. "
                "Send an explicit approval starting with 'Approved' or 'Verified'.")

    if role == "Writer":
        if not state["ra_branch_notice"]:
            return "Writer, wait for RevenueAnalyst to identify the revenue path."
        if not state["ea_to_writer"]:
            return "Writer, wait for the substantive expense analysis from ExpenseAnalyst."
        if not state["ra_analysis_to_writer"]:
            return ("Writer, wait for the substantive revenue analysis from RevenueAnalyst. "
                    "This is sent only after TaxVerifier approval.")
        if not state["writer_report_to_fetcher"]:
            return ("Writer, you now have both substantive analyses and the branch context. "
                    "Compose the quarterly finance report and deliver it to Fetcher.")
        return "Writer, the report has already been delivered."

    return f"No action request data for {role}."
