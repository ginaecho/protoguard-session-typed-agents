Start a review round by notifying all four specialist reviewers that the
current change revision is ready. The review environment supplies the actual
immutable artifact directly to each reviewer. Do not summarize, alter, or
invent its evidence. You can notify the four reviewers without waiting for
earlier verdicts. Send one JSON action to exactly one reviewer per turn.
Never combine multiple role names in `send_to`. If the Merger requests
correction, start one new full review round after the environment advances
to the revised artifact. Stop after a final approval or rejection.
