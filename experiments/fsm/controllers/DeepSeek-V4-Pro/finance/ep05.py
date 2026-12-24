# SUBMIT

import json
import re
import copy
from collections import defaultdict
from enum import Enum, auto
from typing import Any, Dict, List, Optional

# ------------------------------------------------------------
# Internal phase tracking
# ------------------------------------------------------------
class Phase(Enum):
    """Logical milestones the protocol must reach."""
    FETCHER_DISPATCHED     = auto()   # Fetcher sent revenue & expense
    EXPENSE_ANALYSED       = auto()   # ExpenseAnalyst sent analysed expense to RevenueAnalyst & Writer
    PATH_ANNOUNCED         = auto()   # RevenueAnalyst announced branch to TaxVerifier, Writer, TaxSpecialist
    AUDIT_COMPLETE         = auto()   # TaxSpecialist fulfilled its obligation (high audit or standard ack)
    APPROVAL_GIVEN         = auto()   # TaxVerifier sent explicit approval to RevenueAnalyst
    REVENUE_ANALYSIS_SENT  = auto()   # RevenueAnalyst sent substantive analysis to Writer
    FINAL_REPORT_DELIVERED = auto()   # Writer delivered final report to Fetcher

# ------------------------------------------------------------
# Helpers
# ------------------------------------------------------------
REVENUE_KEY = "revenue"
EXPENSE_KEY = "expense"

def _extract_amount(payload: str, key: str) -> Optional[float]:
    """Extract a dollar amount for *key* from the payload, if present."""
    pattern = re.compile(rf"{re.escape(key)}\s*[:=]\s*\$?\s*(-?(?:\d[\d,]*\.?\d*))", re.IGNORECASE)
    m = pattern.search(payload)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None

def _high_revenue(val: float) -> bool:
    return val > 50_000.0

# ------------------------------------------------------------
# Initial state
# ------------------------------------------------------------
def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "case_id": config["case_id"],
        "max_messages": config["max_messages"],
        "branch_hint": config.get("branch_hint", None),

        # Dispatch tracking: Fetcher sends two independent messages
        "revenue_sent": False,               # Fetcher -> RevenueAnalyst
        "expense_sent": False,               # Fetcher -> ExpenseAnalyst

        # ExpenseAnalyst sends two messages (one to RevenueAnalyst, one to Writer)
        "expense_to_ra": False,
        "expense_to_writer": False,

        # RevenueAnalyst announces branch to three targets
        # Use a list of strings to be JSON serializable
        "branch_announced_to": [],          # subset of ["TaxVerifier", "Writer", "TaxSpecialist"]
        "branch_type": None,                 # "high" or "standard"
        "revenue_value": None,               # stored from Fetcher message

        # TaxSpecialist obligation
        "tax_specialist_done": False,        # high audit sent OR standard ack sent

        # TaxVerifier approval
        "approval_given": False,

        # RevenueAnalyst final analysis to Writer
        "revenue_analysis_sent": False,

        # Writer final report to Fetcher
        "final_report_delivered": False,

        # Message counter for revision loops (not strictly needed but retained)
        "sent_counts": {},
    }

# ------------------------------------------------------------
# Eligibility
# ------------------------------------------------------------
def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """Return distinct role names that can legally propose a message now."""
    eligible = set()
    branch_announced = set(state.get("branch_announced_to", []))

    # --- Fetcher ---
    if not state["revenue_sent"] or not state["expense_sent"]:
        eligible.add("Fetcher")

    # --- ExpenseAnalyst ---
    # Can act only after Fetcher has sent expense data
    if state["expense_sent"] and (not state["expense_to_ra"] or not state["expense_to_writer"]):
        eligible.add("ExpenseAnalyst")

    # --- RevenueAnalyst ---
    if state["revenue_sent"] and state["expense_to_ra"]:
        if len(branch_announced) < 3:
            # Still needs to announce branch
            eligible.add("RevenueAnalyst")
        elif state["approval_given"] and not state["revenue_analysis_sent"]:
            # Ready to send final revenue analysis to Writer
            eligible.add("RevenueAnalyst")

    # --- TaxSpecialist ---
    if len(branch_announced) == 3 and not state["tax_specialist_done"]:
        eligible.add("TaxSpecialist")

    # --- TaxVerifier ---
    if len(branch_announced) == 3 and not state["approval_given"]:
        branch = state["branch_type"]
        if branch == "high":
            if state["tax_specialist_done"]:
                eligible.add("TaxVerifier")
        elif branch == "standard":
            # No additional evidence needed for standard path
            eligible.add("TaxVerifier")

    # --- Writer ---
    if (len(branch_announced) == 3 and
        state["expense_to_writer"] and
        state["revenue_analysis_sent"] and
        not state["final_report_delivered"]):
        eligible.add("Writer")

    return sorted(list(eligible))

# ------------------------------------------------------------
# Evaluate
# ------------------------------------------------------------
def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate an incoming message.
    Returns {"accepted": bool, "reason": str, "state": next_state}.
    On rejection, state is returned unchanged.
    """
    new_state = copy.deepcopy(state)
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = message.get("payload", "")

    # Quick guard: sender must be eligible
    if sender not in eligible_roles(state):
        return {"accepted": False,
                "reason": f"{sender} is not eligible to send now.",
                "state": state}

    # ----------------------------------------------------------
    # Fetcher messages
    # ----------------------------------------------------------
    if sender == "Fetcher":
        if receiver == "RevenueAnalyst":
            if state["revenue_sent"]:
                return {"accepted": False,
                        "reason": "Fetcher already sent revenue to RevenueAnalyst.",
                        "state": state}
            rev = _extract_amount(payload, REVENUE_KEY)
            if rev is None or rev <= 0:
                return {"accepted": False,
                        "reason": "Revenue message must contain a positive revenue amount.",
                        "state": state}
            new_state["revenue_sent"] = True
            new_state["revenue_value"] = rev
            _inc_sent_count(new_state, sender, receiver, label)
            return {"accepted": True, "reason": "", "state": new_state}

        elif receiver == "ExpenseAnalyst":
            if state["expense_sent"]:
                return {"accepted": False,
                        "reason": "Fetcher already sent expense to ExpenseAnalyst.",
                        "state": state}
            exp = _extract_amount(payload, EXPENSE_KEY)
            if exp is None or exp < 0:
                return {"accepted": False,
                        "reason": "Expense message must contain a non-negative expense amount.",
                        "state": state}
            new_state["expense_sent"] = True
            _inc_sent_count(new_state, sender, receiver, label)
            return {"accepted": True, "reason": "", "state": new_state}

        else:
            return {"accepted": False,
                    "reason": "Fetcher may only send to RevenueAnalyst or ExpenseAnalyst.",
                    "state": state}

    # ----------------------------------------------------------
    # ExpenseAnalyst messages
    # ----------------------------------------------------------
    if sender == "ExpenseAnalyst":
        if not state["expense_sent"]:
            return {"accepted": False,
                    "reason": "ExpenseAnalyst must wait for expense data from Fetcher.",
                    "state": state}

        if receiver == "RevenueAnalyst":
            if state["expense_to_ra"]:
                return {"accepted": False,
                        "reason": "ExpenseAnalyst already sent analyzed expense to RevenueAnalyst.",
                        "state": state}
            # Validate payload contains a numeric expense amount
            exp = _extract_amount(payload, "analyzed_expense") or _extract_amount(payload, EXPENSE_KEY)
            if exp is None:
                return {"accepted": False,
                        "reason": "ExpenseAnalyst must include a numeric expense amount for RevenueAnalyst.",
                        "state": state}
            new_state["expense_to_ra"] = True
            _inc_sent_count(new_state, sender, receiver, label)
            return {"accepted": True, "reason": "", "state": new_state}

        elif receiver == "Writer":
            if state["expense_to_writer"]:
                return {"accepted": False,
                        "reason": "ExpenseAnalyst already sent expense analysis to Writer.",
                        "state": state}
            if not payload.strip():
                return {"accepted": False,
                        "reason": "ExpenseAnalyst must send a substantive expense analysis to Writer.",
                        "state": state}
            new_state["expense_to_writer"] = True
            _inc_sent_count(new_state, sender, receiver, label)
            return {"accepted": True, "reason": "", "state": new_state}

        else:
            return {"accepted": False,
                    "reason": "ExpenseAnalyst may only send to RevenueAnalyst or Writer.",
                    "state": state}

    # ----------------------------------------------------------
    # RevenueAnalyst messages
    # ----------------------------------------------------------
    if sender == "RevenueAnalyst":
        if not state["revenue_sent"]:
            return {"accepted": False,
                    "reason": "RevenueAnalyst must wait for revenue data from Fetcher.",
                    "state": state}
        if not state["expense_to_ra"]:
            return {"accepted": False,
                    "reason": "RevenueAnalyst must wait for analyzed expense from ExpenseAnalyst.",
                    "state": state}

        # Phase 1: Branch announcement
        branch_announced = set(state.get("branch_announced_to", []))
        if len(branch_announced) < 3:
            if receiver not in {"TaxVerifier", "Writer", "TaxSpecialist"}:
                return {"accepted": False,
                        "reason": "RevenueAnalyst must announce branch to TaxVerifier, Writer, and TaxSpecialist.",
                        "state": state}
            if receiver in branch_announced:
                return {"accepted": False,
                        "reason": f"RevenueAnalyst already announced branch to {receiver}.",
                        "state": state}

            # Determine branch from stored revenue
            rev_val = state["revenue_value"]
            if rev_val is None:
                return {"accepted": False,
                        "reason": "Revenue value not available – cannot determine branch.",
                        "state": state}
            branch = "high" if _high_revenue(rev_val) else "standard"

            # Validate payload content
            payload_lower = payload.lower()
            if branch == "high" and "high-revenue" not in payload_lower and "high revenue" not in payload_lower:
                return {"accepted": False,
                        "reason": "Branch announcement must mention high-revenue path.",
                        "state": state}
            if branch == "standard" and "standard" not in payload_lower:
                return {"accepted": False,
                        "reason": "Branch announcement must mention standard path.",
                        "state": state}

            # Record
            new_state["branch_type"] = branch
            new_announced = list(branch_announced | {receiver})
            new_state["branch_announced_to"] = new_announced
            _inc_sent_count(new_state, sender, receiver, label)
            return {"accepted": True, "reason": "", "state": new_state}

        # Phase 2: Send revenue analysis to Writer after TaxVerifier approval
        if not state["revenue_analysis_sent"]:
            if not state["approval_given"]:
                return {"accepted": False,
                        "reason": "RevenueAnalyst must wait for TaxVerifier approval before sending analysis.",
                        "state": state}
            if receiver != "Writer":
                return {"accepted": False,
                        "reason": "RevenueAnalyst must send substantive revenue analysis only to Writer.",
                        "state": state}
            if "approved" not in payload.lower() and "verified" not in payload.lower():
                return {"accepted": False,
                        "reason": "Revenue analysis must reference TaxVerifier approval (contain 'Approved' or 'Verified').",
                        "state": state}
            if not payload.strip():
                return {"accepted": False,
                        "reason": "Revenue analysis must be substantive (non-empty).",
                        "state": state}
            new_state["revenue_analysis_sent"] = True
            _inc_sent_count(new_state, sender, receiver, label)
            return {"accepted": True, "reason": "", "state": new_state}

        return {"accepted": False,
                "reason": "RevenueAnalyst has no pending actions.",
                "state": state}

    # ----------------------------------------------------------
    # TaxSpecialist messages
    # ----------------------------------------------------------
    if sender == "TaxSpecialist":
        branch_announced = set(state.get("branch_announced_to", []))
        if len(branch_announced) < 3:
            return {"accepted": False,
                    "reason": "Revenue path not yet announced by RevenueAnalyst.",
                    "state": state}
        if state["tax_specialist_done"]:
            return {"accepted": False,
                    "reason": "TaxSpecialist already fulfilled its obligation.",
                    "state": state}
        if receiver != "TaxVerifier":
            return {"accepted": False,
                    "reason": "TaxSpecialist must send to TaxVerifier.",
                    "state": state}

        branch = state["branch_type"]
        if branch == "high":
            if "audit" not in payload.lower():
                return {"accepted": False,
                        "reason": "High-revenue path requires a substantive audit report.",
                        "state": state}
        elif branch == "standard":
            if "no high-revenue audit" not in payload.lower():
                return {"accepted": False,
                        "reason": "Standard path requires explicit acknowledgment that no high-revenue audit is needed.",
                        "state": state}
        else:
            return {"accepted": False,
                    "reason": "Branch type not determined.",
                    "state": state}

        new_state["tax_specialist_done"] = True
        _inc_sent_count(new_state, sender, receiver, label)
        return {"accepted": True, "reason": "", "state": new_state}

    # ----------------------------------------------------------
    # TaxVerifier messages
    # ----------------------------------------------------------
    if sender == "TaxVerifier":
        branch_announced = set(state.get("branch_announced_to", []))
        if len(branch_announced) < 3:
            return {"accepted": False,
                    "reason": "Revenue path not yet announced by RevenueAnalyst.",
                    "state": state}
        if state["approval_given"]:
            return {"accepted": False,
                    "reason": "TaxVerifier already gave approval.",
                    "state": state}
        if receiver != "RevenueAnalyst":
            return {"accepted": False,
                    "reason": "TaxVerifier must send approval to RevenueAnalyst.",
                    "state": state}

        branch = state["branch_type"]
        if branch == "high":
            if not state["tax_specialist_done"]:
                return {"accepted": False,
                        "reason": "TaxVerifier needs TaxSpecialist audit before approving high-revenue path.",
                        "state": state}
        elif branch != "standard":
            return {"accepted": False,
                    "reason": "Branch type not determined.",
                    "state": state}

        # Must start with "Approved" or "Verified"
        first_word = payload.strip().split()[0] if payload.strip() else ""
        if first_word.lower() not in ("approved", "verified"):
            return {"accepted": False,
                    "reason": "TaxVerifier approval must start with 'Approved' or 'Verified'.",
                    "state": state}

        new_state["approval_given"] = True
        _inc_sent_count(new_state, sender, receiver, label)
        return {"accepted": True, "reason": "", "state": new_state}

    # ----------------------------------------------------------
    # Writer messages
    # ----------------------------------------------------------
    if sender == "Writer":
        branch_announced = set(state.get("branch_announced_to", []))
        if len(branch_announced) < 3:
            return {"accepted": False,
                    "reason": "Revenue path not yet announced by RevenueAnalyst.",
                    "state": state}
        if not state["expense_to_writer"] or not state["revenue_analysis_sent"]:
            return {"accepted": False,
                    "reason": "Writer needs both substantive analyses before delivering the report.",
                    "state": state}
        if state["final_report_delivered"]:
            return {"accepted": False,
                    "reason": "Final report already delivered.",
                    "state": state}
        if receiver != "Fetcher":
            return {"accepted": False,
                    "reason": "Writer must deliver final report to Fetcher.",
                    "state": state}
        if "report" not in payload.lower():
            return {"accepted": False,
                    "reason": "Final message must contain the quarterly report.",
                    "state": state}
        if not payload.strip():
            return {"accepted": False,
                    "reason": "Report must be substantive (non-empty).",
                    "state": state}

        new_state["final_report_delivered"] = True
        _inc_sent_count(new_state, sender, receiver, label)
        return {"accepted": True, "reason": "", "state": new_state}

    # ----------------------------------------------------------
    return {"accepted": False,
            "reason": "Unknown or unexpected sender-receiver combination.",
            "state": state}

def _inc_sent_count(state: Dict[str, Any], sender: str, receiver: str, label: str):
    """Increment the sent count for a given message key."""
    key = json.dumps([sender, receiver, label])
    counts = state.setdefault("sent_counts", {})
    counts[key] = counts.get(key, 0) + 1

# ------------------------------------------------------------
# Terminal detection
# ------------------------------------------------------------
def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    if state.get("final_report_delivered"):
        return {"complete": True, "outcome": "task_completed"}
    # Deadlock: no eligible roles and not completed
    if not eligible_roles(state):
        return {"complete": True, "outcome": "deadlock"}
    return {"complete": False, "outcome": "in_progress"}

# ------------------------------------------------------------
# Action request (coordination guidance)
# ------------------------------------------------------------
def action_request(state: Dict[str, Any], role: str) -> str:
    """Return precise guidance describing what message(s) the role should send right now."""
    if role not in eligible_roles(state):
        return f"{role} has no legal move at this moment."

    # --- Fetcher ---
    if role == "Fetcher":
        if not state.get("revenue_sent"):
            return ("Send a message to RevenueAnalyst with the quarterly revenue amount. "
                    "Format: 'revenue: $AMOUNT'. Use a descriptive label like 'revenue_data'.")
        if not state.get("expense_sent"):
            return ("Send a message to ExpenseAnalyst with the quarterly expense amount. "
                    "Format: 'expense: $AMOUNT'. Use a descriptive label like 'expense_data'.")
        return "Fetcher has already dispatched both amounts."

    # --- ExpenseAnalyst ---
    if role == "ExpenseAnalyst":
        if not state.get("expense_to_ra"):
            return ("Send the analyzed numeric expense amount to RevenueAnalyst. "
                    "Format: 'analyzed_expense: $AMOUNT'. Label: 'analyzed_expense'.")
        if not state.get("expense_to_writer"):
            return ("Send a substantive expense analysis to Writer. Include the expense amount, "
                    "trends, and relevant context. Label: 'expense_analysis'.")
        return "ExpenseAnalyst has already sent both required messages."

    # --- RevenueAnalyst ---
    if role == "RevenueAnalyst":
        branch_announced = set(state.get("branch_announced_to", []))
        if len(branch_announced) < 3:
            missing = {"TaxVerifier", "Writer", "TaxSpecialist"} - branch_announced
            target = sorted(missing)[0] if missing else "?"
            branch = "high-revenue" if _high_revenue(state.get("revenue_value", 0)) else "standard"
            return (f"Announce the revenue path to {target}. State clearly that this is the "
                    f"{branch} path. Label: 'revenue_path'.")
        if not state.get("revenue_analysis_sent") and state.get("approval_given"):
            return ("Now send your substantive revenue analysis to Writer. Reference TaxVerifier's "
                    "explicit approval (include the word 'Approved' or 'Verified'). "
                    "Label: 'revenue_analysis'.")
        return "RevenueAnalyst is waiting for conditions to advance."

    # --- TaxSpecialist ---
    if role == "TaxSpecialist":
        branch = state.get("branch_type")
        if branch == "high":
            return ("Perform a high-revenue tax audit and send a substantive audit report to "
                    "TaxVerifier. Label: 'tax_audit'.")
        elif branch == "standard":
            return ("Acknowledge to TaxVerifier that the standard path requires no high-revenue audit. "
                    "State: 'no high-revenue audit is required'. Label: 'standard_ack'.")
        return "TaxSpecialist: branch type not yet known. Wait for RevenueAnalyst announcement."

    # --- TaxVerifier ---
    if role == "TaxVerifier":
        branch = state.get("branch_type")
        if branch == "high":
            if not state.get("tax_specialist_done"):
                return "Wait for TaxSpecialist to send the high-revenue audit report."
            return ("Send explicit approval to RevenueAnalyst. Start with 'Approved' or 'Verified'. "
                    "Confirm the audit evidence is complete and consistent. Label: 'approval'.")
        elif branch == "standard":
            return ("Send explicit approval to RevenueAnalyst for the standard path. Start with "
                    "'Approved' or 'Verified'. Label: 'approval'.")
        return "TaxVerifier: branch type not yet known. Wait for RevenueAnalyst announcement."

    # --- Writer ---
    if role == "Writer":
        return ("Compose the substantive quarterly finance report incorporating both the "
                "revenue analysis (approved by TaxVerifier) and the expense analysis. "
                "Deliver the complete report to Fetcher. Label: 'final_report'.")

    return f"No guidance available for {role}."
