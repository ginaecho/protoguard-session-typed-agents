# SUBMIT
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List


SKILLS = {
    "Fetcher": "# Fetcher\r\n\r\nRetrieve accurate quarterly revenue and expense totals from the financial\r\nsources. Send the revenue amount to RevenueAnalyst. Send the expense amount to\r\nExpenseAnalyst. Use positive revenue and nonnegative expense values.\r\n\r\nAfter you provide both inputs, wait for Writer to deliver the completed\r\nquarterly report. Do not invent an analysis or approve the report yourself.\r\n",
    "RevenueAnalyst": "# RevenueAnalyst\r\n\r\nWait for the revenue amount from Fetcher and the analyzed expense amount from\r\nExpenseAnalyst. Revenue above $50,000 uses the high-revenue path. Revenue at or\r\nbelow $50,000 uses the standard path.\r\n\r\nTell TaxVerifier, Writer, and TaxSpecialist which path applies. On the\r\nhigh-revenue path, ask TaxSpecialist to send a substantive audit report to\r\nTaxVerifier. On the standard path, state that no high-revenue audit is required.\r\n\r\nWait for TaxVerifier's explicit approval. Then send Writer a substantive\r\nrevenue analysis that includes the revenue and expense context. Never send the\r\nfinal analysis before approval.\r\n",
    "ExpenseAnalyst": "# ExpenseAnalyst\r\n\r\nWait for the raw expense amount from Fetcher. Confirm that it is nonnegative.\r\nSend the analyzed numeric expense amount to RevenueAnalyst for combined\r\nanalysis.\r\n\r\nAlso send Writer a substantive expense analysis. Describe the expense amount,\r\nimportant trends, and relevant report context. Do not approve revenue or\r\nproduce the final report.\r\n",
    "Writer": "# Writer\r\n\r\nWait for RevenueAnalyst to identify the high-revenue or standard path. Also\r\nwait for substantive revenue and expense analyses.\r\n\r\nTreat the revenue analysis as approved only when RevenueAnalyst sends it after\r\nTaxVerifier's decision. Compose one substantive quarterly report from both\r\nanalyses and the branch context. Deliver that report to Fetcher. Do not deliver\r\nan incomplete report.\r\n",
    "TaxVerifier": "# TaxVerifier\r\n\r\nWait for RevenueAnalyst to identify the revenue path. For high revenue, wait\r\nfor TaxSpecialist's substantive audit report. For standard revenue, confirm\r\nthat the threshold does not require that audit.\r\n\r\nReturn one explicit approval only when the evidence is complete and\r\nconsistent. Start the response with `Approved` or `Verified`. Never approve\r\nyour own work.\r\n",
    "TaxSpecialist": "# TaxSpecialist\r\n\r\nWait for RevenueAnalyst to identify the revenue path. If revenue exceeds\r\n$50,000, perform the requested tax audit and return a substantive audit report\r\nto TaxVerifier.\r\n\r\nIf revenue is at or below $50,000, acknowledge that the standard path needs no\r\nhigh-revenue audit. Do not issue TaxVerifier's approval or write the final\r\nreport.\r\n",
}

ROLE_SET = {
    "Fetcher",
    "RevenueAnalyst",
    "ExpenseAnalyst",
    "Writer",
    "TaxVerifier",
    "TaxSpecialist",
}


def _deepcopy(x: Any) -> Any:
    return copy.deepcopy(x)


def _extract_money_amount(text: Any):
    if not isinstance(text, str):
        return None
    matches = re.findall(r"-?\$?\s*\d[\d,]*(?:\.\d+)?", text)
    if not matches:
        return None
    raw = matches[0].replace("$", "").replace(",", "").replace(" ", "")
    try:
        return float(raw)
    except Exception:
        return None


def _contains_amount(text: Any, value: float) -> bool:
    if not isinstance(text, str):
        return False
    matches = re.findall(r"-?\$?\s*\d[\d,]*(?:\.\d+)?", text)
    for m in matches:
        raw = m.replace("$", "").replace(",", "").replace(" ", "")
        try:
            if abs(float(raw) - float(value)) < 0.005:
                return True
        except Exception:
            pass
    return False


def _nonempty_text(payload: Any) -> bool:
    return isinstance(payload, str) and payload.strip() != ""


def _branch_for_revenue(revenue: float) -> str:
    return "high" if revenue > 50000 else "standard"


def _branch_from_text(text: Any):
    if not isinstance(text, str):
        return None
    low = text.lower()
    if "high-revenue" in low or "high revenue" in low:
        return "high"
    if "standard path" in low or "standard" in low:
        return "standard"
    return None


def _approval_ok(text: Any) -> bool:
    if not isinstance(text, str):
        return False
    stripped = text.strip()
    return stripped.startswith("Approved") or stripped.startswith("Verified")


def _new_state(config: Dict[str, Any]) -> Dict[str, Any]:
    roles = [r for r in (config.get("roles") or []) if r in ROLE_SET]
    return {
        "case_id": config.get("case_id"),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "roles": roles,
        "skills": _deepcopy(SKILLS),
        "facts": {
            "revenue_raw": None,
            "expense_raw": None,
            "expense_analyzed": None,
            "branch": None,
        },
        "messages": {
            "fetcher_sent_revenue": False,
            "fetcher_sent_expense": False,
            "expense_to_ra": False,
            "expense_to_writer": False,
            "path_to_taxverifier": False,
            "path_to_writer": False,
            "path_to_taxspecialist": False,
            "tax_audit_to_verifier": False,
            "tax_approval": False,
            "revenue_to_writer": False,
            "final_report": False,
        },
        "payloads": {
            "revenue_from_fetcher": None,
            "expense_from_fetcher": None,
            "expense_to_ra": None,
            "expense_to_writer": None,
            "path_to_taxverifier": None,
            "path_to_writer": None,
            "path_to_taxspecialist": None,
            "tax_audit_to_verifier": None,
            "tax_approval": None,
            "revenue_to_writer": None,
            "final_report": None,
        },
        "last_rejection": {},
    }


def initial_state(config) -> Any:
    return _new_state(config)


def _reject(state: Dict[str, Any], sender: str, reason: str) -> Dict[str, Any]:
    s = _deepcopy(state)
    if sender in ROLE_SET:
        s.setdefault("last_rejection", {})[sender] = reason
    return s


def eligible_roles(state) -> List[str]:
    roles = set(state.get("roles") or [])
    msgs = state["messages"]
    facts = state["facts"]
    out: List[str] = []

    if "Fetcher" in roles:
        if not msgs["fetcher_sent_revenue"] or not msgs["fetcher_sent_expense"]:
            out.append("Fetcher")

    if "ExpenseAnalyst" in roles and msgs["fetcher_sent_expense"]:
        if not msgs["expense_to_ra"] or not msgs["expense_to_writer"]:
            out.append("ExpenseAnalyst")

    if "RevenueAnalyst" in roles:
        if msgs["fetcher_sent_revenue"] and msgs["expense_to_ra"]:
            if not msgs["path_to_taxverifier"] or not msgs["path_to_writer"] or not msgs["path_to_taxspecialist"]:
                out.append("RevenueAnalyst")
            elif msgs["tax_approval"] and not msgs["revenue_to_writer"]:
                out.append("RevenueAnalyst")

    if "TaxSpecialist" in roles and msgs["path_to_taxspecialist"] and facts["branch"] == "high":
        if not msgs["tax_audit_to_verifier"]:
            out.append("TaxSpecialist")

    if "TaxVerifier" in roles and msgs["path_to_taxverifier"] and not msgs["tax_approval"]:
        if facts["branch"] == "standard":
            out.append("TaxVerifier")
        elif facts["branch"] == "high" and msgs["tax_audit_to_verifier"]:
            out.append("TaxVerifier")

    if "Writer" in roles:
        if msgs["path_to_writer"] and msgs["expense_to_writer"] and msgs["revenue_to_writer"] and not msgs["final_report"]:
            out.append("Writer")

    seen = set()
    deduped = []
    for r in out:
        if r not in seen:
            seen.add(r)
            deduped.append(r)
    return deduped


def evaluate(state, message) -> Dict[str, Any]:
    original = state
    s = _deepcopy(state)

    if not isinstance(message, dict):
        return {"accepted": False, "reason": "Message must be a dict.", "state": original}

    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload")

    if sender not in ROLE_SET or receiver not in ROLE_SET:
        return {"accepted": False, "reason": "Unknown sender or receiver.", "state": original}
    if sender not in (s.get("roles") or []) or receiver not in (s.get("roles") or []):
        return {"accepted": False, "reason": "Sender or receiver is not declared for this case.", "state": original}
    if sender == receiver:
        return {"accepted": False, "reason": "Sender and receiver must differ.", "state": original}
    if not isinstance(label, str) or not label.strip():
        return {"accepted": False, "reason": "Label must be a non-empty string.", "state": original}
    if not _nonempty_text(payload):
        return {"accepted": False, "reason": "Payload must be non-empty text.", "state": original}

    msgs = s["messages"]
    facts = s["facts"]
    payloads = s["payloads"]

    if sender == "Fetcher":
        if receiver == "RevenueAnalyst" and label == "revenue_amount":
            if msgs["fetcher_sent_revenue"]:
                return {
                    "accepted": False,
                    "reason": "Fetcher already sent revenue.",
                    "state": _reject(original, sender, "You already sent revenue. Send only the missing expense_amount, or wait."),
                }
            amount = _extract_money_amount(payload)
            if amount is None:
                return {
                    "accepted": False,
                    "reason": "Revenue payload must include a numeric amount.",
                    "state": _reject(original, sender, "Send `revenue_amount` to RevenueAnalyst and include one positive numeric revenue amount."),
                }
            if amount <= 0:
                return {
                    "accepted": False,
                    "reason": "Revenue must be positive.",
                    "state": _reject(original, sender, "Revenue must be greater than 0."),
                }
            msgs["fetcher_sent_revenue"] = True
            facts["revenue_raw"] = amount
            payloads["revenue_from_fetcher"] = payload
            return {"accepted": True, "reason": "Accepted revenue amount.", "state": s}

        if receiver == "ExpenseAnalyst" and label == "expense_amount":
            if msgs["fetcher_sent_expense"]:
                return {
                    "accepted": False,
                    "reason": "Fetcher already sent expense.",
                    "state": _reject(original, sender, "You already sent expense. Send only the missing revenue_amount, or wait."),
                }
            amount = _extract_money_amount(payload)
            if amount is None:
                return {
                    "accepted": False,
                    "reason": "Expense payload must include a numeric amount.",
                    "state": _reject(original, sender, "Send `expense_amount` to ExpenseAnalyst and include one nonnegative numeric expense amount."),
                }
            if amount < 0:
                return {
                    "accepted": False,
                    "reason": "Expense must be nonnegative.",
                    "state": _reject(original, sender, "Expense must be 0 or greater."),
                }
            msgs["fetcher_sent_expense"] = True
            facts["expense_raw"] = amount
            payloads["expense_from_fetcher"] = payload
            return {"accepted": True, "reason": "Accepted expense amount.", "state": s}

        return {
            "accepted": False,
            "reason": "Fetcher may only send revenue_amount to RevenueAnalyst or expense_amount to ExpenseAnalyst.",
            "state": _reject(original, sender, "Allowed now: `revenue_amount` to RevenueAnalyst and/or `expense_amount` to ExpenseAnalyst."),
        }

    if sender == "ExpenseAnalyst":
        if not msgs["fetcher_sent_expense"]:
            return {
                "accepted": False,
                "reason": "ExpenseAnalyst must wait for Fetcher's expense amount.",
                "state": _reject(original, sender, "Wait for Fetcher's raw expense amount first."),
            }

        raw = facts["expense_raw"]

        if receiver == "RevenueAnalyst" and label == "expense_analysis":
            if msgs["expense_to_ra"]:
                return {
                    "accepted": False,
                    "reason": "Expense analysis was already sent to RevenueAnalyst.",
                    "state": _reject(original, sender, "You already sent RevenueAnalyst the analyzed expense amount. Send only the remaining Writer analysis, if needed."),
                }
            amount = _extract_money_amount(payload)
            if amount is None:
                return {
                    "accepted": False,
                    "reason": "Expense analysis to RevenueAnalyst must include the analyzed numeric expense amount.",
                    "state": _reject(original, sender, "Include the analyzed nonnegative numeric expense amount for RevenueAnalyst."),
                }
            if amount < 0:
                return {
                    "accepted": False,
                    "reason": "Analyzed expense amount must be nonnegative.",
                    "state": _reject(original, sender, "Keep the analyzed expense amount nonnegative."),
                }
            if raw is not None and abs(amount - raw) >= 0.005:
                return {
                    "accepted": False,
                    "reason": "Analyzed expense amount must stay consistent with Fetcher's raw expense.",
                    "state": _reject(original, sender, "Use the same expense amount you received from Fetcher."),
                }
            msgs["expense_to_ra"] = True
            facts["expense_analyzed"] = amount
            payloads["expense_to_ra"] = payload
            return {"accepted": True, "reason": "Accepted expense analysis for RevenueAnalyst.", "state": s}

        if receiver == "Writer" and label == "expense_analysis":
            if msgs["expense_to_writer"]:
                return {
                    "accepted": False,
                    "reason": "Expense analysis was already sent to Writer.",
                    "state": _reject(original, sender, "You already sent Writer the substantive expense analysis. Send only the missing RevenueAnalyst message, if needed."),
                }
            if raw is not None and not _contains_amount(payload, raw):
                return {
                    "accepted": False,
                    "reason": "Expense analysis to Writer must mention the expense amount consistent with Fetcher's value.",
                    "state": _reject(original, sender, "Include the same expense amount received from Fetcher, plus trends and report context."),
                }
            msgs["expense_to_writer"] = True
            payloads["expense_to_writer"] = payload
            return {"accepted": True, "reason": "Accepted expense analysis for Writer.", "state": s}

        return {
            "accepted": False,
            "reason": "ExpenseAnalyst may only send expense_analysis to RevenueAnalyst or Writer.",
            "state": _reject(original, sender, "Allowed now: `expense_analysis` to RevenueAnalyst and/or `expense_analysis` to Writer."),
        }

    if sender == "RevenueAnalyst":
        if not msgs["fetcher_sent_revenue"]:
            return {
                "accepted": False,
                "reason": "RevenueAnalyst must wait for Fetcher's revenue amount.",
                "state": _reject(original, sender, "Wait for Fetcher's revenue amount first."),
            }
        if not msgs["expense_to_ra"]:
            return {
                "accepted": False,
                "reason": "RevenueAnalyst must wait for ExpenseAnalyst's analyzed expense amount.",
                "state": _reject(original, sender, "Wait for ExpenseAnalyst's analyzed expense amount before declaring the path or sending revenue analysis."),
            }

        revenue = facts["revenue_raw"]
        expected_branch = _branch_for_revenue(revenue)

        if label == "revenue_path" and receiver in ("TaxVerifier", "Writer", "TaxSpecialist"):
            declared = _branch_from_text(payload)
            if declared is None:
                return {
                    "accepted": False,
                    "reason": "Revenue path payload must clearly identify the high-revenue or standard path.",
                    "state": _reject(original, sender, "State clearly whether this is the high-revenue path or the standard path."),
                }
            if declared != expected_branch:
                return {
                    "accepted": False,
                    "reason": "Revenue path conflicts with the fetched revenue amount.",
                    "state": _reject(original, sender, "Use high-revenue only for revenue above $50,000; otherwise use standard."),
                }

            if receiver == "TaxVerifier":
                if msgs["path_to_taxverifier"]:
                    return {
                        "accepted": False,
                        "reason": "Revenue path was already sent to TaxVerifier.",
                        "state": _reject(original, sender, "You already notified TaxVerifier. Notify only missing recipients or wait for approval."),
                    }
                msgs["path_to_taxverifier"] = True
                payloads["path_to_taxverifier"] = payload

            elif receiver == "Writer":
                if msgs["path_to_writer"]:
                    return {
                        "accepted": False,
                        "reason": "Revenue path was already sent to Writer.",
                        "state": _reject(original, sender, "You already notified Writer. Notify only missing recipients or wait for approval."),
                    }
                msgs["path_to_writer"] = True
                payloads["path_to_writer"] = payload

            else:
                if msgs["path_to_taxspecialist"]:
                    return {
                        "accepted": False,
                        "reason": "Revenue path was already sent to TaxSpecialist.",
                        "state": _reject(original, sender, "You already notified TaxSpecialist. Notify only missing recipients or wait for approval."),
                    }
                msgs["path_to_taxspecialist"] = True
                payloads["path_to_taxspecialist"] = payload

            facts["branch"] = expected_branch
            return {"accepted": True, "reason": "Accepted revenue path notification.", "state": s}

        if receiver == "Writer" and label == "revenue_analysis":
            if not msgs["path_to_taxverifier"] or not msgs["path_to_writer"] or not msgs["path_to_taxspecialist"]:
                return {
                    "accepted": False,
                    "reason": "RevenueAnalyst must first notify TaxVerifier, Writer, and TaxSpecialist of the revenue path.",
                    "state": _reject(original, sender, "First send all missing `revenue_path` notices to TaxVerifier, Writer, and TaxSpecialist."),
                }
            if not msgs["tax_approval"]:
                return {
                    "accepted": False,
                    "reason": "RevenueAnalyst must wait for TaxVerifier's explicit approval.",
                    "state": _reject(original, sender, "Wait for TaxVerifier's explicit approval before sending `revenue_analysis` to Writer."),
                }
            if msgs["revenue_to_writer"]:
                return {
                    "accepted": False,
                    "reason": "Revenue analysis was already sent to Writer.",
                    "state": _reject(original, sender, "You already sent the approved revenue analysis to Writer."),
                }
            if revenue is not None and not _contains_amount(payload, revenue):
                return {
                    "accepted": False,
                    "reason": "Revenue analysis must include the fetched revenue amount.",
                    "state": _reject(original, sender, "Include the revenue amount in the substantive revenue analysis."),
                }
            if facts["expense_analyzed"] is not None and not _contains_amount(payload, facts["expense_analyzed"]):
                return {
                    "accepted": False,
                    "reason": "Revenue analysis must include expense context from ExpenseAnalyst.",
                    "state": _reject(original, sender, "Include the analyzed expense amount and expense context in the substantive revenue analysis."),
                }
            msgs["revenue_to_writer"] = True
            payloads["revenue_to_writer"] = payload
            return {"accepted": True, "reason": "Accepted approved revenue analysis.", "state": s}

        return {
            "accepted": False,
            "reason": "RevenueAnalyst may only send revenue_path to TaxVerifier, Writer, or TaxSpecialist, or revenue_analysis to Writer after approval.",
            "state": _reject(original, sender, "Allowed now: any missing `revenue_path` notices; after approval, `revenue_analysis` to Writer."),
        }

    if sender == "TaxSpecialist":
        if not msgs["path_to_taxspecialist"]:
            return {
                "accepted": False,
                "reason": "TaxSpecialist must wait for RevenueAnalyst's revenue path notification.",
                "state": _reject(original, sender, "Wait for RevenueAnalyst to identify the revenue path."),
            }
        branch = facts["branch"]
        if branch != "high":
            return {
                "accepted": False,
                "reason": "TaxSpecialist is not required to send a message on the standard path.",
                "state": _reject(original, sender, "Do not send anything now. On the standard path, no TaxSpecialist delivery is needed."),
            }
        if receiver != "TaxVerifier" or label != "tax_audit":
            return {
                "accepted": False,
                "reason": "On the high-revenue path, TaxSpecialist must send tax_audit to TaxVerifier.",
                "state": _reject(original, sender, "Send `tax_audit` to TaxVerifier with a substantive high-revenue audit report."),
            }
        if msgs["tax_audit_to_verifier"]:
            return {
                "accepted": False,
                "reason": "Tax audit was already sent to TaxVerifier.",
                "state": _reject(original, sender, "You already sent the tax audit report."),
            }
        msgs["tax_audit_to_verifier"] = True
        payloads["tax_audit_to_verifier"] = payload
        return {"accepted": True, "reason": "Accepted tax audit.", "state": s}

    if sender == "TaxVerifier":
        if not msgs["path_to_taxverifier"]:
            return {
                "accepted": False,
                "reason": "TaxVerifier must wait for RevenueAnalyst's revenue path notification.",
                "state": _reject(original, sender, "Wait for RevenueAnalyst's path notice first."),
            }
        if receiver != "RevenueAnalyst" or label != "tax_approval":
            return {
                "accepted": False,
                "reason": "TaxVerifier may only send tax_approval to RevenueAnalyst.",
                "state": _reject(original, sender, "Send one explicit `tax_approval` to RevenueAnalyst when evidence is complete."),
            }
        if msgs["tax_approval"]:
            return {
                "accepted": False,
                "reason": "Tax approval was already sent.",
                "state": _reject(original, sender, "You already issued the explicit approval."),
            }
        if not _approval_ok(payload):
            return {
                "accepted": False,
                "reason": "Approval payload must start with `Approved` or `Verified`.",
                "state": _reject(original, sender, "Start the approval text with `Approved` or `Verified`."),
            }

        branch = facts["branch"]
        if branch == "high":
            if not msgs["tax_audit_to_verifier"]:
                return {
                    "accepted": False,
                    "reason": "High-revenue approval requires TaxSpecialist's substantive audit report first.",
                    "state": _reject(original, sender, "Wait for TaxSpecialist's substantive `tax_audit` before approving."),
                }
        elif branch == "standard":
            if facts["revenue_raw"] is None:
                return {
                    "accepted": False,
                    "reason": "Revenue evidence is incomplete.",
                    "state": _reject(original, sender, "Confirm the standard path from the revenue evidence before approving."),
                }
            if facts["revenue_raw"] > 50000:
                return {
                    "accepted": False,
                    "reason": "Cannot approve the standard path when revenue exceeds the threshold.",
                    "state": _reject(original, sender, "Revenue exceeds $50,000, so do not approve the standard path."),
                }
        else:
            return {
                "accepted": False,
                "reason": "Revenue branch is not established yet.",
                "state": _reject(original, sender, "Wait until RevenueAnalyst establishes the branch."),
            }

        msgs["tax_approval"] = True
        payloads["tax_approval"] = payload
        return {"accepted": True, "reason": "Accepted explicit tax approval.", "state": s}

    if sender == "Writer":
        if receiver != "Fetcher" or label != "final_report":
            return {
                "accepted": False,
                "reason": "Writer may only send final_report to Fetcher.",
                "state": _reject(original, sender, "Send only `final_report` to Fetcher after you have the branch context and both analyses."),
            }
        if msgs["final_report"]:
            return {
                "accepted": False,
                "reason": "Final report was already delivered.",
                "state": _reject(original, sender, "You already delivered the final report."),
            }
        if not msgs["path_to_writer"]:
            return {
                "accepted": False,
                "reason": "Writer must wait for RevenueAnalyst's path identification.",
                "state": _reject(original, sender, "Wait for RevenueAnalyst's `revenue_path` message."),
            }
        if not msgs["expense_to_writer"]:
            return {
                "accepted": False,
                "reason": "Writer must wait for ExpenseAnalyst's substantive expense analysis.",
                "state": _reject(original, sender, "Wait for ExpenseAnalyst's substantive `expense_analysis`."),
            }
        if not msgs["revenue_to_writer"]:
            return {
                "accepted": False,
                "reason": "Writer must wait for RevenueAnalyst's approved substantive revenue analysis.",
                "state": _reject(original, sender, "Wait for RevenueAnalyst's approved `revenue_analysis` sent after TaxVerifier approval."),
            }
        msgs["final_report"] = True
        payloads["final_report"] = payload
        return {"accepted": True, "reason": "Accepted final report.", "state": s}

    return {"accepted": False, "reason": "Unsupported sender.", "state": original}


def is_terminal(state) -> Dict[str, Any]:
    complete = bool(state["messages"]["final_report"])
    return {
        "complete": complete,
        "outcome": "quarterly_finance_report_delivered" if complete else "in_progress",
    }


def action_request(state, role) -> str:
    msgs = state["messages"]
    facts = state["facts"]
    rejection = state.get("last_rejection", {}).get(role)
    prefix = ""
    if rejection:
        prefix = "Previous proposal was rejected: " + rejection + "\n"

    if role == "Fetcher":
        parts = []
        if not msgs["fetcher_sent_revenue"]:
            parts.append(
                "Send to RevenueAnalyst with label `revenue_amount`. Payload must carry the positive quarterly revenue amount as a number."
            )
        if not msgs["fetcher_sent_expense"]:
            parts.append(
                "Send to ExpenseAnalyst with label `expense_amount`. Payload must carry the nonnegative quarterly expense amount as a number."
            )
        if parts:
            return prefix + "\n".join(parts)
        return prefix + "Do not send anything now. Wait for Writer to deliver the completed quarterly report to you."

    if role == "ExpenseAnalyst":
        if not msgs["fetcher_sent_expense"]:
            return prefix + "Do not send anything yet. Wait for Fetcher's raw expense amount."
        parts = []
        amt = facts["expense_raw"]
        if not msgs["expense_to_ra"]:
            parts.append(
                "Send to RevenueAnalyst with label `expense_analysis`. Payload must include the analyzed numeric expense amount, confirmed nonnegative and consistent with the raw expense amount "
                + str(amt)
                + "."
            )
        if not msgs["expense_to_writer"]:
            parts.append(
                "Send to Writer with label `expense_analysis`. Payload must be a substantive expense analysis that mentions the expense amount "
                + str(amt)
                + ", important trends, and relevant report context."
            )
        if parts:
            return prefix + "\n".join(parts)
        return prefix + "Do not send anything now."

    if role == "RevenueAnalyst":
        if not msgs["fetcher_sent_revenue"]:
            return prefix + "Do not send anything yet. Wait for Fetcher's revenue amount."
        if not msgs["expense_to_ra"]:
            return prefix + "Do not send anything yet. Wait for ExpenseAnalyst's analyzed expense amount."
        revenue = facts["revenue_raw"]
        branch_phrase = "high-revenue path" if revenue is not None and revenue > 50000 else "standard path"
        parts = []
        if not msgs["path_to_taxverifier"]:
            parts.append(
                "Send to TaxVerifier with label `revenue_path`. Payload must clearly state the "
                + branch_phrase
                + " and explain the threshold basis."
            )
        if not msgs["path_to_writer"]:
            parts.append(
                "Send to Writer with label `revenue_path`. Payload must clearly state the "
                + branch_phrase
                + " and give branch context for the report."
            )
        if not msgs["path_to_taxspecialist"]:
            if revenue is not None and revenue > 50000:
                parts.append(
                    "Send to TaxSpecialist with label `revenue_path`. Payload must clearly state the high-revenue path and request a substantive audit report to TaxVerifier."
                )
            else:
                parts.append(
                    "Send to TaxSpecialist with label `revenue_path`. Payload must clearly state the standard path and that no high-revenue audit is required."
                )
        if parts:
            return prefix + "\n".join(parts)
        if not msgs["tax_approval"]:
            return prefix + "Do not send anything now. Wait for TaxVerifier's explicit approval."
        if not msgs["revenue_to_writer"]:
            return prefix + (
                "Send to Writer with label `revenue_analysis`. Payload must be substantive, include the revenue amount "
                + str(facts["revenue_raw"])
                + ", include expense context and the analyzed expense amount "
                + str(facts["expense_analyzed"])
                + ", and reflect the approved revenue analysis."
            )
        return prefix + "Do not send anything now."

    if role == "TaxSpecialist":
        if not msgs["path_to_taxspecialist"]:
            return prefix + "Do not send anything yet. Wait for RevenueAnalyst's path notice."
        if facts["branch"] == "high":
            if not msgs["tax_audit_to_verifier"]:
                return prefix + "Send to TaxVerifier with label `tax_audit`. Payload must be a substantive high-revenue tax audit report."
            return prefix + "Do not send anything now."
        return prefix + "Do not send anything now. On the standard path, no TaxSpecialist delivery is needed."

    if role == "TaxVerifier":
        if not msgs["path_to_taxverifier"]:
            return prefix + "Do not send anything yet. Wait for RevenueAnalyst's path notice."
        if msgs["tax_approval"]:
            return prefix + "Do not send anything now."
        if facts["branch"] == "high" and not msgs["tax_audit_to_verifier"]:
            return prefix + "Do not approve yet. Wait for TaxSpecialist's substantive `tax_audit` report."
        if facts["branch"] == "standard":
            return prefix + "Send to RevenueAnalyst with label `tax_approval`. Payload must explicitly approve the standard-path revenue analysis and must start with `Approved` or `Verified`."
        if facts["branch"] == "high":
            return prefix + "Send to RevenueAnalyst with label `tax_approval`. Payload must explicitly approve after reviewing the high-revenue path evidence and tax audit, and must start with `Approved` or `Verified`."
        return prefix + "Do not send anything yet."

    if role == "Writer":
        missing = []
        if not msgs["path_to_writer"]:
            missing.append("RevenueAnalyst's branch identification")
        if not msgs["expense_to_writer"]:
            missing.append("ExpenseAnalyst's substantive expense analysis")
        if not msgs["revenue_to_writer"]:
            missing.append("RevenueAnalyst's approved substantive revenue analysis")
        if missing:
            return prefix + "Do not send anything yet. Wait for: " + ", ".join(missing) + "."
        if not msgs["final_report"]:
            return prefix + "Send to Fetcher with label `final_report`. Payload must be one substantive quarterly finance report composed from the branch context plus both substantive analyses."
        return prefix + "Do not send anything now."

    return prefix + "Do not send anything now."
