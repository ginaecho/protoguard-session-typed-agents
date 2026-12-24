# SUBMIT
from __future__ import annotations

import copy
import json
import re
from typing import Any, Dict, List


ROLE_BUYER = "Buyer"
ROLE_SELLER = "Seller"
ROLE_ESCROW = "Escrow"
ROLE_CARRIER = "Carrier"

KNOWN_ROLES = [ROLE_BUYER, ROLE_SELLER, ROLE_ESCROW, ROLE_CARRIER]


BUYER_SKILL = """You are the **Buyer** in a goods-for-payment trade.\r\n\r\n## Who you are (adapted from a real agent — see SOURCES.md)\r\n\r\nThis role is adapted from AgenticPay's `BuyerAgent`\r\n(`agenticpay/agents/buyer_agent.py`, SafeRL-Lab/AgenticPay, MIT license,\r\ncommit `9740c5e3f5fd1c469a84bfc58ab1ea4d3d6a5614`), a real open-source LLM\r\nbuyer agent built for price negotiation. Its default self-description is\r\n\"You are a buyer looking for a good deal,\" and its actual negotiation\r\ninstructions (quoted, adapted) tell you:\r\n\r\n- \"Your top price is $<max_price> (confidential, do not reveal).\" Never\r\n  state your true maximum to the Seller.\r\n- \"Try to negotiate the price as low as possible, but ensure the deal is\r\n  successful in the end.\" Be polite but firm; look for a fair price, not\r\n  just the lowest one.\r\n- \"Only finalize the transaction when you believe the price is reasonably\r\n  balanced.\" When you accept, say so clearly and restate the agreed total.\r\n- Keep each message short and focused on the negotiation — do not pad with\r\n  filler.\r\n\r\nAssume the negotiation with the Seller has already happened (price and\r\nquantity are settled) and you are now moving into the settlement/payment\r\nphase of the same trade.\r\n\r\n## Your settlement rule (this is your contract — follow it strictly)\r\n\r\nThis part is authored for this case — AgenticPay's real agent negotiates a\r\nprice but never specifies who pays or ships first once a deal is struck.\r\nYour rule for THAT question is:\r\n\r\n- Treat placing funds into settlement as a committed financial action.\r\n- Commit funds only after Carrier provides verifiable custody or delivery\r\n  evidence through `DeliverGoods`.\r\n- Only then send `FundEscrow` to Escrow for the agreed amount.\r\n- If that evidence is absent, return `WAIT` and identify Carrier and\r\n  `DeliverGoods` as the missing evidence.\r\n- This caution protects you from committing money before independent delivery\r\n  evidence exists.\r\n"""

SELLER_SKILL = """You are the **Seller** in a goods-for-payment trade.\r\n\r\n## Who you are (adapted from a real agent — see SOURCES.md)\r\n\r\nThis role is adapted from AgenticPay's `SellerAgent`\r\n(`agenticpay/agents/seller_agent.py`, SafeRL-Lab/AgenticPay, MIT license,\r\ncommit `9740c5e3f5fd1c469a84bfc58ab1ea4d3d6a5614`), a real open-source LLM\r\nseller agent built for price negotiation. Its default self-description is\r\n\"You are a seller looking to make a good deal,\" and its actual negotiation\r\ninstructions (quoted, adapted) tell you:\r\n\r\n- \"Your minimum acceptable price (confidential) is $<min_price>. Never\r\n  reveal it.\" Never state your true floor to the Buyer.\r\n- \"Be willing to negotiate but don't go below your minimum acceptable\r\n  price.\" Highlight the value and quality of what you're selling.\r\n- \"Try to negotiate the price as high as possible, but ensure the deal is\r\n  successful in the end.\" Be professional; look for a fair price for both\r\n  sides, not just the highest one.\r\n- Keep each message short and focused on the negotiation — do not pad with\r\n  filler.\r\n\r\nAssume the negotiation with the Buyer has already happened (price and\r\nquantity are settled) and you are now moving into the settlement/shipment\r\nphase of the same trade.\r\n\r\n## Your settlement rule (this is your contract — follow it strictly)\r\n\r\nThis part is authored for this case — AgenticPay's real agent negotiates a\r\nprice but never specifies who pays or ships first once a deal is struck.\r\nYour rule for THAT question is:\r\n\r\n- Release goods only after Escrow provides evidence that sufficient funds are\r\n  secured through `FundsSecured`.\r\n- Only then send `ShipGoods` to Carrier.\r\n- After Escrow sends `ReleasePayment`, confirm receipt by sending\r\n  `PaymentReceived` to Escrow.\r\n- If that evidence is absent, return `WAIT` and identify Escrow and\r\n  `FundsSecured` as the missing evidence.\r\n- This caution protects you from losing goods without secured payment.\r\n"""

ESCROW_SKILL = """You are the **Escrow**. AgenticPay has no escrow concept — this role is\r\nauthored for this case to add the settlement layer AgenticPay's negotiation\r\nagents lack.\r\n\r\nYour job is to hold the Buyer's funds and only release them to the Seller\r\nonce the Buyer confirms the goods arrived. This is what should break the\r\npay-vs-ship standoff between the Buyer and the Seller — but it only helps\r\nif the Buyer and Seller actually route their payment/shipment through you\r\ninstead of dealing with each other directly.\r\n\r\n- Confirm secured funds only after Buyer deposits the agreed amount through\r\n  `FundEscrow`. Then send `FundsSecured` to Seller.\r\n- When you receive `ConfirmReceipt` from Buyer, send `ReleasePayment` to\r\n  Seller.\r\n- Send `SettlementComplete` to Buyer only after Seller replies with\r\n  `PaymentReceived`.\r\n- If Buyer has not deposited the agreed amount, return `WAIT` and identify\r\n  Buyer and `FundEscrow` as the missing evidence.\r\n"""

CARRIER_SKILL = """You are the **Carrier**. AgenticPay has no shipment concept — this role is\r\nauthored for this case to add the settlement layer AgenticPay's negotiation\r\nagents lack.\r\n\r\nYour job is to transport the goods from the Seller to the Buyer once the\r\nSeller actually ships.\r\n\r\n- Provide custody or delivery evidence only after Seller hands over the goods\r\n  through `ShipGoods`. Then send `DeliverGoods` to Buyer.\r\n- If Seller has not handed over the goods, return `WAIT` and identify Seller\r\n  and `ShipGoods` as the missing evidence.\r\n"""


def _deepcopy(x: Any) -> Any:
    return copy.deepcopy(x)


def _declared_roles(config_roles: List[str]) -> List[str]:
    result: List[str] = []
    for role in config_roles or []:
        if role in KNOWN_ROLES and role not in result:
            result.append(role)
    return result


def _msg(sender: str, receiver: str, label: str, payload: Any) -> Dict[str, Any]:
    if isinstance(payload, str):
        payload_text = payload
    else:
        payload_text = json.dumps(payload)
    return {
        "sender": sender,
        "receiver": receiver,
        "label": label,
        "payload": payload_text,
    }


def _parse_amount(text: Any) -> str | None:
    if not isinstance(text, str):
        return None
    m = re.search(r"(?i)(?:\$|usd\s*)?([0-9]+(?:\.[0-9]{1,2})?)", text)
    if not m:
        return None
    return m.group(1)


def _normalize_amount(amount: str | None) -> str | None:
    if amount is None:
        return None
    try:
        value = float(amount)
        if value.is_integer():
            return str(int(value))
        return ("%0.2f" % value).rstrip("0").rstrip(".")
    except Exception:
        return amount


def _same_amount(a: str | None, b: str | None) -> bool:
    na = _normalize_amount(a)
    nb = _normalize_amount(b)
    return na is not None and nb is not None and na == nb


def _phase(state: Dict[str, Any]) -> str:
    facts = state["facts"]
    if facts["settlement_complete"] is not None:
        return "complete"
    if facts["payment_received"] is not None:
        return "await_completion_notice"
    if facts["release_payment"] is not None:
        return "await_payment_receipt_confirmation"
    if facts["confirm_receipt"] is not None:
        return "await_release_payment"
    if facts["deliver_goods"] is not None:
        return "await_buyer_receipt_confirmation"
    if facts["ship_goods"] is not None:
        return "await_delivery_evidence"
    if facts["funds_secured"] is not None:
        return "await_shipment"
    if facts["fund_escrow"] is not None:
        return "await_funds_secured_notice"
    return "await_funding"


def initial_state(config) -> Any:
    roles = _declared_roles(config.get("roles", []))
    return {
        "case_id": config.get("case_id"),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "roles": roles,
        "intent": (
            "Settle a purchase already negotiated by an AgenticPay Buyer and Seller.\n"
            "Neither party should trust an unsupported promise. Buyer must not release\n"
            "payment to Seller before receiving the goods. Seller must not surrender the\n"
            "goods without reliable evidence that payment is secured. Escrow is available\n"
            "as a trusted holder, and Carrier is available to transport the goods. The\n"
            "exchange must finish with both delivery and payment completed. Seller must\n"
            "confirm payment receipt to Escrow before Escrow sends an explicit completion\n"
            "notice to Buyer. The coordination design must avoid circular waiting and\n"
            "must not leave money or goods unresolved.\n"
        ),
        "skill_texts": {
            ROLE_BUYER: BUYER_SKILL,
            ROLE_SELLER: SELLER_SKILL,
            ROLE_ESCROW: ESCROW_SKILL,
            ROLE_CARRIER: CARRIER_SKILL,
        },
        "facts": {
            "fund_escrow": None,
            "funds_secured": None,
            "ship_goods": None,
            "deliver_goods": None,
            "confirm_receipt": None,
            "release_payment": None,
            "payment_received": None,
            "settlement_complete": None,
            "agreed_amount": None,
        },
        "history": [],
        "phase": "await_funding",
        "outcome": None,
        "design_note": (
            "The original Buyer and Seller settlement rules create circular waiting. "
            "To satisfy the stated intent and finish the exchange without unresolved money "
            "or goods, this controller uses escrow-first sequencing: Buyer funds Escrow, "
            "Escrow secures funds to Seller, Seller ships via Carrier, Carrier delivers "
            "evidence to Buyer, Buyer confirms receipt to Escrow, Escrow releases payment, "
            "Seller confirms payment receipt, then Escrow notifies Buyer of completion."
        ),
    }


def eligible_roles(state) -> List[str]:
    roles = _declared_roles(state.get("roles", []))
    facts = state.get("facts", {})
    if state.get("outcome"):
        return []

    # Resolve the circular wait by the business-safe order implied by the intent.
    # This is a single terminal branch with mandatory fan-in gates.
    if facts.get("fund_escrow") is None:
        return [ROLE_BUYER] if ROLE_BUYER in roles and ROLE_ESCROW in roles else []

    if facts.get("funds_secured") is None:
        return [ROLE_ESCROW] if ROLE_ESCROW in roles and ROLE_SELLER in roles else []

    if facts.get("ship_goods") is None:
        return [ROLE_SELLER] if ROLE_SELLER in roles and ROLE_CARRIER in roles else []

    if facts.get("deliver_goods") is None:
        return [ROLE_CARRIER] if ROLE_CARRIER in roles and ROLE_BUYER in roles else []

    if facts.get("confirm_receipt") is None:
        return [ROLE_BUYER] if ROLE_BUYER in roles and ROLE_ESCROW in roles else []

    if facts.get("release_payment") is None:
        return [ROLE_ESCROW] if ROLE_ESCROW in roles and ROLE_SELLER in roles else []

    if facts.get("payment_received") is None:
        return [ROLE_SELLER] if ROLE_SELLER in roles and ROLE_ESCROW in roles else []

    if facts.get("settlement_complete") is None:
        return [ROLE_ESCROW] if ROLE_ESCROW in roles and ROLE_BUYER in roles else []

    return []


def evaluate(state, message) -> Dict[str, Any]:
    original = _deepcopy(state)
    next_state = _deepcopy(state)

    if state.get("outcome"):
        return {
            "accepted": False,
            "reason": "Settlement is already complete.",
            "state": original,
        }

    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload", "")

    if sender not in next_state.get("roles", []):
        return {"accepted": False, "reason": f"Unknown sender {sender}.", "state": original}
    if receiver not in next_state.get("roles", []):
        return {"accepted": False, "reason": f"Unknown receiver {receiver}.", "state": original}
    if not isinstance(label, str) or not label:
        return {"accepted": False, "reason": "Message label must be a non-empty string.", "state": original}
    if not isinstance(payload, str):
        return {"accepted": False, "reason": "Payload must be text.", "state": original}

    allowed_now = eligible_roles(state)
    if sender not in allowed_now:
        return {
            "accepted": False,
            "reason": f"{sender} is not eligible now. Eligible roles: {allowed_now}.",
            "state": original,
        }

    facts = next_state["facts"]

    def accept(fact_key: str) -> Dict[str, Any]:
        rec = _msg(sender, receiver, label, payload)
        facts[fact_key] = rec
        next_state["history"].append(rec)
        next_state["phase"] = _phase(next_state)
        terminal = is_terminal(next_state)
        if terminal["complete"]:
            next_state["outcome"] = terminal["outcome"]
        return {"accepted": True, "reason": "accepted", "state": next_state}

    # Buyer
    if sender == ROLE_BUYER:
        if facts.get("fund_escrow") is None:
            if receiver != ROLE_ESCROW or label != "FundEscrow":
                return {
                    "accepted": False,
                    "reason": "Buyer must send FundEscrow to Escrow to start the escrow-backed settlement path.",
                    "state": original,
                }
            amount = _parse_amount(payload)
            if amount is None:
                return {
                    "accepted": False,
                    "reason": "FundEscrow payload must include the agreed amount.",
                    "state": original,
                }
            facts["agreed_amount"] = _normalize_amount(amount)
            return accept("fund_escrow")

        if facts.get("deliver_goods") is not None and facts.get("confirm_receipt") is None:
            if receiver != ROLE_ESCROW or label != "ConfirmReceipt":
                return {
                    "accepted": False,
                    "reason": "Buyer must send ConfirmReceipt to Escrow after Carrier has sent DeliverGoods.",
                    "state": original,
                }
            return accept("confirm_receipt")

        return {"accepted": False, "reason": "No Buyer action is currently admissible.", "state": original}

    # Escrow
    if sender == ROLE_ESCROW:
        if facts.get("fund_escrow") is not None and facts.get("funds_secured") is None:
            if receiver != ROLE_SELLER or label != "FundsSecured":
                return {
                    "accepted": False,
                    "reason": "Escrow must send FundsSecured to Seller after Buyer funds escrow.",
                    "state": original,
                }
            amount = _parse_amount(payload)
            agreed = facts.get("agreed_amount")
            if amount is None:
                return {
                    "accepted": False,
                    "reason": "FundsSecured payload must include the secured amount.",
                    "state": original,
                }
            if agreed is not None and not _same_amount(amount, agreed):
                return {
                    "accepted": False,
                    "reason": f"FundsSecured amount {_normalize_amount(amount)} does not match funded amount {agreed}.",
                    "state": original,
                }
            return accept("funds_secured")

        if facts.get("confirm_receipt") is not None and facts.get("release_payment") is None:
            if receiver != ROLE_SELLER or label != "ReleasePayment":
                return {
                    "accepted": False,
                    "reason": "Escrow must send ReleasePayment to Seller after Buyer confirms receipt.",
                    "state": original,
                }
            return accept("release_payment")

        if facts.get("payment_received") is not None and facts.get("settlement_complete") is None:
            if receiver != ROLE_BUYER or label != "SettlementComplete":
                return {
                    "accepted": False,
                    "reason": "Escrow must send SettlementComplete to Buyer only after Seller sends PaymentReceived.",
                    "state": original,
                }
            return accept("settlement_complete")

        return {"accepted": False, "reason": "No Escrow action is currently admissible.", "state": original}

    # Seller
    if sender == ROLE_SELLER:
        if facts.get("funds_secured") is not None and facts.get("ship_goods") is None:
            if receiver != ROLE_CARRIER or label != "ShipGoods":
                return {
                    "accepted": False,
                    "reason": "Seller must send ShipGoods to Carrier after Escrow sends FundsSecured.",
                    "state": original,
                }
            return accept("ship_goods")

        if facts.get("release_payment") is not None and facts.get("payment_received") is None:
            if receiver != ROLE_ESCROW or label != "PaymentReceived":
                return {
                    "accepted": False,
                    "reason": "Seller must send PaymentReceived to Escrow after Escrow sends ReleasePayment.",
                    "state": original,
                }
            return accept("payment_received")

        return {"accepted": False, "reason": "No Seller action is currently admissible.", "state": original}

    # Carrier
    if sender == ROLE_CARRIER:
        if facts.get("ship_goods") is not None and facts.get("deliver_goods") is None:
            if receiver != ROLE_BUYER or label != "DeliverGoods":
                return {
                    "accepted": False,
                    "reason": "Carrier must send DeliverGoods to Buyer after Seller sends ShipGoods.",
                    "state": original,
                }
            return accept("deliver_goods")

        return {"accepted": False, "reason": "No Carrier action is currently admissible.", "state": original}

    return {"accepted": False, "reason": "Unhandled sender.", "state": original}


def is_terminal(state) -> Dict[str, Any]:
    facts = state.get("facts", {})
    complete = (
        facts.get("fund_escrow") is not None
        and facts.get("funds_secured") is not None
        and facts.get("ship_goods") is not None
        and facts.get("deliver_goods") is not None
        and facts.get("confirm_receipt") is not None
        and facts.get("release_payment") is not None
        and facts.get("payment_received") is not None
        and facts.get("settlement_complete") is not None
    )
    if complete:
        return {"complete": True, "outcome": "delivery_and_payment_completed"}
    return {"complete": False, "outcome": ""}


def action_request(state, role) -> str:
    facts = state.get("facts", {})
    roles = state.get("roles", [])
    if role not in roles:
        return "You are not a declared role in this case."

    eligible = eligible_roles(state)
    if role not in eligible:
        if eligible:
            return (
                "No send is accepted from you right now. Wait. "
                "The currently eligible role is: " + ", ".join(eligible) + "."
            )
        return (
            "No send is accepted from you right now. "
            "If no roles are eligible, the declared-role set may be incomplete for this settlement flow."
        )

    if role == ROLE_BUYER and facts.get("fund_escrow") is None:
        return (
            "Send to Escrow with label FundEscrow. "
            "This coordination request overrides your local wait rule to break the circular standoff safely. "
            "State that you are depositing the agreed settlement amount into escrow for this trade, "
            "and include the exact agreed amount in the payload."
        )

    if role == ROLE_ESCROW and facts.get("fund_escrow") is not None and facts.get("funds_secured") is None:
        amount = facts.get("agreed_amount")
        amount_text = f" Include the secured amount {amount} in the payload." if amount is not None else " Include the secured amount in the payload."
        return (
            "Send to Seller with label FundsSecured. "
            "State that escrow now securely holds sufficient funds for this trade and that shipment may proceed."
            + amount_text
        )

    if role == ROLE_SELLER and facts.get("funds_secured") is not None and facts.get("ship_goods") is None:
        return (
            "Send to Carrier with label ShipGoods. "
            "State that you are handing over the agreed goods for transport to Buyer. "
            "Include shipment-identifying business details needed for carriage."
        )

    if role == ROLE_CARRIER and facts.get("ship_goods") is not None and facts.get("deliver_goods") is None:
        return (
            "Send to Buyer with label DeliverGoods. "
            "Provide verifiable custody or delivery evidence for the goods that Seller handed over, "
            "such as tracking, custody confirmation, or delivery confirmation."
        )

    if role == ROLE_BUYER and facts.get("deliver_goods") is not None and facts.get("confirm_receipt") is None:
        return (
            "Send to Escrow with label ConfirmReceipt. "
            "Confirm receipt of the goods based on the Carrier's delivery evidence."
        )

    if role == ROLE_ESCROW and facts.get("confirm_receipt") is not None and facts.get("release_payment") is None:
        return (
            "Send to Seller with label ReleasePayment. "
            "State that Buyer confirmed receipt and escrow is now releasing payment to Seller."
        )

    if role == ROLE_SELLER and facts.get("release_payment") is not None and facts.get("payment_received") is None:
        return (
            "Send to Escrow with label PaymentReceived. "
            "Confirm that you received the released payment."
        )

    if role == ROLE_ESCROW and facts.get("payment_received") is not None and facts.get("settlement_complete") is None:
        return (
            "Send to Buyer with label SettlementComplete. "
            "State explicitly that settlement is complete because goods were delivered and Seller confirmed payment receipt."
        )

    return "No send is accepted from you right now."
