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

LABEL_REVENUE_AMOUNT = "revenue_amount"
LABEL_EXPENSE_AMOUNT = "expense_amount"
LABEL_EXPENSE_ANALYSIS = "expense_analysis"
LABEL_REVENUE_PATH = "revenue_path"
LABEL_TAX_AUDIT_REPORT = "tax_audit_report"
LABEL_TAX_NO_AUDIT = "tax_no_audit_needed"
LABEL_TAX_APPROVAL = "tax_approval"
LABEL_REVENUE_ANALYSIS = "revenue_analysis"
LABEL_FINAL_REPORT = "final_report"


def _roles(state: Dict[str, Any]) -> List[str]:
    return list(state.get("roles", []))


def _copy(state: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(state)


def _text(x: Any) -> str:
    return "" if x is None else str(x).strip()


def _nonempty(x: Any) -> bool:
    return _text(x) != ""


def _extract_number(text: Any) -> float | None:
    s = _text(text).replace(",", "")
    m = re.search(r"-?\$?\s*([0-9]+(?:\.[0-9]+)?)", s)
    if not m:
        return None
    try:
        return float(m.group(1))
    except Exception:
        return None


def _branch_from_revenue(value: float) -> str:
    return "high" if value > 50000 else "standard"


def _approval_prefix_ok(text: Any) -> bool:
    t = _text(text)
    return t.startswith("Approved") or t.startswith("Verified")


def _contains_any(text: Any, phrases: List[str]) -> bool:
    t = _text(text).lower()
    return any(p.lower() in t for p in phrases)


def _writer_ready(state: Dict[str, Any]) -> bool:
    wi = state["writer_inputs"]
    return bool(
        wi["path_received"]
        and wi["expense_analysis_received"]
        and wi["revenue_analysis_received"]
    )


def _set_diag(ns: Dict[str, Any], role: str, reason: str) -> None:
    ns.setdefault("diagnostic", {})
    ns["diagnostic"][role] = reason


def _record(ns: Dict[str, Any], sender: str, receiver: str, label: str, payload: str) -> None:
    ns.setdefault("messages", [])
    ns["messages"].append(
        {
            "sender": sender,
            "receiver": receiver,
            "label": label,
            "payload": payload,
        }
    )
    ns.setdefault("diagnostic", {})
    ns["diagnostic"][sender] = ""


def initial_state(config) -> Any:
    return {
        "case_id": config.get("case_id"),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "roles": list(config.get("roles", [])),
        "facts": {
            "revenue_amount": None,
            "expense_amount": None,
            "expense_nonnegative": None,
            "branch": None,
        },
        "deliveries": {
            "fetcher_to_revenue": False,
            "fetcher_to_expense": False,
            "expense_to_revenue": False,
            "expense_to_writer": False,
            "path_to_verifier": False,
            "path_to_writer": False,
            "path_to_specialist": False,
            "specialist_to_verifier": False,
            "specialist_no_audit": False,
            "verifier_approval": False,
            "revenue_to_writer_analysis": False,
            "writer_to_fetcher": False,
        },
        "writer_inputs": {
            "path_received": False,
            "expense_analysis_received": False,
            "revenue_analysis_received": False,
        },
        "diagnostic": {},
        "messages": [],
    }


def eligible_roles(state) -> List[str]:
    roles = set(_roles(state))
    d = state["deliveries"]
    branch = state["facts"]["branch"]
    out: List[str] = []

    if d["writer_to_fetcher"]:
        return []

    if ROLE_FETCHER in roles and (
        not d["fetcher_to_revenue"] or not d["fetcher_to_expense"]
    ):
        out.append(ROLE_FETCHER)

    if ROLE_EXPENSE in roles and d["fetcher_to_expense"] and (
        not d["expense_to_revenue"] or not d["expense_to_writer"]
    ):
        out.append(ROLE_EXPENSE)

    revenue_can_send_path = (
        d["fetcher_to_revenue"]
        and d["expense_to_revenue"]
        and (
            not d["path_to_verifier"]
            or not d["path_to_writer"]
            or (branch == "high" and not d["path_to_specialist"])
        )
    )
    revenue_can_send_analysis = d["verifier_approval"] and not d["revenue_to_writer_analysis"]
    if ROLE_REVENUE in roles and (revenue_can_send_path or revenue_can_send_analysis):
        out.append(ROLE_REVENUE)

    if (
        ROLE_SPECIALIST in roles
        and branch == "high"
        and d["path_to_specialist"]
        and not d["specialist_to_verifier"]
    ):
        out.append(ROLE_SPECIALIST)

    if ROLE_VERIFIER in roles and not d["verifier_approval"] and d["path_to_verifier"]:
        if branch == "standard":
            out.append(ROLE_VERIFIER)
        elif branch == "high" and d["specialist_to_verifier"]:
            out.append(ROLE_VERIFIER)

    if ROLE_WRITER in roles and not d["writer_to_fetcher"] and _writer_ready(state):
        out.append(ROLE_WRITER)

    seen = set()
    result = []
    for r in out:
        if r in roles and r not in seen:
            seen.add(r)
            result.append(r)
    return result


def evaluate(state, message) -> Dict[str, Any]:
    s = state
    msg = message or {}
    sender = msg.get("sender")
    receiver = msg.get("receiver")
    label = msg.get("label")
    payload = _text(msg.get("payload"))

    if sender not in _roles(s):
        return {"accepted": False, "reason": f"Unknown sender {sender}.", "state": s}
    if receiver not in _roles(s):
        return {"accepted": False, "reason": f"Unknown receiver {receiver}.", "state": s}
    if sender == receiver:
        return {"accepted": False, "reason": "Sender and receiver must differ.", "state": s}
    if sender not in eligible_roles(s):
        return {"accepted": False, "reason": f"{sender} is not eligible to send now.", "state": s}
    if not _nonempty(label):
        return {"accepted": False, "reason": "Missing label.", "state": s}

    ns = _copy(s)
    d = ns["deliveries"]
    facts = ns["facts"]

    if sender == ROLE_FETCHER:
        if receiver == ROLE_REVENUE and label == LABEL_REVENUE_AMOUNT:
            if d["fetcher_to_revenue"]:
                reason = "Revenue amount already sent to RevenueAnalyst."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            value = _extract_number(payload)
            if value is None:
                reason = "Revenue payload must include a numeric amount."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            if value <= 0:
                reason = "Revenue must be positive."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            facts["revenue_amount"] = value
            facts["branch"] = _branch_from_revenue(value)
            d["fetcher_to_revenue"] = True
            _record(ns, sender, receiver, label, payload)
            return {"accepted": True, "reason": "Accepted revenue amount.", "state": ns}

        if receiver == ROLE_EXPENSE and label == LABEL_EXPENSE_AMOUNT:
            if d["fetcher_to_expense"]:
                reason = "Expense amount already sent to ExpenseAnalyst."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            value = _extract_number(payload)
            if value is None:
                reason = "Expense payload must include a numeric amount."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            if value < 0:
                reason = "Expense must be nonnegative."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            facts["expense_amount"] = value
            facts["expense_nonnegative"] = True
            d["fetcher_to_expense"] = True
            _record(ns, sender, receiver, label, payload)
            return {"accepted": True, "reason": "Accepted expense amount.", "state": ns}

        reason = (
            "Fetcher may only send revenue_amount to RevenueAnalyst or "
            "expense_amount to ExpenseAnalyst."
        )
        _set_diag(ns, sender, reason)
        return {"accepted": False, "reason": reason, "state": s}

    if sender == ROLE_EXPENSE:
        if not d["fetcher_to_expense"]:
            reason = "ExpenseAnalyst must wait for Fetcher's raw expense amount."
            _set_diag(ns, sender, reason)
            return {"accepted": False, "reason": reason, "state": s}

        if receiver == ROLE_REVENUE and label == LABEL_EXPENSE_AMOUNT:
            if d["expense_to_revenue"]:
                reason = "Analyzed expense already sent to RevenueAnalyst."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            value = _extract_number(payload)
            if value is None:
                reason = "Analyzed expense payload must include a numeric amount."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            if value < 0:
                reason = "Analyzed expense must be nonnegative."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            facts["expense_amount"] = value
            facts["expense_nonnegative"] = True
            d["expense_to_revenue"] = True
            _record(ns, sender, receiver, label, payload)
            return {"accepted": True, "reason": "Accepted analyzed expense for RevenueAnalyst.", "state": ns}

        if receiver == ROLE_WRITER and label == LABEL_EXPENSE_ANALYSIS:
            if d["expense_to_writer"]:
                reason = "Expense analysis already sent to Writer."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            if not _nonempty(payload):
                reason = "Expense analysis must be substantive."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            d["expense_to_writer"] = True
            ns["writer_inputs"]["expense_analysis_received"] = True
            _record(ns, sender, receiver, label, payload)
            return {"accepted": True, "reason": "Accepted expense analysis for Writer.", "state": ns}

        reason = (
            "ExpenseAnalyst may only send expense_amount to RevenueAnalyst or "
            "expense_analysis to Writer."
        )
        _set_diag(ns, sender, reason)
        return {"accepted": False, "reason": reason, "state": s}

    if sender == ROLE_REVENUE:
        if receiver in (ROLE_VERIFIER, ROLE_WRITER, ROLE_SPECIALIST) and label == LABEL_REVENUE_PATH:
            if not d["fetcher_to_revenue"]:
                reason = "RevenueAnalyst must wait for revenue amount from Fetcher."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            if not d["expense_to_revenue"]:
                reason = "RevenueAnalyst must wait for analyzed expense from ExpenseAnalyst."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}

            branch = facts["branch"]
            low = payload.lower()

            if branch == "high":
                if "high" not in low:
                    reason = "Path notice must identify the high-revenue path."
                    _set_diag(ns, sender, reason)
                    return {"accepted": False, "reason": reason, "state": s}
            else:
                if not (
                    "standard" in low
                    or "no high-revenue audit" in low
                    or "no audit" in low
                ):
                    reason = "Path notice must identify the standard path or state that no high-revenue audit is required."
                    _set_diag(ns, sender, reason)
                    return {"accepted": False, "reason": reason, "state": s}

            if receiver == ROLE_VERIFIER:
                if d["path_to_verifier"]:
                    reason = "Revenue path already sent to TaxVerifier."
                    _set_diag(ns, sender, reason)
                    return {"accepted": False, "reason": reason, "state": s}
                d["path_to_verifier"] = True
                _record(ns, sender, receiver, label, payload)
                return {"accepted": True, "reason": "Accepted revenue path for TaxVerifier.", "state": ns}

            if receiver == ROLE_WRITER:
                if d["path_to_writer"]:
                    reason = "Revenue path already sent to Writer."
                    _set_diag(ns, sender, reason)
                    return {"accepted": False, "reason": reason, "state": s}
                d["path_to_writer"] = True
                ns["writer_inputs"]["path_received"] = True
                _record(ns, sender, receiver, label, payload)
                return {"accepted": True, "reason": "Accepted revenue path for Writer.", "state": ns}

            if receiver == ROLE_SPECIALIST:
                if branch != "high":
                    reason = "TaxSpecialist is contacted only on the high-revenue path."
                    _set_diag(ns, sender, reason)
                    return {"accepted": False, "reason": reason, "state": s}
                if d["path_to_specialist"]:
                    reason = "Revenue path already sent to TaxSpecialist."
                    _set_diag(ns, sender, reason)
                    return {"accepted": False, "reason": reason, "state": s}
                d["path_to_specialist"] = True
                _record(ns, sender, receiver, label, payload)
                return {"accepted": True, "reason": "Accepted high-revenue path for TaxSpecialist.", "state": ns}

        if receiver == ROLE_WRITER and label == LABEL_REVENUE_ANALYSIS:
            if d["revenue_to_writer_analysis"]:
                reason = "Revenue analysis already sent to Writer."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            if not d["verifier_approval"]:
                reason = "RevenueAnalyst must wait for TaxVerifier's explicit approval."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            if not _nonempty(payload):
                reason = "Revenue analysis must be substantive."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            d["revenue_to_writer_analysis"] = True
            ns["writer_inputs"]["revenue_analysis_received"] = True
            _record(ns, sender, receiver, label, payload)
            return {"accepted": True, "reason": "Accepted revenue analysis for Writer.", "state": ns}

        reason = (
            "RevenueAnalyst may send revenue_path to TaxVerifier and Writer, "
            "and to TaxSpecialist only on the high-revenue path; after TaxVerifier approval "
            "RevenueAnalyst may send revenue_analysis to Writer."
        )
        _set_diag(ns, sender, reason)
        return {"accepted": False, "reason": reason, "state": s}

    if sender == ROLE_SPECIALIST:
        if facts["branch"] != "high":
            reason = "TaxSpecialist is not needed on the standard path."
            _set_diag(ns, sender, reason)
            return {"accepted": False, "reason": reason, "state": s}
        if not d["path_to_specialist"]:
            reason = "TaxSpecialist must wait for RevenueAnalyst's high-revenue path request."
            _set_diag(ns, sender, reason)
            return {"accepted": False, "reason": reason, "state": s}
        if receiver == ROLE_VERIFIER and label == LABEL_TAX_AUDIT_REPORT:
            if d["specialist_to_verifier"]:
                reason = "Tax audit report already sent to TaxVerifier."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            if not _nonempty(payload):
                reason = "Tax audit report must be substantive."
                _set_diag(ns, sender, reason)
                return {"accepted": False, "reason": reason, "state": s}
            d["specialist_to_verifier"] = True
            _record(ns, sender, receiver, label, payload)
            return {"accepted": True, "reason": "Accepted tax audit report.", "state": ns}

        reason = "TaxSpecialist may only send tax_audit_report to TaxVerifier on the high-revenue path."
        _set_diag(ns, sender, reason)
        return {"accepted": False, "reason": reason, "state": s}

    if sender == ROLE_VERIFIER:
        if receiver != ROLE_REVENUE or label != LABEL_TAX_APPROVAL:
            reason = "TaxVerifier may only send tax_approval to RevenueAnalyst."
            _set_diag(ns, sender, reason)
            return {"accepted": False, "reason": reason, "state": s}
        if d["verifier_approval"]:
            reason = "Tax approval already sent."
            _set_diag(ns, sender, reason)
            return {"accepted": False, "reason": reason, "state": s}
        if not d["path_to_verifier"]:
            reason = "TaxVerifier must wait for RevenueAnalyst's path notice."
            _set_diag(ns, sender, reason)
            return {"accepted": False, "reason": reason, "state": s}
        if facts["branch"] == "high" and not d["specialist_to_verifier"]:
            reason = "High-revenue approval requires TaxSpecialist's substantive audit report."
            _set_diag(ns, sender, reason)
            return {"accepted": False, "reason": reason, "state": s}
        if not _approval_prefix_ok(payload):
            reason = "Approval must start with `Approved` or `Verified`."
            _set_diag(ns, sender, reason)
            return {"accepted": False, "reason": reason, "state": s}
        d["verifier_approval"] = True
        _record(ns, sender, receiver, label, payload)
        return {"accepted": True, "reason": "Accepted TaxVerifier approval.", "state": ns}

    if sender == ROLE_WRITER:
        if receiver != ROLE_FETCHER or label != LABEL_FINAL_REPORT:
            reason = "Writer may only send final_report to Fetcher."
            _set_diag(ns, sender, reason)
            return {"accepted": False, "reason": reason, "state": s}
        if d["writer_to_fetcher"]:
            reason = "Final report already sent."
            _set_diag(ns, sender, reason)
            return {"accepted": False, "reason": reason, "state": s}
        if not _writer_ready(ns):
            reason = "Writer must wait for branch context and both substantive analyses."
            _set_diag(ns, sender, reason)
            return {"accepted": False, "reason": reason, "state": s}
        if not _nonempty(payload):
            reason = "Final report must be substantive."
            _set_diag(ns, sender, reason)
            return {"accepted": False, "reason": reason, "state": s}
        d["writer_to_fetcher"] = True
        _record(ns, sender, receiver, label, payload)
        return {"accepted": True, "reason": "Accepted final report.", "state": ns}

    reason = f"No allowed transition for sender {sender}."
    _set_diag(ns, sender, reason)
    return {"accepted": False, "reason": reason, "state": s}


def is_terminal(state) -> Dict[str, Any]:
    complete = bool(state["deliveries"]["writer_to_fetcher"])
    return {"complete": complete, "outcome": "completed" if complete else "incomplete"}


def action_request(state, role) -> str:
    d = state["deliveries"]
    facts = state["facts"]
    wi = state["writer_inputs"]
    diag = state.get("diagnostic", {}).get(role, "")
    prefix = f"Previous rejection: {diag}\n" if diag else ""

    if role == ROLE_FETCHER:
        options = []
        if not d["fetcher_to_revenue"]:
            options.append(
                f"Send to {ROLE_REVENUE} with label `{LABEL_REVENUE_AMOUNT}`. "
                "Payload must contain the positive quarterly revenue amount as a numeric value."
            )
        if not d["fetcher_to_expense"]:
            options.append(
                f"Send to {ROLE_EXPENSE} with label `{LABEL_EXPENSE_AMOUNT}`. "
                "Payload must contain the nonnegative quarterly expense amount as a numeric value."
            )
        if options:
            return prefix + "Provide the raw finance inputs now.\n" + "\n".join(options)
        return prefix + f"No send is accepted from you now. Wait for {ROLE_WRITER}'s completed quarterly report."

    if role == ROLE_EXPENSE:
        if not d["fetcher_to_expense"]:
            return prefix + f"Wait for {ROLE_FETCHER} to send the raw expense amount."
        options = []
        if not d["expense_to_revenue"]:
            options.append(
                f"Send to {ROLE_REVENUE} with label `{LABEL_EXPENSE_AMOUNT}`. "
                "Payload must contain the analyzed numeric expense amount and it must be nonnegative."
            )
        if not d["expense_to_writer"]:
            options.append(
                f"Send to {ROLE_WRITER} with label `{LABEL_EXPENSE_ANALYSIS}`. "
                "Payload must be a substantive expense analysis describing the expense amount, important trends, and relevant report context."
            )
        return prefix + "\n".join(options)

    if role == ROLE_REVENUE:
        if not d["fetcher_to_revenue"]:
            return prefix + f"Wait for {ROLE_FETCHER} to send the revenue amount."
        if not d["expense_to_revenue"]:
            return prefix + f"Wait for {ROLE_EXPENSE} to send the analyzed expense amount."
        branch = facts["branch"]
        options = []
        if not d["path_to_verifier"]:
            if branch == "high":
                options.append(
                    f"Send to {ROLE_VERIFIER} with label `{LABEL_REVENUE_PATH}`. "
                    "Payload must identify the high-revenue path and indicate that high-revenue audit evidence is required."
                )
            else:
                options.append(
                    f"Send to {ROLE_VERIFIER} with label `{LABEL_REVENUE_PATH}`. "
                    "Payload must identify the standard path and state that no high-revenue audit is required."
                )
        if not d["path_to_writer"]:
            if branch == "high":
                options.append(
                    f"Send to {ROLE_WRITER} with label `{LABEL_REVENUE_PATH}`. "
                    "Payload must identify the high-revenue path for report context."
                )
            else:
                options.append(
                    f"Send to {ROLE_WRITER} with label `{LABEL_REVENUE_PATH}`. "
                    "Payload must identify the standard path or state that no high-revenue audit is required."
                )
        if branch == "high" and not d["path_to_specialist"]:
            options.append(
                f"Send to {ROLE_SPECIALIST} with label `{LABEL_REVENUE_PATH}`. "
                "Payload must identify the high-revenue path and request a substantive tax audit report to TaxVerifier."
            )
        if d["verifier_approval"] and not d["revenue_to_writer_analysis"]:
            options.append(
                f"Send to {ROLE_WRITER} with label `{LABEL_REVENUE_ANALYSIS}`. "
                "Payload must be a substantive revenue analysis sent after TaxVerifier approval and must include revenue and expense context."
            )
        return prefix + "\n".join(options)

    if role == ROLE_SPECIALIST:
        if facts["branch"] != "high":
            return prefix + "No send is accepted from you now."
        if not d["path_to_specialist"]:
            return prefix + f"Wait for {ROLE_REVENUE} to identify the high-revenue path and request your audit."
        return (
            prefix
            + f"Send to {ROLE_VERIFIER} with label `{LABEL_TAX_AUDIT_REPORT}`. "
            "Payload must be a substantive audit report for the high-revenue case."
        )

    if role == ROLE_VERIFIER:
        if not d["path_to_verifier"]:
            return prefix + f"Wait for {ROLE_REVENUE}'s revenue path notice."
        if facts["branch"] == "high" and not d["specialist_to_verifier"]:
            return prefix + f"Wait for {ROLE_SPECIALIST}'s substantive audit report."
        return (
            prefix
            + f"Send to {ROLE_REVENUE} with label `{LABEL_TAX_APPROVAL}`. "
            "Payload must explicitly approve or verify the evidence and must start with `Approved` or `Verified`."
        )

    if role == ROLE_WRITER:
        if not wi["path_received"]:
            return prefix + f"Wait for {ROLE_REVENUE}'s path notice."
        if not wi["expense_analysis_received"]:
            return prefix + f"Wait for {ROLE_EXPENSE}'s substantive expense analysis."
        if not wi["revenue_analysis_received"]:
            return prefix + f"Wait for {ROLE_REVENUE}'s substantive approved revenue analysis."
        return (
            prefix
            + f"Send to {ROLE_FETCHER} with label `{LABEL_FINAL_REPORT}`. "
            "Payload must be one substantive quarterly finance report composed from the branch context and both substantive analyses."
        )

    return prefix + "No action available."
