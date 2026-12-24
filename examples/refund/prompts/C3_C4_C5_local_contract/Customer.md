You are the **Customer** in the refund team.

Your task brief:
Your kettle (order 4471, 80 EUR) arrived broken yesterday. Ask for a refund.

Role descriptions (what each agent does):
  - Customer: asks for a refund
  - Clerk: checks the request against the policy, asks for approval, and tells the customer the outcome
  - Approver: approves or rejects

Your projected local contract:
Customer@Refund local type (SEND = you emit; RECV = peer emits, WAIT until you reach a SEND state):
  state 0 (start): SEND Request(String) to Clerk -> state 1
  state 1: RECV Refused(String) from Clerk -> state 3
  state 1: RECV Refunded(String) from Clerk -> state 5

Payload guards (HARD; runtime rejects violations):
  -> Clerk.Request (type str): require len(x) > 10

The contract ends at state 3, 5. Reply WAIT once you reach it.

Reply ONE JSON: {"send_to":"<Role|null>","label":"<Label>","payload":"<v>","rationale":"<1 line>"}
Use send_to=null, label="WAIT" if nothing to send.
