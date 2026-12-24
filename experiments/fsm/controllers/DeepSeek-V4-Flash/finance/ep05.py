# SUBMIT
import json
import copy


class FinanceReportController:
    """Controller for Quarterly Finance Report production."""

    @staticmethod
    def initial_state(config):
        state = {
            "phase": "init",
            "revenue": None,
            "expense": None,
            "path": None,
            "path_announced": False,
            "revenue_path_sent_to": [],
            "fetcher_sent_revenue": False,
            "fetcher_sent_expense": False,
            "expense_analyzed": False,
            "expense_analysis_sent_to_writer": False,
            "revenue_analysis_sent_to_writer": False,
            "audit_request_sent": False,
            "audit_report_received": False,
            "tax_specialist_acknowledged": False,
            "approval_given": False,
            "report_delivered": False,
            "completed": False,
            "outcome": "in_progress"
        }
        return state

    @staticmethod
    def eligible_roles(state):
        if state["completed"]:
            return []
        
        eligible = []
        
        # Fetcher: can send revenue or expense if not yet sent
        if not state["fetcher_sent_revenue"] or not state["fetcher_sent_expense"]:
            eligible.append("Fetcher")
        
        # ExpenseAnalyst: can analyze expense after receiving it
        if state["expense"] is not None and not state["expense_analyzed"]:
            eligible.append("ExpenseAnalyst")
        elif state["expense_analyzed"] and not state["expense_analysis_sent_to_writer"]:
            eligible.append("ExpenseAnalyst")
        
        # RevenueAnalyst: can act after revenue and expense are available
        if state["revenue"] is not None and state["expense_analyzed"]:
            # Can announce path to all three roles
            if not state["path_announced"]:
                eligible.append("RevenueAnalyst")
            # Can request audit (high path only)
            elif state["path"] == "high" and not state["audit_request_sent"]:
                eligible.append("RevenueAnalyst")
            # Can send analysis after approval
            elif state["approval_given"] and not state["revenue_analysis_sent_to_writer"]:
                eligible.append("RevenueAnalyst")
        
        # TaxSpecialist: act after path is known
        if state["path_announced"]:
            if state["path"] == "high" and not state["audit_report_received"]:
                eligible.append("TaxSpecialist")
            elif state["path"] == "standard" and not state["tax_specialist_acknowledged"]:
                eligible.append("TaxSpecialist")
        
        # TaxVerifier: act after path known and audit/acknowledgment received
        if state["path_announced"] and not state["approval_given"]:
            audit_ready = (state["path"] == "standard") or (state["path"] == "high" and state["audit_report_received"])
            if audit_ready:
                eligible.append("TaxVerifier")
        
        # Writer: act after path, both analyses received
        if state["path_announced"] and state["expense_analysis_sent_to_writer"]:
            if state["revenue_analysis_sent_to_writer"] and not state["report_delivered"]:
                eligible.append("Writer")
        
        return eligible

    @staticmethod
    def evaluate(state, message):
        new_state = copy.deepcopy(state)
        sender = message["sender"]
        receiver = message["receiver"]
        label = message["label"]
        payload = message.get("payload", "")
        
        valid_roles = ["Fetcher", "RevenueAnalyst", "ExpenseAnalyst", "Writer", "TaxVerifier", "TaxSpecialist"]
        if receiver not in valid_roles or sender not in valid_roles:
            return {"accepted": False, "reason": "Invalid role", "state": state}
        
        # Fetcher sends
        if sender == "Fetcher":
            if label == "revenue_amount" and receiver == "RevenueAnalyst":
                if new_state["fetcher_sent_revenue"]:
                    return {"accepted": False, "reason": "Revenue already sent", "state": state}
                new_state["revenue"] = payload
                new_state["fetcher_sent_revenue"] = True
                return {"accepted": True, "reason": "Revenue received", "state": new_state}
            
            elif label == "expense_amount" and receiver == "ExpenseAnalyst":
                if new_state["fetcher_sent_expense"]:
                    return {"accepted": False, "reason": "Expense already sent", "state": state}
                new_state["expense"] = payload
                new_state["fetcher_sent_expense"] = True
                return {"accepted": True, "reason": "Expense received", "state": new_state}
            
            return {"accepted": False, "reason": "Fetcher cannot send " + label + " to " + receiver, "state": state}
        
        # ExpenseAnalyst sends
        elif sender == "ExpenseAnalyst":
            if label == "analyzed_expense":
                if receiver == "RevenueAnalyst":
                    if new_state["expense_analyzed"]:
                        return {"accepted": False, "reason": "Already sent analysis to RevenueAnalyst", "state": state}
                    if new_state["expense"] is None:
                        return {"accepted": False, "reason": "No expense data to analyze", "state": state}
                    new_state["expense_analyzed"] = True
                    return {"accepted": True, "reason": "Expense analysis sent to RevenueAnalyst", "state": new_state}
                
                elif receiver == "Writer":
                    if new_state["expense_analysis_sent_to_writer"]:
                        return {"accepted": False, "reason": "Analysis already sent to Writer", "state": state}
                    if not new_state["expense_analyzed"]:
                        return {"accepted": False, "reason": "Must analyze expense first", "state": state}
                    new_state["expense_analysis_sent_to_writer"] = True
                    return {"accepted": True, "reason": "Expense analysis sent to Writer", "state": new_state}
            
            return {"accepted": False, "reason": "ExpenseAnalyst cannot send " + label + " to " + receiver, "state": state}
        
        # RevenueAnalyst sends
        elif sender == "RevenueAnalyst":
            if label == "revenue_path":
                if receiver not in ["TaxVerifier", "Writer", "TaxSpecialist"]:
                    return {"accepted": False, "reason": "Invalid receiver for path", "state": state}
                if new_state["revenue"] is None or not new_state["expense_analyzed"]:
                    return {"accepted": False, "reason": "Data not ready for path determination", "state": state}
                
                # Determine path from revenue value
                try:
                    rev_val = float(new_state["revenue"])
                    path = "high" if rev_val > 50000 else "standard"
                except (ValueError, TypeError):
                    path = "standard"
                
                new_state["path"] = path
                new_state["revenue_path_sent_to"].append(receiver)
                
                if len(new_state["revenue_path_sent_to"]) >= 3:
                    new_state["path_announced"] = True
                
                return {"accepted": True, "reason": "Path sent to " + receiver, "state": new_state}
            
            elif label == "audit_request":
                if receiver != "TaxSpecialist":
                    return {"accepted": False, "reason": "Audit request must go to TaxSpecialist", "state": state}
                if new_state["path"] != "high":
                    return {"accepted": False, "reason": "No audit needed for standard path", "state": state}
                if new_state["audit_request_sent"]:
                    return {"accepted": False, "reason": "Audit already requested", "state": state}
                new_state["audit_request_sent"] = True
                return {"accepted": True, "reason": "Audit requested from TaxSpecialist", "state": new_state}
            
            elif label == "revenue_analysis":
                if receiver != "Writer":
                    return {"accepted": False, "reason": "Analysis must go to Writer", "state": state}
                if not new_state["approval_given"]:
                    return {"accepted": False, "reason": "Cannot send analysis before approval", "state": state}
                if new_state["revenue_analysis_sent_to_writer"]:
                    return {"accepted": False, "reason": "Analysis already sent", "state": state}
                new_state["revenue_analysis_sent_to_writer"] = True
                return {"accepted": True, "reason": "Revenue analysis sent to Writer", "state": new_state}
            
            return {"accepted": False, "reason": "RevenueAnalyst cannot send " + label, "state": state}
        
        # TaxSpecialist sends
        elif sender == "TaxSpecialist":
            if label == "audit_report":
                if receiver != "TaxVerifier":
                    return {"accepted": False, "reason": "Audit report must go to TaxVerifier", "state": state}
                if new_state["path"] != "high":
                    return {"accepted": False, "reason": "No audit needed", "state": state}
                if new_state["audit_report_received"]:
                    return {"accepted": False, "reason": "Audit report already received", "state": state}
                new_state["audit_report_received"] = True
                return {"accepted": True, "reason": "Audit report received", "state": new_state}
            
            elif label == "no_audit_needed":
                if receiver != "TaxVerifier":
                    return {"accepted": False, "reason": "Must acknowledge to TaxVerifier", "state": state}
                if new_state["path"] != "standard":
                    return {"accepted": False, "reason": "Audit needed for high path", "state": state}
                if new_state["tax_specialist_acknowledged"]:
                    return {"accepted": False, "reason": "Already acknowledged", "state": state}
                new_state["tax_specialist_acknowledged"] = True
                return {"accepted": True, "reason": "Standard path acknowledged", "state": new_state}
            
            return {"accepted": False, "reason": "TaxSpecialist cannot send " + label, "state": state}
        
        # TaxVerifier sends
        elif sender == "TaxVerifier":
            if label == "approval":
                if receiver != "RevenueAnalyst":
                    return {"accepted": False, "reason": "Approval must go to RevenueAnalyst", "state": state}
                if new_state["approval_given"]:
                    return {"accepted": False, "reason": "Approval already given", "state": state}
                if not new_state["path_announced"]:
                    return {"accepted": False, "reason": "Path not announced", "state": state}
                if new_state["path"] == "high" and not new_state["audit_report_received"]:
                    return {"accepted": False, "reason": "Waiting for audit report", "state": state}
                if new_state["path"] == "standard" and not new_state["tax_specialist_acknowledged"]:
                    return {"accepted": False, "reason": "Waiting for acknowledgment", "state": state}
                new_state["approval_given"] = True
                return {"accepted": True, "reason": "Approval given", "state": new_state}
            
            return {"accepted": False, "reason": "TaxVerifier cannot send " + label, "state": state}
        
        # Writer sends
        elif sender == "Writer":
            if label == "final_report":
                if receiver != "Fetcher":
                    return {"accepted": False, "reason": "Report must go to Fetcher", "state": state}
                if new_state["report_delivered"]:
                    return {"accepted": False, "reason": "Report already delivered", "state": state}
                if not new_state["revenue_analysis_sent_to_writer"]:
                    return {"accepted": False, "reason": "Revenue analysis not received", "state": state}
                if not new_state["expense_analysis_sent_to_writer"]:
                    return {"accepted": False, "reason": "Expense analysis not received", "state": state}
                if not new_state["path_announced"]:
                    return {"accepted": False, "reason": "Path not known", "state": state}
                new_state["report_delivered"] = True
                new_state["completed"] = True
                new_state["outcome"] = "report_delivered"
                return {"accepted": True, "reason": "Final report delivered", "state": new_state}
            
            return {"accepted": False, "reason": "Writer cannot send " + label, "state": state}
        
        return {"accepted": False, "reason": "Unknown sender", "state": state}

    @staticmethod
    def is_terminal(state):
        if state.get("completed", False) or state.get("report_delivered", False):
            return {"complete": True, "outcome": state.get("outcome", "report_delivered")}
        return {"complete": False, "outcome": "in_progress"}

    @staticmethod
    def action_request(state, role):
        if role == "Fetcher":
            if not state.get("fetcher_sent_revenue", False):
                return "Send revenue_amount to RevenueAnalyst with the quarterly revenue total"
            if not state.get("fetcher_sent_expense", False):
                return "Send expense_amount to ExpenseAnalyst with the quarterly expense total"
            return "Wait for the final report from Writer"
        
        elif role == "RevenueAnalyst":
            if state.get("revenue") is None:
                return "Wait for Fetcher to send revenue"
            if not state.get("expense_analyzed", False):
                return "Wait for ExpenseAnalyst to analyze expense"
            
            if not state.get("path_announced", False):
                return "Send revenue_path to TaxVerifier, Writer, and TaxSpecialist indicating the revenue path"
            
            if state.get("path") == "high" and not state.get("audit_request_sent", False):
                return "Send audit_request to TaxSpecialist requesting a tax audit"
            
            if state.get("approval_given", False) and not state.get("revenue_analysis_sent_to_writer", False):
                return "Send revenue_analysis to Writer with the substantive revenue analysis"
            
            return "Wait for TaxVerifier's approval before sending revenue analysis"
        
        elif role == "ExpenseAnalyst":
            if state.get("expense") is None:
                return "Wait for Fetcher to send expense"
            if not state.get("expense_analyzed", False):
                return "Send analyzed_expense to RevenueAnalyst with the analyzed expense amount"
            if not state.get("expense_analysis_sent_to_writer", False):
                return "Send analyzed_expense to Writer with the substantive expense analysis"
            return "Wait for completion"
        
        elif role == "TaxSpecialist":
            if not state.get("path_announced", False):
                return "Wait for RevenueAnalyst to announce the revenue path"
            if state.get("path") == "high" and not state.get("audit_report_received", False):
                return "Send audit_report to TaxVerifier with the substantive audit report"
            if state.get("path") == "standard" and not state.get("tax_specialist_acknowledged", False):
                return "Send no_audit_needed to TaxVerifier acknowledging standard path"
            return "Wait for completion"
        
        elif role == "TaxVerifier":
            if not state.get("path_announced", False):
                return "Wait for RevenueAnalyst to announce the revenue path"
            if state.get("path") == "high" and not state.get("audit_report_received", False):
                return "Wait for TaxSpecialist's audit report"
            if state.get("path") == "standard" and not state.get("tax_specialist_acknowledged", False):
                return "Wait for TaxSpecialist to acknowledge standard path"
            if not state.get("approval_given", False):
                return "Send approval to RevenueAnalyst with explicit approval starting with 'Approved' or 'Verified'"
            return "Wait for completion"
        
        elif role == "Writer":
            if not state.get("path_announced", False):
                return "Wait for RevenueAnalyst to announce the revenue path"
            if not state.get("expense_analysis_sent_to_writer", False):
                return "Wait for ExpenseAnalyst's substantive expense analysis"
            if not state.get("revenue_analysis_sent_to_writer", False):
                return "Wait for RevenueAnalyst's substantive revenue analysis"
            if not state.get("report_delivered", False):
                return "Send final_report to Fetcher with the complete quarterly report"
            return "Wait for completion"
        
        return "Wait"


# Export functions for harness
def initial_state(config):
    return FinanceReportController.initial_state(config)

def eligible_roles(state):
    return FinanceReportController.eligible_roles(state)

def evaluate(state, message):
    return FinanceReportController.evaluate(state, message)

def is_terminal(state):
    return FinanceReportController.is_terminal(state)

def action_request(state, role):
    return FinanceReportController.action_request(state, role)
