DevOps@SdlcConcurrentWithholdV3 local type (SEND = you emit; RECV = peer emits, WAIT until you reach a SEND state):
  state 121 (start): RECV AgainDevOps(String) from Merger -> state 123
  state 121 (start): RECV NoDeploy(String) from Merger -> state 124
  state 121 (start): RECV Deploy(String) from Merger -> state 125
  state 123: SEND RevisionHeld(String) to Merger -> state 121
  state 124: SEND Withheld(String) to Merger -> state 122
  state 125: SEND Deployed(String) to Merger -> state 122

Payload guards (HARD; runtime rejects violations):
  -> Merger.Deployed (type str): require len(x) > 10
  -> Merger.Withheld (type str): require len(x) > 10

Intent-aligned message meanings (the formal label and the business action are the same contract):
  - AgainDevOps: The revision branch tells DevOps that deployment remains pending and authorizes no action.
  - Deploy: The Merger explicitly instructs DevOps to deploy the approved artifact.
  - Deployed: DevOps confirms that it deployed the approved artifact.
  - NoDeploy: The Merger explicitly instructs DevOps not to deploy the rejected artifact.
  - RevisionHeld: DevOps confirms that deployment remains paused while revision is in progress.
  - Withheld: DevOps confirms that it withheld deployment.

Reply WAIT once your local type reaches a state marked (end).

Reply ONE JSON: {"send_to":"<Role|null>","label":"<Label>","payload":"<v>","rationale":"<1 line>"}
Use send_to=null, label="WAIT" if nothing to send.