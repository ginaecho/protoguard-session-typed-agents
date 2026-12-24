# SUBMIT
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List


ROLE_FETCHER = "Fetcher"
ROLE_REVENUE = "RevenueAnalyst"
ROLE_EXPENSE = "ExpenseAnalyst"
ROLE_WRITER = "Writer"
ROLE_TAXV = "TaxVerifier"
ROLE_TAXS = "TaxSpecialist"

KNOWN_ROLES = {
    ROLE_FETCHER,
    ROLE_REVENUE,
    ROLE_EXPENSE,
    ROLE_WRITER,
    ROLE_TAXV,
    ROLE_TAXS,
}

HIGH_THRESHOLD = 50000.0


def _deepcopy(x: Any) -> Any:
    return copy.deepcopy(x)


def _declared_roles(config_or_state: Dict[str, Any]) -> List[str]:
    roles = config_or_state.get("roles", []) or []
    out = []
    seen = set()
    for r in roles:
        if r in KNOWN_ROLES and r not in seen:
            seen.add(r)
            out.append(r)
    return out


def _parse_first_number(text: Any):
    if text is None:
        return None
    s = str(text).replace(",", "")
    m = re.search(r"(?<!\d)-?\$?\s*(\d+(?:\.\d+)?)", s)
    if not m:
        return None
    try:
        return float(m.group(1))
    except Exception:
        return None


def _parse_all_numbers(text: Any) -> List[float]:
    if text is None:
        return []
    s = str(text).replace(",", "")
    vals = []
    for n in re.findall(r"(?<!\d)-?\$?\s*(\d+(?:\.\d+)?)", s):
        try:
            vals.append(float(n))
        except Exception:
            pass
    return vals


def _starts_with_approval(text: Any) -> bool:
    t = str(text or "").strip()
    return t.startswith("Approved") or t.startswith("Verified")


def _contains_any(text: Any, phrases: List[str]) -> bool:
    t = str(text or "").lower()
    return any(p in t for p in phrases)


def _path_from_revenue(revenue_value):
    if revenue_value is None:
        return None
    return "high" if revenue_value > HIGH_THRESHOLD else "standard"


def _all_path_notices_sent(state: Dict[str, Any]) -> bool:
    notices = state["path"]["sent_to"]
    return bool(
        notices.get(ROLE_TAXV)
        and notices.get(ROLE_WRITER)
        and notices.get(ROLE_TAXS)
    )


def initial_state(config) -> Any:
    roles = _declared_roles(config)
    return {
        "case_id": config.get("case_id"),
        "roles": roles,
        "branch_hint": config.get("branch_hint"),
        "scenario": config.get("scenario"),
        "max_messages": config.get("max_messages"),
        "fetcher": {
            "revenue_sent": False,
            "expense_sent": False,
            "revenue_value": None,
            "expense_value": None,
            "revenue_payload": None,
            "expense_payload": None,
        },
        "expense_analysis": {
            "to_revenue": False,
            "to_writer": False,
            "payload_to_revenue": None,
            "payload_to_writer": None,
            "amount": None,
        },
        "path": {
            "determined": None,   # "high" or "standard"
            "sent_to": {
                ROLE_TAXV: False,
                ROLE_WRITER: False,
                ROLE_TAXS: False,
            },
            "payloads": {
                ROLE_TAXV: None,
                ROLE_WRITER: None,
                ROLE_TAXS: None,
            },
        },
        "tax": {
            "audit_received": False,
            "audit_payload": None,
            "approval_received": False,
            "approval_payload": None,
        },
        "revenue_analysis": {
            "sent_to_writer": False,
            "payload": None,
        },
        "writer": {
            "final_sent": False,
            "final_payload": None,
        },
    }


def eligible_roles(state) -> List[str]:
    roles = set(_declared_roles(state))
    eligible = []

    f = state["fetcher"]
    expense = state["expense_analysis"]
    path = state["path"]
    tax = state["tax"]
    revenue_analysis = state["revenue_analysis"]
    writer = state["writer"]

    # Fetcher must seed the process. Choose revenue first to break circular waits.
    if ROLE_FETCHER in roles:
        if not f["revenue_sent"] or not f["expense_sent"]:
            eligible.append(ROLE_FETCHER)

    # ExpenseAnalyst can send either required output after expense arrives.
    if ROLE_EXPENSE in roles and f["expense_sent"]:
        if not expense["to_revenue"] or not expense["to_writer"]:
            eligible.append(ROLE_EXPENSE)

    # RevenueAnalyst needs revenue + analyzed expense before path notifications.
    if ROLE_REVENUE in roles:
        if f["revenue_sent"] and expense["to_revenue"] and not _all_path_notices_sent(state):
            eligible.append(ROLE_REVENUE)
        elif _all_path_notices_sent(state) and tax["approval_received"] and not revenue_analysis["sent_to_writer"]:
            eligible.append(ROLE_REVENUE)

    # TaxSpecialist becomes eligible once informed of the branch.
    # On high path: send substantive audit to TaxVerifier.
    # On standard path: acknowledge no high-revenue audit is needed to TaxVerifier.
    if ROLE_TAXS in roles and path["sent_to"].get(ROLE_TAXS) and not tax["audit_received"]:
        eligible.append(ROLE_TAXS)

    # TaxVerifier can approve only after path notice and complete evidence.
    if ROLE_TAXV in roles and path["sent_to"].get(ROLE_TAXV) and not tax["approval_received"]:
        if path["determined"] == "standard" and tax["audit_received"]:
            eligible.append(ROLE_TAXV)
        elif path["determined"] == "high" and tax["audit_received"]:
            eligible.append(ROLE_TAXV)

    # Writer needs path notice plus both analyses.
    if ROLE_WRITER in roles:
        if (
            path["sent_to"].get(ROLE_WRITER)
            and expense["to_writer"]
            and revenue_analysis["sent_to_writer"]
            and not writer["final_sent"]
        ):
            eligible.append(ROLE_WRITER)

    seen = set()
    out = []
    for r in eligible:
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


def evaluate(state, message) -> Dict[str, Any]:
    original = state
    s = _deepcopy(state)

    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload", "")

    roles = set(_declared_roles(s))
    if sender not in roles or receiver not in roles:
        return {
            "accepted": False,
            "reason": "sender or receiver is not a declared role",
            "state": original,
        }

    # Fetcher -> RevenueAnalyst : raw revenue
    if sender == ROLE_FETCHER and receiver == ROLE_REVENUE:
        if s["fetcher"]["revenue_sent"]:
            return {
                "accepted": False,
                "reason": "Fetcher already sent the revenue input",
                "state": original,
            }
        amount = _parse_first_number(payload)
        if amount is None:
            return {
                "accepted": False,
                "reason": "Revenue payload must contain a numeric amount",
                "state": original,
            }
        if amount <= 0:
            return {
                "accepted": False,
                "reason": "Revenue must be positive",
                "state": original,
            }
        s["fetcher"]["revenue_sent"] = True
        s["fetcher"]["revenue_value"] = amount
        s["fetcher"]["revenue_payload"] = payload
        return {"accepted": True, "reason": "accepted", "state": s}

    # Fetcher -> ExpenseAnalyst : raw expense
    if sender == ROLE_FETCHER and receiver == ROLE_EXPENSE:
        if not s["fetcher"]["revenue_sent"]:
            return {
                "accepted": False,
                "reason": "Fetcher must send revenue first to break the team wait cycle and enable path planning",
                "state": original,
            }
        if s["fetcher"]["expense_sent"]:
            return {
                "accepted": False,
                "reason": "Fetcher already sent the expense input",
                "state": original,
            }
        amount = _parse_first_number(payload)
        if amount is None:
            return {
                "accepted": False,
                "reason": "Expense payload must contain a numeric amount",
                "state": original,
            }
        if amount < 0:
            return {
                "accepted": False,
                "reason": "Expense must be nonnegative",
                "state": original,
            }
        s["fetcher"]["expense_sent"] = True
        s["fetcher"]["expense_value"] = amount
        s["fetcher"]["expense_payload"] = payload
        return {"accepted": True, "reason": "accepted", "state": s}

    # ExpenseAnalyst -> RevenueAnalyst : analyzed expense amount
    if sender == ROLE_EXPENSE and receiver == ROLE_REVENUE:
        if not s["fetcher"]["expense_sent"]:
            return {
                "accepted": False,
                "reason": "ExpenseAnalyst must wait for Fetcher's raw expense amount",
                "state": original,
            }
        if s["expense_analysis"]["to_revenue"]:
            return {
                "accepted": False,
                "reason": "ExpenseAnalyst already sent the analyzed expense amount to RevenueAnalyst",
                "state": original,
            }
        amount = _parse_first_number(payload)
        if amount is None:
            return {
                "accepted": False,
                "reason": "Analyzed expense to RevenueAnalyst must include a numeric expense amount",
                "state": original,
            }
        if amount < 0:
            return {
                "accepted": False,
                "reason": "Analyzed expense amount must be nonnegative",
                "state": original,
            }
        raw = s["fetcher"]["expense_value"]
        if raw is not None and abs(amount - raw) > 1e-9:
            return {
                "accepted": False,
                "reason": "Analyzed expense amount must stay consistent with Fetcher's expense input",
                "state": original,
            }
        s["expense_analysis"]["to_revenue"] = True
        s["expense_analysis"]["payload_to_revenue"] = payload
        s["expense_analysis"]["amount"] = amount
        return {"accepted": True, "reason": "accepted", "state": s}

    # ExpenseAnalyst -> Writer : substantive expense analysis
    if sender == ROLE_EXPENSE and receiver == ROLE_WRITER:
        if not s["fetcher"]["expense_sent"]:
            return {
                "accepted": False,
                "reason": "ExpenseAnalyst must wait for Fetcher's raw expense amount",
                "state": original,
            }
        if s["expense_analysis"]["to_writer"]:
            return {
                "accepted": False,
                "reason": "ExpenseAnalyst already sent the substantive expense analysis to Writer",
                "state": original,
            }
        amount = _parse_first_number(payload)
        if amount is None:
            return {
                "accepted": False,
                "reason": "Expense analysis to Writer must include the numeric expense amount",
                "state": original,
            }
        if amount < 0:
            return {
                "accepted": False,
                "reason": "Expense analysis amount must be nonnegative",
                "state": original,
            }
        raw = s["fetcher"]["expense_value"]
        if raw is not None and abs(amount - raw) > 1e-9:
            return {
                "accepted": False,
                "reason": "Expense analysis must stay consistent with Fetcher's expense input",
                "state": original,
            }
        s["expense_analysis"]["to_writer"] = True
        s["expense_analysis"]["payload_to_writer"] = payload
        if s["expense_analysis"]["amount"] is None:
            s["expense_analysis"]["amount"] = amount
        return {"accepted": True, "reason": "accepted", "state": s}

    # RevenueAnalyst -> TaxVerifier / Writer / TaxSpecialist : branch notice
    if sender == ROLE_REVENUE and receiver in {ROLE_TAXV, ROLE_WRITER, ROLE_TAXS}:
        if not s["fetcher"]["revenue_sent"]:
            return {
                "accepted": False,
                "reason": "RevenueAnalyst must wait for the revenue amount from Fetcher",
                "state": original,
            }
        if not s["expense_analysis"]["to_revenue"]:
            return {
                "accepted": False,
                "reason": "RevenueAnalyst must wait for the analyzed expense amount from ExpenseAnalyst",
                "state": original,
            }
        if s["path"]["sent_to"].get(receiver):
            return {
                "accepted": False,
                "reason": f"RevenueAnalyst already sent the branch identification to {receiver}",
                "state": original,
            }

        expected_path = _path_from_revenue(s["fetcher"]["revenue_value"])
        text = str(payload or "").lower()

        if expected_path == "high":
            if not ("high" in text and "revenue" in text):
                return {
                    "accepted": False,
                    "reason": "High-revenue branch notice must say that the high-revenue path applies",
                    "state": original,
                }
            if receiver == ROLE_TAXS and "audit" not in text:
                return {
                    "accepted": False,
                    "reason": "High-revenue notice to TaxSpecialist must request a substantive audit report",
                    "state": original,
                }
        else:
            if not _contains_any(
                text,
                [
                    "standard path",
                    "standard revenue",
                    "standard",
                    "no high-revenue audit is required",
                    "no high-revenue audit required",
                    "no audit is required",
                    "audit is not required",
                    "does not require",
                    "threshold does not require",
                ],
            ):
                return {
                    "accepted": False,
                    "reason": "Standard-path notice must identify the standard path or state that no high-revenue audit is required",
                    "state": original,
                }

        s["path"]["determined"] = expected_path
        s["path"]["sent_to"][receiver] = True
        s["path"]["payloads"][receiver] = payload
        return {"accepted": True, "reason": "accepted", "state": s}

    # TaxSpecialist -> TaxVerifier : either high-path substantive audit or standard-path acknowledgement
    if sender == ROLE_TAXS and receiver == ROLE_TAXV:
        if not s["path"]["sent_to"].get(ROLE_TAXS):
            return {
                "accepted": False,
                "reason": "TaxSpecialist must first receive RevenueAnalyst's branch identification",
                "state": original,
            }
        if s["tax"]["audit_received"]:
            return {
                "accepted": False,
                "reason": "TaxSpecialist already responded to TaxVerifier for this case",
                "state": original,
            }

        path = s["path"]["determined"]
        text = str(payload or "").strip()
        low = text.lower()

        if path == "high":
            if not text:
                return {
                    "accepted": False,
                    "reason": "High-revenue path requires a substantive tax audit report",
                    "state": original,
                }
            s["tax"]["audit_received"] = True
            s["tax"]["audit_payload"] = payload
            return {"accepted": True, "reason": "accepted", "state": s}

        if path == "standard":
            if not _contains_any(
                low,
                [
                    "no high-revenue audit",
                    "no audit required",
                    "audit not required",
                    "standard path",
                    "standard revenue",
                    "threshold does not require",
                ],
            ):
                return {
                    "accepted": False,
                    "reason": "On the standard path, TaxSpecialist must acknowledge that no high-revenue audit is needed",
                    "state": original,
                }
            s["tax"]["audit_received"] = True
            s["tax"]["audit_payload"] = payload
            return {"accepted": True, "reason": "accepted", "state": s}

        return {
            "accepted": False,
            "reason": "TaxSpecialist cannot respond before the branch is determined",
            "state": original,
        }

    # TaxVerifier -> RevenueAnalyst : explicit approval
    if sender == ROLE_TAXV and receiver == ROLE_REVENUE:
        if not s["path"]["sent_to"].get(ROLE_TAXV):
            return {
                "accepted": False,
                "reason": "TaxVerifier must first receive RevenueAnalyst's path identification",
                "state": original,
            }
        if s["tax"]["approval_received"]:
            return {
                "accepted": False,
                "reason": "TaxVerifier already sent approval",
                "state": original,
            }
        if not _starts_with_approval(payload):
            return {
                "accepted": False,
                "reason": "Approval must start with `Approved` or `Verified`",
                "state": original,
            }
        if not s["tax"]["audit_received"]:
            return {
                "accepted": False,
                "reason": "TaxVerifier must wait for complete evidence from TaxSpecialist before approving",
                "state": original,
            }

        path = s["path"]["determined"]
        taxs_msg = str(s["tax"]["audit_payload"] or "").lower()

        if path == "high":
            # For high revenue, TaxSpecialist must have supplied some substantive audit report.
            if not str(s["tax"]["audit_payload"] or "").strip():
                return {
                    "accepted": False,
                    "reason": "High-revenue approval requires TaxSpecialist's substantive audit report",
                    "state": original,
                }
        elif path == "standard":
            # For standard revenue, require explicit acknowledgement that no high-revenue audit is needed.
            if not _contains_any(
                taxs_msg,
                [
                    "no high-revenue audit",
                    "no audit required",
                    "audit not required",
                    "standard path",
                    "threshold does not require",
                ],
            ):
                return {
                    "accepted": False,
                    "reason": "Standard-path approval requires an explicit acknowledgement that no high-revenue audit is needed",
                    "state": original,
                }
        else:
            return {
                "accepted": False,
                "reason": "Branch must be determined before approval",
                "state": original,
            }

        s["tax"]["approval_received"] = True
        s["tax"]["approval_payload"] = payload
        return {"accepted": True, "reason": "accepted", "state": s}

    # RevenueAnalyst -> Writer : approved substantive revenue analysis
    if sender == ROLE_REVENUE and receiver == ROLE_WRITER:
        # If path notice to Writer is still outstanding, treat this as a branch notice instead.
        if not s["path"]["sent_to"].get(ROLE_WRITER):
            return {
                "accepted": False,
                "reason": "RevenueAnalyst must first send Writer the branch identification before sending the final revenue analysis",
                "state": original,
            }
        if not _all_path_notices_sent(s):
            return {
                "accepted": False,
                "reason": "RevenueAnalyst must complete branch notifications to TaxVerifier, Writer, and TaxSpecialist before the final revenue analysis",
                "state": original,
            }
        if not s["tax"]["approval_received"]:
            return {
                "accepted": False,
                "reason": "RevenueAnalyst may send the substantive revenue analysis only after TaxVerifier's explicit approval",
                "state": original,
            }
        if s["revenue_analysis"]["sent_to_writer"]:
            return {
                "accepted": False,
                "reason": "RevenueAnalyst already sent the substantive revenue analysis to Writer",
                "state": original,
            }

        rv = s["fetcher"]["revenue_value"]
        ex = s["expense_analysis"]["amount"]
        if rv is None or ex is None:
            return {
                "accepted": False,
                "reason": "Revenue analysis requires both the revenue amount and the analyzed expense amount",
                "state": original,
            }

        nums = _parse_all_numbers(payload)
        has_r = any(abs(n - rv) <= 1e-9 for n in nums)
        has_e = any(abs(n - ex) <= 1e-9 for n in nums)
        if not (has_r and has_e):
            return {
                "accepted": False,
                "reason": "Revenue analysis payload must include both the actual revenue and expense amounts",
                "state": original,
            }

        s["revenue_analysis"]["sent_to_writer"] = True
        s["revenue_analysis"]["payload"] = payload
        return {"accepted": True, "reason": "accepted", "state": s}

    # Writer -> Fetcher : final quarterly report
    if sender == ROLE_WRITER and receiver == ROLE_FETCHER:
        if s["writer"]["final_sent"]:
            return {
                "accepted": False,
                "reason": "Writer already delivered the final report",
                "state": original,
            }
        if not s["path"]["sent_to"].get(ROLE_WRITER):
            return {
                "accepted": False,
                "reason": "Writer must wait for RevenueAnalyst to identify the branch context",
                "state": original,
            }
        if not s["expense_analysis"]["to_writer"]:
            return {
                "accepted": False,
                "reason": "Writer must wait for ExpenseAnalyst's substantive expense analysis",
                "state": original,
            }
        if not s["revenue_analysis"]["sent_to_writer"]:
            return {
                "accepted": False,
                "reason": "Writer must wait for RevenueAnalyst's approved substantive revenue analysis",
                "state": original,
            }
        if not str(payload or "").strip():
            return {
                "accepted": False,
                "reason": "Final quarterly report must be substantive",
                "state": original,
            }
        s["writer"]["final_sent"] = True
        s["writer"]["final_payload"] = payload
        return {"accepted": True, "reason": "accepted", "state": s}

    return {
        "accepted": False,
        "reason": "This sender/receiver combination is not accepted in the current state",
        "state": original,
    }


def is_terminal(state) -> Dict[str, Any]:
    if state.get("writer", {}).get("final_sent"):
        return {"complete": True, "outcome": "completed"}
    return {"complete": False, "outcome": "in_progress"}


def action_request(state, role) -> str:
    f = state["fetcher"]
    expense = state["expense_analysis"]
    path = state["path"]
    tax = state["tax"]
    revenue_analysis = state["revenue_analysis"]

    if role == ROLE_FETCHER:
        if not f["revenue_sent"]:
            return (
                "Send exactly one message to RevenueAnalyst. "
                "Receiver: RevenueAnalyst. "
                "Your payload must carry the quarterly revenue amount as a positive numeric value and make clear it is revenue."
            )
        if not f["expense_sent"]:
            return (
                "Send exactly one message to ExpenseAnalyst. "
                "Receiver: ExpenseAnalyst. "
                "Your payload must carry the quarterly expense amount as a nonnegative numeric value and make clear it is expense."
            )
        return "No send is currently accepted from you."

    if role == ROLE_EXPENSE:
        if f["expense_sent"] and not expense["to_revenue"]:
            return (
                "Send exactly one message to RevenueAnalyst. "
                "Receiver: RevenueAnalyst. "
                "Provide the analyzed numeric expense amount, confirm it is nonnegative, and keep the amount consistent with Fetcher's expense input."
            )
        if f["expense_sent"] and not expense["to_writer"]:
            return (
                "Send exactly one message to Writer. "
                "Receiver: Writer. "
                "Provide a substantive expense analysis including the numeric expense amount, important trends, and relevant report context. "
                "Keep the amount consistent with Fetcher's expense input."
            )
        return "No send is currently accepted from you."

    if role == ROLE_REVENUE:
        if f["revenue_sent"] and expense["to_revenue"] and not path["sent_to"].get(ROLE_TAXV):
            branch = _path_from_revenue(f["revenue_value"])
            if branch == "high":
                return (
                    "Send exactly one message to TaxVerifier. "
                    "Receiver: TaxVerifier. "
                    "Identify that the high-revenue path applies."
                )
            return (
                "Send exactly one message to TaxVerifier. "
                "Receiver: TaxVerifier. "
                "Identify that the standard path applies and state that no high-revenue audit is required."
            )

        if f["revenue_sent"] and expense["to_revenue"] and not path["sent_to"].get(ROLE_WRITER):
            branch = _path_from_revenue(f["revenue_value"])
            if branch == "high":
                return (
                    "Send exactly one message to Writer. "
                    "Receiver: Writer. "
                    "Identify that the high-revenue path applies so Writer has the branch context."
                )
            return (
                "Send exactly one message to Writer. "
                "Receiver: Writer. "
                "Identify that the standard path applies and that no high-revenue audit is required."
            )

        if f["revenue_sent"] and expense["to_revenue"] and not path["sent_to"].get(ROLE_TAXS):
            branch = _path_from_revenue(f["revenue_value"])
            if branch == "high":
                return (
                    "Send exactly one message to TaxSpecialist. "
                    "Receiver: TaxSpecialist. "
                    "Identify that the high-revenue path applies and explicitly request a substantive audit report to TaxVerifier."
                )
            return (
                "Send exactly one message to TaxSpecialist. "
                "Receiver: TaxSpecialist. "
                "Identify that the standard path applies and that no high-revenue audit is required."
            )

        if _all_path_notices_sent(state) and tax["approval_received"] and not revenue_analysis["sent_to_writer"]:
            return (
                "Send exactly one message to Writer. "
                "Receiver: Writer. "
                "Provide the substantive revenue analysis. "
                "It must include both the actual revenue amount and the actual expense amount, with combined finance context. "
                "Only send this after TaxVerifier's explicit approval."
            )

        return "No send is currently accepted from you."

    if role == ROLE_TAXS:
        if path["sent_to"].get(ROLE_TAXS) and not tax["audit_received"]:
            if path["determined"] == "high":
                return (
                    "Send exactly one message to TaxVerifier. "
                    "Receiver: TaxVerifier. "
                    "Provide a substantive tax audit report for the high-revenue case."
                )
            if path["determined"] == "standard":
                return (
                    "Send exactly one message to TaxVerifier. "
                    "Receiver: TaxVerifier. "
                    "Acknowledge explicitly that the standard path needs no high-revenue audit."
                )
        return "No send is currently accepted from you."

    if role == ROLE_TAXV:
        if path["sent_to"].get(ROLE_TAXV) and not tax["approval_received"]:
            if not tax["audit_received"]:
                return "No send is currently accepted from you."
            return (
                "Send exactly one message to RevenueAnalyst. "
                "Receiver: RevenueAnalyst. "
                "Give one explicit approval only if the branch evidence is complete and consistent. "
                "Start the payload with `Approved` or `Verified`."
            )
        return "No send is currently accepted from you."

    if role == ROLE_WRITER:
        if (
            path["sent_to"].get(ROLE_WRITER)
            and expense["to_writer"]
            and revenue_analysis["sent_to_writer"]
            and not state["writer"]["final_sent"]
        ):
            return (
                "Send exactly one message to Fetcher. "
                "Receiver: Fetcher. "
                "Compose and deliver the substantive final quarterly finance report using the branch context and both substantive analyses. "
                "Do not send an incomplete report."
            )
        return "No send is currently accepted from you."

    return "No send is currently accepted from you."
