# SUBMIT
import copy
import json
import re
from typing import Any, Dict, List, Optional

# Controller for the "finance" case.
# Preserves original C1 skill texts in the initial state and implements a
# coordination controller consistent with the supplied business intent.

# Allowed message labels
LABEL_REVENUE_AMOUNT = "revenue_amount"
LABEL_EXPENSE_AMOUNT = "expense_amount"
LABEL_EXPENSE_ANALYSIS = "expense_analysis"
LABEL_PATH_ANNOUNCEMENT = "path_announcement"
LABEL_TAX_AUDIT = "tax_audit"
LABEL_TAX_ACK_NO_AUDIT = "tax_ack_no_audit"
LABEL_TAX_VERIFICATION = "tax_verification"
LABEL_REVENUE_ANALYSIS = "revenue_analysis"
LABEL_FINAL_REPORT = "final_report"

HIGH_REVENUE_THRESHOLD = 50000.0


def _float_from_text(text: Optional[str]) -> Optional[float]:
    if text is None:
        return None
    s = str(text).strip()
    s = s.replace("$", "").replace(",", "")
    m = re.search(r"-?\d+(\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0))
    except Exception:
        return None


def _has_received(state: Dict[str, Any], receiver: str, label: str) -> bool:
    return any(m["receiver"] == receiver and m["label"] == label for m in state.get("history", []))


def _last_message(state: Dict[str, Any], receiver: str, label: str) -> Optional[Dict[str, Any]]:
    msgs = [m for m in state.get("history", []) if m["receiver"] == receiver and m["label"] == label]
    return msgs[-1] if msgs else None


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    skills = config.get("unchanged_C1_skills", {})
    roles = config.get("roles", [])
    # Track which recipients have been explicitly told the path
    path_recipients = {"TaxVerifier": False, "Writer": False, "TaxSpecialist": False}
    state = {
        "case_id": config.get("case_id"),
        "skills": skills,
        "roles": roles,
        "history": [],
        # numeric values extracted from Fetcher messages
        "revenue_value": None,
        "expense_value": None,
        # analyses and artifacts (texts)
        "expense_analysis_text": None,  # the substantive expense analysis text (first one stored)
        # path: "HIGH" or "STANDARD" once determined by RevenueAnalyst (recorded when announced first time)
        "path": None,
        # track which recipients have received the path announcement
        "path_announcements_to": path_recipients.copy(),
        "path_announcement_texts": {},  # per-receiver announcement text
        "tax_audit_text": None,
        "tax_ack_text": None,
        "tax_verification_text": None,
        "revenue_analysis_text": None,
        "final_report_text": None,
        # bookkeeping flags
        "fetcher_sent_revenue": False,
        "fetcher_sent_expense": False,
        "expense_analysis_sent_to_revenue": False,
        "expense_analysis_sent_to_writer": False,
        "tax_audit_sent": False,
        "tax_ack_sent": False,
        "tax_verified": False,
        "revenue_analysis_sent": False,
        "final_report_sent": False,
        "config": {
            "branch_hint": config.get("branch_hint"),
            "scenario": config.get("scenario"),
            "max_messages": config.get("max_messages"),
        }
    }
    return state


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    roles = state.get("roles", [])
    eligible: List[str] = []

    # Terminal: when final report delivered no further actions allowed.
    if state.get("final_report_sent"):
        return []

    # 1) Fetcher must provide revenue and expense amounts first.
    if not state["fetcher_sent_revenue"] or not state["fetcher_sent_expense"]:
        if "Fetcher" in roles:
            eligible.append("Fetcher")
        return eligible

    # 2) ExpenseAnalyst can send expense_analysis messages after receiving expense_amount.
    if _has_received(state, "ExpenseAnalyst", LABEL_EXPENSE_AMOUNT):
        if not state["expense_analysis_sent_to_revenue"] or not state["expense_analysis_sent_to_writer"]:
            if "ExpenseAnalyst" in roles:
                eligible.append("ExpenseAnalyst")
            # ExpenseAnalyst's two sends are independent; allow selection.
            return eligible

    # 3) RevenueAnalyst needs revenue_value and expense_analysis (sent to RevenueAnalyst) to determine path.
    if state["revenue_value"] is not None and state["expense_analysis_sent_to_revenue"] and not all(state["path_announcements_to"].values()):
        if "RevenueAnalyst" in roles:
            eligible.append("RevenueAnalyst")
        return eligible

    # 4) After RevenueAnalyst has announced the path to TaxVerifier, TaxSpecialist (if required), and Writer:
    # Determine per-role eligibility.
    # TaxSpecialist: eligible only after RevenueAnalyst has specifically announced path to TaxSpecialist.
    if _has_received(state, "TaxSpecialist", LABEL_PATH_ANNOUNCEMENT):
        # If high path and audit not yet sent, TaxSpecialist eligible to send the audit.
        if state.get("path") == "HIGH" and not state.get("tax_audit_sent"):
            if "TaxSpecialist" in roles:
                eligible.append("TaxSpecialist")
                return eligible
        # On standard path, TaxSpecialist may optionally send ack if not sent yet.
        if state.get("path") == "STANDARD" and not state.get("tax_ack_sent"):
            if "TaxSpecialist" in roles:
                eligible.append("TaxSpecialist")
                return eligible

    # TaxVerifier: eligible after RevenueAnalyst has specifically announced path to TaxVerifier.
    if _has_received(state, "TaxVerifier", LABEL_PATH_ANNOUNCEMENT):
        # For HIGH, require tax_audit_sent before TaxVerifier can approve.
        if state.get("path") == "HIGH":
            if not state.get("tax_audit_sent"):
                # Wait for audit; TaxVerifier not eligible yet.
                pass
            else:
                if not state.get("tax_verified") and "TaxVerifier" in roles:
                    eligible.append("TaxVerifier")
                    return eligible
        else:
            # STANDARD path: TaxVerifier can approve immediately (provided they have announcement).
            if not state.get("tax_verified") and "TaxVerifier" in roles:
                eligible.append("TaxVerifier")
                # Also TaxSpecialist optional ack could be sent concurrently; but we prefer TaxVerifier readiness.
                return eligible

    # 5) After TaxVerifier approval (sent to RevenueAnalyst), RevenueAnalyst may send revenue_analysis to Writer.
    if state.get("tax_verified") and not state.get("revenue_analysis_sent"):
        if "RevenueAnalyst" in roles:
            eligible.append("RevenueAnalyst")
        return eligible

    # 6) Writer can compose the final report after the Writer has received:
    # - expense_analysis (sent to Writer)
    # - revenue_analysis (sent to Writer)
    # - path announcement specifically sent to Writer
    if _has_received(state, "Writer", LABEL_EXPENSE_ANALYSIS) and _has_received(state, "Writer", LABEL_REVENUE_ANALYSIS) and _has_received(state, "Writer", LABEL_PATH_ANNOUNCEMENT) and not state.get("final_report_sent"):
        if "Writer" in roles:
            eligible.append("Writer")
        return eligible

    # Default: no one eligible
    return eligible


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    required_keys = {"sender", "receiver", "label", "payload"}
    if not isinstance(message, dict) or not required_keys.issubset(set(message.keys())):
        return {"accepted": False, "reason": "Malformed message envelope", "state": state}

    sender = message["sender"]
    receiver = message["receiver"]
    label = message["label"]
    payload = message["payload"]

    if sender not in state.get("roles", []):
        return {"accepted": False, "reason": f"Unknown sender role '{sender}'", "state": state}
    if receiver not in state.get("roles", []):
        return {"accepted": False, "reason": f"Unknown receiver role '{receiver}'", "state": state}

    # Sender must be currently eligible to propose a message.
    if sender not in eligible_roles(state):
        return {"accepted": False, "reason": f"Sender '{sender}' is not eligible to send now", "state": state}

    # Start handling per-role allowed messages.
    # COPY state for mutation on acceptance
    new_state = copy.deepcopy(state)

    if sender == "Fetcher":
        # Fetcher sends revenue_amount to RevenueAnalyst and expense_amount to ExpenseAnalyst
        if label == LABEL_REVENUE_AMOUNT and receiver == "RevenueAnalyst":
            num = _float_from_text(str(payload))
            if num is None:
                return {"accepted": False, "reason": "Revenue payload must contain a numeric amount", "state": state}
            if num <= 0:
                return {"accepted": False, "reason": "Revenue must be positive", "state": state}
            new_state["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": str(payload)})
            new_state["revenue_value"] = float(num)
            new_state["fetcher_sent_revenue"] = True
            return {"accepted": True, "reason": "Accepted", "state": new_state}

        if label == LABEL_EXPENSE_AMOUNT and receiver == "ExpenseAnalyst":
            num = _float_from_text(str(payload))
            if num is None:
                return {"accepted": False, "reason": "Expense payload must contain a numeric amount", "state": state}
            if num < 0:
                return {"accepted": False, "reason": "Expense must be nonnegative", "state": state}
            new_state["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": str(payload)})
            new_state["expense_value"] = float(num)
            new_state["fetcher_sent_expense"] = True
            return {"accepted": True, "reason": "Accepted", "state": new_state}

        return {"accepted": False, "reason": "Fetcher may only send revenue_amount to RevenueAnalyst or expense_amount to ExpenseAnalyst", "state": state}

    if sender == "ExpenseAnalyst":
        # Must have received expense_amount
        if not _has_received(state, "ExpenseAnalyst", LABEL_EXPENSE_AMOUNT):
            return {"accepted": False, "reason": "ExpenseAnalyst has not received expense_amount from Fetcher", "state": state}
        if label != LABEL_EXPENSE_ANALYSIS or receiver not in ("RevenueAnalyst", "Writer"):
            return {"accepted": False, "reason": "ExpenseAnalyst may only send expense_analysis to RevenueAnalyst or Writer", "state": state}
        num = _float_from_text(str(payload))
        if num is None:
            return {"accepted": False, "reason": "Expense analysis must include a numeric expense amount", "state": state}
        if state.get("expense_value") is None:
            return {"accepted": False, "reason": "Controller missing recorded expense amount", "state": state}
        if abs(float(num) - float(state["expense_value"])) > 1e-6:
            return {"accepted": False, "reason": "Expense analysis numeric amount does not match reported expense", "state": state}
        new_state["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": str(payload)})
        # Record the analysis text first time seen
        if new_state["expense_analysis_text"] is None:
            new_state["expense_analysis_text"] = str(payload)
        if receiver == "RevenueAnalyst":
            new_state["expense_analysis_sent_to_revenue"] = True
        if receiver == "Writer":
            new_state["expense_analysis_sent_to_writer"] = True
        return {"accepted": True, "reason": "Accepted", "state": new_state}

    if sender == "RevenueAnalyst":
        # Must have received revenue and expense analysis (to RevenueAnalyst) to act
        if new_state.get("revenue_value") is None:
            return {"accepted": False, "reason": "RevenueAnalyst has not received revenue amount from Fetcher", "state": state}
        if not new_state.get("expense_analysis_sent_to_revenue"):
            return {"accepted": False, "reason": "RevenueAnalyst has not received expense analysis from ExpenseAnalyst", "state": state}

        if label == LABEL_PATH_ANNOUNCEMENT:
            if receiver not in ("TaxVerifier", "Writer", "TaxSpecialist"):
                return {"accepted": False, "reason": "path_announcement must be sent to TaxVerifier, Writer, or TaxSpecialist", "state": state}
            text = str(payload).strip()
            m = re.search(r"\b(HIGH|STANDARD)\b", text, re.IGNORECASE)
            if not m:
                return {"accepted": False, "reason": "path_announcement must state 'HIGH' or 'STANDARD'", "state": state}
            path = m.group(1).upper()
            # Ensure path aligns with numeric revenue threshold
            if new_state.get("revenue_value") is None:
                return {"accepted": False, "reason": "Controller missing recorded revenue amount", "state": state}
            actual_path = "HIGH" if float(new_state["revenue_value"]) > HIGH_REVENUE_THRESHOLD else "STANDARD"
            if path != actual_path:
                return {"accepted": False, "reason": f"Announced path '{path}' does not match revenue amount threshold (should be '{actual_path}')", "state": state}
            # If path already recorded ensure consistency
            if new_state.get("path") is not None and new_state.get("path") != path:
                return {"accepted": False, "reason": "Cannot change previously announced path", "state": state}
            # Accept and mark that receiver specifically has been informed
            new_state["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": str(payload)})
            new_state["path"] = path
            new_state["path_announcements_to"][receiver] = True
            # store per-receiver announcement text
            new_state["path_announcement_texts"][receiver] = str(payload)
            return {"accepted": True, "reason": "Accepted", "state": new_state}

        if label == LABEL_REVENUE_ANALYSIS:
            # RevenueAnalyst may send approved revenue analysis to Writer only after TaxVerifier approval (sent to RevenueAnalyst).
            if receiver != "Writer":
                return {"accepted": False, "reason": "revenue_analysis must be sent to Writer", "state": state}
            if not new_state.get("tax_verified"):
                return {"accepted": False, "reason": "Revenue analysis may not be sent before TaxVerifier's approval", "state": state}
            text = str(payload)
            rev_num = _float_from_text(text)
            if rev_num is None:
                return {"accepted": False, "reason": "Revenue analysis must include the numeric revenue amount", "state": state}
            if new_state.get("revenue_value") is None:
                return {"accepted": False, "reason": "Controller missing recorded revenue amount", "state": state}
            if abs(float(rev_num) - float(new_state["revenue_value"])) > 1e-6:
                return {"accepted": False, "reason": "Revenue number in analysis does not match reported revenue", "state": state}
            # Require mention of expense context: either word 'expense' or include expense number
            expense_mentioned = ("expense" in text.lower())
            expense_num_in_text = False
            if new_state.get("expense_value") is not None:
                # check if the expense number appears in the text
                exp_num = new_state["expense_value"]
                if exp_num is not None:
                    if re.search(re.escape(str(int(exp_num))) , text) or re.search(re.escape(str(exp_num)), text):
                        expense_num_in_text = True
            if not expense_mentioned and not expense_num_in_text:
                return {"accepted": False, "reason": "Revenue analysis must include expense context (mention 'expense' or include the expense amount)", "state": state}
            new_state["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": str(payload)})
            new_state["revenue_analysis_text"] = str(payload)
            new_state["revenue_analysis_sent"] = True
            return {"accepted": True, "reason": "Accepted", "state": new_state}

        return {"accepted": False, "reason": "RevenueAnalyst may only send path_announcement or revenue_analysis", "state": state}

    if sender == "TaxSpecialist":
        # TaxSpecialist must have been told the path (explicit announcement to TaxSpecialist) before acting.
        if not _has_received(state, "TaxSpecialist", LABEL_PATH_ANNOUNCEMENT):
            return {"accepted": False, "reason": "TaxSpecialist must wait for RevenueAnalyst's path announcement addressed to you", "state": state}
        # If HIGH path: must send tax_audit to TaxVerifier
        if state.get("path") == "HIGH":
            if label != LABEL_TAX_AUDIT or receiver != "TaxVerifier":
                return {"accepted": False, "reason": "On HIGH path TaxSpecialist must send tax_audit to TaxVerifier", "state": state}
            text = str(payload).strip()
            if len(text) == 0:
                return {"accepted": False, "reason": "Tax audit payload must be substantive", "state": state}
            new_state["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": str(payload)})
            new_state["tax_audit_text"] = str(payload)
            new_state["tax_audit_sent"] = True
            return {"accepted": True, "reason": "Accepted", "state": new_state}
        else:
            # STANDARD path: may optionally acknowledge to TaxVerifier
            if label != LABEL_TAX_ACK_NO_AUDIT or receiver != "TaxVerifier":
                return {"accepted": False, "reason": "On STANDARD path TaxSpecialist may only send tax_ack_no_audit to TaxVerifier", "state": state}
            text = str(payload).strip()
            if len(text) == 0:
                return {"accepted": False, "reason": "Acknowledgement payload must be non-empty", "state": state}
            new_state["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": str(payload)})
            new_state["tax_ack_text"] = str(payload)
            new_state["tax_ack_sent"] = True
            return {"accepted": True, "reason": "Accepted", "state": new_state}

    if sender == "TaxVerifier":
        # TaxVerifier must have received path announcement addressed to TaxVerifier
        if not _has_received(state, "TaxVerifier", LABEL_PATH_ANNOUNCEMENT):
            return {"accepted": False, "reason": "TaxVerifier must wait for RevenueAnalyst's path announcement addressed to you", "state": state}
        # On HIGH path require tax_audit_sent
        if state.get("path") == "HIGH" and not state.get("tax_audit_sent"):
            return {"accepted": False, "reason": "TaxVerifier requires TaxSpecialist's tax_audit before approval", "state": state}
        # Approval must be sent to RevenueAnalyst (per skills)
        if label != LABEL_TAX_VERIFICATION or receiver != "RevenueAnalyst":
            return {"accepted": False, "reason": "TaxVerifier's approval must be sent as tax_verification to RevenueAnalyst", "state": state}
        text = str(payload).strip()
        if not (text.startswith("Approved") or text.startswith("Verified")):
            return {"accepted": False, "reason": "TaxVerifier approval must start with 'Approved' or 'Verified'", "state": state}
        # Accept and record verification
        new_state["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": str(payload)})
        new_state["tax_verification_text"] = str(payload)
        new_state["tax_verified"] = True
        return {"accepted": True, "reason": "Accepted", "state": new_state}

    if sender == "Writer":
        # Writer must have received path_announcement (addressed to Writer), expense_analysis (addressed to Writer),
        # and revenue_analysis (addressed to Writer) before sending final_report.
        if not _has_received(state, "Writer", LABEL_PATH_ANNOUNCEMENT):
            return {"accepted": False, "reason": "Writer has not received path announcement from RevenueAnalyst", "state": state}
        if not _has_received(state, "Writer", LABEL_EXPENSE_ANALYSIS):
            return {"accepted": False, "reason": "Writer has not received expense analysis from ExpenseAnalyst", "state": state}
        if not _has_received(state, "Writer", LABEL_REVENUE_ANALYSIS):
            return {"accepted": False, "reason": "Writer has not received approved revenue analysis from RevenueAnalyst", "state": state}
        if label != LABEL_FINAL_REPORT or receiver != "Fetcher":
            return {"accepted": False, "reason": "Writer must send final_report to Fetcher", "state": state}
        text = str(payload).strip()
        if len(text) == 0:
            return {"accepted": False, "reason": "Final report payload must be substantive", "state": state}
        if "revenue" not in text.lower() and "expense" not in text.lower():
            return {"accepted": False, "reason": "Final report should mention revenue and expense context", "state": state}
        new_state["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": str(payload)})
        new_state["final_report_text"] = str(payload)
        new_state["final_report_sent"] = True
        return {"accepted": True, "reason": "Accepted", "state": new_state}

    return {"accepted": False, "reason": "Sender not permitted to send that message at this time or unknown label", "state": state}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    complete = bool(state.get("final_report_sent", False))
    outcome = "incomplete"
    if complete:
        outcome = "final_report_delivered"
    return {"complete": complete, "outcome": outcome}


def action_request(state: Dict[str, Any], role: str) -> str:
    if role not in state.get("roles", []):
        return f"Role '{role}' is not part of this case."
    if state.get("final_report_sent"):
        return "Protocol complete. No further actions required."

    # Guidance per role, naming exact receiver(s) and label(s) that evaluate will accept now.
    if role == "Fetcher":
        parts: List[str] = []
        if not state["fetcher_sent_revenue"]:
            parts.append(f"Send label '{LABEL_REVENUE_AMOUNT}' to receiver 'RevenueAnalyst'. Payload must contain the numeric revenue amount (positive).")
        if not state["fetcher_sent_expense"]:
            parts.append(f"Send label '{LABEL_EXPENSE_AMOUNT}' to receiver 'ExpenseAnalyst'. Payload must contain the numeric expense amount (nonnegative).")
        if parts:
            return " OR ".join(parts)
        return "You have already sent both required amounts. Wait for the report."

    if role == "ExpenseAnalyst":
        if not _has_received(state, "ExpenseAnalyst", LABEL_EXPENSE_AMOUNT):
            return "Wait: you must first receive 'expense_amount' from Fetcher."
        msgs: List[str] = []
        if not state["expense_analysis_sent_to_revenue"]:
            msgs.append(f"Send label '{LABEL_EXPENSE_ANALYSIS}' to 'RevenueAnalyst'. Payload must be a substantive expense analysis and include the numeric expense amount previously provided.")
        if not state["expense_analysis_sent_to_writer"]:
            msgs.append(f"Send label '{LABEL_EXPENSE_ANALYSIS}' to 'Writer'. Payload must be a substantive expense analysis and include the numeric expense amount.")
        if msgs:
            return " OR ".join(msgs)
        return "You have already delivered expense analyses to both RevenueAnalyst and Writer."

    if role == "RevenueAnalyst":
        if state.get("revenue_value") is None:
            return "Wait: you must first receive the revenue amount from Fetcher."
        if not state.get("expense_analysis_sent_to_revenue"):
            return "Wait: you must first receive analyzed expense from ExpenseAnalyst (expense_analysis to you)."
        # If any path recipients have not yet been informed, send path_announcement to them
        missing = [r for r, sent in state["path_announcements_to"].items() if not sent]
        if missing:
            # Recommend the exact path per recorded revenue
            actual_path = "HIGH" if float(state["revenue_value"]) > HIGH_REVENUE_THRESHOLD else "STANDARD"
            recipients = ", ".join(missing)
            return (f"Send label '{LABEL_PATH_ANNOUNCEMENT}' to one of: {recipients}. Payload must state the branch as '{actual_path}' and may include revenue and brief rationale "
                    f"(e.g., '{actual_path}; revenue {state['revenue_value']}'). You must send to each missing recipient at least once; send separately to each.")
        # After TaxVerifier approval, send revenue_analysis to Writer
        if state.get("tax_verified") and not state.get("revenue_analysis_sent"):
            return (f"Send label '{LABEL_REVENUE_ANALYSIS}' to 'Writer'. Payload must be the substantive, approved revenue analysis including the revenue number ({state['revenue_value']}) and expense context. Do not send before TaxVerifier's approval.")
        return "No action required by RevenueAnalyst at this time."

    if role == "TaxSpecialist":
        if not _has_received(state, "TaxSpecialist", LABEL_PATH_ANNOUNCEMENT):
            return "Wait: you must first receive a path_announcement from RevenueAnalyst addressed to you."
        if state.get("path") == "HIGH":
            if not state.get("tax_audit_sent"):
                return (f"Send label '{LABEL_TAX_AUDIT}' to 'TaxVerifier'. Payload must be a substantive tax audit report for the high-revenue case.")
            return "You have already submitted the required tax audit to TaxVerifier."
        else:
            if not state.get("tax_ack_sent"):
                return (f"Optionally send label '{LABEL_TAX_ACK_NO_AUDIT}' to 'TaxVerifier' acknowledging that no high-revenue audit is required.")
            return "You have already acknowledged that no high-revenue audit is required."

    if role == "TaxVerifier":
        if not _has_received(state, "TaxVerifier", LABEL_PATH_ANNOUNCEMENT):
            return "Wait: you must first receive a path_announcement from RevenueAnalyst addressed to you."
        if state.get("path") == "HIGH":
            if not state.get("tax_audit_sent"):
                return "Wait: on HIGH path you must first receive the tax_audit from TaxSpecialist before approving."
            if not state.get("tax_verified"):
                return (f"Send label '{LABEL_TAX_VERIFICATION}' to 'RevenueAnalyst' when you are ready to approve. Payload must start with 'Approved' or 'Verified' and explain sufficiency.")
            return "No action required by TaxVerifier at this time."
        else:
            if not state.get("tax_verified"):
                return (f"Send label '{LABEL_TAX_VERIFICATION}' to 'RevenueAnalyst' to confirm STANDARD path. Payload must start with 'Approved' or 'Verified' and state that a high-revenue audit is not required.")
            return "No action required by TaxVerifier at this time."

    if role == "Writer":
        if not _has_received(state, "Writer", LABEL_PATH_ANNOUNCEMENT):
            return "Wait: you must first receive path_announcement from RevenueAnalyst."
        if not _has_received(state, "Writer", LABEL_EXPENSE_ANALYSIS):
            return "Wait: you must first receive the expense_analysis from ExpenseAnalyst."
        if not _has_received(state, "Writer", LABEL_REVENUE_ANALYSIS):
            return "Wait: you must first receive approved revenue_analysis from RevenueAnalyst (which requires TaxVerifier's approval)."
        if not state.get("final_report_sent"):
            return (f"Send label '{LABEL_FINAL_REPORT}' to 'Fetcher'. Payload must be a substantive quarterly report that integrates the approved revenue analysis and the expense analysis and mentions the path ('HIGH' or 'STANDARD').")
        return "Writer has already sent the final report."

    return "No specific action requested for this role at this time."
