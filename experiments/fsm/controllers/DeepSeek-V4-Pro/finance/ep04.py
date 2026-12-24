# SUBMIT
# finance_controller.py
import json
import re
from typing import Any, Dict, List, Optional

# ---- helpers ----------------------------------------------------------------
def _first_int(payload: str) -> Optional[int]:
    """Return the first signed integer found in *payload*, or None."""
    m = re.search(r'[-+]?\d[\d,]*', payload)
    if not m:
        return None
    return int(re.sub(r'[,]', '', m.group()))

# ---- states ----------------------------------------------------------------
INITIAL           = "INITIAL"
FETCHER_SENT_REV  = "FETCHER_SENT_REV"   # revenue sent, expense pending
FETCHER_SENT_BOTH = "FETCHER_SENT_BOTH"  # both amounts sent
EXP_ANALYSED      = "EXP_ANALYSED"       # ExpenseAnalyst sent to RevAnalyst & Writer
BRANCH_IDENTIFIED = "BRANCH_IDENTIFIED"  # RevenueAnalyst announced path
TAX_SPEC_DONE     = "TAX_SPEC_DONE"      # high‑rev path: TaxSpecialist audit received by TaxVerifier
TAX_VER_DONE      = "TAX_VER_DONE"       # TaxVerifier approved
REV_REPORT_SENT   = "REV_REPORT_SENT"    # RevenueAnalyst sent final analysis to Writer
DONE              = "DONE"

# labels that the controller uses for evaluation (derived from skill texts)
L_REVENUE         = "revenue"
L_EXPENSE         = "expense"         # raw amount from Fetcher to ExpenseAnalyst
L_EXP_ANALYSIS    = "expense_analysis"  # ExpAnalyst → RevAnalyst
L_EXP_TO_WRITER   = "expense_report"   # ExpAnalyst → Writer substantive analysis
L_PATH            = "path"            # RevAnalyst → TaxVerifier, Writer, TaxSpecialist
L_AUDIT_REQUEST   = "audit_request"  # RevAnalyst → TaxSpecialist (only high rev)
L_TAX_AUDIT       = "tax_audit"      # TaxSpecialist → TaxVerifier
L_APPROVAL        = "approval"       # TaxVerifier → RevAnalyst
L_REV_ANALYSIS    = "revenue_analysis"# RevAnalyst → Writer (after approval)
L_REPORT          = "report"         # Writer → Fetcher

# ---- initial_state ----------------------------------------------------------
def initial_state(config: dict) -> dict:
    return {
        "phase": INITIAL,
        "branch": None,               # "high" or "standard", set after path msg
        # fan‑in counters / sent flags
        "fetcher_sent_rev": False,
        "fetcher_sent_exp": False,
        "exp_analyst_sent_exp_analysis": False,
        "exp_analyst_sent_exp_report": False,
        "path_sent_to_taxverifier": False,
        "path_sent_to_writer": False,
        "path_sent_to_taxspecialist": False,
        "tax_special_audit_sent": False,
        "tax_verifier_approved": False,
        "rev_analysis_sent": False,
        "writer_report_sent": False,
        # store the revenue value once seen so we can decide branch
        "rev_value": None,
        "exp_value": None,
    }

# ---- eligible_roles ---------------------------------------------------------
def eligible_roles(state: dict) -> List[str]:
    """Return the roles allowed to send a message in the current state."""
    p = state["phase"]

    # 1) initial – Fetcher must provide amounts
    if p == INITIAL:
        return ["Fetcher"]

    # 2) after Fetcher sent revenue but not expense, wait for the other
    if p == FETCHER_SENT_REV:
        return ["Fetcher"]

    # 3) both amounts sent, ExpenseAnalyst must produce analyses
    if p == FETCHER_SENT_BOTH:
        if not (state["exp_analyst_sent_exp_analysis"] and state["exp_analyst_sent_exp_report"]):
            return ["ExpenseAnalyst"]
        # once ExpenseAnalyst has sent both, RevenueAnalyst can proceed
        return ["RevenueAnalyst"]

    # 4) ExpenseAnalyst has sent both analyses, RevenueAnalyst identifies path
    if p == EXP_ANALYSED:
        return ["RevenueAnalyst"]

    # 5) branch identified, coordinate tax audit/verification
    if p == BRANCH_IDENTIFIED:
        roles = []
        if state["branch"] == "high":
            if not state["tax_special_audit_sent"]:
                roles.append("TaxSpecialist")
        if not state["tax_verifier_approved"]:
            # TaxVerifier can act once it has the path info and (if high) audit
            if state["branch"] == "standard":
                roles.append("TaxVerifier")
            elif state["branch"] == "high" and state["tax_special_audit_sent"]:
                roles.append("TaxVerifier")
        return roles

    if p == TAX_SPEC_DONE:
        # high‑rev: TaxSpecialist sent audit, TaxVerifier must now approve
        if not state["tax_verifier_approved"]:
            return ["TaxVerifier"]
        return ["TaxVerifier"]

    if p == TAX_VER_DONE:
        # RevenueAnalyst needs to send final analysis to Writer
        if not state["rev_analysis_sent"]:
            return ["RevenueAnalyst"]
        # else Writer may write if it has both reports
        if not state["writer_report_sent"]:
            return ["Writer"]
        return []

    if p == REV_REPORT_SENT:
        if not state["writer_report_sent"]:
            return ["Writer"]
        return []

    if p == DONE:
        return []

    return []

# ---- evaluate ---------------------------------------------------------------
def evaluate(state: dict, message: dict) -> dict:
    """
    Validate a proposed message.  Return {accepted, reason, state} where
    *state* is a shallow copy of the original state, mutated only when
    accepted.
    """
    sender = message["sender"]
    receiver = message["receiver"]
    label = message["label"]
    payload = message.get("payload", "")
    # work on a copy
    new_state = {k: v for k, v in state.items()}  # shallow enough

    p = state["phase"]

    # ---------- Fetcher sends revenue amount to RevenueAnalyst -----------------
    if p == INITIAL and sender == "Fetcher" and receiver == "RevenueAnalyst" and label == L_REVENUE:
        rev = _first_int(payload)
        if rev is None:
            return {"accepted": False, "reason": "Revenue amount not found in payload", "state": state}
        # Must be positive (business intent: positive revenue)
        if rev <= 0:
            return {"accepted": False, "reason": "Revenue must be positive", "state": state}
        new_state["phase"] = FETCHER_SENT_REV
        new_state["fetcher_sent_rev"] = True
        new_state["rev_value"] = rev
        return {"accepted": True, "reason": "Revenue recorded", "state": new_state}

    # ---------- Fetcher sends expense amount to ExpenseAnalyst (after rev) ----  
    if p == FETCHER_SENT_REV and sender == "Fetcher" and receiver == "ExpenseAnalyst" and label == L_EXPENSE:
        exp = _first_int(payload)
        if exp is None:
            return {"accepted": False, "reason": "Expense amount not found", "state": state}
        if exp < 0:
            return {"accepted": False, "reason": "Expense must be nonnegative", "state": state}
        new_state["phase"] = FETCHER_SENT_BOTH
        new_state["fetcher_sent_exp"] = True
        new_state["exp_value"] = exp
        return {"accepted": True, "reason": "Expense recorded", "state": new_state}

    # ---------- ExpenseAnalyst sends analysed expense to RevenueAnalyst -------  
    if p in (FETCHER_SENT_BOTH, EXP_ANALYSED) and sender == "ExpenseAnalyst" and receiver == "RevenueAnalyst" and label == L_EXP_ANALYSIS:
        if state["exp_analyst_sent_exp_analysis"]:
            return {"accepted": False, "reason": "Expense analysis already sent to RevAnalyst", "state": state}
        new_state["exp_analyst_sent_exp_analysis"] = True
        # phase transitions when both expense sends are done
        if new_state["exp_analyst_sent_exp_analysis"] and new_state["exp_analyst_sent_exp_report"]:
            new_state["phase"] = EXP_ANALYSED
        return {"accepted": True, "reason": "Expense analysis to RevAnalyst accepted", "state": new_state}

    # ---------- ExpenseAnalyst sends substantive expense analysis to Writer --
    if p in (FETCHER_SENT_BOTH, EXP_ANALYSED) and sender == "ExpenseAnalyst" and receiver == "Writer" and label == L_EXP_TO_WRITER:
        if state["exp_analyst_sent_exp_report"]:
            return {"accepted": False, "reason": "Expense report already sent to Writer", "state": state}
        # payload must contain some substantive analysis (not just empty)
        if len(payload.strip()) < 20:
            return {"accepted": False, "reason": "Expense analysis must be substantive (at least 20 chars)", "state": state}
        new_state["exp_analyst_sent_exp_report"] = True
        if new_state["exp_analyst_sent_exp_analysis"] and new_state["exp_analyst_sent_exp_report"]:
            new_state["phase"] = EXP_ANALYSED
        return {"accepted": True, "reason": "Expense report to Writer accepted", "state": new_state}

    # ---------- RevenueAnalyst identifies path --------------------------------
    if p == EXP_ANALYSED and sender == "RevenueAnalyst":
        # allowed path destinations: TaxVerifier, Writer, TaxSpecialist
        if label != L_PATH:
            return {"accepted": False, "reason": f"Label must be '{L_PATH}' to announce path", "state": state}
        # determine branch from stored revenue value
        rev = new_state["rev_value"]
        if rev is None:
            return {"accepted": False, "reason": "Revenue value unknown", "state": state}
        # payload must contain "high" or "standard"
        if "high" in payload.lower():
            branch = "high"
        elif "standard" in payload.lower():
            branch = "standard"
        else:
            return {"accepted": False, "reason": "Path must mention 'high' or 'standard'", "state": state}
        # business consistency
        if branch == "high" and rev <= 50000:
            return {"accepted": False, "reason": "Revenue ${:,.0f} <= 50,000, cannot be high-revenue path".format(rev), "state": state}
        if branch == "standard" and rev > 50000:
            return {"accepted": False, "reason": "Revenue ${:,.0f} > 50,000, must be high-revenue path".format(rev), "state": state}
        # record branch once (first path message)
        if state["branch"] is None:
            new_state["branch"] = branch
            new_state["phase"] = BRANCH_IDENTIFIED
        # mark each sent destination (fan-in of three)
        if receiver == "TaxVerifier":
            new_state["path_sent_to_taxverifier"] = True
        elif receiver == "Writer":
            new_state["path_sent_to_writer"] = True
        elif receiver == "TaxSpecialist":
            new_state["path_sent_to_taxspecialist"] = True
        else:
            return {"accepted": False, "reason": "Path must be sent to TaxVerifier, Writer, or TaxSpecialist", "state": state}
        return {"accepted": True, "reason": "Path ({}) announced to {}".format(branch, receiver), "state": new_state}

    # ---------- TaxSpecialist responds to path -------------------------------
    if p == BRANCH_IDENTIFIED and new_state.get("branch") == "high":
        if sender == "TaxSpecialist" and receiver == "TaxVerifier" and label == L_TAX_AUDIT:
            if new_state["tax_special_audit_sent"]:
                return {"accepted": False, "reason": "Tax audit already sent", "state": state}
            if len(payload.strip()) < 30:
                return {"accepted": False, "reason": "Audit report must be substantive (at least 30 chars)", "state": state}
            new_state["tax_special_audit_sent"] = True
            new_state["phase"] = TAX_SPEC_DONE
            return {"accepted": True, "reason": "High-value tax audit accepted", "state": new_state}

    # TaxSpecialist standard path acknowledgement (optional)
    if p == BRANCH_IDENTIFIED and new_state.get("branch") == "standard":
        if sender == "TaxSpecialist" and receiver == "TaxVerifier" and label == L_TAX_AUDIT:
            # standard: no audit required; TaxSpecialist may acknowledge
            if new_state["tax_special_audit_sent"]:
                return {"accepted": False, "reason": "Already acknowledged", "state": state}
            new_state["tax_special_audit_sent"] = True
            return {"accepted": True, "reason": "Standard path acknowledged", "state": new_state}

    # ---------- TaxVerifier approval -----------------------------------------
    if p in (BRANCH_IDENTIFIED, TAX_SPEC_DONE) and sender == "TaxVerifier" and receiver == "RevenueAnalyst" and label == L_APPROVAL:
        if new_state["tax_verifier_approved"]:
            return {"accepted": False, "reason": "Already approved", "state": state}
        # Must have all required inputs
        if new_state["branch"] == "high":
            if not new_state.get("tax_special_audit_sent"):
                return {"accepted": False, "reason": "TaxVerifier needs TaxSpecialist audit for high revenue", "state": state}
        if not new_state.get("path_sent_to_taxverifier"):
            return {"accepted": False, "reason": "TaxVerifier hasn't received path identification", "state": state}
        # payload must contain explicit approval
        if not re.search(r'\b(Approved|Verified)\b', payload, re.IGNORECASE):
            return {"accepted": False, "reason": "TaxVerifier must say 'Approved' or 'Verified'", "state": state}
        new_state["tax_verifier_approved"] = True
        new_state["phase"] = TAX_VER_DONE
        return {"accepted": True, "reason": "TaxVerifier approved", "state": new_state}

    # ---------- RevenueAnalyst sends final revenue analysis to Writer --------
    if p == TAX_VER_DONE and sender == "RevenueAnalyst" and receiver == "Writer" and label == L_REV_ANALYSIS:
        if state["rev_analysis_sent"]:
            return {"accepted": False, "reason": "Revenue analysis already sent", "state": state}
        if len(payload.strip()) < 30:
            return {"accepted": False, "reason": "Revenue analysis must be substantive (at least 30 chars)", "state": state}
        new_state["rev_analysis_sent"] = True
        new_state["phase"] = REV_REPORT_SENT
        return {"accepted": True, "reason": "Revenue analysis delivered to Writer", "state": new_state}

    # ---------- Writer composes and sends report to Fetcher ------------------
    if p == REV_REPORT_SENT and sender == "Writer" and receiver == "Fetcher" and label == L_REPORT:
        if state["writer_report_sent"]:
            return {"accepted": False, "reason": "Report already sent", "state": state}
        # Writer MUST have received both expense report and revenue analysis
        if not (state.get("exp_analyst_sent_exp_report") and state.get("rev_analysis_sent")):
            return {"accepted": False, "reason": "Writer needs both substantive analyses before delivery", "state": state}
        if len(payload.strip()) < 50:
            return {"accepted": False, "reason": "Final report must be substantive (at least 50 chars)", "state": state}
        new_state["writer_report_sent"] = True
        new_state["phase"] = DONE
        return {"accepted": True, "reason": "Final report delivered", "state": new_state}

    # ---- fallback: message not allowed in current phase ---------------------
    return {"accepted": False, "reason": "Message {} from {} to {} not allowed in phase {}".format(label, sender, receiver, p), "state": state}

# ---- is_terminal ------------------------------------------------------------
def is_terminal(state: dict) -> dict:
    if state["phase"] == DONE:
        return {"complete": True, "outcome": "Quarterly Finance Report delivered to Fetcher"}
    # Deadlock detection: if no eligible roles and not done, it's a deadlock.
    if not eligible_roles(state) and state["phase"] != DONE:
        return {"complete": True, "outcome": "Deadlock: no further actions possible"}
    return {"complete": False, "outcome": ""}

# ---- action_request ---------------------------------------------------------
def action_request(state: dict, role: str) -> str:
    """
    Return instruction text that tells *role* what message(s) evaluate()
    will accept from it in the current state.
    """
    p = state["phase"]

    if role == "Fetcher":
        if p == INITIAL:
            return (
                "Send a message to RevenueAnalyst with label 'revenue' and the positive "
                "revenue amount (e.g., $75,000). After that you will be asked for the expense."
            )
        if p == FETCHER_SENT_REV:
            return (
                "Send a message to ExpenseAnalyst with label 'expense' and the non-negative "
                "expense amount (e.g., $30,000)."
            )
        if p in (FETCHER_SENT_BOTH, EXP_ANALYSED, BRANCH_IDENTIFIED, TAX_SPEC_DONE, TAX_VER_DONE, REV_REPORT_SENT):
            return "Wait for the final quarterly report from Writer. Do not send anything now."
        return "No action permitted now."

    if role == "ExpenseAnalyst":
        if p in (FETCHER_SENT_BOTH, EXP_ANALYSED):
            msgs = []
            if not state.get("exp_analyst_sent_exp_analysis"):
                msgs.append(
                    "Send the analyzed expense amount to RevenueAnalyst using label 'expense_analysis'. "
                    "Mention that the value is nonnegative and provide the expense figure."
                )
            if not state.get("exp_analyst_sent_exp_report"):
                msgs.append(
                    "Send a substantive expense analysis to Writer using label 'expense_report'. "
                    "Describe the expense amount, trends, and relevant context (at least 20 characters)."
                )
            if msgs:
                return " ".join(msgs)
            return "You have already sent both required analyses. Wait."
        return "Wait for the expense amount from Fetcher first."

    if role == "RevenueAnalyst":
        if p == EXP_ANALYSED:
            branch = "high" if (state.get("rev_value") or 0) > 50000 else "standard"
            return (
                "Announce the path to TaxVerifier, Writer, and TaxSpecialist using label 'path'. "
                "Revenue is ${:,.0f}, so use the '{}' path. "
                "Each message must state the path explicitly ('high' or 'standard')."
            ).format(state["rev_value"], branch)
        if p in (BRANCH_IDENTIFIED, TAX_SPEC_DONE):
            return "Wait for TaxVerifier's explicit approval before sending the final revenue analysis."
        if p == TAX_VER_DONE and not state.get("rev_analysis_sent"):
            return (
                "Send the substantive revenue analysis to Writer using label 'revenue_analysis'. "
                "Include revenue and expense context and note that TaxVerifier approved it (at least 30 characters)."
            )
        return "Wait for Fetcher's revenue and ExpenseAnalyst's analysis."

    if role == "TaxSpecialist":
        if p == BRANCH_IDENTIFIED and state.get("branch") == "high":
            if not state.get("tax_special_audit_sent"):
                return (
                    "Send a substantive tax audit report to TaxVerifier using label 'tax_audit'. "
                    "Provide detailed audit findings (at least 30 characters)."
                )
        if p == BRANCH_IDENTIFIED and state.get("branch") == "standard":
            if not state.get("tax_special_audit_sent"):
                return (
                    "Acknowledge to TaxVerifier using label 'tax_audit' that no high-revenue "
                    "audit is needed for the standard path."
                )
        return "Wait for RevenueAnalyst to identify the revenue path."

    if role == "TaxVerifier":
        if p in (BRANCH_IDENTIFIED, TAX_SPEC_DONE):
            return (
                "Send your explicit approval to RevenueAnalyst using label 'approval'. "
                "Start with 'Approved' or 'Verified' and confirm the evidence is complete."
            )
        return "Wait for RevenueAnalyst to identify the path, and for TaxSpecialist if high revenue."

    if role == "Writer":
        if p == REV_REPORT_SENT and not state.get("writer_report_sent"):
            return (
                "You now have both the expense report and the approved revenue analysis. "
                "Compose the quarterly finance report and send it to Fetcher using label 'report'. "
                "The report must be substantive (at least 50 characters)."
            )
        return "Wait for the expense analysis and the approved revenue analysis."

    return "No action required at this time."
