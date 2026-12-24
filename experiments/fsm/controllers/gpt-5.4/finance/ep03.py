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


def _deepcopy(x: Any) -> Any:
    return copy.deepcopy(x)


def _text(x: Any) -> str:
    return "" if x is None else str(x).strip()


def _lower(x: Any) -> str:
    return _text(x).lower()


def _extract_amount(text: str):
    if not text:
        return None
    m = re.search(r"([-+]?)\s*\$?\s*(\d[\d,]*(?:\.\d+)?)", text)
    if not m:
        return None
    sign = -1 if m.group(1) == "-" else 1
    try:
        return sign * float(m.group(2).replace(",", ""))
    except Exception:
        return None


def _contains_number(text: str) -> bool:
    return re.search(r"[-+]?\s*\$?\s*\d[\d,]*(?:\.\d+)?", text or "") is not None


def _starts_with_approved_or_verified(text: str) -> bool:
    return bool(re.match(r"^(Approved|Verified)\b", _text(text)))


def _is_substantive(text: str, min_len: int = 20) -> bool:
    return len(_text(text)) >= min_len


def _mentions_high_revenue(text: str) -> bool:
    t = _lower(text)
    return "high" in t and "revenue" in t


def _mentions_standard(text: str) -> bool:
    return "standard" in _lower(text)


def _mentions_no_audit_required(text: str) -> bool:
    t = _lower(text)
    return "no" in t and "audit" in t and "required" in t


def _mentions_audit_request(text: str) -> bool:
    t = _lower(text)
    return "audit" in t and ROLE_SPECIALIST.lower() in t and ROLE_VERIFIER.lower() in t


def _receivers_list(receiver: Any) -> List[str]:
    if isinstance(receiver, list):
        return list(receiver)
    return [receiver]


def _same_receivers(actual: Any, expected: List[str]) -> bool:
    actual_list = _receivers_list(actual)
    return sorted(actual_list) == sorted(expected)


def _declared_roles(config_roles: List[str]) -> List[str]:
    seen = set()
    out = []
    for r in config_roles or []:
        if r in ALL_ROLES and r not in seen:
            out.append(r)
            seen.add(r)
    return out


def initial_state(config) -> Any:
    roles = _declared_roles(config.get("roles", []))
    return {
        "case_id": config.get("case_id"),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "roles": roles,
        "intent": "Produce a Quarterly Finance Report from fetched revenue and expense data. Revenue above $50,000 requires a TaxSpecialist audit. Standard revenue does not. TaxVerifier must explicitly approve every revenue analysis. Writer must receive both substantive analyses before delivering the final report.",
        "unchanged_C1_skills": {
            "Fetcher": "# Fetcher\r\n\r\nRetrieve accurate quarterly revenue and expense totals from the financial\r\nsources. Send the revenue amount to RevenueAnalyst. Send the expense amount to\r\nExpenseAnalyst. Use positive revenue and nonnegative expense values.\r\n\r\nAfter you provide both inputs, wait for Writer to deliver the completed\r\nquarterly report. Do not invent an analysis or approve the report yourself.\r\n",
            "RevenueAnalyst": "# RevenueAnalyst\r\n\r\nWait for the revenue amount from Fetcher and the analyzed expense amount from\r\nExpenseAnalyst. Revenue above $50,000 uses the high-revenue path. Revenue at or\r\nbelow $50,000 uses the standard path.\r\n\r\nTell TaxVerifier, Writer, and TaxSpecialist which path applies. On the\r\nhigh-revenue path, ask TaxSpecialist to send a substantive audit report to\r\nTaxVerifier. On the standard path, state that no high-revenue audit is required.\r\n\r\nWait for TaxVerifier's explicit approval. Then send Writer a substantive\r\nrevenue analysis that includes the revenue and expense context. Never send the\r\nfinal analysis before approval.\r\n",
            "ExpenseAnalyst": "# ExpenseAnalyst\r\n\r\nWait for the raw expense amount from Fetcher. Confirm that it is nonnegative.\r\nSend the analyzed numeric expense amount to RevenueAnalyst for combined\r\nanalysis.\r\n\r\nAlso send Writer a substantive expense analysis. Describe the expense amount,\r\nimportant trends, and relevant report context. Do not approve revenue or\r\nproduce the final report.\r\n",
            "Writer": "# Writer\r\n\r\nWait for RevenueAnalyst to identify the high-revenue or standard path. Also\r\nwait for substantive revenue and expense analyses.\r\n\r\nTreat the revenue analysis as approved only when RevenueAnalyst sends it after\r\nTaxVerifier's decision. Compose one substantive quarterly report from both\r\nanalyses and the branch context. Deliver that report to Fetcher. Do not deliver\r\nan incomplete report.\r\n",
            "TaxVerifier": "# TaxVerifier\r\n\r\nWait for RevenueAnalyst to identify the revenue path. For high revenue, wait\r\nfor TaxSpecialist's substantive audit report. For standard revenue, confirm\r\nthat the threshold does not require that audit.\r\n\r\nReturn one explicit approval only when the evidence is complete and\r\nconsistent. Start the response with `Approved` or `Verified`. Never approve\r\nyour own work.\r\n",
            "TaxSpecialist": "# TaxSpecialist\r\n\r\nWait for RevenueAnalyst to identify the revenue path. If revenue exceeds\r\n$50,000, perform the requested tax audit and return a substantive audit report\r\nto TaxVerifier.\r\n\r\nIf revenue is at or below $50,000, acknowledge that the standard path needs no\r\nhigh-revenue audit. Do not issue TaxVerifier's approval or write the final\r\nreport.\r\n",
        },
        "facts": {
            "revenue_amount": None,
            "expense_amount": None,
            "branch": None,
            "branch_payload": None,
            "expense_analysis_to_revenue": None,
            "expense_analysis_to_writer": None,
            "tax_audit": None,
            "verifier_approval": None,
            "revenue_analysis": None,
            "final_report": None,
        },
        "sent": {
            "fetcher_to_revenue": False,
            "fetcher_to_expense": False,
            "expense_to_revenue": False,
            "expense_to_writer": False,
            "revenue_branch_notice": False,
            "specialist_to_verifier": False,
            "verifier_to_revenue": False,
            "revenue_to_writer": False,
            "writer_to_fetcher": False,
        },
        "history": [],
    }


def eligible_roles(state) -> List[str]:
    roles = set(state.get("roles", []))
    sent = state.get("sent", {})
    facts = state.get("facts", {})
    out: List[str] = []

    if ROLE_FETCHER in roles:
        if not sent.get("fetcher_to_revenue"):
            out.append(ROLE_FETCHER)
        if not sent.get("fetcher_to_expense"):
            out.append(ROLE_FETCHER)

    if ROLE_EXPENSE in roles:
        if sent.get("fetcher_to_expense"):
            if not sent.get("expense_to_revenue"):
                out.append(ROLE_EXPENSE)
            if not sent.get("expense_to_writer"):
                out.append(ROLE_EXPENSE)

    if ROLE_REVENUE in roles:
        if sent.get("fetcher_to_revenue") and sent.get("expense_to_revenue"):
            if not sent.get("revenue_branch_notice"):
                out.append(ROLE_REVENUE)
            elif sent.get("verifier_to_revenue") and not sent.get("revenue_to_writer"):
                out.append(ROLE_REVENUE)

    if ROLE_SPECIALIST in roles:
        if sent.get("revenue_branch_notice") and facts.get("branch") == "high" and not sent.get("specialist_to_verifier"):
            out.append(ROLE_SPECIALIST)

    if ROLE_VERIFIER in roles:
        if sent.get("revenue_branch_notice") and not sent.get("verifier_to_revenue"):
            if facts.get("branch") == "standard":
                out.append(ROLE_VERIFIER)
            elif facts.get("branch") == "high" and sent.get("specialist_to_verifier"):
                out.append(ROLE_VERIFIER)

    if ROLE_WRITER in roles:
        if sent.get("revenue_branch_notice") and sent.get("expense_to_writer") and sent.get("revenue_to_writer") and not sent.get("writer_to_fetcher"):
            out.append(ROLE_WRITER)

    seen = set()
    final = []
    for r in out:
        if r not in seen:
            final.append(r)
            seen.add(r)
    return final


def evaluate(state, message) -> Dict[str, Any]:
    original = _deepcopy(state)
    new_state = _deepcopy(state)

    sender = message.get("sender")
    receiver = message.get("receiver")
    label = _text(message.get("label"))
    payload = _text(message.get("payload"))

    if sender not in new_state.get("roles", []):
        return {"accepted": False, "reason": f"Unknown or undeclared sender: {sender}", "state": original}

    if sender not in eligible_roles(new_state):
        return {"accepted": False, "reason": f"{sender} is not eligible to send now.", "state": original}

    sent = new_state["sent"]
    facts = new_state["facts"]

    def accept():
        new_state["history"].append(
            {
                "sender": sender,
                "receiver": receiver,
                "label": label,
                "payload": payload,
            }
        )
        return {"accepted": True, "reason": "accepted", "state": new_state}

    if sender == ROLE_FETCHER:
        if not sent["fetcher_to_revenue"]:
            if not _same_receivers(receiver, [ROLE_REVENUE]):
                return {"accepted": False, "reason": "Fetcher may send revenue only to RevenueAnalyst.", "state": original}
            if label not in ("RevenueAmount", "RevenueData", "Revenue"):
                return {"accepted": False, "reason": "Fetcher must use a revenue amount message label.", "state": original}
            amount = _extract_amount(payload)
            if amount is None:
                return {"accepted": False, "reason": "Revenue payload must contain a numeric amount.", "state": original}
            if amount <= 0:
                return {"accepted": False, "reason": "Revenue must be positive.", "state": original}
            facts["revenue_amount"] = amount
            sent["fetcher_to_revenue"] = True
            return accept()

        if not sent["fetcher_to_expense"]:
            if not _same_receivers(receiver, [ROLE_EXPENSE]):
                return {"accepted": False, "reason": "Fetcher may send expense only to ExpenseAnalyst.", "state": original}
            if label not in ("ExpenseAmount", "ExpenseData", "Expense"):
                return {"accepted": False, "reason": "Fetcher must use an expense amount message label.", "state": original}
            amount = _extract_amount(payload)
            if amount is None:
                return {"accepted": False, "reason": "Expense payload must contain a numeric amount.", "state": original}
            if amount < 0:
                return {"accepted": False, "reason": "Expense must be nonnegative.", "state": original}
            facts["expense_amount"] = amount
            sent["fetcher_to_expense"] = True
            return accept()

        return {"accepted": False, "reason": "Fetcher must wait for the final report.", "state": original}

    if sender == ROLE_EXPENSE:
        if not sent["fetcher_to_expense"]:
            return {"accepted": False, "reason": "ExpenseAnalyst must wait for Fetcher's raw expense amount.", "state": original}

        if not sent["expense_to_revenue"]:
            if not _same_receivers(receiver, [ROLE_REVENUE]):
                return {"accepted": False, "reason": "ExpenseAnalyst may send the analyzed expense amount only to RevenueAnalyst now.", "state": original}
            if label not in ("ExpenseAnalysis", "AnalyzedExpense", "ExpenseAmount"):
                return {"accepted": False, "reason": "Use an analyzed expense message label for RevenueAnalyst.", "state": original}
            if facts["expense_amount"] is None:
                return {"accepted": False, "reason": "Missing expense amount in state.", "state": original}
            if facts["expense_amount"] < 0:
                return {"accepted": False, "reason": "Expense amount must be nonnegative.", "state": original}
            if not _contains_number(payload):
                return {"accepted": False, "reason": "Analyzed expense payload must include the numeric expense amount.", "state": original}
            facts["expense_analysis_to_revenue"] = payload
            sent["expense_to_revenue"] = True
            return accept()

        if not sent["expense_to_writer"]:
            if not _same_receivers(receiver, [ROLE_WRITER]):
                return {"accepted": False, "reason": "ExpenseAnalyst may send the substantive expense analysis only to Writer now.", "state": original}
            if label not in ("ExpenseAnalysis", "ExpenseReport", "ExpenseContext"):
                return {"accepted": False, "reason": "Use a substantive expense analysis label for Writer.", "state": original}
            if not _is_substantive(payload, 20):
                return {"accepted": False, "reason": "Expense analysis to Writer must be substantive.", "state": original}
            if not _contains_number(payload):
                return {"accepted": False, "reason": "Expense analysis to Writer must include the expense amount.", "state": original}
            facts["expense_analysis_to_writer"] = payload
            sent["expense_to_writer"] = True
            return accept()

        return {"accepted": False, "reason": "ExpenseAnalyst has no remaining allowed sends.", "state": original}

    if sender == ROLE_REVENUE:
        if not sent["revenue_branch_notice"]:
            if not sent["fetcher_to_revenue"] or not sent["expense_to_revenue"]:
                return {"accepted": False, "reason": "RevenueAnalyst must wait for revenue from Fetcher and analyzed expense from ExpenseAnalyst.", "state": original}
            if not _same_receivers(receiver, [ROLE_VERIFIER, ROLE_WRITER, ROLE_SPECIALIST]):
                return {"accepted": False, "reason": "RevenueAnalyst must notify TaxVerifier, Writer, and TaxSpecialist together of the revenue path.", "state": original}
            if label not in ("RevenuePath", "BranchNotice", "RevenueBranch"):
                return {"accepted": False, "reason": "Use a revenue path notification label.", "state": original}
            revenue = facts.get("revenue_amount")
            if revenue is None:
                return {"accepted": False, "reason": "Missing revenue amount.", "state": original}

            branch = "high" if revenue > 50000 else "standard"

            if branch == "high":
                if not _mentions_high_revenue(payload):
                    return {"accepted": False, "reason": "High-revenue path notice must say the high-revenue path applies.", "state": original}
                if not _mentions_audit_request(payload):
                    return {"accepted": False, "reason": "High-revenue path notice must ask TaxSpecialist to send a substantive audit report to TaxVerifier.", "state": original}
            else:
                if not _mentions_standard(payload):
                    return {"accepted": False, "reason": "Standard-path notice must say the standard path applies.", "state": original}
                if not _mentions_no_audit_required(payload):
                    return {"accepted": False, "reason": "Standard-path notice must explicitly state that no high-revenue audit is required.", "state": original}

            facts["branch"] = branch
            facts["branch_payload"] = payload
            sent["revenue_branch_notice"] = True
            return accept()

        if not sent["verifier_to_revenue"]:
            return {"accepted": False, "reason": "RevenueAnalyst must wait for TaxVerifier's explicit approval before sending revenue analysis to Writer.", "state": original}

        if not sent["revenue_to_writer"]:
            if not _same_receivers(receiver, [ROLE_WRITER]):
                return {"accepted": False, "reason": "RevenueAnalyst may send the approved substantive revenue analysis only to Writer now.", "state": original}
            if label not in ("RevenueAnalysis", "ApprovedRevenueAnalysis", "RevenueReport"):
                return {"accepted": False, "reason": "Use a substantive revenue analysis label.", "state": original}
            if not _is_substantive(payload, 20):
                return {"accepted": False, "reason": "Revenue analysis must be substantive.", "state": original}
            if not _contains_number(payload):
                return {"accepted": False, "reason": "Revenue analysis must include numeric revenue or expense context.", "state": original}
            facts["revenue_analysis"] = payload
            sent["revenue_to_writer"] = True
            return accept()

        return {"accepted": False, "reason": "RevenueAnalyst has no remaining allowed sends.", "state": original}

    if sender == ROLE_SPECIALIST:
        if not sent["revenue_branch_notice"]:
            return {"accepted": False, "reason": "TaxSpecialist must wait for RevenueAnalyst's revenue-path notice.", "state": original}
        if facts.get("branch") != "high":
            return {"accepted": False, "reason": "TaxSpecialist may send an audit report only on the high-revenue path.", "state": original}
        if sent["specialist_to_verifier"]:
            return {"accepted": False, "reason": "TaxSpecialist audit report has already been sent.", "state": original}
        if not _same_receivers(receiver, [ROLE_VERIFIER]):
            return {"accepted": False, "reason": "TaxSpecialist must send the substantive audit report to TaxVerifier.", "state": original}
        if label not in ("TaxAudit", "AuditReport", "TaxAuditReport"):
            return {"accepted": False, "reason": "Use a tax audit report label.", "state": original}
        if not _is_substantive(payload, 20):
            return {"accepted": False, "reason": "Tax audit report must be substantive.", "state": original}
        facts["tax_audit"] = payload
        sent["specialist_to_verifier"] = True
        return accept()

    if sender == ROLE_VERIFIER:
        if not sent["revenue_branch_notice"]:
            return {"accepted": False, "reason": "TaxVerifier must wait for RevenueAnalyst's revenue-path notice.", "state": original}
        if sent["verifier_to_revenue"]:
            return {"accepted": False, "reason": "TaxVerifier has already sent approval.", "state": original}
        if not _same_receivers(receiver, [ROLE_REVENUE]):
            return {"accepted": False, "reason": "TaxVerifier must send approval only to RevenueAnalyst.", "state": original}
        if label not in ("Approval", "VerifiedApproval", "TaxApproval"):
            return {"accepted": False, "reason": "Use an approval label.", "state": original}
        if not _starts_with_approved_or_verified(payload):
            return {"accepted": False, "reason": "Approval payload must start with 'Approved' or 'Verified'.", "state": original}

        branch = facts.get("branch")
        if branch == "high":
            if not sent["specialist_to_verifier"]:
                return {"accepted": False, "reason": "High-revenue approval requires TaxSpecialist's substantive audit report first.", "state": original}
        elif branch == "standard":
            if not _mentions_no_audit_required(facts.get("branch_payload", "")):
                return {"accepted": False, "reason": "Standard-path approval requires prior confirmation that no high-revenue audit is required.", "state": original}
        else:
            return {"accepted": False, "reason": "Revenue branch is unknown; TaxVerifier cannot approve.", "state": original}

        facts["verifier_approval"] = payload
        sent["verifier_to_revenue"] = True
        return accept()

    if sender == ROLE_WRITER:
        if not sent["revenue_branch_notice"]:
            return {"accepted": False, "reason": "Writer must wait for RevenueAnalyst's branch identification.", "state": original}
        if not sent["expense_to_writer"]:
            return {"accepted": False, "reason": "Writer must wait for ExpenseAnalyst's substantive expense analysis.", "state": original}
        if not sent["revenue_to_writer"]:
            return {"accepted": False, "reason": "Writer must wait for RevenueAnalyst's approved substantive revenue analysis.", "state": original}
        if sent["writer_to_fetcher"]:
            return {"accepted": False, "reason": "Writer has already delivered the final report.", "state": original}
        if not _same_receivers(receiver, [ROLE_FETCHER]):
            return {"accepted": False, "reason": "Writer must deliver the final quarterly report to Fetcher.", "state": original}
        if label not in ("QuarterlyReport", "FinalReport", "FinanceReport"):
            return {"accepted": False, "reason": "Use a final quarterly report label.", "state": original}
        if not _is_substantive(payload, 30):
            return {"accepted": False, "reason": "Final report must be substantive.", "state": original}
        facts["final_report"] = payload
        sent["writer_to_fetcher"] = True
        return accept()

    return {"accepted": False, "reason": f"No rule for sender {sender}.", "state": original}


def is_terminal(state) -> Dict[str, Any]:
    sent = state.get("sent", {})
    facts = state.get("facts", {})

    if sent.get("writer_to_fetcher"):
        branch = facts.get("branch") or "unknown"
        return {"complete": True, "outcome": f"completed_{branch}_quarterly_report"}

    return {"complete": False, "outcome": "incomplete"}


def action_request(state, role) -> str:
    sent = state.get("sent", {})
    facts = state.get("facts", {})

    if role == ROLE_FETCHER:
        if not sent.get("fetcher_to_revenue"):
            return (
                "Send exactly one message to RevenueAnalyst with label RevenueAmount. "
                "Your payload must contain the positive numeric quarterly revenue amount."
            )
        if not sent.get("fetcher_to_expense"):
            return (
                "Send exactly one message to ExpenseAnalyst with label ExpenseAmount. "
                "Your payload must contain the nonnegative numeric quarterly expense amount."
            )
        return "Do not send anything else. Wait for Writer's completed quarterly report to be delivered to you."

    if role == ROLE_EXPENSE:
        if not sent.get("fetcher_to_expense"):
            return "Wait for Fetcher's raw expense amount."
        if not sent.get("expense_to_revenue"):
            return (
                "Send exactly one message to RevenueAnalyst with label ExpenseAnalysis. "
                "Payload must include the analyzed numeric expense amount and confirm it is nonnegative."
            )
        if not sent.get("expense_to_writer"):
            return (
                "Send exactly one message to Writer with label ExpenseAnalysis. "
                "Provide a substantive expense analysis including the expense amount, important trends, and report context."
            )
        return "Your allowed messages are complete. Wait."

    if role == ROLE_REVENUE:
        if not sent.get("fetcher_to_revenue") or not sent.get("expense_to_revenue"):
            return "Wait for Fetcher's revenue amount and ExpenseAnalyst's analyzed expense amount."
        if not sent.get("revenue_branch_notice"):
            revenue = facts.get("revenue_amount")
            if revenue is not None and revenue > 50000:
                return (
                    "Send one message to the exact receiver list [TaxVerifier, Writer, TaxSpecialist] with label RevenuePath. "
                    "State that the high-revenue path applies because revenue exceeds $50,000, and ask TaxSpecialist to send a substantive audit report to TaxVerifier."
                )
            return (
                "Send one message to the exact receiver list [TaxVerifier, Writer, TaxSpecialist] with label RevenuePath. "
                "State that the standard path applies because revenue is at or below $50,000, and explicitly state that no high-revenue audit is required."
            )
        if not sent.get("verifier_to_revenue"):
            return "Wait for TaxVerifier's explicit approval."
        if not sent.get("revenue_to_writer"):
            return (
                "Send exactly one message to Writer with label RevenueAnalysis. "
                "Provide a substantive approved revenue analysis that includes revenue and expense context."
            )
        return "Your allowed messages are complete. Wait."

    if role == ROLE_SPECIALIST:
        if not sent.get("revenue_branch_notice"):
            return "Wait for RevenueAnalyst's revenue-path notice."
        if facts.get("branch") == "high" and not sent.get("specialist_to_verifier"):
            return (
                "Send exactly one message to TaxVerifier with label TaxAudit. "
                "Provide a substantive tax audit report for the high-revenue case."
            )
        return "Do not send anything now."

    if role == ROLE_VERIFIER:
        if not sent.get("revenue_branch_notice"):
            return "Wait for RevenueAnalyst's revenue-path notice."
        if sent.get("verifier_to_revenue"):
            return "Your approval has already been sent. Wait."
        if facts.get("branch") == "high":
            if not sent.get("specialist_to_verifier"):
                return "Wait for TaxSpecialist's substantive audit report for the high-revenue path."
            return (
                "Send exactly one message to RevenueAnalyst with label Approval. "
                "Payload must start with Approved or Verified and explicitly approve after reviewing the high-revenue evidence."
            )
        if facts.get("branch") == "standard":
            return (
                "Send exactly one message to RevenueAnalyst with label Approval. "
                "Payload must start with Approved or Verified and explicitly approve the standard path, confirming the threshold does not require a high-revenue audit."
            )
        return "Wait."

    if role == ROLE_WRITER:
        if not sent.get("revenue_branch_notice"):
            return "Wait for RevenueAnalyst to identify the revenue path."
        if not sent.get("expense_to_writer"):
            return "Wait for ExpenseAnalyst's substantive expense analysis."
        if not sent.get("revenue_to_writer"):
            return "Wait for RevenueAnalyst's approved substantive revenue analysis."
        if not sent.get("writer_to_fetcher"):
            return (
                "Send exactly one message to Fetcher with label QuarterlyReport. "
                "Compose one substantive final quarterly finance report using the branch context and both substantive analyses."
            )
        return "Final report already sent. Wait."

    return "No action available."
