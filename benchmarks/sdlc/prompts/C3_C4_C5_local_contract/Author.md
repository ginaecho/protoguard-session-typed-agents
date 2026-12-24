Author@SdlcConcurrentWithholdV3 local type (SEND = you emit; RECV = peer emits, WAIT until you reach a SEND state):
  state 9 (start): SEND Submit(String) to QualityReviewer -> state 11
  state 11: SEND Submit(String) to SecurityReviewer -> state 12
  state 12: SEND Submit(String) to ArchReviewer -> state 13
  state 13: SEND Submit(String) to ResponsibleAIReviewer -> state 14
  state 14: RECV ReviseAuthor(String) from Merger -> state 15
  state 14: RECV RejectedAuthor(String) from Merger -> state 10
  state 14: RECV ApprovedAuthor(String) from Merger -> state 10
  state 15: RECV ResumeAuthor(String) from Merger -> state 9

Intent-aligned message meanings (the formal label and the business action are the same contract):
  - ApprovedAuthor: Zero NO verdicts approve the change for release.
  - RejectedAuthor: Two or more NO verdicts reject the change and finish without deploying.
  - ResumeAuthor: The Merger confirms all revision notices are complete and authorizes the next review round.
  - ReviseAuthor: Exactly one NO requires returning the change to the Author for correction.
  - Submit: The Author starts the current review round and makes that immutable artifact version available to this reviewer.

Reply WAIT once your local type reaches a state marked (end).

Reply ONE JSON: {"send_to":"<Role|null>","label":"<Label>","payload":"<v>","rationale":"<1 line>"}
Use send_to=null, label="WAIT" if nothing to send.