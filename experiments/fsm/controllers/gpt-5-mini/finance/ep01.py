# SUBMIT
from __future__ import annotations
import re
import copy
from typing import Any, Dict, List, Optional, Tuple

# Controller for the "finance" case.
# Preserves original supplied skill texts in state for reference.

SKILLS = {
    "Fetcher": "# Fetcher\r\n\r\nRetrieve accurate quarterly revenue and expense totals from the financial\r\nsources. Send the revenue amount to RevenueAnalyst. Send the expense amount to\r\nExpenseAnalyst. Use positive revenue and nonnegative expense values.\r\n\r\nAfter you provide both inputs, wait for Writer to deliver the completed\r\nquarterly report. Do not invent an analysis or approve the report yourself.\r\n",
    "RevenueAnalyst": "# RevenueAnalyst\r\n\r\nWait for the revenue amount from Fetcher and the analyzed expense amount from\r\nExpenseAnalyst. Revenue above $50,000 uses the high-revenue path. Revenue at or\r\nbelow $50,000 uses the standard path.\r\n\r\nTell TaxVerifier, Writer, and TaxSpecialist which path applies. On the\r\nhigh-revenue path, ask TaxSpecialist to send a substantive audit report to\r\nTaxVerifier. On the standard path, state that no high-revenue audit is required.\r\n\r\nWait for TaxVerifier's explicit approval. Then send Writer a substantive\r\nrevenue analysis that includes the revenue and expense context. Never send the\r\nfinal analysis before approval.\r\n",
    "ExpenseAnalyst": "# ExpenseAnalyst\r\n\r\nWait for the raw expense amount from Fetcher. Confirm that it is nonnegative.\r\nSend the analyzed numeric expense amount to RevenueAnalyst for combined\r\nanalysis.\r\n\r\nAlso send Writer a substantive expense analysis. Describe the expense amount,\r\nimportant trends, and relevant report context. Do not approve revenue or\r\nproduce the final report.\r\n",
    "Writer": "# Writer\r\n\r\nWait for RevenueAnalyst to identify the high-revenue or standard path. Also\r\nwait for substantive revenue and expense analyses.\r\n\r\nTreat the revenue analysis as approved only when RevenueAnalyst sends it after\r\nTaxVerifier's decision. Compose one substantive quarterly report from both\r\nanalyses and the branch context. Deliver that report to Fetcher. Do not deliver\r\nan incomplete report.\r\n",
    "TaxVerifier": "# TaxVerifier\r\n\r\nWait for RevenueAnalyst to identify the revenue path. For high revenue, wait\r\nfor TaxSpecialist's substantive audit report. For standard revenue, confirm\r\nthat the threshold does not require that audit.\r\n\r\nReturn one explicit approval only when the evidence is complete and\r\nconsistent. Start the response with `Approved` or `Verified`. Never approve\r\nyour own work.\r\n",
    "TaxSpecialist": "# TaxSpecialist\r\n\r\nWait for RevenueAnalyst to identify the revenue path. If revenue exceeds\r\n$50,000, perform the requested tax audit and return a substantive audit report\r\nto TaxVerifier.\r\n\r\nIf revenue is at or below $50,000, acknowledge that the standard path needs no\r\nhigh-revenue audit. Do not issue TaxVerifier's approval or write the final\r\nreport.\r\n"
}

# Helper: extract first numeric amount from text.
_amount_re = re.compile(r"[-+]?\$?\s*([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d+)?|[0-9]+(?:\.\d+)?)")

def parse_amount(text: str) -> Optional[float]:
    if not isinstance(text, str):
        return None
    m = _amount_re.search(text)
    if not m:
        return None
    s = m.group(1).replace(",", "")
    try:
        return float(s)
    except Exception:
        return None

def _clone(state: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(state)

# Internal: possible labels we accept
LABELS = {
    "revenue_amount",
    "expense_amount",
    "analyzed_expense",
    "expense_analysis",
    "path_notice",
    "audit_report",
    "no_audit_ack",
    "tax_approval",
    "revenue_analysis",
    "final_report"
}

# Conditions
HIGH_REVENUE_THRESHOLD = 50000.0

# -------------------------
# API functions to implement
# -------------------------
def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Create initial controller state. Must be JSON-serializable.
    """
    state = {
        "case_id": config.get("case_id"),
        "skills": SKILLS,
        "roles": list(config.get("roles", [])),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        # history of accepted envelopes
        "messages": [],  # each is dict(sender, receiver, label, payload)
        # parsed numeric values and flags
        "revenue_value": None,
        "expense_value": None,
        "fetched_revenue_sent": False,
        "fetched_expense_sent": False,
        "expense_analyzed_sent_to_RA": False,
        "expense_analysis_sent_to_writer": False,
        "path_notice_sent_to_TaxVerifier": False,
        "path_notice_sent_to_Writer": False,
        "path_notice_sent_to_TaxSpecialist": False,
        "taxspecialist_audit_received_by_TV": False,
        "taxspecialist_ack_received_by_TV": False,
        "tax_approval_sent_to_RA": False,
        "revenue_analysis_sent_to_writer": False,
        "final_report_sent_to_fetcher": False,
        # book-keeping: path determined when RA sends any path_notice
        "determined_path": None,  # "high" or "standard" when determined
        # store last diagnostics for rejected sends
        "last_rejection": None,
    }
    return state

def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return distinct declared role names that can legally propose a message now.
    """
    roles = state.get("roles", [])
    elig = set()

    # Fetcher: must send revenue_amount and expense_amount to start
    if not state["fetched_revenue_sent"] or not state["fetched_expense_sent"]:
        elig.add("Fetcher")

    # ExpenseAnalyst: eligible only after Fetcher sent expense_amount and before it sends analyzed outputs
    if state["fetched_expense_sent"]:
        if not state["expense_analyzed_sent_to_RA"] or not state["expense_analysis_sent_to_writer"]:
            elig.add("ExpenseAnalyst")

    # RevenueAnalyst: eligible to send path_notice only after both revenue and analyzed expense are available
    if state["fetched_revenue_sent"] and state["expense_analyzed_sent_to_RA"]:
        # RA may need to send path notices to up to three recipients
        if (not state["path_notice_sent_to_TaxVerifier"] or
            not state["path_notice_sent_to_Writer"] or
            not state["path_notice_sent_to_TaxSpecialist"]):
            elig.add("RevenueAnalyst")
        # RA may send revenue_analysis after tax approval
        if state["tax_approval_sent_to_RA"] and not state["revenue_analysis_sent_to_writer"]:
            elig.add("RevenueAnalyst")

    # TaxSpecialist: eligible after RA has sent path_notice to TaxSpecialist
    if state["path_notice_sent_to_TaxSpecialist"]:
        if state["determined_path"] == "high" and not state["taxspecialist_audit_received_by_TV"]:
            elig.add("TaxSpecialist")
        if state["determined_path"] == "standard" and not state["taxspecialist_ack_received_by_TV"]:
            # optional ack allowed once
            elig.add("TaxSpecialist")

    # TaxVerifier: eligible after receiving path_notice to TaxVerifier. Approval allowed only when required evidence present.
    if state["path_notice_sent_to_TaxVerifier"] and not state["tax_approval_sent_to_RA"]:
        if state["determined_path"] == "standard":
            elig.add("TaxVerifier")
        elif state["determined_path"] == "high" and state["taxspecialist_audit_received_by_TV"]:
            elig.add("TaxVerifier")

    # Writer: eligible only after it has received expense_analysis, path_notice, and revenue_analysis
    if state["path_notice_sent_to_Writer"] and state["expense_analysis_sent_to_writer"] and state["revenue_analysis_sent_to_writer"]:
        if not state["final_report_sent_to_fetcher"]:
            elig.add("Writer")

    return [r for r in roles if r in elig]

def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and, if allowed, accept a proposed message and return the updated state.
    message contains sender, receiver, label, payload.
    """
    st = _clone(state)
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload", "")

    # Basic validation
    if sender not in st.get("roles", []):
        return {"accepted": False, "reason": f"Unknown sender: {sender}", "state": state}
    if receiver not in st.get("roles", []):
        return {"accepted": False, "reason": f"Unknown receiver: {receiver}", "state": state}
    if label not in LABELS:
        return {"accepted": False, "reason": f"Unknown label: {label}", "state": state}

    # Reject if terminal already reached (no further sends allowed)
    term = is_terminal(st)
    if term.get("complete"):
        return {"accepted": False, "reason": "Case already complete; no further messages accepted.", "state": state}

    def reject(reason: str):
        st["last_rejection"] = reason
        return {"accepted": False, "reason": reason, "state": state}

    # Handle Fetcher sends
    if sender == "Fetcher":
        if label == "revenue_amount" and receiver == "RevenueAnalyst":
            if st["fetched_revenue_sent"]:
                return reject("Revenue amount already sent by Fetcher.")
            amt = parse_amount(payload)
            if amt is None:
                return reject("Fetcher revenue payload must include a numeric revenue amount.")
            if amt <= 0:
                return reject("Revenue must be positive.")
            st["revenue_value"] = float(amt)
            st["fetched_revenue_sent"] = True
            st["messages"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            return {"accepted": True, "reason": "Accepted revenue sent to RevenueAnalyst.", "state": st}
        elif label == "expense_amount" and receiver == "ExpenseAnalyst":
            if st["fetched_expense_sent"]:
                return reject("Expense amount already sent by Fetcher.")
            amt = parse_amount(payload)
            if amt is None:
                return reject("Fetcher expense payload must include a numeric expense amount.")
            if amt < 0:
                return reject("Expense must be nonnegative.")
            st["expense_value"] = float(amt)
            st["fetched_expense_sent"] = True
            st["messages"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            return {"accepted": True, "reason": "Accepted expense sent to ExpenseAnalyst.", "state": st}
        else:
            return reject("Fetcher may only send revenue_amount to RevenueAnalyst or expense_amount to ExpenseAnalyst at this time.")

    # ExpenseAnalyst sends
    if sender == "ExpenseAnalyst":
        if not st["fetched_expense_sent"]:
            return reject("ExpenseAnalyst has not received expense_amount from Fetcher yet.")
        if label == "analyzed_expense" and receiver == "RevenueAnalyst":
            if st["expense_analyzed_sent_to_RA"]:
                return reject("ExpenseAnalyst already sent analyzed expense to RevenueAnalyst.")
            amt = parse_amount(payload)
            if amt is None:
                return reject("analyzed_expense payload must include a numeric analyzed expense amount.")
            if st["expense_value"] is not None and abs(float(amt) - st["expense_value"]) > 1e-6:
                return reject("analyzed_expense numeric value must match the expense amount originally provided by Fetcher.")
            st["expense_analyzed_sent_to_RA"] = True
            st["messages"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            return {"accepted": True, "reason": "Accepted analyzed_expense to RevenueAnalyst.", "state": st}
        elif label == "expense_analysis" and receiver == "Writer":
            if st["expense_analysis_sent_to_writer"]:
                return reject("ExpenseAnalyst already sent expense_analysis to Writer.")
            amt = parse_amount(payload)
            if amt is None:
                return reject("expense_analysis payload must include a numeric expense amount.")
            if st["expense_value"] is not None and abs(float(amt) - st["expense_value"]) > 1e-6:
                return reject("expense_analysis numeric amount must match the expense amount originally provided by Fetcher.")
            # require some non-empty text describing trends: simple heuristic: length > 10
            if len(payload.strip()) < 10:
                return reject("expense_analysis should include substantive description (longer text).")
            st["expense_analysis_sent_to_writer"] = True
            st["messages"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            return {"accepted": True, "reason": "Accepted expense_analysis to Writer.", "state": st}
        else:
            return reject("ExpenseAnalyst can send analyzed_expense to RevenueAnalyst or expense_analysis to Writer.")

    # RevenueAnalyst sends
    if sender == "RevenueAnalyst":
        if label == "path_notice":
            if not (st["fetched_revenue_sent"] and st["expense_analyzed_sent_to_RA"]):
                return reject("RevenueAnalyst may not decide path until both revenue and analyzed expense are available.")
            # Accept path_notice to any of the three recipients if not already sent to that recipient
            if receiver not in {"TaxVerifier", "Writer", "TaxSpecialist"}:
                return reject("RevenueAnalyst path_notice receiver must be TaxVerifier, Writer, or TaxSpecialist.")
            # Prevent duplicate per-target sends
            if receiver == "TaxVerifier" and st["path_notice_sent_to_TaxVerifier"]:
                return reject("path_notice already sent to TaxVerifier.")
            if receiver == "Writer" and st["path_notice_sent_to_Writer"]:
                return reject("path_notice already sent to Writer.")
            if receiver == "TaxSpecialist" and st["path_notice_sent_to_TaxSpecialist"]:
                return reject("path_notice already sent to TaxSpecialist.")

            # Validate payload includes the revenue amount and explicit path word consistent with internal amount
            amt = parse_amount(payload)
            if amt is None or st["revenue_value"] is None or abs(float(amt) - st["revenue_value"]) > 1e-6:
                return reject("path_notice must include the revenue amount matching the fetched revenue.")
            # enforce included path string ("high" or "standard")
            text = (payload or "").lower()
            if "high" in text:
                declared = "high"
            elif "standard" in text:
                declared = "standard"
            else:
                return reject("path_notice must state whether path is 'high' or 'standard'.")
            computed = "high" if st["revenue_value"] > HIGH_REVENUE_THRESHOLD else "standard"
            if declared != computed:
                return reject(f"path_notice declares '{declared}' but computed path based on revenue is '{computed}'.")
            # Accept and set flags
            st["determined_path"] = computed
            if receiver == "TaxVerifier":
                st["path_notice_sent_to_TaxVerifier"] = True
            elif receiver == "Writer":
                st["path_notice_sent_to_Writer"] = True
            else:  # TaxSpecialist
                st["path_notice_sent_to_TaxSpecialist"] = True
            st["messages"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            return {"accepted": True, "reason": f"Accepted path_notice to {receiver} ({computed}).", "state": st}

        elif label == "revenue_analysis" and receiver == "Writer":
            # revenue_analysis allowed only after TaxVerifier's explicit approval
            if not st["tax_approval_sent_to_RA"]:
                return reject("RevenueAnalyst may not send revenue_analysis until TaxVerifier has provided explicit approval.")
            if st["revenue_analysis_sent_to_writer"]:
                return reject("Revenue analysis already sent to Writer.")
            # Validate payload contains both revenue and expense numbers
            nums = re.findall(r"[-+]?\$?\s*([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d+)?|[0-9]+(?:\.\d+)?)", payload)
            if len(nums) < 2:
                return reject("revenue_analysis must include both revenue and expense numeric values.")
            try:
                rev_num = float(nums[0].replace(",", ""))
                exp_num = float(nums[1].replace(",", ""))
            except Exception:
                return reject("revenue_analysis numeric values could not be parsed.")
            if st["revenue_value"] is not None and abs(rev_num - st["revenue_value"]) > 1e-6:
                return reject("revenue_analysis revenue number must match the fetched revenue.")
            if st["expense_value"] is not None and abs(exp_num - st["expense_value"]) > 1e-6:
                return reject("revenue_analysis expense number must match the fetched expense.")
            # require substantive analysis text
            if len(payload.strip()) < 20:
                return reject("revenue_analysis should include substantive analysis text.")
            st["revenue_analysis_sent_to_writer"] = True
            st["messages"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            return {"accepted": True, "reason": "Accepted revenue_analysis to Writer.", "state": st}
        else:
            return reject("RevenueAnalyst can send path_notice to TaxVerifier/Writer/TaxSpecialist or revenue_analysis to Writer (after approval).")

    # TaxSpecialist sends
    if sender == "TaxSpecialist":
        if not st["path_notice_sent_to_TaxSpecialist"]:
            return reject("TaxSpecialist has not yet received a path_notice from RevenueAnalyst.")
        if st["determined_path"] == "high":
            if label != "audit_report" or receiver != "TaxVerifier":
                return reject("For high-revenue path, TaxSpecialist should send audit_report to TaxVerifier.")
            if st["taxspecialist_audit_received_by_TV"]:
                return reject("TaxSpecialist audit_report already sent to TaxVerifier.")
            # require substantive content
            if len(payload.strip()) < 20:
                return reject("audit_report should be substantive.")
            # require audit to reference revenue number
            amt = parse_amount(payload)
            if st["revenue_value"] is not None and (amt is None or abs(float(amt) - st["revenue_value"]) > 1e-6):
                return reject("audit_report should reference the revenue amount provided by RevenueAnalyst.")
            st["taxspecialist_audit_received_by_TV"] = True
            st["messages"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            return {"accepted": True, "reason": "Accepted audit_report to TaxVerifier.", "state": st}
        else:
            # standard path: TaxSpecialist may optionally acknowledge to TaxVerifier
            if label != "no_audit_ack" or receiver != "TaxVerifier":
                return reject("For standard path, TaxSpecialist should send no_audit_ack to TaxVerifier (optional).")
            if st["taxspecialist_ack_received_by_TV"]:
                return reject("TaxSpecialist already acknowledged no-audit to TaxVerifier.")
            if len(payload.strip()) < 5:
                return reject("no_audit_ack should include a short acknowledgment.")
            st["taxspecialist_ack_received_by_TV"] = True
            st["messages"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            return {"accepted": True, "reason": "Accepted no_audit_ack to TaxVerifier.", "state": st}

    # TaxVerifier sends
    if sender == "TaxVerifier":
        if not st["path_notice_sent_to_TaxVerifier"]:
            return reject("TaxVerifier has not yet received path_notice from RevenueAnalyst.")
        if label != "tax_approval" or receiver != "RevenueAnalyst":
            return reject("TaxVerifier may only send tax_approval to RevenueAnalyst.")
        # If high path, require audit received
        if st["determined_path"] == "high" and not st["taxspecialist_audit_received_by_TV"]:
            return reject("TaxVerifier cannot approve high-revenue path until TaxSpecialist's audit_report is received.")
        # payload must start with Approved or Verified
        if not isinstance(payload, str) or not (payload.strip().startswith("Approved") or payload.strip().startswith("Verified")):
            return reject("tax_approval payload must start with 'Approved' or 'Verified'.")
        st["tax_approval_sent_to_RA"] = True
        st["messages"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
        return {"accepted": True, "reason": "Accepted tax_approval to RevenueAnalyst.", "state": st}

    # Writer sends
    if sender == "Writer":
        if label != "final_report" or receiver != "Fetcher":
            return reject("Writer may only send final_report to Fetcher.")
        # ensure writer has received required inputs
        if not st["path_notice_sent_to_Writer"]:
            return reject("Writer has not received path_notice from RevenueAnalyst.")
        if not st["expense_analysis_sent_to_writer"]:
            return reject("Writer has not received expense_analysis from ExpenseAnalyst.")
        if not st["revenue_analysis_sent_to_writer"]:
            return reject("Writer has not received the approved revenue_analysis from RevenueAnalyst.")
        if st["final_report_sent_to_fetcher"]:
            return reject("final_report already sent to Fetcher.")
        # require content mention both revenue and expense numbers and path
        nums = re.findall(r"[-+]?\$?\s*([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d+)?|[0-9]+(?:\.\d+)?)", payload)
        if len(nums) < 2:
            return reject("final_report should include both revenue and expense numeric values.")
        # ensure path word present
        if ("high" not in (payload or "").lower()) and ("standard" not in (payload or "").lower()):
            return reject("final_report should state whether the high-revenue or standard path applies.")
        st["final_report_sent_to_fetcher"] = True
        st["messages"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
        return {"accepted": True, "reason": "Accepted final_report to Fetcher.", "state": st}

    return reject("Message not allowed in current state or unexpected sender/label/receiver combination.")

def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return whether the protocol is complete. complete==True only after all obligations for an allowed terminal branch finish.
    For this scenario the terminal condition is that Writer has delivered the final_report to Fetcher.
    """
    complete = bool(state.get("final_report_sent_to_fetcher", False))
    outcome = "completed" if complete else "in_progress"
    return {"complete": complete, "outcome": outcome}

def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Guidance shown to the selected role describing exactly which receiver(s), label(s), and payload content the controller will accept now.
    """
    # Helper to list allowed actions for a role
    def allowed_for(role_name: str) -> List[Tuple[str, str, str]]:
        acts = []
        st = state
        if role_name == "Fetcher":
            if not st["fetched_revenue_sent"]:
                acts.append(("RevenueAnalyst", "revenue_amount", "Include a numeric revenue amount > 0 (e.g. 'revenue: 60000')."))
            if not st["fetched_expense_sent"]:
                acts.append(("ExpenseAnalyst", "expense_amount", "Include a numeric expense amount >= 0 (e.g. 'expense: 12345')."))
        elif role_name == "ExpenseAnalyst":
            if st["fetched_expense_sent"] and not st["expense_analyzed_sent_to_RA"]:
                acts.append(("RevenueAnalyst", "analyzed_expense", "Include the numeric analyzed expense equal to the fetched expense (e.g. 'analyzed expense: 12345')."))
            if st["fetched_expense_sent"] and not st["expense_analysis_sent_to_writer"]:
                acts.append(("Writer", "expense_analysis", "Include the expense numeric and a substantive analysis text (describe trends and context)."))
        elif role_name == "RevenueAnalyst":
            if st["fetched_revenue_sent"] and st["expense_analyzed_sent_to_RA"]:
                if not st["path_notice_sent_to_TaxVerifier"]:
                    acts.append(("TaxVerifier", "path_notice", "State the revenue amount and whether path is 'high' or 'standard' (e.g. 'revenue: 60000; path: high')."))
                if not st["path_notice_sent_to_Writer"]:
                    acts.append(("Writer", "path_notice", "State the revenue amount and whether path is 'high' or 'standard' for Writer's context."))
                if not st["path_notice_sent_to_TaxSpecialist"]:
                    acts.append(("TaxSpecialist", "path_notice", "State the revenue amount and request audit if path is 'high', or acknowledge no audit if 'standard'."))
            if st["tax_approval_sent_to_RA"] and not st["revenue_analysis_sent_to_writer"]:
                acts.append(("Writer", "revenue_analysis", "After TaxVerifier approval, send a substantive revenue analysis that includes the revenue and expense numeric values and interpretation."))
        elif role_name == "TaxSpecialist":
            if st["path_notice_sent_to_TaxSpecialist"]:
                if st["determined_path"] == "high" and not st["taxspecialist_audit_received_by_TV"]:
                    acts.append(("TaxVerifier", "audit_report", "Send a substantive audit report to TaxVerifier (include revenue amount and findings)."))
                if st["determined_path"] == "standard" and not st["taxspecialist_ack_received_by_TV"]:
                    acts.append(("TaxVerifier", "no_audit_ack", "Send a brief acknowledgment that no high-revenue audit is required."))
        elif role_name == "TaxVerifier":
            if st["path_notice_sent_to_TaxVerifier"] and not st["tax_approval_sent_to_RA"]:
                if st["determined_path"] == "standard":
                    acts.append(("RevenueAnalyst", "tax_approval", "When ready, send an explicit approval starting with 'Approved' or 'Verified' (e.g. 'Approved: evidence consistent')."))
                elif st["determined_path"] == "high" and st["taxspecialist_audit_received_by_TV"]:
                    acts.append(("RevenueAnalyst", "tax_approval", "After receiving TaxSpecialist's audit report, send an explicit approval starting with 'Approved' or 'Verified'."))
        elif role_name == "Writer":
            if st["path_notice_sent_to_Writer"] and st["expense_analysis_sent_to_writer"] and st["revenue_analysis_sent_to_writer"] and not st["final_report_sent_to_fetcher"]:
                acts.append(("Fetcher", "final_report", "Compose the final quarterly report combining the approved revenue_analysis and expense_analysis and the branch context (state 'high' or 'standard'); include both numeric values and findings."))
        return acts

    acts = allowed_for(role)
    if not acts:
        return f"No actions available now for role {role}."

    # Build human-readable guidance listing allowed sends
    lines = []
    for recv, label, guidance in acts:
        lines.append(f"Send to {recv} with label '{label}': {guidance}")
    return " OR ".join(lines)
