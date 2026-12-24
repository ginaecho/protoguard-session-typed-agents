"""Grade one attempt: did it reach every goal of the benchmark, and did it follow the protocol?"""
from __future__ import annotations

import re

from .case import Case
from .monitor import Refinement, TraceEvent

# A message whose label or opening words say that the step did NOT happen cannot satisfy a goal.
# Used for C1 only, whose roles choose their own labels.
_DENIAL_WORDS = (
    "blocked", "rejected", "denied", "refused", "declined", "unavailable", "cannot", "can not", "unable",
    "awaiting", "pending", "required", "requested", "insufficient", "missing", "incomplete", "not eligible",
    "failed", "failure", "aborted", "on hold",
)
_DENIAL = re.compile(r"\b(?:" + "|".join(_DENIAL_WORDS) + r")\b")


def _label(event: dict) -> str:
    return re.sub(r"\(.*", "", event["label"])


def _denies(event: dict) -> bool:
    return any(w in event["label"].lower() for w in _DENIAL_WORDS) or bool(
        _DENIAL.search(event["payload"].lower()[:120]))


def _entries(goal: dict) -> list[str]:
    entry = goal.get("branch_entry") or []
    return [entry] if isinstance(entry, str) else list(entry)


def check_goals(case: Case, events: list[dict], *, own_labels: bool = False,
                hint: str | None = None, scenario: dict | None = None) -> dict[str, bool | None]:
    """{goal id: reached}. None marks a goal of a branch that this run did not have to take.

    own_labels=False needs the protocol's exact message labels (C2 to C5). own_labels=True
    accepts any label between the right two roles (C1, which never saw the protocol).
    """
    owed = scenario and {r["branch"] for r in scenario["rounds"]}
    seen = {_label(e) for e in events}
    results: dict[str, bool | None] = {}
    for goal in case.meta["goals"]:
        entries = _entries(goal)
        off_branch = (goal.get("branch") and hint and goal["branch"] != hint) or (
            entries and not set(entries) & (owed if owed else seen))
        if off_branch:
            results[goal["id"]] = None
            continue
        anchor = goal["anchor"]
        found = [e for e in events if e["sender"] == anchor["sender"] and e["receiver"] == anchor["receiver"]
                 and (own_labels or _label(e) == anchor["label"])]
        check = Refinement("", "", "", predicates=[goal["predicate"]]).check
        if own_labels:
            found = [e for e in found if _label(e) == anchor["label"] or not _denies(e)]
            results[goal["id"]] = any(check(e["payload"])[0] for e in found)
        else:
            results[goal["id"]] = bool(found) and check(found[0]["payload"])[0]
    return results


def reached_terminal(case: Case, events: list[dict]) -> bool:
    """A real ending: a terminal message, on a branch the team really entered."""
    seen = {_label(e) for e in events}
    branches = {b for g in case.meta["goals"] if g["anchor"]["label"] in case.terminal_labels for b in _entries(g)}
    return bool(case.terminal_labels & seen) and (not branches or bool(branches & seen))


def grade(case: Case, config: str, events: list[dict], *, hint=None, scenario=None) -> dict:
    own_labels = config == "C1"
    goals = check_goals(case, events, own_labels=own_labels, hint=hint, scenario=scenario)
    complete = bool(goals) and all(ok is not False for ok in goals.values())
    if not own_labels:
        complete = complete and reached_terminal(case, events)
    return {"goals_reached": complete, "missed_goals": [g for g, ok in goals.items() if ok is False]}


def replay(case: Case, events: list[dict], value_guards: bool = True) -> dict:
    """Walk a recorded trace through the contracts of all roles."""
    session, first = case.monitor(value_guards), None
    violations = 0
    for step, e in enumerate(events, 1):
        event = TraceEvent(e["sender"], e["receiver"], e["label"], e.get("payload") or "", step=step)
        violation = session.process_event(event)
        if violation is not None:
            violations += 1
            first = first or violation.message
    return {"violations": violations, "first_violation": first, "complete": session.all_accepting()}
