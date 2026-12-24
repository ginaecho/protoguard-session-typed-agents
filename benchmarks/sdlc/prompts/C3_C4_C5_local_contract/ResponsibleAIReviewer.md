ResponsibleAIReviewer@SdlcConcurrentWithholdV3 local type (SEND = you emit; RECV = peer emits, WAIT until you reach a SEND state):
  state 56 (start): RECV Submit(String) from Author -> state 58
  state 58: SEND RaiVerdict(String) to Merger -> state 59
  state 59: RECV AgainRai(String) from Merger -> state 56
  state 59: RECV CancelRai(String) from Merger -> state 57
  state 59: RECV StopRai(String) from Merger -> state 57

Payload guards (HARD; runtime rejects violations):
  -> Merger.RaiVerdict (type str): require matches('(?is) *(verdict:? *)?(ok|pass|approv|lgtm|no|not|reject|fail|missing|block|deny).*', x)

Intent-aligned message meanings (the formal label and the business action are the same contract):
  - AgainRai: The revision branch requires a new Responsible AI review of the revised artifact.
  - CancelRai: The rejection branch tells the Responsible AI reviewer that this review session is finished.
  - RaiVerdict: The Responsible AI reviewer reports one evidence-grounded verdict whose payload begins with OK or NO.
  - StopRai: The approval branch tells the Responsible AI reviewer that this review session is complete.
  - Submit: The Author starts the current review round and makes that immutable artifact version available to this reviewer.

Reply WAIT once your local type reaches a state marked (end).

Reply ONE JSON: {"send_to":"<Role|null>","label":"<Label>","payload":"<v>","rationale":"<1 line>"}
Use send_to=null, label="WAIT" if nothing to send.