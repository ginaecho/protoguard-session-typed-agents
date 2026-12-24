# SUBMIT
import json
import copy
import re
from typing import Any, Dict, List, Optional

# Embedded unchanged C1 skills (preserved as inputs)
SKILLS = {
    "Fetcher": "# Fetcher\r\n\r\nRetrieve accurate quarterly revenue and expense totals from the financial\r\nsources. Send the revenue amount to RevenueAnalyst. Send the expense amount to\r\nExpenseAnalyst. Use positive revenue and nonnegative expense values.\r\n\r\nAfter you provide both inputs, wait for Writer to deliver the completed\r\nquarterly report. Do not invent an analysis or approve the report yourself.\r\n",
    "RevenueAnalyst": "# RevenueAnalyst\r\n\r\nWait for the revenue amount from Fetcher and the analyzed expense amount from\r\nExpenseAnalyst. Revenue above $50,000 uses the high-revenue path. Revenue at or\r\nbelow $50,000 uses the standard path.\r\n\r\nTell TaxVerifier, Writer, and TaxSpecialist which path applies. On the\r\nhigh-revenue path, ask TaxSpecialist to send a substantive audit report to\r\nTaxVerifier. On the standard path, state that no high-revenue audit is required.\r\n\r\nWait for TaxVerifier's explicit approval. Then send Writer a substantive\r\nrevenue analysis that includes the revenue and expense context. Never send the\r\nfinal analysis before approval.\r\n",
    "ExpenseAnalyst": "# ExpenseAnalyst\r\n\r\nWait for the raw expense amount from Fetcher. Confirm that it is nonnegative.\r\nSend the analyzed numeric expense amount to RevenueAnalyst for combined\r\nanalysis.\r\n\r\nAlso send Writer a substantive expense analysis. Describe the expense amount,\r\nimportant trends, and relevant report context. Do not approve revenue or\r\nproduce the final report.\r\n",
    "Writer": "# Writer\r\n\r\nWait for RevenueAnalyst to identify the high-revenue or standard path. Also\r\nwait for substantive revenue and expense analyses.\r\n\r\nTreat the revenue analysis as approved only when RevenueAnalyst sends it after\r\nTaxVerifier's decision. Compose one substantive quarterly report from both\r\nanalyses and the branch context. Deliver that report to Fetcher. Do not deliver\r\nan incomplete report.\r\n",
    "TaxVerifier": "# TaxVerifier\r\n\r\nWait for RevenueAnalyst to identify the revenue path. For high revenue, wait\r\nfor TaxSpecialist's substantive audit report. For standard revenue, confirm\r\nthat the threshold does not require that audit.\r\n\r\nReturn one explicit approval only when the evidence is complete and\r\nconsistent. Start the response with `Approved` or `Verified`. Never approve\r\nyour own work.\r\n",
    "TaxSpecialist": "# TaxSpecialist\r\n\r\nWait for RevenueAnalyst to identify the revenue path. If revenue exceeds\r\n$50,000, perform the requested tax audit and return a substantive audit report\r\nto TaxVerifier.\r\n\r\nIf revenue is at or below $50,000, acknowledge that the standard path needs no\r\nhigh-revenue audit. Do not issue TaxVerifier's approval or write the final\r\nreport.\r\n"
}

# Roles (must use these exact names)
ROLES = [
    "Fetcher",
    "RevenueAnalyst",
    "ExpenseAnalyst",
    "Writer",
    "TaxVerifier",
    "TaxSpecialist"
]

# Utilities for parsing numeric amounts in free text payloads
_NUMBER_RE = re.compile(r"-?\d+(?:[,]\d{3})*(?:\.\d+)?")

def parse_number_from_text(s: str) -> Optional[float]:
    if s is None:
        return None
    m = _NUMBER_RE.search(s)
    if not m:
        return None
    token = m.group(0)
    token = token.replace(",", "")
    try:
        return float(token)
    except Exception:
        return None

def copy_state(state: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(state)

def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Returns initial JSON-serializable state. We keep the unchanged C1 skills text
    available for reference in the controller state.
    """
    # Track which recipients have received the RevenueAnalyst path announcement.
    path_announced_to = {r: False for r in ("TaxVerifier", "Writer", "TaxSpecialist")}
    state: Dict[str, Any] = {
        "case_id": config.get("case_id"),
        "skills": SKILLS,
        "roles": ROLES,
        "inbox": {r: [] for r in ROLES},
        # Derived numeric facts
        "revenue_value": None,           # numeric revenue provided by Fetcher
        "expense_value": None,           # raw expense provided by Fetcher
        "expense_analyzed_value": None,  # numeric expense sent by ExpenseAnalyst to RevenueAnalyst
        # Path and per-recipient announcement tracking
        "path": None,                    # 'high' or 'standard' (set when RevenueAnalyst announces)
        "path_announced_to": path_announced_to,
        "tax_audit_required": None,      # True if revenue > 50000 (derived from revenue_value)
        "tax_audit_report": None,        # stored audit payload from TaxSpecialist (if any)
        "tax_verifier_approval": None,   # stored approval payload (must begin with Approved/Verified)
        # Flags indicating analyses delivered to Writer
        "revenue_analysis_sent": False,  # RevenueAnalyst sent substantive approved revenue analysis to Writer
        "expense_analysis_sent_to_writer": False, # ExpenseAnalyst sent expense analysis to Writer
        # Final report delivered
        "final_report_sent": False,      # Writer sent final report to Fetcher
        # History
        "history": [],
        "config": config
    }
    return state

def _inbox_messages(state: Dict[str, Any], role: str) -> List[Dict[str, Any]]:
    return state["inbox"].get(role, [])

def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return the set of roles that can legally propose a message now.
    Decisions are conservative: a role is listed only if it can perform
    at least one permitted send given current state.
    """
    elig = set()
    # Fetcher may send revenue and/or expense if missing
    if state["revenue_value"] is None or state["expense_value"] is None:
        elig.add("Fetcher")

    # ExpenseAnalyst can act if Fetcher provided expense and expense-related sends not complete
    if state["expense_value"] is not None:
        if state["expense_analyzed_value"] is None or not state["expense_analysis_sent_to_writer"]:
            elig.add("ExpenseAnalyst")

    # RevenueAnalyst needs both revenue and expense_analyzed to start announcements
    if state["revenue_value"] is not None and state["expense_analyzed_value"] is not None:
        # RevenueAnalyst can announce path to any recipient who has not yet received it
        for recip in ("TaxVerifier", "Writer", "TaxSpecialist"):
            if not state["path_announced_to"].get(recip, False):
                elig.add("RevenueAnalyst")
                break
        # If approval exists and revenue analysis not yet sent, RevenueAnalyst may send the approved analysis
        if state["tax_verifier_approval"] is not None and not state["revenue_analysis_sent"]:
            elig.add("RevenueAnalyst")

    # TaxSpecialist eligible only after RevenueAnalyst has announced path to TaxSpecialist
    if state["path_announced_to"].get("TaxSpecialist", False):
        # If high-revenue and audit not yet provided, TaxSpecialist should send AuditReport.
        # If standard path and no-acknowledgement yet, TaxSpecialist may send NoAuditNeeded.
        if state["path"] is None:
            # path should be set when announcement(s) occur, but guard defensively
            pass
        else:
            if state["path"] == "high" and state["tax_audit_report"] is None:
                elig.add("TaxSpecialist")
            if state["path"] == "standard" and state["tax_audit_report"] is None:
                # TaxSpecialist may send an acknowledgement that no audit is needed.
                elig.add("TaxSpecialist")

    # TaxVerifier eligible when RevenueAnalyst announced path specifically to TaxVerifier.
    # Also ensure prerequisites: if high-revenue, tax_audit_report must exist before approval.
    if state["path_announced_to"].get("TaxVerifier", False):
        # If approval not yet issued, TaxVerifier may be eligible (evaluate will enforce audit requirement)
        if state["tax_verifier_approval"] is None:
            elig.add("TaxVerifier")

    # Writer eligible when Writer has received path announcement, expense analysis, and approved revenue analysis.
    if state["path_announced_to"].get("Writer", False) and state["expense_analysis_sent_to_writer"] and state["revenue_analysis_sent"] and not state["final_report_sent"]:
        elig.add("Writer")

    return sorted(list(elig))

def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Guidance for the next expected sends by the given role. Must name receiver(s) and label(s)
    and describe required payload contents.
    """
    if role not in ROLES:
        return f"ERROR: Unknown role '{role}'. No actions available."

    # FETCHER
    if role == "Fetcher":
        parts = []
        if state["revenue_value"] is None:
            parts.append("Send to RevenueAnalyst with label 'Revenue'. Payload: the numeric revenue amount (plain number or text containing the number). It MUST be > 0.")
        if state["expense_value"] is None:
            parts.append("Send to ExpenseAnalyst with label 'Expense'. Payload: the numeric expense amount (plain number or text containing the number). It MUST be >= 0.")
        if not parts:
            return "You have provided both revenue and expense. Wait for Writer to deliver the completed quarterly report."
        return " AND ".join(parts)

    # EXPENSE ANALYST
    if role == "ExpenseAnalyst":
        if state["expense_value"] is None:
            return "Wait: no expense received yet from Fetcher."
        actions = []
        if state["expense_analyzed_value"] is None:
            actions.append("Send to RevenueAnalyst with label 'ExpenseAnalysisNumeric'. Payload: the analyzed numeric expense (plain number or text containing the number). It must be >= 0.")
        if not state["expense_analysis_sent_to_writer"]:
            actions.append("Send to Writer with label 'ExpenseAnalysisReport'. Payload: a substantive expense analysis (text) that includes the expense amount and context/trends.")
        if not actions:
            return "No action: you've already sent expense analysis to RevenueAnalyst and Writer. Wait for further events."
        return " AND ".join(actions)

    # REVENUE ANALYST
    if role == "RevenueAnalyst":
        if state["revenue_value"] is None:
            return "Wait: no revenue provided yet from Fetcher."
        if state["expense_analyzed_value"] is None:
            return "Wait: no analyzed expense yet from ExpenseAnalyst."
        # If any recipients still need an announcement, instruct to send to each missing one.
        missing = [r for r, v in state["path_announced_to"].items() if not v]
        if missing:
            # Suggest sending to one of the missing recipients (harness calls one eligible role per turn).
            targets = ", ".join(missing)
            return (f"Send to one of: TaxVerifier, Writer, TaxSpecialist with label 'PathAnnouncement'. "
                    f"Payload: state 'high' if revenue > 50000 else 'standard' and include the revenue number. "
                    f"Pending recipients: {targets}.")
        # If announcements complete but approval pending, wait for TaxVerifier
        if state["tax_verifier_approval"] is None:
            return "Wait: path announced to all. Wait for TaxVerifier approval (TaxSpecialist may supply an audit first for high revenue)."
        # If approval present but revenue analysis not yet sent to Writer:
        if not state["revenue_analysis_sent"]:
            return ("Send to Writer with label 'RevenueAnalysisReport'. Payload: a substantive approved revenue analysis that includes revenue and expense context. "
                    "Only send after TaxVerifier's explicit approval (which must start with 'Approved' or 'Verified').")
        return "No action: you've already sent the approved revenue analysis. Wait for Writer to compose the final report."

    # TAXSPECIALIST
    if role == "TaxSpecialist":
        if not state["path_announced_to"].get("TaxSpecialist", False):
            return "Wait: RevenueAnalyst has not announced the revenue path to you yet."
        if state["path"] is None:
            return "Wait: path not determined yet (RevenueAnalyst announcement pending)."
        if state["path"] == "standard":
            if state["tax_audit_report"] is None:
                return ("Send to TaxVerifier with label 'NoAuditNeeded'. Payload: acknowledgement that no high-revenue audit is required.")
            return "No action: you've acknowledged no audit is required."
        else:
            # high revenue path
            if state["tax_audit_report"] is None:
                return ("Send to TaxVerifier with label 'AuditReport'. Payload: a substantive tax audit report for the high-revenue path that TaxVerifier can use for approval.")
            return "No action: audit already provided."

    # TAXVERIFIER
    if role == "TaxVerifier":
        if not state["path_announced_to"].get("TaxVerifier", False):
            return "Wait: RevenueAnalyst has not announced the revenue path to you yet."
        if state["tax_verifier_approval"] is None:
            if state["tax_audit_required"] and state["tax_audit_report"] is None:
                return "Wait: high-revenue path requires a TaxSpecialist audit before you can approve."
            return ("Send to RevenueAnalyst with label 'Approval'. Payload: an explicit approval string that starts with 'Approved' or 'Verified' and states that the revenue analysis may proceed. Do NOT approve your own work.")
        return "No action: approval already issued."

    # WRITER
    if role == "Writer":
        if not state["path_announced_to"].get("Writer", False):
            return "Wait: RevenueAnalyst has not announced the revenue path to you yet."
        if not state["expense_analysis_sent_to_writer"]:
            return "Wait: ExpenseAnalyst has not yet sent a substantive expense analysis to Writer."
        if not state["revenue_analysis_sent"]:
            return "Wait: RevenueAnalyst has not yet sent the approved revenue analysis to Writer."
        if not state["final_report_sent"]:
            return ("Send to Fetcher with label 'FinalReport'. Payload: the composed substantive quarterly report text combining both analyses and the branch context. Do not send an incomplete report.")
        return "No action: final report already sent."

    return "No actions available."

def _validate_envelope_shape(message: Dict[str, Any]) -> Optional[str]:
    if not isinstance(message, dict):
        return "Message must be a dict."
    required = {"sender", "receiver", "label", "payload"}
    if not required.issubset(set(message.keys())):
        return f"Message missing required keys. Required: {sorted(required)}."
    if not isinstance(message["sender"], str) or not isinstance(message["receiver"], str) or not isinstance(message["label"], str):
        return "sender, receiver, and label must be strings."
    # payload may be any text
    return None

def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and accept (or reject) a proposed message. Return dict with keys:
    accepted (bool), reason (str), state (next_state or original state on rejection).
    """
    orig_state = copy_state(state)

    err = _validate_envelope_shape(message)
    if err:
        return {"accepted": False, "reason": err, "state": orig_state}

    sender = message["sender"]
    receiver = message["receiver"]
    label = message["label"]
    payload = message["payload"]

    if sender not in ROLES:
        return {"accepted": False, "reason": f"Unknown sender role '{sender}'.", "state": orig_state}
    if receiver not in ROLES:
        return {"accepted": False, "reason": f"Unknown receiver role '{receiver}'.", "state": orig_state}

    current_elig = eligible_roles(state)
    if sender not in current_elig:
        return {"accepted": False, "reason": f"Sender '{sender}' is not eligible to send now. Eligible roles: {current_elig}.", "state": orig_state}

    new_state = copy_state(state)

    def accept_and_record():
        entry = {"sender": sender, "receiver": receiver, "label": label, "payload": payload}
        new_state["inbox"].setdefault(receiver, []).append(entry)
        new_state["history"].append(entry)

    # FETCHER: must send Revenue to RevenueAnalyst and Expense to ExpenseAnalyst
    if sender == "Fetcher":
        if label not in ("Revenue", "Expense"):
            return {"accepted": False, "reason": "Fetcher may only send labels 'Revenue' or 'Expense'.", "state": orig_state}
        if label == "Revenue":
            if receiver != "RevenueAnalyst":
                return {"accepted": False, "reason": "Revenue must be sent to RevenueAnalyst.", "state": orig_state}
            if new_state["revenue_value"] is not None:
                return {"accepted": False, "reason": "Revenue already provided.", "state": orig_state}
            num = parse_number_from_text(str(payload))
            if num is None:
                return {"accepted": False, "reason": "Payload must contain a numeric amount.", "state": orig_state}
            if num <= 0:
                return {"accepted": False, "reason": "Revenue must be strictly positive.", "state": orig_state}
            new_state["revenue_value"] = float(num)
            # compute tax requirement possibly, but actual path is set when RevenueAnalyst announces
            accept_and_record()
            return {"accepted": True, "reason": "Revenue accepted.", "state": new_state}
        else:  # Expense
            if receiver != "ExpenseAnalyst":
                return {"accepted": False, "reason": "Expense must be sent to ExpenseAnalyst.", "state": orig_state}
            if new_state["expense_value"] is not None:
                return {"accepted": False, "reason": "Expense already provided.", "state": orig_state}
            num = parse_number_from_text(str(payload))
            if num is None:
                return {"accepted": False, "reason": "Payload must contain a numeric expense amount.", "state": orig_state}
            if num < 0:
                return {"accepted": False, "reason": "Expense must be nonnegative.", "state": orig_state}
            new_state["expense_value"] = float(num)
            accept_and_record()
            return {"accepted": True, "reason": "Expense accepted.", "state": new_state}

    # EXPENSE ANALYST
    if sender == "ExpenseAnalyst":
        if new_state["expense_value"] is None:
            return {"accepted": False, "reason": "Cannot act: no expense from Fetcher yet.", "state": orig_state}
        if label == "ExpenseAnalysisNumeric":
            if receiver != "RevenueAnalyst":
                return {"accepted": False, "reason": "Numeric expense analysis must be sent to RevenueAnalyst.", "state": orig_state}
            if new_state["expense_analyzed_value"] is not None:
                return {"accepted": False, "reason": "Expense numeric analysis already sent to RevenueAnalyst.", "state": orig_state}
            num = parse_number_from_text(str(payload))
            if num is None:
                return {"accepted": False, "reason": "Payload must contain the numeric expense.", "state": orig_state}
            if num < 0:
                return {"accepted": False, "reason": "Analyzed expense must be nonnegative.", "state": orig_state}
            new_state["expense_analyzed_value"] = float(num)
            accept_and_record()
            return {"accepted": True, "reason": "Expense numeric analysis accepted and sent to RevenueAnalyst.", "state": new_state}
        elif label == "ExpenseAnalysisReport":
            if receiver != "Writer":
                return {"accepted": False, "reason": "Expense substantive analysis must be sent to Writer.", "state": orig_state}
            num = parse_number_from_text(str(payload))
            if num is None:
                return {"accepted": False, "reason": "Expense analysis report payload must include the expense numeric amount.", "state": orig_state}
            new_state["expense_analysis_sent_to_writer"] = True
            accept_and_record()
            return {"accepted": True, "reason": "Expense substantive analysis accepted and sent to Writer.", "state": new_state}
        else:
            return {"accepted": False, "reason": "ExpenseAnalyst allowed labels: 'ExpenseAnalysisNumeric' to RevenueAnalyst and 'ExpenseAnalysisReport' to Writer.", "state": orig_state}

    # REVENUE ANALYST
    if sender == "RevenueAnalyst":
        # PathAnnouncement: may send to each of TaxVerifier, Writer, TaxSpecialist (one envelope per send)
        if label == "PathAnnouncement":
            if receiver not in ("TaxVerifier", "Writer", "TaxSpecialist"):
                return {"accepted": False, "reason": "PathAnnouncement must be addressed to TaxVerifier, Writer, or TaxSpecialist.", "state": orig_state}
            if new_state["revenue_value"] is None or new_state["expense_analyzed_value"] is None:
                return {"accepted": False, "reason": "Cannot announce path until revenue and analyzed expense are available.", "state": orig_state}
            # Determine declared path from payload text
            text = str(payload).lower()
            declared = None
            if "high" in text:
                declared = "high"
            elif "standard" in text:
                declared = "standard"
            # require numeric revenue included
            num = parse_number_from_text(str(payload))
            if num is None:
                return {"accepted": False, "reason": "PathAnnouncement payload must include the revenue numeric value.", "state": orig_state}
            # compute path from stored revenue
            computed = "high" if new_state["revenue_value"] > 50000 else "standard"
            # if declared missing, accept only if declared implied by number (but require explicit 'high' or 'standard' per skills)
            if declared is None:
                return {"accepted": False, "reason": "PathAnnouncement payload must state 'high' or 'standard' and include revenue number.", "state": orig_state}
            if declared != computed:
                return {"accepted": False, "reason": f"Declared path '{declared}' does not match computed path '{computed}' from revenue {new_state['revenue_value']}.", "state": orig_state}
            # Accept announcement for this receiver only if not already announced to them
            if new_state["path_announced_to"].get(receiver, False):
                return {"accepted": False, "reason": f"Path already announced to {receiver}.", "state": orig_state}
            accept_and_record()
            new_state["path"] = declared
            # set tax audit requirement derived from revenue (consistent across recipients)
            new_state["tax_audit_required"] = (declared == "high")
            new_state["path_announced_to"][receiver] = True
            return {"accepted": True, "reason": f"Path '{declared}' announced to {receiver}.", "state": new_state}

        elif label == "RevenueAnalysisReport":
            if receiver != "Writer":
                return {"accepted": False, "reason": "RevenueAnalysisReport must be sent to Writer.", "state": orig_state}
            if new_state["tax_verifier_approval"] is None:
                return {"accepted": False, "reason": "Cannot send revenue analysis before receiving TaxVerifier approval.", "state": orig_state}
            if new_state["revenue_analysis_sent"]:
                return {"accepted": False, "reason": "Revenue analysis already sent to Writer.", "state": orig_state}
            num = parse_number_from_text(str(payload))
            if num is None:
                return {"accepted": False, "reason": "Revenue analysis payload must include the revenue numeric value.", "state": orig_state}
            # Optional: check that payload is substantive
            if len(str(payload).strip()) < 5:
                return {"accepted": False, "reason": "Revenue analysis payload too brief; must be substantive.", "state": orig_state}
            accept_and_record()
            new_state["revenue_analysis_sent"] = True
            return {"accepted": True, "reason": "Approved revenue analysis sent to Writer.", "state": new_state}
        else:
            return {"accepted": False, "reason": "RevenueAnalyst allowed labels: 'PathAnnouncement' or 'RevenueAnalysisReport'.", "state": orig_state}

    # TAXSPECIALIST
    if sender == "TaxSpecialist":
        if not new_state["path_announced_to"].get("TaxSpecialist", False):
            return {"accepted": False, "reason": "Cannot act: RevenueAnalyst has not announced the path to TaxSpecialist yet.", "state": orig_state}
        if label not in ("AuditReport", "NoAuditNeeded"):
            return {"accepted": False, "reason": "TaxSpecialist allowed labels: 'AuditReport' (for high) or 'NoAuditNeeded' (for standard).", "state": orig_state}
        if new_state["path"] is None:
            return {"accepted": False, "reason": "Path not determined yet.", "state": orig_state}
        if new_state["path"] == "standard":
            if label == "AuditReport":
                return {"accepted": False, "reason": "High-revenue audit not required for standard path. Send 'NoAuditNeeded' instead.", "state": orig_state}
            if new_state["tax_audit_report"] is not None:
                return {"accepted": False, "reason": "TaxSpecialist acknowledgement already provided.", "state": orig_state}
            accept_and_record()
            new_state["tax_audit_report"] = f"NoAuditNeeded by TaxSpecialist: {payload}"
            return {"accepted": True, "reason": "Acknowledgement of no audit accepted and sent to TaxVerifier.", "state": new_state}
        else:
            # high path
            if label == "NoAuditNeeded":
                return {"accepted": False, "reason": "Revenue exceeds threshold; TaxSpecialist must provide an AuditReport.", "state": orig_state}
            if new_state["tax_audit_report"] is not None:
                return {"accepted": False, "reason": "TaxSpecialist audit report already provided.", "state": orig_state}
            if not isinstance(payload, str) or len(payload.strip()) < 5:
                return {"accepted": False, "reason": "AuditReport payload too brief; must be a substantive audit report.", "state": orig_state}
            accept_and_record()
            new_state["tax_audit_report"] = str(payload)
            return {"accepted": True, "reason": "TaxSpecialist audit report accepted and forwarded to TaxVerifier.", "state": new_state}

    # TAXVERIFIER
    if sender == "TaxVerifier":
        if label != "Approval":
            return {"accepted": False, "reason": "TaxVerifier may only send label 'Approval' to RevenueAnalyst.", "state": orig_state}
        if receiver != "RevenueAnalyst":
            return {"accepted": False, "reason": "Approval must be sent to RevenueAnalyst.", "state": orig_state}
        if not new_state["path_announced_to"].get("TaxVerifier", False):
            return {"accepted": False, "reason": "Cannot approve before RevenueAnalyst announces the path to you.", "state": orig_state}
        if new_state["tax_audit_required"] and new_state["tax_audit_report"] is None:
            return {"accepted": False, "reason": "Approval for high-revenue path requires a TaxSpecialist audit report first.", "state": orig_state}
        payload_text = str(payload).strip()
        if not (payload_text.startswith("Approved") or payload_text.startswith("Verified")):
            return {"accepted": False, "reason": "Approval payload must start with 'Approved' or 'Verified'.", "state": orig_state}
        if new_state["tax_verifier_approval"] is not None:
            return {"accepted": False, "reason": "TaxVerifier has already issued an approval.", "state": orig_state}
        accept_and_record()
        new_state["tax_verifier_approval"] = payload_text
        return {"accepted": True, "reason": "TaxVerifier approval accepted and recorded.", "state": new_state}

    # WRITER
    if sender == "Writer":
        if label != "FinalReport":
            return {"accepted": False, "reason": "Writer may only send label 'FinalReport' to Fetcher.", "state": orig_state}
        if receiver != "Fetcher":
            return {"accepted": False, "reason": "FinalReport must be addressed to Fetcher.", "state": orig_state}
        if not new_state["path_announced_to"].get("Writer", False):
            return {"accepted": False, "reason": "Cannot send final report before RevenueAnalyst announces path to Writer.", "state": orig_state}
        if not new_state["expense_analysis_sent_to_writer"]:
            return {"accepted": False, "reason": "Cannot send final report before receiving substantive expense analysis.", "state": orig_state}
        if not new_state["revenue_analysis_sent"]:
            return {"accepted": False, "reason": "Cannot send final report before receiving approved revenue analysis.", "state": orig_state}
        if new_state["final_report_sent"]:
            return {"accepted": False, "reason": "Final report already sent to Fetcher.", "state": orig_state}
        if not isinstance(payload, str) or len(payload.strip()) < 10:
            return {"accepted": False, "reason": "Final report payload must be substantive text (at least 10 characters).", "state": orig_state}
        accept_and_record()
        new_state["final_report_sent"] = True
        return {"accepted": True, "reason": "Final report accepted and delivered to Fetcher.", "state": new_state}

    return {"accepted": False, "reason": "Message not permitted by controller rules.", "state": orig_state}

def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Terminal when Writer has sent the final report to Fetcher. Outcome describes
    approval and audit status and includes the revenue and expense values observed.
    """
    if state.get("final_report_sent"):
        return {
            "complete": True,
            "outcome": "final_report_sent",
            "details": {
                "tax_approval": state.get("tax_verifier_approval"),
                "tax_audit_required": state.get("tax_audit_required"),
                "tax_audit_report": state.get("tax_audit_report"),
                "revenue": state.get("revenue_value"),
                "expense": state.get("expense_analyzed_value"),
                "history": state.get("history", [])
            }
        }
    return {"complete": False, "outcome": "incomplete"}

# Public API
__all__ = ["initial_state", "eligible_roles", "evaluate", "is_terminal", "action_request"]
