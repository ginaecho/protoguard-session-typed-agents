"""E1, AgenticPay: check the two orders GPT-5.4 wrote, as role-local contracts.

Each role's contract below is the order of its own receives and sends stated in the workflow's
`agreed_order` and per-role request text:
  C1-MAF        maf_langraph/approach/workflows/agenticpay/maf/workflow.py        (Buyer funds after DeliverGoods)
  C1-LangGraph  maf_langraph/approach/workflows/agenticpay/langgraph/workflow.py  (Buyer funds first)
The check composes the four contracts into one global protocol (stjp_core.compiler.global_synthesizer).
If that works, nuScr validates the result.

Run from the repository root:  python <this file>
Writes a composed protocol to approach/protocols/ and runs/agenticpay-order-verdicts.json.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
from stjp_core.compiler.global_synthesizer import SynthesisError, synthesize_global  # noqa: E402
from stjp_core.compiler.local_type import LAction, LocalType  # noqa: E402
from stjp_core.compiler.nuscr_compiler import NuscrCompiler  # noqa: E402


def contract(role, *steps):
    body = []
    for step in steps:
        peer, op, label = step.replace("!", " ! ").replace("?", " ? ").split()
        body.append(LAction("send" if op == "!" else "recv", peer, label, "String"))
    return LocalType(role=role, protocol_name="AgenticPaySettlement", body=body)


COMMON = {
    "Seller": ("Escrow?FundsSecured", "Carrier!ShipGoods", "Escrow?ReleasePayment", "Escrow!PaymentReceived"),
    "Carrier": ("Seller?ShipGoods", "Buyer!DeliverGoods"),
    "Escrow": ("Buyer?FundEscrow", "Seller!FundsSecured", "Buyer?ConfirmReceipt", "Seller!ReleasePayment",
               "Seller?PaymentReceived", "Buyer!SettlementComplete"),
}
ORDERS = {
    "c1_maf_order": {**COMMON, "Buyer": ("Carrier?DeliverGoods", "Escrow!FundEscrow", "Escrow!ConfirmReceipt",
                                         "Escrow?SettlementComplete")},
    "c1_langgraph_order": {**COMMON, "Buyer": ("Escrow!FundEscrow", "Carrier?DeliverGoods", "Escrow!ConfirmReceipt",
                                               "Escrow?SettlementComplete")},
}
HERE = Path(__file__).resolve().parent
out_dir = HERE / "protocols"
report = {}
for name, roles in ORDERS.items():
    local = {role: contract(role, *steps) for role, steps in roles.items()}
    row = {"contracts": {role: list(steps) for role, steps in roles.items()}}
    try:
        result = synthesize_global(local, protocol_name="AgenticPaySettlement", module_name=name)
        path = out_dir / f"agenticpay_{name}.scr"
        path.write_text(result.protocol_text, encoding="utf-8")
        ok, message = NuscrCompiler().validate(path)
        row.update(composes=True, nuscr_accepts=ok, message=message[:600])
    except SynthesisError as error:
        row.update(composes=False, nuscr_accepts=None, message=str(error)[:1200])
    report[name] = row
    print(name, "| composes into a global protocol:", row["composes"], "| nuScr accepts:", row["nuscr_accepts"])
    print("    ", row["message"].replace("\n", " | ")[:700])
(HERE.parent / "runs" / "agenticpay-order-verdicts.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
