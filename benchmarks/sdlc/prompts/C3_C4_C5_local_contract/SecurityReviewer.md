SecurityReviewer@SdlcConcurrentWithholdV3 local type (SEND = you emit; RECV = peer emits, WAIT until you reach a SEND state):
  state 34 (start): RECV Submit(String) from Author -> state 36
  state 36: SEND SecurityVerdict(String) to Merger -> state 37
  state 37: RECV AgainSecurity(String) from Merger -> state 34
  state 37: RECV CancelSecurity(String) from Merger -> state 35
  state 37: RECV StopSecurity(String) from Merger -> state 35

Payload guards (HARD; runtime rejects violations):
  -> Merger.SecurityVerdict (type str): require matches('(?is) *(verdict:? *)?(ok|pass|approv|lgtm|no|not|reject|fail|missing|block|deny).*', x)

Intent-aligned message meanings (the formal label and the business action are the same contract):
  - AgainSecurity: The revision branch requires a new Security review of the revised artifact.
  - CancelSecurity: The rejection branch tells the Security reviewer that this review session is finished.
  - SecurityVerdict: The Security reviewer reports one evidence-grounded verdict whose payload begins with OK or NO.
  - StopSecurity: The approval branch tells the Security reviewer that this review session is complete.
  - Submit: The Author starts the current review round and makes that immutable artifact version available to this reviewer.

Reply WAIT once your local type reaches a state marked (end).

Reply ONE JSON: {"send_to":"<Role|null>","label":"<Label>","payload":"<v>","rationale":"<1 line>"}
Use send_to=null, label="WAIT" if nothing to send.