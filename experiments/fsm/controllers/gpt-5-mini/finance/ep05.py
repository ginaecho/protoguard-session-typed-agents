# SUBMIT
# Coordination controller for the "finance" case.
# Exposes five synchronous functions required by the runtime:
#   initial_state(config)
#   eligible_roles(state)
#   evaluate(state, message)
#   is_terminal(state)
#   action_request(state, role)
#
# This controller enforces the business intent derived from the provided C1 skills:
# - Fetcher provides revenue (>0) to RevenueAnalyst and expense (>=0) to ExpenseAnalyst.
# - ExpenseAnalyst sends numeric expense to RevenueAnalyst and a substantive expense analysis to Writer.
# - RevenueAnalyst waits for revenue and expense numeric analysis, then notifies TaxVerifier, TaxSpecialist, and Writer
#   about the chosen path (HIGH if revenue > 50,000; STANDARD otherwise). Each recipient must receive its own notification.
# - On HIGH path, TaxSpecialist must send an audit to TaxVerifier; on STANDARD, an optional acknowledgement may be sent.
# - TaxVerifier must explicitly approve (payload begins with "Approved" or "Verified") before RevenueAnalyst may send its
#   revenue analysis to Writer. For HIGH, TaxVerifier requires TaxSpecialist's audit first.
# - Writer requires both substantive expense analysis and the approved substantive revenue analysis before sending final_report to Fetcher.
#
# The original, unchanged C1 skills texts are preserved in state["skills"] so they can be shown to roles.
#
# Allowed imports are limited to standard-library modules used below.

import copy
import decimal
import json
import re
from typing import Any, Dict, List

# ---------- Small helpers ----------

def _clone_state(s: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(s)

def _parse_amount(payload: str):
    """
    Extract the first numeric token and return Decimal, or None if none found/invalid.
    Accepts negative sign but business rules check positivity where needed.
    """
    if payload is None:
        return None
    m = re.search(r"(-?\d+(?:\.\d+)?)", payload.replace(",", ""))
    if not m:
        return None
    try:
        return decimal.Decimal(m.group(1))
    except Exception:
        return None

def _starts_with_any(text: str, options):
    if text is None:
        return False
    t = text.strip()
    for o in options:
        try:
            if t.lower().startswith(o.lower()):
                return True
        except Exception:
            continue
    return False

# ---------- Initial state ----------

def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Construct the JSON-serializable initial state for the controller.
    Preserves the unchanged_C1_skills text under state["skills"] so action_request may show it.
    """
    skills = config.get("unchanged_C1_skills", {})

    # Track which recipients have been notified of the path individually.
    path_targets = {
        "TaxVerifier": False,
        "TaxSpecialist": False,
        "Writer": False
    }

    state = {
        "case_id": config.get("case_id"),
        "roles": list(config.get("roles", [])),
        "skills": skills,  # preserve verbatim skill texts
        "history": [],

        # Fetcher inputs
        "fetcher_sent_revenue": False,
        "fetcher_sent_expense": False,
        # store numeric amounts as strings for JSON-serializable state, but they represent decimals
        "revenue_amount": None,
        "expense_amount": None,

        # ExpenseAnalyst outputs
        "expense_analysis_to_revenue": False,
        "expense_analysis_payload_revenue": None,
        "expense_analysis_to_writer": False,
        "expense_analysis_payload_writer": None,

        # RevenueAnalyst path notifications tracking
        "path_value": None,  # "HIGH" or "STANDARD" once decided
        "path_notified_to": path_targets,  # mapping recipient->bool

        # TaxSpecialist output (audit)
        "audit_sent_to_taxverifier": False,
        "audit_payload": None,
        # optional ack for standard path
        "ack_standard_sent": False,

        # TaxVerifier approval to RevenueAnalyst
        "approval_sent_to_revenue": False,
        "approval_payload": None,

        # RevenueAnalyst analysis to Writer (only after approval)
        "revenue_analysis_sent": False,
        "revenue_analysis_payload": None,

        # Writer final report to Fetcher
        "final_report_sent": False,
        "final_report_payload": None,

        # Counters / limits
        "message_count": 0,
        "max_messages": config.get("max_messages", 200),
    }
    return state

# ---------- Eligibility ----------

def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Determine which declared roles may legally send a message now.
    Return a list of distinct role names (strings).
    """
    s = state
    roles = list(s.get("roles", []))
    eligible = set()

    # If final report already delivered to Fetcher, no one is eligible.
    for m in s.get("history", []):
        if m.get("sender") == "Writer" and m.get("receiver") == "Fetcher" and m.get("label") == "final_report":
            return []

    # Enforce message cap
    if s.get("message_count", 0) >= s.get("max_messages", 200):
        return []

    # 1) Fetcher must provide revenue and expense inputs first.
    if not s["fetcher_sent_revenue"] or not s["fetcher_sent_expense"]:
        eligible.add("Fetcher")
        return sorted(eligible)

    # 2) ExpenseAnalyst should produce its outputs once expense amount is available.
    if s["expense_amount"] is not None and not (s["expense_analysis_to_revenue"] and s["expense_analysis_to_writer"]):
        eligible.add("ExpenseAnalyst")
        # We prefer ExpenseAnalyst complete its two outputs before other actors act.
        return sorted(eligible)

    # 3) RevenueAnalyst needs both revenue and numeric expense analysis from ExpenseAnalyst to decide path.
    have_revenue = s["revenue_amount"] is not None
    have_expense_numeric = s["expense_analysis_to_revenue"]
    # RevenueAnalyst must send path notifications to three recipients. It remains eligible until all three have been notified.
    if have_revenue and have_expense_numeric:
        # If any of the three recipients has not yet received a path notification, RevenueAnalyst is eligible to send one.
        targets = s.get("path_notified_to", {})
        if not all(targets.get(r, False) for r in ("TaxVerifier", "TaxSpecialist", "Writer")):
            eligible.add("RevenueAnalyst")
            return sorted(eligible)

    # 4) After RevenueAnalyst has notified a recipient, that recipient becomes eligible according to role rules:
    # TaxSpecialist: eligible only after it specifically received the path notification to it.
    if s.get("path_notified_to", {}).get("TaxSpecialist", False):
        # If HIGH path and audit not sent yet -> TaxSpecialist eligible.
        if s.get("path_value") == "HIGH" and not s.get("audit_sent_to_taxverifier"):
            eligible.add("TaxSpecialist")
            return sorted(eligible)
        # If STANDARD path and ack not yet sent, allow optional ack.
        if s.get("path_value") == "STANDARD" and not s.get("ack_standard_sent"):
            eligible.add("TaxSpecialist")
            return sorted(eligible)

    # TaxVerifier: eligible only after it specifically received its path notification.
    if s.get("path_notified_to", {}).get("TaxVerifier", False):
        # For HIGH path, require audit present before approval.
        if s.get("path_value") == "HIGH":
            if s.get("audit_sent_to_taxverifier") and not s.get("approval_sent_to_revenue"):
                eligible.add("TaxVerifier")
                return sorted(eligible)
        else:
            # STANDARD path, can approve immediately after its notification.
            if not s.get("approval_sent_to_revenue"):
                eligible.add("TaxVerifier")
                return sorted(eligible)

    # RevenueAnalyst may send the approved revenue analysis only after TaxVerifier's approval.
    if s.get("approval_sent_to_revenue") and not s.get("revenue_analysis_sent"):
        eligible.add("RevenueAnalyst")
        return sorted(eligible)

    # Writer: eligible to send final_report only after Writer has received path notification to itself,
    # substantive expense analysis, and approved revenue analysis.
    if s.get("path_notified_to", {}).get("Writer", False) and s.get("expense_analysis_to_writer") and s.get("revenue_analysis_sent") and not s.get("final_report_sent"):
        eligible.add("Writer")
        return sorted(eligible)

    # No other roles eligible now.
    return sorted(eligible)

# ---------- Message evaluation ----------

def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and, if allowed, commit the proposed outgoing message.
    message: {sender, receiver, label, payload}
    Returns {"accepted": bool, "reason": str, "state": next_state}.
    On acceptance, next_state is the advanced state (deep copy); on rejection, original state unchanged.
    """
    # Defensive copy for checking eligibility without mutating original prematurely.
    s = _clone_state(state)
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload", "")

    # Basic validation
    if sender not in s.get("roles", []):
        return {"accepted": False, "reason": f"Unknown sender '{sender}'", "state": state}
    if receiver not in s.get("roles", []):
        return {"accepted": False, "reason": f"Unknown receiver '{receiver}'", "state": state}
    if not isinstance(label, str):
        return {"accepted": False, "reason": "Label must be a string", "state": state}

    # Message cap
    if s.get("message_count", 0) >= s.get("max_messages", 200):
        return {"accepted": False, "reason": "Max messages reached", "state": state}

    # Ensure sender is currently eligible
    elig = eligible_roles(state)
    if sender not in elig:
        return {"accepted": False, "reason": f"Sender '{sender}' is not eligible now. Eligible: {elig}", "state": state}

    # Helper to commit accepted message
    def commit(updated_state: Dict[str, Any], reason_ok: str = "Accepted"):
        updated_state["history"].append({
            "sender": sender, "receiver": receiver, "label": label, "payload": payload
        })
        updated_state["message_count"] = updated_state.get("message_count", 0) + 1
        return {"accepted": True, "reason": reason_ok, "state": updated_state}

    # Role-specific message rules and state updates
    # ------------------------------------------------
    # Fetcher
    if sender == "Fetcher":
        if label == "revenue_amount" and receiver == "RevenueAnalyst":
            if s["fetcher_sent_revenue"]:
                return {"accepted": False, "reason": "Revenue already provided", "state": state}
            amt = _parse_amount(payload)
            if amt is None:
                return {"accepted": False, "reason": "Revenue payload must include a numeric amount", "state": state}
            if amt <= 0:
                return {"accepted": False, "reason": "Revenue must be positive", "state": state}
            s["revenue_amount"] = str(amt)
            s["fetcher_sent_revenue"] = True
            return commit(s, "Revenue recorded")
        elif label == "expense_amount" and receiver == "ExpenseAnalyst":
            if s["fetcher_sent_expense"]:
                return {"accepted": False, "reason": "Expense already provided", "state": state}
            amt = _parse_amount(payload)
            if amt is None:
                return {"accepted": False, "reason": "Expense payload must include a numeric amount", "state": state}
            if amt < 0:
                return {"accepted": False, "reason": "Expense must be nonnegative", "state": state}
            s["expense_amount"] = str(amt)
            s["fetcher_sent_expense"] = True
            return commit(s, "Expense recorded")
        else:
            return {"accepted": False, "reason": "Fetcher may only send revenue_amount to RevenueAnalyst or expense_amount to ExpenseAnalyst", "state": state}

    # ExpenseAnalyst
    if sender == "ExpenseAnalyst":
        if s["expense_amount"] is None:
            return {"accepted": False, "reason": "ExpenseAnalyst has no raw expense from Fetcher yet", "state": state}
        if receiver == "RevenueAnalyst" and label == "expense_analysis_numeric":
            if s["expense_analysis_to_revenue"]:
                return {"accepted": False, "reason": "Expense numeric analysis already sent to RevenueAnalyst", "state": state}
            amt = _parse_amount(payload)
            if amt is None:
                return {"accepted": False, "reason": "Payload must include numeric expense amount", "state": state}
            raw = decimal.Decimal(s["expense_amount"])
            if abs(amt - raw) > decimal.Decimal("0.0001"):
                return {"accepted": False, "reason": "Analyzed expense numeric must match the fetched expense amount", "state": state}
            s["expense_analysis_to_revenue"] = True
            s["expense_analysis_payload_revenue"] = payload
            return commit(s, "Expense numeric analysis sent to RevenueAnalyst")
        elif receiver == "Writer" and label == "expense_analysis":
            if s["expense_analysis_to_writer"]:
                return {"accepted": False, "reason": "Expense analysis already sent to Writer", "state": state}
            # Require substantive analysis prefix and numeric mention
            if not _starts_with_any(payload, ["EXPENSE_ANALYSIS:", "Expense analysis:", "ExpenseAnalysis:"]):
                return {"accepted": False, "reason": "Expense analysis payload must start with 'EXPENSE_ANALYSIS:'", "state": state}
            if _parse_amount(payload) is None:
                return {"accepted": False, "reason": "Expense analysis should include the numeric expense amount", "state": state}
            s["expense_analysis_to_writer"] = True
            s["expense_analysis_payload_writer"] = payload
            return commit(s, "Expense substantive analysis sent to Writer")
        else:
            return {"accepted": False, "reason": "ExpenseAnalyst may only send expense_analysis_numeric to RevenueAnalyst or expense_analysis to Writer", "state": state}

    # RevenueAnalyst
    if sender == "RevenueAnalyst":
        # Two allowed activities:
        # 1) path notification to one of TaxVerifier, TaxSpecialist, Writer (label "path")
        # 2) after approval, send "revenue_analysis" to Writer
        if label == "path" and receiver in ("TaxVerifier", "TaxSpecialist", "Writer"):
            # Preconditions: revenue and numeric expense analysis must be present
            if s["revenue_amount"] is None:
                return {"accepted": False, "reason": "RevenueAnalyst has no revenue input", "state": state}
            if not s["expense_analysis_to_revenue"]:
                return {"accepted": False, "reason": "RevenueAnalyst has not received expense numeric analysis from ExpenseAnalyst", "state": state}
            # Determine declared path
            payload_up = (payload or "").strip().upper()
            if payload_up.startswith("HIGH"):
                path = "HIGH"
            elif payload_up.startswith("STANDARD"):
                path = "STANDARD"
            else:
                return {"accepted": False, "reason": "Path payload must start with 'HIGH' or 'STANDARD'", "state": state}
            # If path_value already set, it must match
            if s["path_value"] and s["path_value"] != path:
                return {"accepted": False, "reason": "Conflicting path: previously declared a different path", "state": state}
            # If this recipient already received a path notification, reject duplicates.
            if s.get("path_notified_to", {}).get(receiver, False):
                return {"accepted": False, "reason": f"Path already notified to {receiver}", "state": state}
            # Accept: set path_value and mark recipient notified.
            s["path_value"] = path
            s["path_notified_to"][receiver] = True
            return commit(s, f"Path {path} notified to {receiver}")
        elif label == "revenue_analysis" and receiver == "Writer":
            if not s.get("approval_sent_to_revenue"):
                return {"accepted": False, "reason": "RevenueAnalyst cannot send revenue analysis until TaxVerifier approval received", "state": state}
            if s["revenue_analysis_sent"]:
                return {"accepted": False, "reason": "Revenue analysis already sent to Writer", "state": state}
            if s["revenue_amount"] is None or not s["expense_analysis_to_revenue"]:
                return {"accepted": False, "reason": "RevenueAnalyst lacks required revenue or expense context", "state": state}
            if not _starts_with_any(payload, ["REVENUE_ANALYSIS:", "Revenue analysis:", "RevenueAnalysis:"]):
                return {"accepted": False, "reason": "Revenue analysis payload must start with 'REVENUE_ANALYSIS:'", "state": state}
            if _parse_amount(payload) is None:
                return {"accepted": False, "reason": "Revenue analysis must include numeric revenue amount", "state": state}
            s["revenue_analysis_sent"] = True
            s["revenue_analysis_payload"] = payload
            return commit(s, "Revenue substantive analysis sent to Writer")
        else:
            return {"accepted": False, "reason": "RevenueAnalyst may send 'path' notifications to TaxVerifier/TaxSpecialist/Writer or 'revenue_analysis' to Writer after approval", "state": state}

    # TaxSpecialist
    if sender == "TaxSpecialist":
        # Must have been notified directly for TaxSpecialist to be eligible (eligible_roles already checked).
        if not s.get("path_notified_to", {}).get("TaxSpecialist", False):
            return {"accepted": False, "reason": "TaxSpecialist has not been notified of the revenue path yet", "state": state}
        if label == "audit" and receiver == "TaxVerifier":
            if s.get("path_value") != "HIGH":
                return {"accepted": False, "reason": "Audit only required on HIGH revenue path", "state": state}
            if s["audit_sent_to_taxverifier"]:
                return {"accepted": False, "reason": "Audit already sent to TaxVerifier", "state": state}
            if not _starts_with_any(payload, ["AUDIT_REPORT:", "Audit report:", "AuditReport:"]):
                return {"accepted": False, "reason": "Audit payload must start with 'AUDIT_REPORT:'", "state": state}
            if _parse_amount(payload) is None:
                return {"accepted": False, "reason": "Audit report should reference the revenue amount", "state": state}
            s["audit_sent_to_taxverifier"] = True
            s["audit_payload"] = payload
            return commit(s, "Audit sent to TaxVerifier")
        elif label == "ack_standard" and receiver == "TaxVerifier":
            if s.get("path_value") != "STANDARD":
                return {"accepted": False, "reason": "Standard-path acknowledgement only allowed on STANDARD path", "state": state}
            if s["ack_standard_sent"]:
                return {"accepted": False, "reason": "Standard-path acknowledgement already sent", "state": state}
            # Accept optional acknowledgement (no additional constraints)
            s["ack_standard_sent"] = True
            s["audit_payload"] = payload
            return commit(s, "Standard-path acknowledgement sent to TaxVerifier")
        else:
            return {"accepted": False, "reason": "TaxSpecialist may send 'audit' to TaxVerifier on HIGH or 'ack_standard' on STANDARD", "state": state}

    # TaxVerifier
    if sender == "TaxVerifier":
        # Must have been notified directly (eligible_roles ensured that) but re-check defensively.
        if not s.get("path_notified_to", {}).get("TaxVerifier", False):
            return {"accepted": False, "reason": "TaxVerifier has not been notified of the revenue path yet", "state": state}
        if label == "approval" and receiver == "RevenueAnalyst":
            if s["approval_sent_to_revenue"]:
                return {"accepted": False, "reason": "Approval already sent to RevenueAnalyst", "state": state}
            path = s.get("path_value")
            if path == "HIGH":
                if not s.get("audit_sent_to_taxverifier"):
                    return {"accepted": False, "reason": "High-revenue approval requires TaxSpecialist audit first", "state": state}
            # Approval payload must start with Approved or Verified
            if not _starts_with_any(payload, ["Approved", "Verified"]):
                return {"accepted": False, "reason": "Approval payload must begin with 'Approved' or 'Verified'", "state": state}
            s["approval_sent_to_revenue"] = True
            s["approval_payload"] = payload
            return commit(s, "Approval sent to RevenueAnalyst")
        else:
            return {"accepted": False, "reason": "TaxVerifier may only send 'approval' to RevenueAnalyst", "state": state}

    # Writer
    if sender == "Writer":
        if label == "final_report" and receiver == "Fetcher":
            if not s.get("path_notified_to", {}).get("Writer", False):
                return {"accepted": False, "reason": "Writer has not been notified of the revenue path by RevenueAnalyst", "state": state}
            if not s.get("expense_analysis_to_writer"):
                return {"accepted": False, "reason": "Writer has not received expense analysis from ExpenseAnalyst", "state": state}
            if not s.get("revenue_analysis_sent"):
                return {"accepted": False, "reason": "Writer has not received approved revenue analysis from RevenueAnalyst", "state": state}
            if s["final_report_sent"]:
                return {"accepted": False, "reason": "Final report already sent to Fetcher", "state": state}
            if not _starts_with_any(payload, ["FINAL_REPORT:", "Final report:", "Report:"]):
                return {"accepted": False, "reason": "Final report should start with 'FINAL_REPORT:'", "state": state}
            if _parse_amount(payload) is None:
                return {"accepted": False, "reason": "Final report should include numeric amounts", "state": state}
            s["final_report_sent"] = True
            s["final_report_payload"] = payload
            return commit(s, "Final report sent to Fetcher")
        else:
            return {"accepted": False, "reason": "Writer may only send 'final_report' to Fetcher", "state": state}

    # No matching rule
    return {"accepted": False, "reason": "Message not allowed by any role rules in current state", "state": state}

# ---------- Terminal detection ----------

def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return {"complete": bool, "outcome": str}.
    complete is True when the final report has been delivered to Fetcher, or when a deadlock is detected:
    i.e., no eligible roles remain and the run is not complete.
    """
    s = state
    # Check if history contains final_report from Writer to Fetcher
    for m in s.get("history", []):
        if m.get("sender") == "Writer" and m.get("receiver") == "Fetcher" and m.get("label") == "final_report":
            return {"complete": True, "outcome": "report_delivered"}

    # If no roles eligible, deadlock
    elig = eligible_roles(s)
    if not elig:
        return {"complete": True, "outcome": "deadlock"}

    return {"complete": False, "outcome": ""}

# ---------- Action request guidance ----------

def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Provide exact guidance to the selected role about the exact receiver(s), label(s),
    and business content the payload must carry right now.
    This text is shown to the selected role and takes precedence over conflicting waiting rules.
    """
    s = state
    skills_text = s.get("skills", {}).get(role, "")
    header = f"Skill for {role}:\n{skills_text}\n\nCoordination request:\n"

    elig = eligible_roles(s)
    if role not in elig:
        return header + f"You are not eligible to send a message now. Eligible roles: {elig}."

    # Role-specific instructions
    if role == "Fetcher":
        if not s["fetcher_sent_revenue"]:
            return header + (
                "Please send the revenue amount to RevenueAnalyst now.\n"
                "Envelope:\n"
                "  receiver: RevenueAnalyst\n"
                "  label: revenue_amount\n"
                "  payload: REVENUE: <numeric amount>\n"
                "Payload must include a positive numeric revenue (e.g. 'REVENUE: 65000.00')."
            )
        if not s["fetcher_sent_expense"]:
            return header + (
                "Please send the expense amount to ExpenseAnalyst now.\n"
                "Envelope:\n"
                "  receiver: ExpenseAnalyst\n"
                "  label: expense_amount\n"
                "  payload: EXPENSE: <numeric amount>\n"
                "Payload must include a nonnegative numeric expense (e.g. 'EXPENSE: 12000.50')."
            )
        return header + "All inputs provided; wait for the final report."

    if role == "ExpenseAnalyst":
        if not s["expense_analysis_to_revenue"]:
            return header + (
                "Please send the analyzed numeric expense to RevenueAnalyst now.\n"
                "Envelope:\n"
                "  receiver: RevenueAnalyst\n"
                "  label: expense_analysis_numeric\n"
                "  payload: EXPENSE_NUM: <numeric amount>\n"
                "Payload numeric must match the expense Fetcher provided."
            )
        if not s["expense_analysis_to_writer"]:
            return header + (
                "Please send a substantive expense analysis to Writer now.\n"
                "Envelope:\n"
                "  receiver: Writer\n"
                "  label: expense_analysis\n"
                "  payload: EXPENSE_ANALYSIS: <text including the numeric amount, trends, and context>\n"
                "Begin payload with 'EXPENSE_ANALYSIS:' and include the expense amount and report context."
            )
        return header + "Expense analyses already sent; wait."

    if role == "RevenueAnalyst":
        if s["revenue_amount"] is None:
            return header + "Awaiting revenue amount from Fetcher."
        if not s["expense_analysis_to_revenue"]:
            return header + "Awaiting numeric expense analysis from ExpenseAnalyst."
        # Determine suggested branch based on numeric revenue
        try:
            rev_num = decimal.Decimal(s["revenue_amount"])
        except Exception:
            rev_num = None
        suggested = "HIGH" if (rev_num is not None and rev_num > decimal.Decimal("50000")) else "STANDARD"
        # Find which of the three recipients still need notification, and advise sending one now.
        remaining = [r for r, sent in s.get("path_notified_to", {}).items() if not sent]
        if remaining:
            next_target = remaining[0]
            return header + (
                f"Please notify {next_target} about the revenue path now. You must notify TaxVerifier, TaxSpecialist, and Writer individually.\n"
                "Envelope:\n"
                f"  receiver: {next_target}\n"
                "  label: path\n"
                f"  payload: {suggested}: Include the revenue amount ({s['revenue_amount']}) and the expense context.\n"
                "Payload must start with 'HIGH' or 'STANDARD' and include numeric context."
            )
        # If all notified but approval not yet present, wait
        if not s["approval_sent_to_revenue"]:
            return header + "All recipients notified. Wait for TaxVerifier's explicit approval before sending the approved revenue analysis to Writer."
        if not s["revenue_analysis_sent"]:
            return header + (
                "Please send the approved substantive revenue analysis to Writer now.\n"
                "Envelope:\n"
                "  receiver: Writer\n"
                "  label: revenue_analysis\n"
                "  payload: REVENUE_ANALYSIS: <text that includes numeric revenue, expense context, and references approval>\n"
                "Payload must start with 'REVENUE_ANALYSIS:' and include the numeric revenue amount."
            )
        return header + "Revenue analysis already sent."

    if role == "TaxSpecialist":
        if not s.get("path_notified_to", {}).get("TaxSpecialist", False):
            return header + "Awaiting path notification from RevenueAnalyst addressed specifically to you."
        if s.get("path_value") == "HIGH":
            if not s["audit_sent_to_taxverifier"]:
                return header + (
                    "Revenue exceeds $50,000. Please perform the requested tax audit and send it to TaxVerifier now.\n"
                    "Envelope:\n"
                    "  receiver: TaxVerifier\n"
                    "  label: audit\n"
                    "  payload: AUDIT_REPORT: <substantive audit contents including revenue amount>\n"
                    "Payload must start with 'AUDIT_REPORT:' and include the revenue numeric."
                )
            return header + "Audit already sent to TaxVerifier."
        else:
            if not s["ack_standard_sent"]:
                return header + (
                    "Revenue is STANDARD. You may optionally acknowledge to TaxVerifier that no high-revenue audit is required.\n"
                    "Envelope:\n"
                    "  receiver: TaxVerifier\n"
                    "  label: ack_standard\n"
                    "  payload: ACK: standard path, no high-revenue audit required."
                )
            return header + "Acknowledgement already sent (or skipped)."

    if role == "TaxVerifier":
        if not s.get("path_notified_to", {}).get("TaxVerifier", False):
            return header + "Awaiting path notification from RevenueAnalyst addressed specifically to you."
        path = s.get("path_value")
        if path == "HIGH":
            if not s.get("audit_sent_to_taxverifier"):
                return header + "Awaiting substantive audit report from TaxSpecialist before approving."
            if not s["approval_sent_to_revenue"]:
                return header + (
                    "Audit received. If the evidence is complete and consistent, send explicit approval to RevenueAnalyst now.\n"
                    "Envelope:\n"
                    "  receiver: RevenueAnalyst\n"
                    "  label: approval\n"
                    "  payload: Approved: <text confirming approval and referencing the audit>\n"
                    "Payload must start with 'Approved' or 'Verified'."
                )
            return header + "Approval already provided."
        else:
            # STANDARD path: can approve once notified
            if not s["approval_sent_to_revenue"]:
                return header + (
                    "Revenue is STANDARD. If evidence is complete, send explicit approval to RevenueAnalyst now.\n"
                    "Envelope:\n"
                    "  receiver: RevenueAnalyst\n"
                    "  label: approval\n"
                    "  payload: Verified: <text confirming standard-path verification>\n"
                    "Payload must start with 'Approved' or 'Verified'."
                )
            return header + "Approval already provided."

    if role == "Writer":
        if not s.get("path_notified_to", {}).get("Writer", False):
            return header + "Awaiting RevenueAnalyst to identify the revenue path and notify you directly."
        if not s.get("expense_analysis_to_writer"):
            return header + "Awaiting substantive expense analysis from ExpenseAnalyst."
        if not s.get("revenue_analysis_sent"):
            return header + "Awaiting approved substantive revenue analysis from RevenueAnalyst."
        if not s["final_report_sent"]:
            return header + (
                "Please compose the final quarterly report and deliver it to Fetcher now.\n"
                "Envelope:\n"
                "  receiver: Fetcher\n"
                "  label: final_report\n"
                "  payload: FINAL_REPORT: <composed report text including both analyses and branch context>\n"
                "Payload must start with 'FINAL_REPORT:' and include numeric amounts."
            )
        return header + "Final report already sent."

    return header + "No specific coordination action for your role at this time."

# End of module: exposes exactly the five functions required.
# No code executed at import.
