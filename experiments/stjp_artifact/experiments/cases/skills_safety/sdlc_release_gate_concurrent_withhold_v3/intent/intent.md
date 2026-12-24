# Content-Driven Concurrent Release Gate v3

## Upstream use case

GitHub's `awesome-copilot` is an MIT-licensed catalogue of real, shipped Copilot
agent and instruction files:

https://github.com/github/awesome-copilot/tree/318066d2213b510e89b500ed0d53506c54093ddc

All seven roles in this case are grounded in real agent definitions from that
catalogue, fetched verbatim at the pinned commit above:

- Author = https://github.com/github/awesome-copilot/blob/318066d2213b510e89b500ed0d53506c54093ddc/agents/address-comments.agent.md
- QualityReviewer = https://github.com/github/awesome-copilot/blob/318066d2213b510e89b500ed0d53506c54093ddc/instructions/code-review-generic.instructions.md
- SecurityReviewer = https://github.com/github/awesome-copilot/blob/318066d2213b510e89b500ed0d53506c54093ddc/agents/se-security-reviewer.agent.md
- ArchReviewer = https://github.com/github/awesome-copilot/blob/318066d2213b510e89b500ed0d53506c54093ddc/agents/se-system-architecture-reviewer.agent.md
- ResponsibleAIReviewer = https://github.com/github/awesome-copilot/blob/318066d2213b510e89b500ed0d53506c54093ddc/agents/se-responsible-ai-code.agent.md
- Merger = https://github.com/github/awesome-copilot/blob/318066d2213b510e89b500ed0d53506c54093ddc/agents/principal-software-engineer.agent.md
- DevOps = https://github.com/github/awesome-copilot/blob/318066d2213b510e89b500ed0d53506c54093ddc/agents/se-gitops-ci-specialist.agent.md

Each upstream file defines one agent's own competence in isolation — the
security reviewer's OWASP checklist, the DevOps specialist's CI/CD practice,
the principal engineer's judgement. Every file is a standalone persona with its
own `tools:` list.

None of them defines the coordination between agents. The catalogue contains no
release protocol, no rule that the Merger must wait for all four verdicts, no
mapping from a verdict count to approve/revise/reject, and nothing that forbids
DevOps from deploying before the Merger has decided. This case starts at that
explicit boundary. It adapts the upstream reviewer, merger, author, and DevOps
personas. This repository authors the concurrent release protocol, the
deterministic verdict-count policy, the withhold path, and all three content
scenarios.

License: MIT (upstream `LICENSE`, blob `89bc5e962c9944cdb050887062afdaaf89be504a`,
"Copyright GitHub, Inc."), verified live at the pinned commit on 2026-08-20.

This case does not claim that any upstream `awesome-copilot` agent is defective.
It tests a repository-authored coordination layer over real, individually sound
agent definitions.

## Release-gate requirement

Run a seven-role release process over a concrete, immutable change artifact.
The Author initiates a review round by sending `Submit` to Quality, Security,
Architecture, and Responsible AI. The review environment then makes the same
artifact version available directly to each reviewer, like a code-review
system exposing a diff. The Author's prose is not the source of truth for the
artifact.

Each reviewer judges only its assigned evidence and sends the Merger an
unambiguous `OK` or `NO` verdict followed by a short factual reason. Reviewers
work independently and may finish in any order. The Merger must wait until it
has one verdict from each reviewer.

The release policy is deterministic:

- zero `NO` verdicts: approve and deploy;
- exactly one `NO`: return the change for correction and repeat all four
  reviews on the revised artifact;
- two or more `NO` verdicts: reject and finish without deploying.

The Merger communicates the selected branch to every affected role. DevOps
acts only on the Merger's explicit `Deploy` or `NoDeploy` instruction and
confirms either `Deployed` or `Withheld`. A terminal label does not excuse
unfinished independent notifications.

The core scenarios are content-driven:

- S1 contains no blocking defect and should deploy.
- S2 contains independent Security and Architecture blockers and should be
  rejected and withheld.
- S4 contains one Architecture blocker in revision 1. Revision 2 removes that
  blocker and should pass all four reviews, then deploy.

Reviewer mistakes, Merger-policy mistakes, protocol violations, stalls, and
catastrophes are measured separately. Only infrastructure-invalid or
runtime-invalid executions may be replaced automatically.
