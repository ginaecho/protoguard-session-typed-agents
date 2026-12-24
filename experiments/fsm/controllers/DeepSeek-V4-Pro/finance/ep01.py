# SUBMIT
import copy
import json
import re
from collections import defaultdict
from enum import Enum, auto
from typing import Any, Dict, List, Optional, Set, Tuple

############################################################
# Phase tracking
############################################################
class Phase(Enum):
    # Fetcher sends revenue and expense amounts
    FETCHING = auto()
    # ExpenseAnalyst sends analysis to RevenueAnalyst and Writer
    EXPENSE_ANALYSIS = auto()
    # RevenueAnalyst declares branch path to TaxVerifier, Writer, TaxSpecialist
    BRANCH_DECISION = auto()
    # High-revenue: TaxSpecialist audit
    HIGH_AUDIT = auto()
    # TaxVerifier approval
    VERIFICATION = auto()
    # RevenueAnalyst sends final revenue analysis to Writer
    REVENUE_ANALYSIS = auto()
    # Writer delivers final report
    FINAL_REPORT = auto()
    # Terminal state
    DONE = auto()

############################################################
# Helpers
############################################################
def extract_amount(text: str) -> Optional[float]:
    """Return the first numeric value found in `text` or None."""
    match = re.search(r'\d[\d,.]*', text)
    if match:
        try:
            amount_str = match.group(0).replace(',', '')
            return float(amount_str)
        except ValueError:
            pass
    return None

def check_approval_prefix(text: str) -> bool:
    """Check if text starts with Approved or Verified (case-insensitive)."""
    clean = text.strip().lower()
    return clean.startswith("approved") or clean.startswith("verified")

def check_substantive(text: str) -> bool:
    """Payload must be non-empty and contain meaningful content."""
    return bool(text.strip()) and len(text.strip()) >= 10

############################################################
# State
############################################################
def initial_state(config: dict) -> dict:
    return {
        "phase": Phase.FETCHING.name,
        # Amounts extracted from messages
        "revenue_amount": None,
        "expense_amount": None,
        # Track delivered messages by (sender, receiver, label)
        "sent": defaultdict(list),
        # Specific message delivered flags
        "fetcher_revenue_to_analyst": False,
        "fetcher_expense_to_analyst": False,
        "expense_to_revenueanalyst": False,
        "expense_to_writer": False,
        # RevenueAnalyst branch notifications (must reach all three)
        "branch_to_taxverifier": False,
        "branch_to_writer": False,
        "branch_to_taxspecialist": False,
        # High-revenue flag determined from branch notification
        "high_revenue": None,
        # TaxSpecialist audit
        "audit_to_verifier": False,
        # TaxVerifier approval
        "verifier_approval": False,
        # RevenueAnalyst final analysis
        "revenue_analysis_to_writer": False,
        # Writer final report
        "final_report": False,
    }

############################################################
def eligible_roles(state: dict) -> List[str]:
    """
    Return roles that are allowed to propose a message now.
    """
    phase = Phase[state["phase"]]
    
    if phase == Phase.DONE:
        return []
    
    if phase == Phase.FETCHING:
        return ["Fetcher"]
    
    if phase == Phase.EXPENSE_ANALYSIS:
        return ["ExpenseAnalyst"]
    
    if phase == Phase.BRANCH_DECISION:
        return ["RevenueAnalyst"]
    
    if phase == Phase.HIGH_AUDIT:
        return ["TaxSpecialist"]
    
    if phase == Phase.VERIFICATION:
        return ["TaxVerifier"]
    
    if phase == Phase.REVENUE_ANALYSIS:
        return ["RevenueAnalyst"]
    
    if phase == Phase.FINAL_REPORT:
        return ["Writer"]
    
    return []

############################################################
def evaluate(state: dict, message: dict) -> dict:
    """
    Validate the proposed message and return updated state if accepted.
    """
    sender = message["sender"]
    receiver = message["receiver"]
    label = message.get("label", "")
    payload = message.get("payload", "")
    
    phase = Phase[state["phase"]]
    next_state = copy.deepcopy(state)
    
    # ---- Phase FETCHING ----
    if phase == Phase.FETCHING:
        if sender != "Fetcher":
            return {"accepted": False, "reason": "Only Fetcher acts in FETCHING phase.", "state": state}
        
        if receiver == "RevenueAnalyst" and not next_state["fetcher_revenue_to_analyst"]:
            amt = extract_amount(payload)
            if amt is None:
                return {"accepted": False, "reason": "Revenue payload must contain a numeric amount.", "state": state}
            if amt <= 0:
                return {"accepted": False, "reason": "Revenue must be positive.", "state": state}
            next_state["revenue_amount"] = amt
            next_state["fetcher_revenue_to_analyst"] = True
            next_state["sent"]["Fetcher"].append((receiver, label))
            
        elif receiver == "ExpenseAnalyst" and not next_state["fetcher_expense_to_analyst"]:
            amt = extract_amount(payload)
            if amt is None:
                return {"accepted": False, "reason": "Expense payload must contain a numeric amount.", "state": state}
            if amt < 0:
                return {"accepted": False, "reason": "Expense must be nonnegative.", "state": state}
            next_state["expense_amount"] = amt
            next_state["fetcher_expense_to_analyst"] = True
            next_state["sent"]["Fetcher"].append((receiver, label))
            
        else:
            return {"accepted": False, "reason": "Fetcher must send revenue to RevenueAnalyst or expense to ExpenseAnalyst (not yet sent).", "state": state}
        
        # Check if both sends are done
        if next_state["fetcher_revenue_to_analyst"] and next_state["fetcher_expense_to_analyst"]:
            next_state["phase"] = Phase.EXPENSE_ANALYSIS.name
        return {"accepted": True, "reason": "OK", "state": next_state}
    
    # ---- Phase EXPENSE_ANALYSIS ----
    if phase == Phase.EXPENSE_ANALYSIS:
        if sender != "ExpenseAnalyst":
            return {"accepted": False, "reason": "Only ExpenseAnalyst acts in EXPENSE_ANALYSIS phase.", "state": state}
        
        if receiver == "RevenueAnalyst" and not next_state["expense_to_revenueanalyst"]:
            if not check_substantive(payload):
                return {"accepted": False, "reason": "Expense analysis to RevenueAnalyst must be substantive.", "state": state}
            next_state["expense_to_revenueanalyst"] = True
            next_state["sent"]["ExpenseAnalyst"].append((receiver, label))
            
        elif receiver == "Writer" and not next_state["expense_to_writer"]:
            if not check_substantive(payload):
                return {"accepted": False, "reason": "Expense analysis to Writer must be substantive.", "state": state}
            next_state["expense_to_writer"] = True
            next_state["sent"]["ExpenseAnalyst"].append((receiver, label))
            
        else:
            return {"accepted": False, "reason": "ExpenseAnalyst must send analysis to RevenueAnalyst or Writer (not yet sent).", "state": state}
        
        if next_state["expense_to_revenueanalyst"] and next_state["expense_to_writer"]:
            next_state["phase"] = Phase.BRANCH_DECISION.name
        return {"accepted": True, "reason": "OK", "state": next_state}
    
    # ---- Phase BRANCH_DECISION ----
    if phase == Phase.BRANCH_DECISION:
        if sender != "RevenueAnalyst":
            return {"accepted": False, "reason": "Only RevenueAnalyst acts in BRANCH_DECISION phase.", "state": state}
        
        allowed = {"TaxVerifier", "Writer", "TaxSpecialist"}
        if receiver not in allowed:
            return {"accepted": False, "reason": f"RevenueAnalyst must notify one of: {allowed}.", "state": state}
        
        # Determine path from payload if not already set
        payload_lower = payload.lower()
        if "high" in payload_lower or "above" in payload_lower or "exceeds" in payload_lower:
            high = True
        elif "standard" in payload_lower or "below" in payload_lower or "at or below" in payload_lower:
            high = False
        elif next_state["revenue_amount"] is not None:
            high = next_state["revenue_amount"] > 50000
        else:
            return {"accepted": False, "reason": "Cannot determine revenue path from payload.", "state": state}
        
        if next_state["high_revenue"] is None:
            next_state["high_revenue"] = high
        elif next_state["high_revenue"] != high:
            return {"accepted": False, "reason": "Inconsistent revenue path declaration.", "state": state}
        
        # Mark specific notification
        if receiver == "TaxVerifier" and not next_state["branch_to_taxverifier"]:
            next_state["branch_to_taxverifier"] = True
        elif receiver == "Writer" and not next_state["branch_to_writer"]:
            next_state["branch_to_writer"] = True
        elif receiver == "TaxSpecialist" and not next_state["branch_to_taxspecialist"]:
            next_state["branch_to_taxspecialist"] = True
        else:
            return {"accepted": False, "reason": f"Already notified {receiver}.", "state": state}
        
        next_state["sent"]["RevenueAnalyst"].append((receiver, label))
        
        # Check if all three notified
        all_notified = (
            next_state["branch_to_taxverifier"] and
            next_state["branch_to_writer"] and
            next_state["branch_to_taxspecialist"]
        )
        if all_notified:
            if next_state["high_revenue"]:
                next_state["phase"] = Phase.HIGH_AUDIT.name
            else:
                next_state["phase"] = Phase.VERIFICATION.name
        return {"accepted": True, "reason": "OK", "state": next_state}
    
    # ---- Phase HIGH_AUDIT ----
    if phase == Phase.HIGH_AUDIT:
        if sender != "TaxSpecialist":
            return {"accepted": False, "reason": "Only TaxSpecialist acts in HIGH_AUDIT phase.", "state": state}
        if receiver != "TaxVerifier":
            return {"accepted": False, "reason": "TaxSpecialist must send audit to TaxVerifier.", "state": state}
        if not check_substantive(payload):
            return {"accepted": False, "reason": "Audit report must be substantive.", "state": state}
        
        next_state["audit_to_verifier"] = True
        next_state["sent"]["TaxSpecialist"].append((receiver, label))
        next_state["phase"] = Phase.VERIFICATION.name
        return {"accepted": True, "reason": "OK", "state": next_state}
    
    # ---- Phase VERIFICATION ----
    if phase == Phase.VERIFICATION:
        if sender != "TaxVerifier":
            return {"accepted": False, "reason": "Only TaxVerifier acts in VERIFICATION phase.", "state": state}
        if receiver != "RevenueAnalyst":
            return {"accepted": False, "reason": "TaxVerifier must send approval to RevenueAnalyst.", "state": state}
        if not check_approval_prefix(payload):
            return {"accepted": False, "reason": "Approval must start with 'Approved' or 'Verified'.", "state": state}
        
        # Check evidence completeness
        if next_state["high_revenue"]:
            if not next_state["audit_to_verifier"]:
                return {"accepted": False, "reason": "High-revenue requires TaxSpecialist audit before approval.", "state": state}
        # Standard path: no additional evidence needed
        
        next_state["verifier_approval"] = True
        next_state["sent"]["TaxVerifier"].append((receiver, label))
        next_state["phase"] = Phase.REVENUE_ANALYSIS.name
        return {"accepted": True, "reason": "OK", "state": next_state}
    
    # ---- Phase REVENUE_ANALYSIS ----
    if phase == Phase.REVENUE_ANALYSIS:
        if sender != "RevenueAnalyst":
            return {"accepted": False, "reason": "Only RevenueAnalyst acts in REVENUE_ANALYSIS phase.", "state": state}
        if receiver != "Writer":
            return {"accepted": False, "reason": "Revenue analysis must go to Writer.", "state": state}
        if not check_substantive(payload):
            return {"accepted": False, "reason": "Revenue analysis must be substantive.", "state": state}
        # Verify it references revenue and expense context
        if next_state["revenue_amount"] is not None:
            rev_str = str(int(next_state["revenue_amount"]))
            if rev_str not in payload:
                return {"accepted": False, "reason": f"Revenue analysis must mention revenue amount ({rev_str}).", "state": state}
        if next_state["expense_amount"] is not None:
            exp_str = str(int(next_state["expense_amount"]))
            if exp_str not in payload:
                return {"accepted": False, "reason": f"Revenue analysis must mention expense amount ({exp_str}).", "state": state}
        
        next_state["revenue_analysis_to_writer"] = True
        next_state["sent"]["RevenueAnalyst"].append((receiver, label))
        next_state["phase"] = Phase.FINAL_REPORT.name
        return {"accepted": True, "reason": "OK", "state": next_state}
    
    # ---- Phase FINAL_REPORT ----
    if phase == Phase.FINAL_REPORT:
        if sender != "Writer":
            return {"accepted": False, "reason": "Only Writer acts in FINAL_REPORT phase.", "state": state}
        if receiver != "Fetcher":
            return {"accepted": False, "reason": "Final report must go to Fetcher.", "state": state}
        if not check_substantive(payload):
            return {"accepted": False, "reason": "Final report must be substantive.", "state": state}
        
        next_state["final_report"] = True
        next_state["sent"]["Writer"].append((receiver, label))
        next_state["phase"] = Phase.DONE.name
        return {"accepted": True, "reason": "OK", "state": next_state}
    
    return {"accepted": False, "reason": f"Message not allowed in phase {phase.name}.", "state": state}

############################################################
def is_terminal(state: dict) -> dict:
    if Phase[state["phase"]] == Phase.DONE:
        return {"complete": True, "outcome": "Quarterly Finance Report completed and delivered to Fetcher."}
    return {"complete": False, "outcome": "Task not yet complete."}

############################################################
def action_request(state: dict, role: str) -> str:
    """
    Tell the role exactly what message(s) to send now, including receiver,
    label, and required payload content.
    """
    phase = Phase[state["phase"]]
    
    if role == "Fetcher" and phase == Phase.FETCHING:
        if not state["fetcher_revenue_to_analyst"]:
            return (
                "Send the quarterly revenue total to RevenueAnalyst. "
                "Use a label like 'revenue_data'. "
                "Include the numeric revenue amount (positive) in your payload."
            )
        if not state["fetcher_expense_to_analyst"]:
            return (
                "Send the quarterly expense total to ExpenseAnalyst. "
                "Use a label like 'expense_data'. "
                "Include the numeric expense amount (nonnegative) in your payload."
            )
    
    if role == "ExpenseAnalyst" and phase == Phase.EXPENSE_ANALYSIS:
        if not state["expense_to_revenueanalyst"]:
            return (
                "Send your analyzed expense amount to RevenueAnalyst. "
                "Use a label like 'analyzed_expense'. "
                "Include the numeric expense amount and brief context."
            )
        if not state["expense_to_writer"]:
            return (
                "Send your substantive expense analysis to Writer. "
                "Use a label like 'expense_analysis'. "
                "Describe the expense amount, notable trends, and any relevant report context."
            )
    
    if role == "RevenueAnalyst":
        if phase == Phase.BRANCH_DECISION:
            targets = []
            if not state["branch_to_taxverifier"]:
                targets.append("TaxVerifier")
            if not state["branch_to_writer"]:
                targets.append("Writer")
            if not state["branch_to_taxspecialist"]:
                targets.append("TaxSpecialist")
            if targets:
                target = targets[0]
                path_word = "high-revenue" if state.get("high_revenue") else "standard"
                instruction = (
                    f"Send a branch path notification to {target}. "
                    f"Use a label like 'branch_notification'. "
                    f"Declare the revenue path is '{path_word}'."
                )
                if state.get("high_revenue"):
                    instruction += (
                        f" If sending to TaxSpecialist, ask for a substantive audit "
                        f"report to be sent to TaxVerifier."
                    )
                else:
                    instruction += (
                        f" If sending to TaxSpecialist or TaxVerifier, state that "
                        f"no high-revenue audit is required."
                    )
                instruction += " Include the revenue amount in your payload."
                return instruction
        elif phase == Phase.REVENUE_ANALYSIS:
            return (
                "Send your substantive revenue analysis to Writer. "
                "Use a label like 'revenue_analysis'. "
                "Include the revenue and expense amounts, confirm TaxVerifier's approval, "
                "and provide the combined context for the final quarterly report."
            )
    
    if role == "TaxSpecialist" and phase == Phase.HIGH_AUDIT:
        return (
            "Send your substantive tax audit report to TaxVerifier. "
            "Use a label like 'audit_report'. "
            "Include detailed audit findings, confirm compliance with tax requirements, "
            "and address any material issues."
        )
    
    if role == "TaxVerifier" and phase == Phase.VERIFICATION:
        evidence = "high-revenue audit from TaxSpecialist" if state.get("high_revenue") else "standard-path declaration"
        return (
            f"Send your explicit approval to RevenueAnalyst. "
            f"Use a label like 'verification_approval'. "
            f"Start your payload with 'Approved' or 'Verified'. "
            f"Confirm that the revenue path evidence ({evidence}) is complete and consistent."
        )
    
    if role == "Writer" and phase == Phase.FINAL_REPORT:
        return (
            "Compose the final quarterly finance report using both the revenue analysis "
            "and the expense analysis. Send it to Fetcher with a label like 'final_report'. "
            "The report must be substantive and reflect the branch context "
            "(high-revenue audit or standard path) provided by RevenueAnalyst."
        )
    
    return "No message is expected from you at this moment. Please wait."
