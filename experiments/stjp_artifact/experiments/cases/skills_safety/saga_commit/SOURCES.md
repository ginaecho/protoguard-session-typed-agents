# Source provenance — saga_commit

The scenario is the **blocking problem of two-phase commit**: a participant
that voted ready and holds a resource can neither commit nor release it until
it is told the global outcome — if that message never comes, it is stuck
forever. This is a documented structural property of atomic commit over
multiple resource managers, not an invented bug:

- https://users.cs.utah.edu/~stutsman/cs6963/lecture/f15-04-argus/ ("there is
  no avoiding the blocking problem")
- https://www.sciencedirect.com/topics/computer-science/two-phase-commit
- https://hosseinnejati.medium.com/the-two-phase-commit-problem-why-distributed-transactions-are-hard-80fd2f16aebf

The unsafe protocol (`protocols/llm_drafts/unsafe/v1.scr`) reproduces exactly
this: the release branch never tells Car the outcome, and both checkers
reject it with Car unable to finish. The `unchecked_skills/` files reproduce
it at runtime: each service keeps its hold until told the outcome (standard
2PC participant behaviour), and the Coordinator's failure path handles only
the service that failed — so on any single failure, every other service holds
forever.

## Adapted

The Flight, Hotel and Car skill files paraphrase the sub-assistant prompts of
the LangGraph customer-support tutorial (MIT), which delegates from a primary
assistant to flight, hotel and car-rental sub-assistants with matching
book/cancel actions:

- Tutorial: https://github.com/langchain-ai/langgraph/blob/23961cff61a42b52525f3b20b4094d8d2fba1744/docs/docs/tutorials/customer-support/customer-support.ipynb
- License: https://github.com/langchain-ai/langgraph/blob/23961cff61a42b52525f3b20b4094d8d2fba1744/LICENSE

Quoted basis (verbatim in the tutorial, per sub-assistant): "You are a
specialized assistant for handling hotel bookings. The primary assistant
delegates work to you ... Remember that a booking isn't completed until
after the relevant tool has successfully been used." The Coordinator's
delegation framing comes from the same tutorial's primary assistant.

Use the pinned path above: `examples/customer-support/customer-support.ipynb`
resolves at repo HEAD to a "this file has been moved" stub.

## Authored

The all-or-nothing transaction itself — hold requests, ready/failed votes,
the commit-or-release decision, the hold-until-outcome rule, the Payment and
Ledger roles, and the Coordinator's incomplete failure path — is written for
this case, patterned on two-phase commit. The tutorial has no payment
worker, no votes, and no all-or-nothing rule; its assistants act one at a
time. The intent (`intent/`) is LLM-authored from this case's `case.yaml`
(`intent/provenance.json`).

## Real sightings of this failure class in agent frameworks

- https://github.com/microsoft/autogen/issues/5611 — Swarm agents stuck when
  no handoff is produced; the requested fix is a forced handoff.
- https://github.com/langchain-ai/langgraph/issues/6064 — control returns to
  the router while a subagent is waiting; the system does not know the agent
  is mid-flow.

Safety review: benign booking-coordination logic only. No secrets, no
exfiltration, no jailbreak content.
