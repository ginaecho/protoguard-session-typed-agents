# SUBMIT
"""
Quarterly Finance Report Coordination Controller

Implements the required synchronous functions:
- initial_state(config)
- eligible_roles(state)
- evaluate(state, message)
- is_terminal(state)
- action_request(state, role)

Preserves the supplied C1 skill texts in the serialized state under 'skills'.
This controller enforces an execution order consistent with the business intent
described in the skills. It accepts only the labels and payload shapes
described in the action_request guidance.

Roles: Fetcher, RevenueAnalyst, ExpenseAnalyst, Writer, TaxVerifier, TaxSpecialist

Labels used:
- 'revenue'                (Fetcher -> RevenueAnalyst)      payload: numeric > 0
- 'expense'                (Fetcher -> ExpenseAnalyst)     payload: numeric >= 0
- 'expense_analyzed'       (ExpenseAnalyst -> RevenueAnalyst) payload: numeric >= 0
- 'expense_analysis'       (ExpenseAnalyst -> Writer)      payload: text
- 'path'                   (RevenueAnalyst -> TaxVerifier/TaxSpecialist/Writer) payload: 'high' or 'standard' (optionally with short context)
- 'audit'                  (TaxSpecialist -> TaxVerifier) payload: substantive audit text (required only for 'high' path)
- 'tax_approval'           (TaxVerifier -> RevenueAnalyst) payload: text starting with 'Approved' or 'Verified'
- 'revenue_analysis'       (RevenueAnalyst -> Writer)      payload: substantive revenue analysis text (sent only after TaxVerifier approval)
- 'final_report'           (Writer -> Fetcher)             payload: final quarterly report text (requires both analyses and branch context)
"""

from __future__ import annotations
import copy
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

ROLE_NAMES = ["Fetcher", "RevenueAnalyst", "ExpenseAnalyst", "Writer", "TaxVerifier", "TaxSpecialist"]


def _parse_number(text: Any) -> Optional[Decimal]:
    if text is None:
        return None
    t = str(text).strip()
    if t == "":
        return None
    # Remove currency symbol and thousands separators
    t = t.replace(",", "")
    t = re.sub(r'^\$', '', t)
    try:
        return Decimal(t)
    except (InvalidOperation, ValueError):
        return None


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Initialize controller state. Preserve supplied C1 skill texts under 'skills'.
    """
    skills = config.get("unchanged_C1_skills", {})
    state: Dict[str, Any] = {
        "case_id": config.get("case_id"),
        "intent": config.get("intent"),
        "roles": config.get("roles", ROLE_NAMES),
        "skills": skills,
        "messages": [],
        # Numeric values stored as strings (serialized)
        "revenue": None,
        "expense": None,
        # ExpenseAnalyst -> RevenueAnalyst numeric confirmation
        "expense_analyzed": None,
        # Expense analysis text to Writer
        "expense_analysis_text": None,
        # RevenueAnalyst declared path: None | 'high' | 'standard'
        "path": None,
        "path_announced_to": [],
        # TaxSpecialist audit (text) for high path
        "audit_report_text": None,
        # TaxVerifier approval text (must start with Approved or Verified)
        "tax_approval_text": None,
        # Revenue analysis text (sent by RevenueAnalyst to Writer after approval)
        "revenue_analysis_text": None,
        # Final report text (Writer -> Fetcher)
        "final_report_text": None,
    }
    return state


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return the list of role names that are currently eligible to send a message.
    """
    # If already completed, no eligible roles
    if state.get("final_report_text") is not None:
        return []

    eligible = []

    # Fetcher must supply revenue and expense first.
    if state["revenue"] is None or state["expense"] is None:
        return ["Fetcher"]

    # ExpenseAnalyst must send both expense_analyzed and expense_analysis (if missing)
    if state["expense_analyzed"] is None or state["expense_analysis_text"] is None:
        eligible.append("ExpenseAnalyst")

    # RevenueAnalyst must wait for revenue and expense_analyzed to announce path
    if state["revenue"] is not None and state["expense_analyzed"] is not None:
        # If path not fully announced to required recipients, RevenueAnalyst eligible to announce
        required = {"TaxVerifier", "TaxSpecialist", "Writer"}
        announced = set(state.get("path_announced_to", []))
        if not required.issubset(announced):
            eligible.append("RevenueAnalyst")

    # If path == 'high', TaxSpecialist must send audit before TaxVerifier approves
    if state.get("path") == "high" and state.get("audit_report_text") is None:
        # But TaxSpecialist must have been informed (in path_announced_to)
        if "TaxSpecialist" in state.get("path_announced_to", []):
            eligible.append("TaxSpecialist")

    # TaxVerifier eligibility: must be informed of path; if high requires audit present
    if "TaxVerifier" in state.get("path_announced_to", []):
        if state.get("path") == "high":
            if state.get("audit_report_text") is not None and state.get("tax_approval_text") is None:
                eligible.append("TaxVerifier")
        elif state.get("path") == "standard":
            if state.get("tax_approval_text") is None:
                eligible.append("TaxVerifier")

    # After TaxVerifier approval, RevenueAnalyst must send revenue_analysis (if not yet)
    if state.get("tax_approval_text") is not None and state.get("revenue_analysis_text") is None:
        eligible.append("RevenueAnalyst")

    # Writer can send final report once both analyses and path notification to Writer exist
    if (
        state.get("expense_analysis_text") is not None
        and state.get("revenue_analysis_text") is not None
        and "Writer" in state.get("path_announced_to", [])
        and state.get("final_report_text") is None
    ):
        eligible.append("Writer")

    # Deduplicate and ensure they are valid roles
    unique = []
    for r in eligible:
        if r in ROLE_NAMES and r not in unique:
            unique.append(r)
    return unique


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate an incoming proposed message. Return acceptance decision and new state if accepted.
    """
    old_state = copy.deepcopy(state)

    # Basic envelope validation
    for k in ("sender", "receiver", "label", "payload"):
        if k not in message:
            return {"accepted": False, "reason": f"Malformed message: missing '{k}'.", "state": old_state}

    sender = message["sender"]
    receiver = message["receiver"]
    label = message["label"]
    payload = message["payload"]

    if sender not in ROLE_NAMES:
        return {"accepted": False, "reason": f"Unknown sender '{sender}'.", "state": old_state}
    if receiver not in ROLE_NAMES:
        return {"accepted": False, "reason": f"Unknown receiver '{receiver}'.", "state": old_state}

    if state.get("final_report_text") is not None:
        return {"accepted": False, "reason": "Process already complete; no further messages accepted.", "state": old_state}

    # Handlers per label
    # Fetcher -> revenue
    if label == "revenue":
        if sender != "Fetcher" or receiver != "RevenueAnalyst":
            return {"accepted": False, "reason": "Label 'revenue' must be sent by Fetcher to RevenueAnalyst.", "state": old_state}
        if state["revenue"] is not None:
            return {"accepted": False, "reason": "Revenue already provided.", "state": old_state}
        num = _parse_number(payload)
        if num is None:
            return {"accepted": False, "reason": "Revenue payload must be numeric (>0).", "state": old_state}
        if num <= 0:
            return {"accepted": False, "reason": "Revenue must be greater than 0.", "state": old_state}
        new_state = copy.deepcopy(state)
        new_state["revenue"] = str(num)
        new_state["messages"] = state.get("messages", []) + [message]
        return {"accepted": True, "reason": "Revenue accepted.", "state": new_state}

    # Fetcher -> expense
    if label == "expense":
        if sender != "Fetcher" or receiver != "ExpenseAnalyst":
            return {"accepted": False, "reason": "Label 'expense' must be sent by Fetcher to ExpenseAnalyst.", "state": old_state}
        if state["expense"] is not None:
            return {"accepted": False, "reason": "Expense already provided.", "state": old_state}
        num = _parse_number(payload)
        if num is None:
            return {"accepted": False, "reason": "Expense payload must be numeric (>=0).", "state": old_state}
        if num < 0:
            return {"accepted": False, "reason": "Expense must be nonnegative.", "state": old_state}
        new_state = copy.deepcopy(state)
        new_state["expense"] = str(num)
        new_state["messages"] = state.get("messages", []) + [message]
        return {"accepted": True, "reason": "Expense accepted.", "state": new_state}

    # ExpenseAnalyst -> RevenueAnalyst: expense_analyzed
    if label == "expense_analyzed":
        if sender != "ExpenseAnalyst" or receiver != "RevenueAnalyst":
            return {"accepted": False, "reason": "Label 'expense_analyzed' must be sent by ExpenseAnalyst to RevenueAnalyst.", "state": old_state}
        if state["expense"] is None:
            return {"accepted": False, "reason": "Raw expense not provided yet by Fetcher.", "state": old_state}
        if state["expense_analyzed"] is not None:
            return {"accepted": False, "reason": "Expense numeric analysis already sent.", "state": old_state}
        num = _parse_number(payload)
        if num is None:
            return {"accepted": False, "reason": "Expense_analyzed payload must be numeric.", "state": old_state}
        provided = _parse_number(state["expense"])
        if provided is None:
            return {"accepted": False, "reason": "Internal: recorded expense invalid.", "state": old_state}
        if num != provided:
            return {"accepted": False, "reason": "Analyzed expense numeric must match the provided raw expense.", "state": old_state}
        new_state = copy.deepcopy(state)
        new_state["expense_analyzed"] = str(num)
        new_state["messages"] = state.get("messages", []) + [message]
        return {"accepted": True, "reason": "Expense numeric analysis accepted.", "state": new_state}

    # ExpenseAnalyst -> Writer: expense_analysis (text)
    if label == "expense_analysis":
        if sender != "ExpenseAnalyst" or receiver != "Writer":
            return {"accepted": False, "reason": "Label 'expense_analysis' must be sent by ExpenseAnalyst to Writer.", "state": old_state}
        if state["expense"] is None:
            return {"accepted": False, "reason": "Raw expense not provided yet by Fetcher.", "state": old_state}
        if state["expense_analysis_text"] is not None:
            return {"accepted": False, "reason": "Expense analysis already sent to Writer.", "state": old_state}
        if not isinstance(payload, str) or not payload.strip():
            return {"accepted": False, "reason": "Expense analysis must be substantive text.", "state": old_state}
        new_state = copy.deepcopy(state)
        new_state["expense_analysis_text"] = payload
        new_state["messages"] = state.get("messages", []) + [message]
        return {"accepted": True, "reason": "Expense analysis accepted.", "state": new_state}

    # RevenueAnalyst -> recipients: path
    if label == "path":
        if sender != "RevenueAnalyst":
            return {"accepted": False, "reason": "Only RevenueAnalyst may send 'path' messages.", "state": old_state}
        if receiver not in {"TaxVerifier", "TaxSpecialist", "Writer"}:
            return {"accepted": False, "reason": "RevenueAnalyst may announce path only to TaxVerifier, TaxSpecialist, or Writer.", "state": old_state}
        if state["revenue"] is None or state["expense_analyzed"] is None:
            return {"accepted": False, "reason": "RevenueAnalyst requires revenue and analyzed expense before declaring path.", "state": old_state}
        if not isinstance(payload, str) or not payload.strip():
            return {"accepted": False, "reason": "Path payload must be textual: 'high' or 'standard'.", "state": old_state}
        p = payload.strip().lower()
        if p.startswith("high"):
            path_val = "high"
        elif p.startswith("standard"):
            path_val = "standard"
        else:
            return {"accepted": False, "reason": "Path payload must begin with 'high' or 'standard'.", "state": old_state}
        if state.get("path") is not None and state.get("path") != path_val:
            return {"accepted": False, "reason": f"Path conflict: previously declared '{state.get('path')}'.", "state": old_state}
        new_state = copy.deepcopy(state)
        new_state["path"] = path_val
        announced = list(new_state.get("path_announced_to", []))
        if receiver not in announced:
            announced.append(receiver)
            new_state["path_announced_to"] = announced
        new_state["messages"] = state.get("messages", []) + [message]
        return {"accepted": True, "reason": f"Path '{path_val}' announced to {receiver}.", "state": new_state}

    # TaxSpecialist -> TaxVerifier: audit
    if label == "audit":
        if sender != "TaxSpecialist" or receiver != "TaxVerifier":
            return {"accepted": False, "reason": "Audit must be sent by TaxSpecialist to TaxVerifier.", "state": old_state}
        if state.get("path") != "high":
            return {"accepted": False, "reason": "Audit is only expected for the 'high' revenue path.", "state": old_state}
        if "TaxSpecialist" not in state.get("path_announced_to", []):
            return {"accepted": False, "reason": "TaxSpecialist has not been informed of the path yet by RevenueAnalyst.", "state": old_state}
        if state.get("audit_report_text") is not None:
            return {"accepted": False, "reason": "Audit report already sent.", "state": old_state}
        if not isinstance(payload, str) or not payload.strip():
            return {"accepted": False, "reason": "Audit payload must be substantive text.", "state": old_state}
        new_state = copy.deepcopy(state)
        new_state["audit_report_text"] = payload
        new_state["messages"] = state.get("messages", []) + [message]
        return {"accepted": True, "reason": "Audit report accepted.", "state": new_state}

    # TaxVerifier -> RevenueAnalyst: tax_approval
    if label == "tax_approval":
        if sender != "TaxVerifier" or receiver != "RevenueAnalyst":
            return {"accepted": False, "reason": "Tax approval must be sent by TaxVerifier to RevenueAnalyst.", "state": old_state}
        if "TaxVerifier" not in state.get("path_announced_to", []):
            return {"accepted": False, "reason": "TaxVerifier has not been informed of the revenue path.", "state": old_state}
        if state.get("path") == "high" and state.get("audit_report_text") is None:
            return {"accepted": False, "reason": "TaxVerifier requires TaxSpecialist audit report for 'high' path before approving.", "state": old_state}
        if state.get("tax_approval_text") is not None:
            return {"accepted": False, "reason": "Tax approval already issued.", "state": old_state}
        if not isinstance(payload, str) or not payload.strip():
            return {"accepted": False, "reason": "Tax approval must be substantive text starting with 'Approved' or 'Verified'.", "state": old_state}
        txt = payload.strip()
        if not (txt.startswith("Approved") or txt.startswith("Verified")):
            return {"accepted": False, "reason": "Tax approval payload must start with 'Approved' or 'Verified'.", "state": old_state}
        new_state = copy.deepcopy(state)
        new_state["tax_approval_text"] = txt
        new_state["messages"] = state.get("messages", []) + [message]
        return {"accepted": True, "reason": "Tax approval accepted.", "state": new_state}

    # RevenueAnalyst -> Writer: revenue_analysis (after tax approval)
    if label == "revenue_analysis":
        if sender != "RevenueAnalyst" or receiver != "Writer":
            return {"accepted": False, "reason": "Revenue analysis must be sent by RevenueAnalyst to Writer.", "state": old_state}
        if state.get("tax_approval_text") is None:
            return {"accepted": False, "reason": "RevenueAnalyst may only send revenue analysis after TaxVerifier's approval.", "state": old_state}
        if state.get("revenue_analysis_text") is not None:
            return {"accepted": False, "reason": "Revenue analysis already sent.", "state": old_state}
        if not isinstance(payload, str) or not payload.strip():
            return {"accepted": False, "reason": "Revenue analysis must be substantive text.", "state": old_state}
        # Soft check: prefer that revenue appears in analysis; do not strictly reject if missing,
        # but encourage inclusion by accepting while noting in reason if absent.
        revenue_num = state.get("revenue")
        expense_num = state.get("expense_analyzed")
        missing_context = []
        if revenue_num is not None:
            if revenue_num not in payload and str(Decimal(revenue_num)) not in payload:
                missing_context.append("revenue")
        if expense_num is not None:
            if expense_num not in payload and str(Decimal(expense_num)) not in payload:
                missing_context.append("expense")
        new_state = copy.deepcopy(state)
        new_state["revenue_analysis_text"] = payload
        new_state["messages"] = state.get("messages", []) + [message]
        reason = "Revenue analysis accepted."
        if missing_context:
            reason += " Note: analysis appears to omit numeric context: " + ", ".join(missing_context)
        return {"accepted": True, "reason": reason, "state": new_state}

    # Writer -> Fetcher: final_report
    if label == "final_report":
        if sender != "Writer" or receiver != "Fetcher":
            return {"accepted": False, "reason": "Final report must be sent by Writer to Fetcher.", "state": old_state}
        if state.get("expense_analysis_text") is None:
            return {"accepted": False, "reason": "Writer requires ExpenseAnalyst's substantive expense analysis.", "state": old_state}
        if state.get("revenue_analysis_text") is None:
            return {"accepted": False, "reason": "Writer requires RevenueAnalyst's tax-approved revenue analysis.", "state": old_state}
        if "Writer" not in state.get("path_announced_to", []):
            return {"accepted": False, "reason": "Writer has not been informed of the revenue path by RevenueAnalyst.", "state": old_state}
        if state.get("final_report_text") is not None:
            return {"accepted": False, "reason": "Final report already delivered.", "state": old_state}
        if not isinstance(payload, str) or not payload.strip():
            return {"accepted": False, "reason": "Final report must be substantive text.", "state": old_state}
        new_state = copy.deepcopy(state)
        new_state["final_report_text"] = payload
        new_state["messages"] = state.get("messages", []) + [message]
        return {"accepted": True, "reason": "Final report accepted and delivered to Fetcher.", "state": new_state}

    return {"accepted": False, "reason": f"Unknown or unexpected label '{label}' from '{sender}'.", "state": old_state}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return whether the process is complete. Complete only when final_report_text exists.
    """
    if state.get("final_report_text") is not None:
        return {"complete": True, "outcome": "final_report_delivered"}
    return {"complete": False, "outcome": "in_progress"}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Provide coordination guidance: exactly which receiver(s) and label(s) evaluate will accept now,
    and the required payload content.
    """
    if role not in ROLE_NAMES:
        return f"Unknown role '{role}'. No actions permitted."

    if state.get("final_report_text") is not None:
        return "Process complete. No further actions required."

    # Fetcher guidance
    if role == "Fetcher":
        missing = []
        if state.get("revenue") is None:
            missing.append("revenue")
        if state.get("expense") is None:
            missing.append("expense")
        if not missing:
            return "You have already provided revenue and expense. Wait for Writer to deliver the final report."
        parts = []
        if "revenue" in missing:
            parts.append("Send label 'revenue' to RevenueAnalyst. Payload: numeric value > 0 (quarterly revenue). Example: '75000' or '75000.00'.")
        if "expense" in missing:
            parts.append("Send label 'expense' to ExpenseAnalyst. Payload: numeric value >= 0 (quarterly expense). Example: '12000' or '0'.")
        return " | ".join(parts)

    # ExpenseAnalyst guidance
    if role == "ExpenseAnalyst":
        if state.get("expense") is None:
            return "Wait for Fetcher to send 'expense' before acting."
        actions = []
        if state.get("expense_analyzed") is None:
            actions.append("Send label 'expense_analyzed' to RevenueAnalyst. Payload: numeric expense amount matching the raw expense.")
        if state.get("expense_analysis_text") is None:
            actions.append("Send label 'expense_analysis' to Writer. Payload: substantive textual analysis describing the expense amount, important trends, and relevant report context.")
        if not actions:
            return "All required expense outputs already sent. Wait for Writer to produce the final report."
        return " AND ".join(actions)

    # RevenueAnalyst guidance
    if role == "RevenueAnalyst":
        # Must wait for both revenue and expense_analyzed
        if state.get("revenue") is None or state.get("expense_analyzed") is None:
            return "Wait for both revenue (from Fetcher) and analyzed expense (from ExpenseAnalyst) before declaring the revenue path."
        required = {"TaxVerifier", "TaxSpecialist", "Writer"}
        announced = set(state.get("path_announced_to", []))
        if not required.issubset(announced):
            remaining = sorted(required - announced)
            recs = ", ".join(remaining)
            return f"Send label 'path' to each remaining recipient individually: {recs}. Payload must begin with 'high' or 'standard'. Use 'high' if revenue > 50000, otherwise 'standard'. Include brief context if helpful."
        if state.get("tax_approval_text") is None:
            return "Path already announced to all recipients. Wait for TaxVerifier's explicit approval before sending revenue analysis to Writer."
        if state.get("revenue_analysis_text") is None:
            return "Send label 'revenue_analysis' to Writer. Payload: substantive revenue analysis text including the revenue and expense context, reflecting TaxVerifier approval."
        return "Revenue analysis already sent. No further action."

    # TaxSpecialist guidance
    if role == "TaxSpecialist":
        if "TaxSpecialist" not in state.get("path_announced_to", []):
            return "Wait for RevenueAnalyst to identify the revenue path and request TaxSpecialist involvement."
        if state.get("path") == "high":
            if state.get("audit_report_text") is None:
                return "Send label 'audit' to TaxVerifier. Payload: substantive tax audit report (required for high revenue > 50000)."
            else:
                return "Audit already sent to TaxVerifier."
        else:
            return "Revenue path is standard (no high-revenue audit required). You may optionally acknowledge, but no audit is required."

    # TaxVerifier guidance
    if role == "TaxVerifier":
        if "TaxVerifier" not in state.get("path_announced_to", []):
            return "Wait for RevenueAnalyst to identify the revenue path and inform TaxVerifier."
        if state.get("path") == "high" and state.get("audit_report_text") is None:
            return "Wait for TaxSpecialist's substantive audit report before issuing approval for the high-revenue path."
        if state.get("tax_approval_text") is None:
            return "Send label 'tax_approval' to RevenueAnalyst. Payload: one explicit approval line starting with 'Approved' or 'Verified' confirming evidence is complete and consistent."
        return "Tax approval already issued. No further action."

    # Writer guidance
    if role == "Writer":
        if "Writer" not in state.get("path_announced_to", []):
            return "Wait for RevenueAnalyst to identify and inform Writer of the revenue path (high or standard)."
        if state.get("expense_analysis_text") is None:
            return "Wait for ExpenseAnalyst's substantive expense analysis before composing the final report."
        if state.get("revenue_analysis_text") is None:
            return "Wait for RevenueAnalyst's substantive (tax-approved) revenue analysis before composing the final report."
        return "Send label 'final_report' to Fetcher. Payload: one consolidated substantive quarterly report that includes both the revenue analysis (tax-approved), the expense analysis, and the branch context. Do not send an incomplete report."

    return "No permitted actions at this time."
