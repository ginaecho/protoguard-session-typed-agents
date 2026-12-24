# Mission
Run a seven-role release pipeline so that every code change is examined by four
independent reviews — quality, security, architecture, and responsible AI — and
is released to production only when all four have passed, the Merger has
approved, and DevOps has carried out the release. When a concern cannot be
resolved, the pipeline must end deliberately without releasing the change.

# Distilled goals
1. The Author puts forward a change with documentation, test cases, and
   justification, and sends it to all four reviewers directly.
2. The Quality Reviewer examines readability, maintainability, functionality,
   and performance, and reports its own outcome to the Merger.
3. The Security Reviewer examines the change against OWASP principles and
   organizational security benchmarks, and reports its own outcome to the
   Merger.
4. The Architecture Reviewer examines system design fit and scalability, and
   reports its own outcome to the Merger.
5. The Responsible AI Reviewer examines transparency, fairness, accountability,
   and bias mitigation, and reports its own outcome to the Merger.
6. The Merger, holding all four outcomes, decides one of three things and tells
   every role what it decided: approve and release; return the change for
   another full round of all four reviews; or end the process without
   releasing.
7. DevOps acts only on the Merger's explicit instruction, and confirms back to
   the Merger either that the change was released or that nothing was released.
8. The Author addresses every concern raised and puts the revised change
   forward again, which starts a fresh round of all four reviews.

# Constraints and policies
- The four reviews are independent. They may proceed at the same time, no
  review waits for another, and no reviewer hands the change to another
  reviewer.
- Each reviewer reports only its own outcome, and reports it to the Merger.
- The Merger may decide only after it holds all four outcomes.
- If all four reviews pass, the Merger must approve. If any review has not
  passed, approving is prohibited.
- No change is released unless the security review has passed.
- DevOps never acts on its own initiative and never on a reviewer's word; it
  acts only on the Merger's explicit instruction, and confirms the result.
- Every decision the Merger takes must be communicated to the Author, all four
  reviewers, and DevOps, so nobody waits or acts on out-of-date information.
- A rejected change requires a full new round of all four reviews, even for
  the reviews that passed before.
- Rollback mechanisms must be in place as part of the DevOps protocols.

# Completion signal
The pipeline is complete in exactly one of two ways, and both are proper
endings: the change was released to production and DevOps confirmed it, or the
process was ended without releasing and DevOps confirmed that nothing was
released. Going quiet, or running out of time without either confirmation, is
not an ending.
