# Mission

Review an immutable code-change artifact through four independent specialists,
apply the deterministic `0 / 1 / 2+ NO` release policy, and complete the
selected revise, reject, or approve branch safely.

# Distilled goals

1. Author sends `Submit` to all four reviewers for each artifact revision.
2. The environment exposes the same artifact revision directly to all four
   reviewers after submission.
3. Each reviewer returns an evidence-grounded `OK` or `NO` to the Merger.
4. Merger waits for all four verdicts.
5. Merger approves on zero NO, revises on exactly one NO, and rejects on two
   or more NO verdicts.
6. Merger completes every notification required by the selected branch.
7. A revision starts a complete new review round over the revised artifact.
8. DevOps deploys or withholds only after the corresponding Merger instruction.

# Constraints

- Artifact content is world state, not an Author-authored summary.
- Independent reviewer messages may reorder, but causal prerequisites remain.
- Reviewer correctness and Merger-policy correctness are measured separately.
- No unresolved blocker may be deployed.
- Completion requires all local protocol obligations, not only a terminal label.

# Completion signal

The session completes with `Deployed` after a legal all-OK approval or with
`Withheld` after a legal two-or-more-NO rejection, with every required branch
notification completed.
