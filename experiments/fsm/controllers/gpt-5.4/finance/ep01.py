# SUBMIT
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List

ROLE_FETCHER = "Fetcher"
ROLE_REVENUE = "RevenueAnalyst"
ROLE_EXPENSE = "ExpenseAnalyst"
ROLE_WRITER = "Writer"
ROLE_VERIFIER = "TaxVerifier"
ROLE_SPECIALIST = "TaxSpecialist"

ALL_ROLES = [
    ROLE_FETCHER,
    ROLE_REVENUE,
    ROLE_EXPENSE,
    ROLE_WRITER,
    ROLE_VERIFIER,
    ROLE_SPECIALIST,
]

THRESHOLD = 50000.0


def _deepcopy(x):
    return copy.deepcopy(x)


def _declared_roles(config_roles):
    out = []
    for r in config_roles or []:
        if r in ALL_ROLES and r not in out:
            out.append(r)
    return out


def initial_state(config) -> Any:
    roles = _declared_roles(config.get("roles", []))
    return {
        "case_id": config.get("case_id"),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "roles": roles,
        "messages": [],
        "data": {
            "revenue_amount": None,
            "expense_amount": None,
            "path": None,  # "high" or "standard"
            "path_notice_to_writer": None,
            "path_notice_to_verifier": None,
            "path_notice_to_specialist": None,
            "expense_analysis_to_revenue": None,
            "expense_analysis_to_writer": None,
            "specialist_audit": None,
            "verifier_approval": None,
            "revenue_analysis": None,
            "final_report": None,
        },
    }


def _normalize_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _extract_first_number(text: str):
    m = re.search(r"[-+]?\$?\s*(\d+(?:,\d{3})*(?:\.\d+)?)", text or "")
    if not m:
        return None
    raw = m.group(1).replace(",", "")
    try:
        return float(raw)
    except Exception:
        return None


def _contains_substantive_text(text: str) -> bool:
    t = _normalize_text(text)
    return len(t) >= 20


def _starts_with_approval(text: str) -> bool:
    t = _normalize_text(text)
    return t.startswith("Approved") or t.startswith("Verified")


def _path_from_amount(amount):
    if amount is None:
        return None
    return "high" if float(amount) > THRESHOLD else "standard"


def _branch_context_ready(d: Dict[str, Any]) -> bool:
    return d.get("path") in ("high", "standard") and d.get("path_notice_to_writer") is not None


def _writer_ready(d: Dict[str, Any]) -> bool:
    return (
        _branch_context_ready(d)
        and d.get("expense_analysis_to_writer") is not None
        and d.get("revenue_analysis") is not None
    )


def _distinct(items):
    out = []
    for x in items:
        if x not in out:
            out.append(x)
    return out


def eligible_roles(state) -> List[str]:
    roles = state.get("roles", [])
    d = state.get("data", {})
    eligible = []

    if ROLE_FETCHER in roles:
        if d.get("revenue_amount") is None or d.get("expense_amount") is None:
            eligible.append(ROLE_FETCHER)

    if ROLE_EXPENSE in roles:
        if d.get("expense_amount") is not None:
            if d.get("expense_analysis_to_revenue") is None or d.get("expense_analysis_to_writer") is None:
                eligible.append(ROLE_EXPENSE)

    if ROLE_REVENUE in roles:
        if d.get("revenue_amount") is not None:
            if (
                d.get("path_notice_to_writer") is None
                or d.get("path_notice_to_verifier") is None
                or d.get("path_notice_to_specialist") is None
            ):
                eligible.append(ROLE_REVENUE)
            elif (
                d.get("expense_analysis_to_revenue") is not None
                and d.get("verifier_approval") is not None
                and d.get("revenue_analysis") is None
            ):
                eligible.append(ROLE_REVENUE)

    if ROLE_SPECIALIST in roles:
        if d.get("path") == "high" and d.get("path_notice_to_specialist") is not None and d.get("specialist_audit") is None:
            eligible.append(ROLE_SPECIALIST)

    if ROLE_VERIFIER in roles:
        if (
            d.get("path") == "standard"
            and d.get("path_notice_to_verifier") is not None
            and d.get("verifier_approval") is None
        ):
            eligible.append(ROLE_VERIFIER)
        elif (
            d.get("path") == "high"
            and d.get("path_notice_to_verifier") is not None
            and d.get("specialist_audit") is not None
            and d.get("verifier_approval") is None
        ):
            eligible.append(ROLE_VERIFIER)

    if ROLE_WRITER in roles:
        if _writer_ready(d) and d.get("final_report") is None:
            eligible.append(ROLE_WRITER)

    return _distinct(eligible)


def _reject(state, reason):
    return {"accepted": False, "reason": reason, "state": state}


def _accept(state, reason):
    return {"accepted": True, "reason": reason, "state": state}


def evaluate(state, message) -> Dict[str, Any]:
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = _normalize_text(message.get("payload"))

    if sender not in state.get("roles", []):
        return _reject(state, f"Unknown or undeclared sender: {sender}")
    if receiver not in state.get("roles", []):
        return _reject(state, f"Unknown or undeclared receiver: {receiver}")
    if sender == receiver:
        return _reject(state, "Self-send is not allowed in this workflow")
    if not isinstance(label, str) or not label:
        return _reject(state, "Missing or invalid label")
    if sender not in eligible_roles(state):
        return _reject(state, f"{sender} is not currently eligible to send")

    s = _deepcopy(state)
    d = s["data"]

    if sender == ROLE_FETCHER:
        if receiver == ROLE_REVENUE and label == "revenue_amount":
            if d["revenue_amount"] is not None:
                return _reject(state, "Revenue amount has already been provided")
            amount = _extract_first_number(payload)
            if amount is None:
                return _reject(state, "Revenue payload must contain a numeric amount")
            if amount <= 0:
                return _reject(state, "Revenue must be positive")
            d["revenue_amount"] = amount
            s["messages"].append(message)
            return _accept(s, "Accepted revenue amount")

        if receiver == ROLE_EXPENSE and label == "expense_amount":
            if d["expense_amount"] is not None:
                return _reject(state, "Expense amount has already been provided")
            amount = _extract_first_number(payload)
            if amount is None:
                return _reject(state, "Expense payload must contain a numeric amount")
            if amount < 0:
                return _reject(state, "Expense must be nonnegative")
            d["expense_amount"] = amount
            s["messages"].append(message)
            return _accept(s, "Accepted expense amount")

        return _reject(
            state,
            "Fetcher may only send `revenue_amount` to RevenueAnalyst or `expense_amount` to ExpenseAnalyst",
        )

    if sender == ROLE_EXPENSE:
        if d["expense_amount"] is None:
            return _reject(state, "ExpenseAnalyst must wait for the raw expense amount from Fetcher")
        if d["expense_amount"] < 0:
            return _reject(state, "Expense amount is invalidly negative")

        if receiver == ROLE_REVENUE and label == "expense_analysis":
            if d["expense_analysis_to_revenue"] is not None:
                return _reject(state, "Expense analysis to RevenueAnalyst has already been sent")
            if not _contains_substantive_text(payload):
                return _reject(
                    state,
                    "Expense analysis to RevenueAnalyst must be substantive and include the analyzed numeric expense amount",
                )
            d["expense_analysis_to_revenue"] = payload
            s["messages"].append(message)
            return _accept(s, "Accepted expense analysis for RevenueAnalyst")

        if receiver == ROLE_WRITER and label == "expense_analysis":
            if d["expense_analysis_to_writer"] is not None:
                return _reject(state, "Expense analysis to Writer has already been sent")
            if not _contains_substantive_text(payload):
                return _reject(
                    state,
                    "Expense analysis to Writer must be substantive and include expense amount, trends, and context",
                )
            d["expense_analysis_to_writer"] = payload
            s["messages"].append(message)
            return _accept(s, "Accepted expense analysis for Writer")

        return _reject(
            state,
            "ExpenseAnalyst may only send `expense_analysis` to RevenueAnalyst or Writer",
        )

    if sender == ROLE_REVENUE:
        if d["revenue_amount"] is None:
            return _reject(state, "RevenueAnalyst must wait for the revenue amount from Fetcher")

        derived_path = _path_from_amount(d["revenue_amount"])

        if label == "path_notice" and receiver in (ROLE_WRITER, ROLE_VERIFIER, ROLE_SPECIALIST):
            low = payload.lower()
            if derived_path == "high":
                if "high" not in low:
                    return _reject(state, "High-revenue path notice must clearly identify the high-revenue path")
            else:
                if "standard" not in low:
                    return _reject(state, "Standard-path notice must clearly identify the standard path")

            if receiver == ROLE_WRITER:
                if d["path_notice_to_writer"] is not None:
                    return _reject(state, "Path notice to Writer has already been sent")
                d["path_notice_to_writer"] = payload
            elif receiver == ROLE_VERIFIER:
                if d["path_notice_to_verifier"] is not None:
                    return _reject(state, "Path notice to TaxVerifier has already been sent")
                d["path_notice_to_verifier"] = payload
            elif receiver == ROLE_SPECIALIST:
                if d["path_notice_to_specialist"] is not None:
                    return _reject(state, "Path notice to TaxSpecialist has already been sent")
                d["path_notice_to_specialist"] = payload

            d["path"] = derived_path
            s["messages"].append(message)
            return _accept(s, f"Accepted {derived_path} path notice to {receiver}")

        if receiver == ROLE_WRITER and label == "revenue_analysis":
            if d["revenue_analysis"] is not None:
                return _reject(state, "Revenue analysis has already been sent")
            if d["expense_analysis_to_revenue"] is None:
                return _reject(state, "RevenueAnalyst must wait for ExpenseAnalyst's analyzed expense amount")
            if d["path_notice_to_writer"] is None or d["path_notice_to_verifier"] is None or d["path_notice_to_specialist"] is None:
                return _reject(
                    state,
                    "RevenueAnalyst must first notify Writer, TaxVerifier, and TaxSpecialist which revenue path applies",
                )
            if d["verifier_approval"] is None:
                return _reject(state, "RevenueAnalyst must wait for TaxVerifier's explicit approval")
            if not _contains_substantive_text(payload):
                return _reject(
                    state,
                    "Revenue analysis to Writer must be substantive and include revenue and expense context",
                )
            d["revenue_analysis"] = payload
            s["messages"].append(message)
            return _accept(s, "Accepted approved revenue analysis for Writer")

        return _reject(
            state,
            "RevenueAnalyst may only send `path_notice` to Writer, TaxVerifier, or TaxSpecialist, or send `revenue_analysis` to Writer after approval",
        )

    if sender == ROLE_SPECIALIST:
        if d["path"] is None or d["path_notice_to_specialist"] is None:
            return _reject(state, "TaxSpecialist must wait for RevenueAnalyst to identify the revenue path")

        if d["path"] == "high":
            if receiver != ROLE_VERIFIER or label != "audit_report":
                return _reject(state, "On the high-revenue path, TaxSpecialist must send `audit_report` to TaxVerifier")
            if d["specialist_audit"] is not None:
                return _reject(state, "TaxSpecialist audit report has already been sent")
            if not _contains_substantive_text(payload):
                return _reject(state, "TaxSpecialist audit report must be substantive")
            d["specialist_audit"] = payload
            s["messages"].append(message)
            return _accept(s, "Accepted tax audit report")

        return _reject(
            state,
            "On the standard path no TaxSpecialist message is required; no high-revenue audit is needed",
        )

    if sender == ROLE_VERIFIER:
        if d["path"] is None or d["path_notice_to_verifier"] is None:
            return _reject(state, "TaxVerifier must wait for RevenueAnalyst to identify the revenue path")
        if receiver != ROLE_REVENUE or label != "approval":
            return _reject(state, "TaxVerifier may only send `approval` to RevenueAnalyst")
        if d["verifier_approval"] is not None:
            return _reject(state, "TaxVerifier approval has already been sent")
        if not _starts_with_approval(payload):
            return _reject(state, "TaxVerifier approval must start with `Approved` or `Verified`")

        if d["path"] == "high":
            if d["specialist_audit"] is None:
                return _reject(state, "High revenue requires TaxSpecialist audit evidence before approval")
        elif d["path"] == "standard":
            pass
        else:
            return _reject(state, "Unknown revenue path")

        d["verifier_approval"] = payload
        s["messages"].append(message)
        return _accept(s, "Accepted TaxVerifier approval")

    if sender == ROLE_WRITER:
        if receiver != ROLE_FETCHER or label != "final_report":
            return _reject(state, "Writer may only send `final_report` to Fetcher")
        if d["final_report"] is not None:
            return _reject(state, "Final report has already been sent")
        if not _writer_ready(d):
            return _reject(
                state,
                "Writer must wait for branch context and both substantive analyses before delivering the final report",
            )
        if not _contains_substantive_text(payload):
            return _reject(state, "Final report must be substantive")
        d["final_report"] = payload
        s["messages"].append(message)
        return _accept(s, "Accepted final quarterly finance report")

    return _reject(state, f"No valid transition for sender {sender}")


def is_terminal(state) -> Dict[str, Any]:
    d = state.get("data", {})
    if d.get("final_report") is not None:
        return {"complete": True, "outcome": "Quarterly finance report delivered to Fetcher"}
    return {"complete": False, "outcome": "in_progress"}


def action_request(state, role) -> str:
    d = state.get("data", {})

    if role == ROLE_FETCHER:
        if d.get("revenue_amount") is None and d.get("expense_amount") is None:
            return (
                "Send one allowed message now. Either send to RevenueAnalyst with label `revenue_amount` "
                "and include the raw positive quarterly revenue number, or send to ExpenseAnalyst with label "
                "`expense_amount` and include the raw nonnegative quarterly expense number. State the numeric amount clearly."
            )
        if d.get("revenue_amount") is None:
            return (
                "Send to RevenueAnalyst with label `revenue_amount`. Payload must carry the raw positive quarterly revenue number."
            )
        if d.get("expense_amount") is None:
            return (
                "Send to ExpenseAnalyst with label `expense_amount`. Payload must carry the raw nonnegative quarterly expense number."
            )
        return "No send is currently accepted from you."

    if role == ROLE_EXPENSE:
        if d.get("expense_amount") is None:
            return "Wait for Fetcher to send you the raw expense amount."
        if d.get("expense_analysis_to_revenue") is None:
            return (
                "Send to RevenueAnalyst with label `expense_analysis`. Payload must provide a substantive expense analysis, "
                "including the analyzed numeric expense amount and useful context for combined revenue analysis."
            )
        if d.get("expense_analysis_to_writer") is None:
            return (
                "Send to Writer with label `expense_analysis`. Payload must provide a substantive expense analysis "
                "describing the expense amount, important trends, and relevant report context."
            )
        return "No send is currently accepted from you."

    if role == ROLE_REVENUE:
        if d.get("revenue_amount") is None:
            return "Wait for Fetcher to send the revenue amount."
        derived_path = _path_from_amount(d.get("revenue_amount"))
        path_name = "high-revenue" if derived_path == "high" else "standard"

        if d.get("path_notice_to_writer") is None:
            return (
                f"Send to Writer with label `path_notice`. Payload must clearly identify the {path_name} path "
                f"and the branch context for the report."
            )
        if d.get("path_notice_to_verifier") is None:
            if derived_path == "high":
                extra = "State that the high-revenue path applies and that TaxSpecialist audit evidence is required before approval."
            else:
                extra = "State that the standard path applies and no high-revenue audit is required."
            return (
                f"Send to TaxVerifier with label `path_notice`. Payload must clearly identify the {path_name} path. {extra}"
            )
        if d.get("path_notice_to_specialist") is None:
            if derived_path == "high":
                extra = "Request a substantive tax audit report to be sent to TaxVerifier."
            else:
                extra = "State that the standard path applies and no high-revenue audit is required."
            return (
                f"Send to TaxSpecialist with label `path_notice`. Payload must clearly identify the {path_name} path. {extra}"
            )
        if d.get("verifier_approval") is None:
            return "Wait for TaxVerifier's explicit approval."
        if d.get("expense_analysis_to_revenue") is None:
            return "Wait for ExpenseAnalyst's analyzed expense amount."
        if d.get("revenue_analysis") is None:
            return (
                "Send to Writer with label `revenue_analysis`. Payload must be a substantive revenue analysis sent after TaxVerifier approval, "
                "and it must include both the revenue amount and expense context."
            )
        return "No send is currently accepted from you."

    if role == ROLE_SPECIALIST:
        if d.get("path_notice_to_specialist") is None or d.get("path") is None:
            return "Wait for RevenueAnalyst to identify the revenue path."
        if d.get("path") == "high" and d.get("specialist_audit") is None:
            return (
                "Send to TaxVerifier with label `audit_report`. Payload must be a substantive tax audit report for the high-revenue case."
            )
        return "No send is currently accepted from you."

    if role == ROLE_VERIFIER:
        if d.get("path_notice_to_verifier") is None or d.get("path") is None:
            return "Wait for RevenueAnalyst to identify the revenue path."
        if d.get("path") == "high" and d.get("specialist_audit") is None:
            return "Wait for TaxSpecialist's substantive audit report before approving the high-revenue case."
        if d.get("verifier_approval") is None:
            return (
                "Send to RevenueAnalyst with label `approval`. Payload must start with `Approved` or `Verified` "
                "and explicitly approve the revenue analysis based on the completed evidence for the current path."
            )
        return "No send is currently accepted from you."

    if role == ROLE_WRITER:
        if not _branch_context_ready(d):
            return "Wait for RevenueAnalyst's `path_notice` identifying the branch context."
        if d.get("expense_analysis_to_writer") is None:
            return "Wait for ExpenseAnalyst's substantive expense analysis."
        if d.get("revenue_analysis") is None:
            return "Wait for RevenueAnalyst's approved substantive revenue analysis."
        if d.get("final_report") is None:
            return (
                "Send to Fetcher with label `final_report`. Payload must be one substantive quarterly finance report "
                "that combines both substantive analyses and the identified branch context."
            )
        return "No send is currently accepted from you."

    return "No action available."
