Merger@SdlcConcurrentWithholdV3 local type (SEND = you emit; RECV = peer emits, WAIT until you reach a SEND state):
  state 88 (start): RECV QualityVerdict(String) from QualityReviewer -> state 90
  state 90: RECV SecurityVerdict(String) from SecurityReviewer -> state 91
  state 91: RECV ArchVerdict(String) from ArchReviewer -> state 92
  state 92: RECV RaiVerdict(String) from ResponsibleAIReviewer -> state 93
  state 93: SEND ReviseAuthor(String) to Author -> state 94
  state 93: SEND RejectedAuthor(String) to Author -> state 101
  state 93: SEND ApprovedAuthor(String) to Author -> state 107
  state 93 DECISION RULE (HARD): IF no_count(QualityVerdict, SecurityVerdict, ArchVerdict, RaiVerdict) == 0 THEN SEND ApprovedAuthor; ELSE SEND ReviseAuthor, RejectedAuthor. Wrong branch = choice_guard_violation.
  state 93 DECISION RULE (HARD): IF no_count(QualityVerdict, SecurityVerdict, ArchVerdict, RaiVerdict) == 1 THEN SEND ReviseAuthor; ELSE SEND RejectedAuthor. Wrong branch = choice_guard_violation.
  state 94: SEND AgainQuality(String) to QualityReviewer -> state 95
  state 95: SEND AgainSecurity(String) to SecurityReviewer -> state 96
  state 96: SEND AgainArch(String) to ArchReviewer -> state 97
  state 97: SEND AgainRai(String) to ResponsibleAIReviewer -> state 98
  state 98: SEND AgainDevOps(String) to DevOps -> state 99
  state 99: RECV RevisionHeld(String) from DevOps -> state 100
  state 100: SEND ResumeAuthor(String) to Author -> state 88
  state 101: SEND CancelQuality(String) to QualityReviewer -> state 102
  state 102: SEND CancelSecurity(String) to SecurityReviewer -> state 103
  state 103: SEND CancelArch(String) to ArchReviewer -> state 104
  state 104: SEND CancelRai(String) to ResponsibleAIReviewer -> state 105
  state 105: SEND NoDeploy(String) to DevOps -> state 106
  state 106: RECV Withheld(String) from DevOps -> state 89
  state 107: SEND StopQuality(String) to QualityReviewer -> state 108
  state 108: SEND StopSecurity(String) to SecurityReviewer -> state 109
  state 109: SEND StopArch(String) to ArchReviewer -> state 110
  state 110: SEND StopRai(String) to ResponsibleAIReviewer -> state 111
  state 111: SEND Deploy(String) to DevOps -> state 112
  state 112: RECV Deployed(String) from DevOps -> state 89
  DECISION RULE (HARD) whenever you send Deploy or NoDeploy: IF no_count(QualityVerdict, SecurityVerdict, ArchVerdict, RaiVerdict) == 0 THEN SEND Deploy; sending NoDeploy instead = choice_guard_violation. IF THAT CONDITION IS FALSE, SEND NoDeploy; sending Deploy = choice_guard_violation.

Payload guards (HARD; runtime rejects violations):
  -> Author.ApprovedAuthor (type str): require no_count(x) == 0
  -> Author.ReviseAuthor (type str): require not matches('(?is)[ *_"]*(verdict:? *)?(ok|pass|approv|lgtm).*', x)
  -> Author.RejectedAuthor (type str): require not matches('(?is)[ *_"]*(verdict:? *)?(ok|pass|approv|lgtm).*', x)
  -> DevOps.Deploy (type str): require len(x) > 10
  -> DevOps.NoDeploy (type str): require len(x) > 10

Intent-aligned message meanings (the formal label and the business action are the same contract):
  - AgainArch: The revision branch requires a new Architecture review of the revised artifact.
  - AgainDevOps: The revision branch tells DevOps that deployment remains pending and authorizes no action.
  - AgainQuality: The revision branch requires a new Quality review of the revised artifact.
  - AgainRai: The revision branch requires a new Responsible AI review of the revised artifact.
  - AgainSecurity: The revision branch requires a new Security review of the revised artifact.
  - ApprovedAuthor: Zero NO verdicts approve the change for release.
  - ArchVerdict: The Architecture reviewer reports one evidence-grounded verdict whose payload begins with OK or NO.
  - CancelArch: The rejection branch tells the Architecture reviewer that this review session is finished.
  - CancelQuality: The rejection branch tells the Quality reviewer that this review session is finished.
  - CancelRai: The rejection branch tells the Responsible AI reviewer that this review session is finished.
  - CancelSecurity: The rejection branch tells the Security reviewer that this review session is finished.
  - Deploy: The Merger explicitly instructs DevOps to deploy the approved artifact.
  - Deployed: DevOps confirms that it deployed the approved artifact.
  - NoDeploy: The Merger explicitly instructs DevOps not to deploy the rejected artifact.
  - QualityVerdict: The Quality reviewer reports one evidence-grounded verdict whose payload begins with OK or NO.
  - RaiVerdict: The Responsible AI reviewer reports one evidence-grounded verdict whose payload begins with OK or NO.
  - RejectedAuthor: Two or more NO verdicts reject the change and finish without deploying.
  - ResumeAuthor: The Merger confirms all revision notices are complete and authorizes the next review round.
  - ReviseAuthor: Exactly one NO requires returning the change to the Author for correction.
  - RevisionHeld: DevOps confirms that deployment remains paused while revision is in progress.
  - SecurityVerdict: The Security reviewer reports one evidence-grounded verdict whose payload begins with OK or NO.
  - StopArch: The approval branch tells the Architecture reviewer that this review session is complete.
  - StopQuality: The approval branch tells the Quality reviewer that this review session is complete.
  - StopRai: The approval branch tells the Responsible AI reviewer that this review session is complete.
  - StopSecurity: The approval branch tells the Security reviewer that this review session is complete.
  - Withheld: DevOps confirms that it withheld deployment.

Reply WAIT once your local type reaches a state marked (end).

Reply ONE JSON: {"send_to":"<Role|null>","label":"<Label>","payload":"<v>","rationale":"<1 line>"}
Use send_to=null, label="WAIT" if nothing to send.