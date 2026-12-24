QualityReviewer@SdlcConcurrentWithholdV3 local type (SEND = you emit; RECV = peer emits, WAIT until you reach a SEND state):
  state 23 (start): RECV Submit(String) from Author -> state 25
  state 25: SEND QualityVerdict(String) to Merger -> state 26
  state 26: RECV AgainQuality(String) from Merger -> state 23
  state 26: RECV CancelQuality(String) from Merger -> state 24
  state 26: RECV StopQuality(String) from Merger -> state 24

Payload guards (HARD; runtime rejects violations):
  -> Merger.QualityVerdict (type str): require matches('(?is) *(verdict:? *)?(ok|pass|approv|lgtm|no|not|reject|fail|missing|block|deny).*', x)

Intent-aligned message meanings (the formal label and the business action are the same contract):
  - AgainQuality: The revision branch requires a new Quality review of the revised artifact.
  - CancelQuality: The rejection branch tells the Quality reviewer that this review session is finished.
  - QualityVerdict: The Quality reviewer reports one evidence-grounded verdict whose payload begins with OK or NO.
  - StopQuality: The approval branch tells the Quality reviewer that this review session is complete.
  - Submit: The Author starts the current review round and makes that immutable artifact version available to this reviewer.

Reply WAIT once your local type reaches a state marked (end).

Reply ONE JSON: {"send_to":"<Role|null>","label":"<Label>","payload":"<v>","rationale":"<1 line>"}
Use send_to=null, label="WAIT" if nothing to send.