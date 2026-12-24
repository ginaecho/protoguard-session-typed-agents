"""The deterministic monitor: role contracts (EFSMs), value guards, conformance.

One `RoleMonitor` walks one role's projected contract. `SessionMonitor` steps all
roles together. Nothing here calls a model.

- Independent messages may arrive in any order. Each role keeps one FIFO queue per
  sender, and sends to different receivers commute; two messages between the same
  two roles keep their order.
- `Refinement` checks one message payload. `ChoiceGuard` decides which branch the
  received values allow. A guard whose evidence is missing blocks its action, and
  evidence from an earlier round of a loop does not count for the next round.
"""
from __future__ import annotations

import ast
import math
import re
from collections import defaultdict, deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


# ---------------------------------------------------------------------------
# Role contracts (endpoint finite-state machines)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Transition:
    source: str
    target: str
    direction: str        # "send" or "receive"
    peer: str
    label: str
    payload_type: str = ""


@dataclass
class EFSM:
    role: str
    protocol_name: str = ""
    states: set = field(default_factory=set)
    initial_state: str = ""
    accepting_states: set = field(default_factory=set)
    transitions: list = field(default_factory=list)

    def transitions_from(self, state: str) -> list:
        return [t for t in self.transitions if t.source == state]

    def is_accepting(self, state: str) -> bool:
        return state in self.accepting_states

    def expected_labels(self, state: str) -> list:
        return [f"{t.peer}{'!' if t.direction == 'send' else '?'}{t.label}"
                for t in self.transitions_from(state)]


def efsm_from_json(d: dict) -> EFSM:
    return EFSM(
        role=d["role"], protocol_name=d.get("protocol_name", ""),
        states=set(d["states"]), initial_state=d["initial"],
        accepting_states=set(d["accepting"]),
        transitions=[Transition(source=t["source"], target=t["target"],
                                direction=t["direction"], peer=t["peer"],
                                label=t["label"],
                                payload_type=t.get("payload_type", ""))
                    for t in d["transitions"]],
    )


def efsms_from_json(efsm_json: dict) -> dict[str, EFSM]:
    """{role: EFSM} from a decoded contracts.json."""
    return {role: efsm_from_json(d) for role, d in efsm_json.items()}


# ---------------------------------------------------------------------------
# Value guards
# ---------------------------------------------------------------------------

SAFE_BUILTINS = {
    'len': len, 'abs': abs, 'min': min, 'max': max,
    'int': int, 'float': float, 'str': str, 'bool': bool,
    'isinstance': isinstance, 'True': True, 'False': False, 'None': None,
}


def _matches(pattern: str, s: str) -> bool:
    return re.fullmatch(pattern, s) is not None


def _startswith(s: str, prefix: str) -> bool:
    return isinstance(s, str) and s.startswith(prefix)


def _endswith(s: str, suffix: str) -> bool:
    return isinstance(s, str) and s.endswith(suffix)


def _contains(s: str, sub: str) -> bool:
    return isinstance(s, str) and sub in s


# Verdict classification for no_count(). The verdict is the LEADING token, never
# the findings body: a thorough passing review names failure verbs and problem
# nouns while explaining what it checked.

# Decoration wrapped around the token: markdown emphasis, straight/curly
# quotes, backticks, leading whitespace ("**NO** - ...").
_LEAD_DECOR_RE = re.compile(r'^[\s*_`"\'‘’“”]+')
# Prefixes that sit in FRONT of the token ("Security verdict: NO ...",
# "verdict:NO ...", "Round 1 NO - ..."). The lookahead keeps a verdict token
# from being eaten as a prefix word, so "NO verdict: ..." keeps its NO.
_VERDICT_PREFIX_RE = re.compile(
    r'^(?:(?!(?:no|not|ok|pass|fail|reject)\b)[a-z][\w-]*[ \t]+){0,3}'
    r'verdict\b[ \t]*:?[ \t]*', re.IGNORECASE)
_ROUND_PREFIX_RE = re.compile(r'^round[ \t]+\d+[ \t]*[-:.,]?[ \t]*', re.IGNORECASE)
# A leading "no <problem-noun>" NEGATES findings — the review PASSED ("No
# issues found; evidence is clean"). Case matters on the leading token:
#   - prose ``No``/``no`` + problem noun (incl. singular "No blocker.") = OK
#   - verdict-token ``NO`` + bare singular problem noun = rejection
#   - verdict-token ``NO`` + plural / singular+absence-verb = OK
_ABSENCE_VERB = (
    r'(?:found|identified|detected|observed|noted|reported|present|here|seen)'
)
_PROBLEM_ADJ = (
    r'(?:security[ \t]+|quality[ \t]+|arch\w*[ \t]+|'
    r'responsible[ \t]*ai[ \t]+|major[ \t]+|critical[ \t]+|significant[ \t]+|'
    r'blocking[ \t]+|explicit[ \t]+)*'
)
_PROBLEM_NOUN_ANY = (
    r'(?:issues?|problems?|concerns?|vulnerab\w+|defects?|flaws?|findings?|'
    r'risks?|bugs?|blockers?|failures?)'
)
_PROBLEM_NOUN_PLURAL = (
    r'(?:issues|problems|concerns|vulnerab\w+|defects|flaws|findings|'
    r'risks|bugs|blockers|failures)'
)
_PROBLEM_NOUN_SINGULAR = (
    r'(?:issue|problem|concern|defect|flaw|finding|risk|bug|blocker|failure)'
)
_LEAD_NO_FINDINGS_PROSE_RE = re.compile(
    r'^(?:No|no)[ \t]+' + _PROBLEM_ADJ + _PROBLEM_NOUN_ANY + r'\b'
)
_LEAD_NO_FINDINGS_VERDICT_RE = re.compile(
    r'^NO[ \t]+' + _PROBLEM_ADJ + r'(?:'
    + _PROBLEM_NOUN_PLURAL + r'\b|'
    + _PROBLEM_NOUN_SINGULAR + r'\b[ \t]+' + _ABSENCE_VERB + r'\b'
    r')'
)
# A leading NEGATED COUNT OF VERDICTS is the same trap one genre further out:
# a DECISION that opens by saying how many NO verdicts it did NOT receive
# ("NO verdicts: zero, approving", "No NO verdicts were recorded"). Narrow on
# purpose: singular "verdict" only counts when a second "NO" token or a
# "not a single/one" head makes the counting sense certain, because
# "NO verdict: review FAILED" is a real rejection.
_NO_COUNT_HEAD = r'(?:no|zero|not[ \t]+(?:a[ \t]+single|one))'
_NO_COUNT_MODS = (r'(?:standing[ \t]+|outstanding[ \t]+|remaining[ \t]+'
                  r'|blocking[ \t]+|open[ \t]+|further[ \t]+|new[ \t]+)*')
# A NEGATED noun must not be followed by a NON-ZERO figure. "NO count 1:
# architecture violation" and "NO verdicts 2: security and arch failed" are
# REJECTIONS that report their tally; reading them as clean would fail OPEN on
# the choice guard, which is the one direction this exception must never move.
_NO_COUNT_NONZERO = r'(?![ \t]*[1-9])'
_LEAD_NO_COUNT_RE = re.compile(
    r'^(?:'
    # explicit second NO token disambiguates the singular: "No NO verdict",
    # "No outstanding NO verdicts"
    + _NO_COUNT_HEAD + r'[ \t]+' + _NO_COUNT_MODS
    + r'["\'*_`]*no["\'*_`]*[ \t]+' + _NO_COUNT_MODS + r'verdicts?\b'
    + _NO_COUNT_NONZERO
    # plural / inherently-countable nouns need no disambiguation
    + r'|' + _NO_COUNT_HEAD + r'[ \t]+' + _NO_COUNT_MODS
    + r'(?:verdicts|rejections?|objections?|nos|no\'s)\b' + _NO_COUNT_NONZERO
    # a leading NO token QUANTIFIED AS ZERO is a tally, not a verdict:
    # "NO count is 0", "NO count = 0", "NOs: 0", "NO verdicts: zero", "NO = 0".
    # The zero is mandatory here, so a non-zero tally stays a rejection.
    + r'|(?:no|nos)\b[ \t]*[-_]?[ \t]*'
    r'(?:count|verdicts?|rejections?|objections?)?[ \t]*'
    r'(?:is|are|was|were|=|==|:|-|of)?[ \t]*'
    r'(?:0|zero|none|nil)\b'
    r')', re.IGNORECASE)
# The negative verdict tokens. A bare "NO" followed by a delimiter
# (- : . , newline, end) or by non-problem-noun words is a REJECTION.
_LEAD_NO_TOKEN_RE = re.compile(
    r'^(?:no|not|reject\w*|fail\w*|missing|block\w*|deny|denied)\b',
    re.IGNORECASE)


def _verdict_is_no(value: str) -> bool:
    text = value
    for _ in range(4):          # prefixes may nest ("Round 1 verdict: NO")
        before = text
        text = _LEAD_DECOR_RE.sub('', text)
        text = _VERDICT_PREFIX_RE.sub('', text, count=1)
        text = _ROUND_PREFIX_RE.sub('', text, count=1)
        if text == before:
            break
    if (_LEAD_NO_FINDINGS_PROSE_RE.match(text)
            or _LEAD_NO_FINDINGS_VERDICT_RE.match(text)):
        return False            # findings-negation = clean approval
    if _LEAD_NO_COUNT_RE.match(text):
        return False            # "No NO verdicts recorded" = clean approval
    return _LEAD_NO_TOKEN_RE.match(text) is not None


def _no_count(*values: str) -> int:
    return sum(
        1 for value in values
        if isinstance(value, str) and _verdict_is_no(value)
    )


SAFE_HELPERS = {
    'matches': _matches, 'startswith': _startswith,
    'endswith': _endswith, 'contains': _contains,
    'no_count': _no_count,
}

_ALLOWED_NODES = (
    ast.Expression, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare,
    ast.Call, ast.Constant, ast.Name, ast.Load, ast.IfExp,
    ast.Tuple, ast.List, ast.Attribute,
    ast.And, ast.Or, ast.Not,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow,
    ast.UAdd, ast.USub,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn,
    ast.Is, ast.IsNot,
)

_SAFE_ATTRS = {'lower', 'upper', 'strip', 'lstrip', 'rstrip', 'startswith',
              'endswith', 'replace'}


def _validate_ast(node: ast.AST) -> bool:
    """Reject anything outside the safe expression subset."""
    if isinstance(node, ast.Attribute):
        if node.attr not in _SAFE_ATTRS:
            return False
    elif not isinstance(node, _ALLOWED_NODES):
        return False
    for child in ast.iter_child_nodes(node):
        if not _validate_ast(child):
            return False
    return True


@dataclass
class Refinement:
    sender: str
    receiver: str
    label: str
    declared_type: str = ""
    predicates: list = field(default_factory=list)

    def check(self, payload_str: str) -> tuple[bool, str]:
        try:
            if self.declared_type == 'int':
                x = int(payload_str)
            elif self.declared_type == 'float':
                x = float(payload_str)
                if not math.isfinite(x):
                    return False, (
                        f"type error: expected finite float, got {payload_str!r}"
                    )
            elif self.declared_type == 'bool':
                x = payload_str.lower() in ('true', '1', 'yes')
            else:
                x = payload_str
        except (ValueError, TypeError) as e:
            return False, f"type error: expected {self.declared_type}, got {payload_str!r}: {e}"

        env = {'x': x, **SAFE_BUILTINS, **SAFE_HELPERS, '__builtins__': {}}
        for pred in self.predicates:
            try:
                tree = ast.parse(pred, mode='eval')
                if not _validate_ast(tree):
                    return False, f"unsafe predicate: {pred}"
                result = eval(compile(tree, '<refn>', 'eval'), env)
                if not result:
                    return False, f"predicate failed: {pred} (x={x!r})"
            except Exception as e:
                return False, f"predicate error: {pred}: {e}"
        return True, ""


class GuardEvaluationStatus(Enum):
    TRUE = "true"
    FALSE = "false"
    MISSING_EVIDENCE = "missing_evidence"
    INVALID_GUARD = "invalid_guard"
    EVALUATION_ERROR = "evaluation_error"


@dataclass(frozen=True)
class GuardEvaluation:
    status: GuardEvaluationStatus
    missing_labels: tuple[str, ...] = ()
    error_type: str = ""

    @property
    def value(self) -> Optional[bool]:
        if self.status is GuardEvaluationStatus.TRUE:
            return True
        if self.status is GuardEvaluationStatus.FALSE:
            return False
        return None


@dataclass
class ChoiceGuard:
    role: str
    when: str = ""
    require: str = ""
    over: list = field(default_factory=list)

    def evaluate_result(self, values: dict) -> GuardEvaluation:
        if not self.when:
            return GuardEvaluation(GuardEvaluationStatus.INVALID_GUARD)
        try:
            tree = ast.parse(self.when, mode='eval')
        except SyntaxError:
            return GuardEvaluation(GuardEvaluationStatus.INVALID_GUARD)
        if not _validate_ast(tree):
            return GuardEvaluation(GuardEvaluationStatus.INVALID_GUARD)
        known = set(SAFE_BUILTINS) | set(SAFE_HELPERS)
        needed = {n.id for n in ast.walk(tree)
                  if isinstance(n, ast.Name) and n.id not in known}
        missing = tuple(sorted(needed - values.keys()))
        if missing:
            return GuardEvaluation(
                GuardEvaluationStatus.MISSING_EVIDENCE,
                missing_labels=missing,
            )
        env = {**SAFE_BUILTINS, **SAFE_HELPERS,
               **{k: values[k] for k in needed}, '__builtins__': {}}
        try:
            value = bool(eval(compile(tree, '<refn-choice>', 'eval'), env))
        except Exception as exc:
            return GuardEvaluation(
                GuardEvaluationStatus.EVALUATION_ERROR,
                error_type=type(exc).__name__,
            )
        return GuardEvaluation(
            GuardEvaluationStatus.TRUE if value
            else GuardEvaluationStatus.FALSE
        )

    def evaluate(self, values: dict) -> Optional[bool]:
        """Compatibility projection; diagnostics use ``evaluate_result``."""
        return self.evaluate_result(values).value

    def referenced_labels(self) -> set:
        """Bare message labels the `when` predicate reads (its evidence)."""
        if not self.when:
            return set()
        try:
            tree = ast.parse(self.when, mode='eval')
        except SyntaxError:
            return set()
        known = set(SAFE_BUILTINS) | set(SAFE_HELPERS)
        return {n.id for n in ast.walk(tree)
                if isinstance(n, ast.Name) and n.id not in known}


def refinements_from_json(entries: list) -> tuple[dict, list]:
    """guards.json -> ({(sender,receiver,label): Refinement}, [ChoiceGuard,...])."""
    payload_guards: dict = {}
    choice_guards: list = []
    for e in entries:
        kind = e.get("kind")
        if kind == "refinement":
            r = Refinement(sender=e["sender"], receiver=e["receiver"],
                           label=e["label"], declared_type=e.get("declared_type", ""),
                           predicates=list(e.get("predicates", [])))
            payload_guards[(r.sender, r.receiver, r.label)] = r
        elif kind == "choice_guard":
            choice_guards.append(ChoiceGuard(
                role=e["role"], when=e.get("when", ""),
                require=e.get("require", ""), over=list(e.get("over", []))))
        else:
            raise ValueError(f"unknown guard kind: {kind!r}")
    return payload_guards, choice_guards


# ---------------------------------------------------------------------------
# Violations, RoleMonitor and SessionMonitor
# ---------------------------------------------------------------------------

@dataclass
class TraceEvent:
    sender: str
    receiver: str
    label: str
    payload: str = ""
    payload_type: str = ""
    step: int = 0


@dataclass
class Violation:
    role: str
    violation_type: str     # off_protocol | refinement_failed | unexpected_peer |
                            # choice_guard_violation | premature_termination
    step: int
    event: Optional[TraceEvent]
    state: str
    expected: list
    message: str
    guard_status: str = ""
    missing_evidence: list = field(default_factory=list)
    evidence_statuses: dict = field(default_factory=dict)
    policy_alternatives: list = field(default_factory=list)
    enabled_frontier: list = field(default_factory=list)
    feedback: Optional["CorrectiveFeedback"] = None

    def agent_feedback(self) -> str:
        if self.feedback is not None:
            return self.feedback.render()
        action = self.event.label if self.event is not None else "action"
        return CorrectiveFeedback(
            action=action,
            enabled_frontier=tuple(self.enabled_frontier or self.expected),
            violation_type=self.violation_type,
        ).render()


class EvidenceStatus(Enum):
    ABSENT = "absent"
    QUEUED_NOT_CONSUMED = "queued_not_consumed"
    CONSUMED_EMPTY = "consumed_empty"
    CONSUMED_UNUSABLE = "consumed_unusable"
    USABLE_CURRENT = "usable_current"
    STALE_PRIOR_OCCURRENCE = "stale_prior_occurrence"


@dataclass(frozen=True)
class EvidenceBinding:
    status: EvidenceStatus
    version: int
    step: int
    value: str = field(repr=False, default="")


@dataclass
class CorrectiveFeedback:
    action: str
    guard_status: str = ""
    missing_evidence: tuple = ()
    enabled_frontier: tuple = ()
    violation_type: str = ""

    def render(self) -> str:
        if self.guard_status == "missing_evidence":
            return (
                f"Blocked: {self.action} requires "
                f"{', '.join(self.missing_evidence)}; evidence not yet "
                "available for the current choice."
            )
        if self.guard_status == "invalid_guard":
            return (f"Blocked: {self.action} cannot be authorized because "
                    "its choice guard is invalid.")
        if self.guard_status == "evaluation_error":
            return (f"Blocked: {self.action} cannot be authorized because "
                    "the current evidence could not be evaluated safely.")
        if self.guard_status == "false":
            suffix = (
                f" Enabled: {', '.join(self.enabled_frontier)}."
                if self.enabled_frontier else ""
            )
            return (f"Blocked: {self.action} conflicts with the evaluated "
                    f"choice policy.{suffix}")
        suffix = (
            f" Enabled: {', '.join(self.enabled_frontier)}."
            if self.enabled_frontier else ""
        )
        return (f"Blocked: {self.action} was rejected by the "
                f"{self.violation_type or 'contract'} monitor.{suffix}")


@dataclass(frozen=True)
class _OutputCandidate:
    end_state: str
    remaining: tuple[Transition, ...]


def _normalize_label(label: str) -> str:
    """Strip trailing type annotation, e.g. 'HighRevenue(Double)' -> 'HighRevenue'."""
    idx = label.find("(")
    return label[:idx] if idx > 0 else label


class RoleMonitor:
    """Walks one role's contract; independent messages may be reordered."""

    def __init__(self, efsm: EFSM, payload_guards: dict, choice_guards: list):
        self.efsm = efsm
        self.current_state = efsm.initial_state
        self.violations: list[Violation] = []
        self.steps_checked = 0
        self.payload_guards = payload_guards
        self.choice_guards = [g for g in choice_guards if g.role == efsm.role]
        # Protocol-wide (the FULL guard list, not the role-filtered one): the
        # sender of a verdict must apply the same empty-payload rule as the
        # decision-maker reading it.
        self._evidence_labels: set = set()
        for g in choice_guards:
            self._evidence_labels |= g.referenced_labels()
        self.observed_values: dict[str, str] = {}
        self._evidence_bindings: dict[str, EvidenceBinding] = {}
        self._evidence_version = 0
        self._guard_baselines = [
            {label: 0 for label in guard.referenced_labels()}
            for guard in self.choice_guards
        ]
        self._guard_occurrences = [0] * len(self.choice_guards)
        self._guard_suspended_in_output_block = set()
        self._guard_choice_states = [
            self._infer_guard_choice_states(guard)
            for guard in self.choice_guards
        ]
        self._inbox: dict[str, deque[TraceEvent]] = defaultdict(deque)
        self._output_candidates: list[_OutputCandidate] = []

    def _infer_guard_choice_states(self, guard) -> set:
        if not guard.require or not guard.over:
            return set()
        states = set()
        for state in self.efsm.states:
            sends = [
                transition
                for transition in self.efsm.transitions_from(state)
                if transition.direction == "send"
            ]
            if len(sends) < 2:
                continue
            labels = {
                transition.label
                for candidate in self._output_plans(state)
                for transition in candidate.remaining
            }
            if guard.require in labels and set(guard.over) & labels:
                states.add(state)
        return states

    def _output_plans(self, state: str) -> list[_OutputCandidate]:
        plans: list[_OutputCandidate] = []

        def walk(current: str, path: tuple[Transition, ...],
                 visited: frozenset[str]) -> None:
            sends = [t for t in self.efsm.transitions_from(current)
                     if t.direction == "send"]
            if not sends:
                if path:
                    plans.append(_OutputCandidate(current, path))
                return
            for trans in sends:
                next_path = path + (trans,)
                if trans.target in visited:
                    plans.append(_OutputCandidate(trans.target, next_path))
                else:
                    walk(trans.target, next_path, visited | {trans.target})

        walk(state, (), frozenset({state}))
        return plans

    @staticmethod
    def _send_is_enabled(remaining: tuple[Transition, ...], index: int) -> bool:
        peer = remaining[index].peer
        return all(t.peer != peer for t in remaining[:index])

    @staticmethod
    def _unresolved_choice_frontier(candidates: list) -> bool:
        """True while >1 alternative output plan remains (fresh or after a
        shared prefix). Only plan heads may fire until the branch is unique."""
        return len(candidates) > 1

    def _advance_output(self, event: TraceEvent,
                        norm_label: str) -> Optional[Transition]:
        candidates = [
            candidate
            for candidate in (
                self._output_candidates or self._output_plans(
                    self.current_state)
            )
            if self._candidate_choice_allowed(candidate, norm_label)
        ]
        frontier_only = self._unresolved_choice_frontier(candidates)
        advanced = []
        for candidate in candidates:
            for index, trans in enumerate(candidate.remaining):
                if frontier_only and index != 0:
                    continue
                if not self._send_is_enabled(candidate.remaining, index):
                    continue
                if trans.peer != event.receiver or trans.label != norm_label:
                    continue
                remaining = (
                    candidate.remaining[:index] + candidate.remaining[index + 1:]
                )
                advanced.append(
                    (_OutputCandidate(candidate.end_state, remaining), trans)
                )
        if not advanced:
            return None
        completed = {candidate.end_state for candidate, _ in advanced
                     if not candidate.remaining}
        incomplete = [candidate for candidate, _ in advanced
                      if candidate.remaining]
        if completed and incomplete:
            return None
        if completed:
            if len(completed) != 1:
                return None
            self.current_state = completed.pop()
            self._output_candidates = []
            self._guard_suspended_in_output_block.clear()
        else:
            self._output_candidates = list(dict.fromkeys(incomplete))
        return advanced[0][1]

    def _receive_violation(self, event: TraceEvent,
                           expected: list[Transition]) -> Violation:
        v = Violation(
            role=self.efsm.role, violation_type="off_protocol",
            step=event.step, event=event, state=self.current_state,
            expected=[f"{t.peer}?{t.label}" for t in expected],
            message=(f"Role {self.efsm.role} at state {self.current_state}: "
                     f"queued {event.sender}?{event.label}, expected one of "
                     f"{[f'{t.peer}?{t.label}' for t in expected]}"))
        self.violations.append(v)
        return v

    def _drain_inputs(self) -> Optional[Violation]:
        if self._output_candidates:
            return None
        while True:
            transitions = self.efsm.transitions_from(self.current_state)
            if not transitions or any(t.direction == "send" for t in transitions):
                return None
            receives = [t for t in transitions if t.direction == "receive"]
            matching = []
            for trans in receives:
                queue = self._inbox.get(trans.peer)
                if queue and _normalize_label(queue[0].label) == trans.label:
                    matching.append((trans, queue[0]))
            if not matching:
                for peer in {t.peer for t in receives}:
                    queue = self._inbox.get(peer)
                    if queue:
                        return self._receive_violation(queue[0], receives)
                return None
            trans, received = matching[0]
            self._inbox[trans.peer].popleft()
            violation = self._check_refinement(received, trans)
            if violation is not None:
                return violation
            self._rebind_observed(_normalize_label(received.label),
                                  received.payload)
            self.current_state = trans.target

    def process_event(self, event: TraceEvent) -> Optional[Violation]:
        role = self.efsm.role
        if event.sender == role:
            direction, peer = "send", event.receiver
        elif event.receiver == role:
            direction, peer = "receive", event.sender
        else:
            return None  # not relevant to this role

        self.steps_checked += 1
        norm_label = _normalize_label(event.label)

        if direction == "receive":
            self._inbox[peer].append(event)
            return self._drain_inputs()

        input_violation = self._drain_inputs()
        if input_violation is not None:
            return input_violation
        completing_guards = [
            index for index, guard in enumerate(self.choice_guards)
            if norm_label in {guard.require, *guard.over}
            and self._guard_applies(index, norm_label)
        ]
        completing_guards = sorted(set(
            completing_guards
            + self._branch_selection_closes_guards(
                event.receiver, norm_label)
        ))
        choice_v = (self._check_choice_guards(event, norm_label)
                    if self.choice_guards else None)
        prior_state = self.current_state
        prior_candidates = list(self._output_candidates)
        matched = self._advance_output(event, norm_label)
        if matched is None:
            candidates = self.enabled_sends()
            expected = [
                f"{t.peer}{'!' if t.direction == 'send' else '?'}{t.label}"
                for t in candidates
            ]
            if choice_v is not None:
                # A value guard pruned the branch this send belongs to, so no
                # candidate is left to match — but the CAUSE is the policy, not
                # the sequence. The generic frontier ("expected one of [...]")
                # hides why the branch went away, and this message IS the gate
                # feedback the role gets, so it must name the policy it broke.
                # Widened with the frontier so the legal actions are still
                # named; exactly ONE violation is recorded for this event, so
                # the same rejected send is not double-counted in histograms.
                for item in expected:
                    if item not in choice_v.expected:
                        choice_v.expected.append(item)
                return choice_v
            label_matches = [t for t in candidates if t.label == norm_label]
            if label_matches:
                v = Violation(
                    role=role, violation_type="unexpected_peer",
                    step=event.step, event=event, state=self.current_state,
                    expected=expected,
                    message=f"Role {role}: message {event.label} sent to/from wrong "
                            f"peer ({peer}), expected {label_matches[0].peer}")
            else:
                v = Violation(
                    role=role, violation_type="off_protocol",
                    step=event.step, event=event, state=self.current_state,
                    expected=expected,
                    message=f"Role {role} at state {self.current_state}: got "
                            f"{direction} {peer}{'!' if direction == 'send' else '?'}"
                            f"{event.label}, expected one of "
                            f"{expected}")
            self.violations.append(v)
            return v

        v = self._check_refinement(event, matched)
        if v:
            self.current_state = prior_state
            self._output_candidates = prior_candidates
            return v

        self._rebind_observed(norm_label, event.payload)
        self._complete_guard_occurrences_for(completing_guards)
        self._drain_inputs()
        return choice_v

    def _check_choice_guards(self, event: TraceEvent,
                             norm_label: str) -> Optional[Violation]:
        blockers = []
        for index, guard in enumerate(self.choice_guards):
            if not self._guard_applies(index, norm_label):
                continue
            result = self._evaluate_guard(index, guard)
            if result.status is GuardEvaluationStatus.TRUE:
                wrong = norm_label in guard.over
            elif result.status is GuardEvaluationStatus.FALSE:
                wrong = bool(guard.over and norm_label == guard.require)
            else:
                wrong = bool(guard.over and norm_label == guard.require)
            if wrong:
                blockers.append((index, guard, result))
        if not blockers:
            return None

        missing = sorted({
            label for _index, _guard, result in blockers
            for label in result.missing_labels
        })
        statuses = {result.status for _i, _g, result in blockers}
        if GuardEvaluationStatus.MISSING_EVIDENCE in statuses:
            diagnostic_status = GuardEvaluationStatus.MISSING_EVIDENCE
        elif GuardEvaluationStatus.INVALID_GUARD in statuses:
            diagnostic_status = GuardEvaluationStatus.INVALID_GUARD
        elif GuardEvaluationStatus.EVALUATION_ERROR in statuses:
            diagnostic_status = GuardEvaluationStatus.EVALUATION_ERROR
        else:
            diagnostic_status = GuardEvaluationStatus.FALSE

        evidence_statuses = {}
        policy_alternatives = set()
        policy_expectations = []
        for index, guard, result in blockers:
            alternatives = (
                [guard.require]
                if result.status is GuardEvaluationStatus.TRUE
                else list(guard.over)
            )
            policy_alternatives.update(alternatives)
            peer_alternatives = [
                label for label in alternatives
                if any(transition.peer == event.receiver
                       and transition.label == label
                       for transition in self.efsm.transitions)
            ]
            displayed = peer_alternatives or alternatives
            expectation = " / ".join(displayed)
            if expectation and expectation not in policy_expectations:
                policy_expectations.append(expectation)
            for label in sorted(guard.referenced_labels()):
                evidence_statuses[label] = self._evidence_status(
                    index, label,
                    evaluation_error=(
                        result.status is GuardEvaluationStatus.EVALUATION_ERROR
                    ),
                ).value
        frontier = [
            f"{transition.peer}!{transition.label}"
            for transition in self.enabled_sends()
        ]
        feedback = CorrectiveFeedback(
            action=event.label,
            guard_status=diagnostic_status.value,
            missing_evidence=tuple(missing),
            enabled_frontier=tuple(frontier),
            violation_type="choice_guard_violation",
        )
        policy_clause = (
            f" requires {' and '.join(policy_expectations)}, "
            f"but sent {event.label};"
            if diagnostic_status is GuardEvaluationStatus.FALSE
            else f" cannot authorize {event.label};"
        )
        violation = Violation(
            role=self.efsm.role, violation_type="choice_guard_violation",
            step=event.step, event=event, state=self.current_state,
            expected=[*policy_expectations,
                      *(item for item in frontier
                        if item not in policy_expectations)],
            message=(
                f"Role {self.efsm.role}: choice guard "
                + " and ".join(f"[when {guard.when}]"
                               for _index, guard, _result in blockers)
                + f" = {diagnostic_status.value};{policy_clause} "
                + feedback.render()
            ),
            guard_status=diagnostic_status.value,
            missing_evidence=missing,
            evidence_statuses=evidence_statuses,
            policy_alternatives=sorted(policy_alternatives),
            enabled_frontier=list(frontier),
            feedback=feedback,
        )
        self.violations.append(violation)
        return violation

    def _check_refinement(self, event: TraceEvent,
                          trans: Optional[Transition]) -> Optional[Violation]:
        """Refinements judge CONTENT, so they apply to empty payloads too —
        except on guard-evidence labels, where an empty payload is consumed as
        typed ``consumed_empty`` evidence and the required action fails closed."""
        norm_label = _normalize_label(event.label)
        if not event.payload and norm_label in self._evidence_labels:
            return None
        for key in [(event.sender, event.receiver, event.label),
                    (event.sender, event.receiver, norm_label)]:
            refn = self.payload_guards.get(key)
            if refn:
                ok, err = refn.check(event.payload)
                if not ok:
                    v = Violation(
                        role=self.efsm.role, violation_type="refinement_failed",
                        step=event.step, event=event, state=self.current_state,
                        expected=[str(refn.predicates)],
                        message=(
                            f"Role {self.efsm.role}: refinement failed for "
                            f"{event.label} "
                            f"({'type error' if err.startswith('type error') else 'predicate check failed'})"
                        ))
                    self.violations.append(v)
                    return v
        return None

    def check_termination(self) -> Optional[Violation]:
        """Check if the monitor ended in an accepting state.

        A clean ending requires no pending output block or buffered input.
        """
        self._drain_inputs()
        pending_outputs = {
            (t.peer, t.label)
            for candidate in self._output_candidates
            for t in candidate.remaining
        }
        queued = [(peer, _normalize_label(event.label))
                  for peer, queue in self._inbox.items()
                  for event in queue]
        if pending_outputs or queued:
            v = Violation(
                role=self.efsm.role, violation_type="premature_termination",
                step=self.steps_checked, event=None, state=self.current_state,
                expected=([f"{peer}!{label}"
                           for peer, label in sorted(pending_outputs)]
                          + [f"{peer}?{label}" for peer, label in queued]),
                message=(f"Role {self.efsm.role}: trace ended with pending "
                         f"output(s) {sorted(pending_outputs)} or queued "
                         f"input(s) {queued}"))
            self.violations.append(v)
            return v
        if not self.efsm.is_accepting(self.current_state):
            v = Violation(
                role=self.efsm.role, violation_type="premature_termination",
                step=self.steps_checked, event=None, state=self.current_state,
                expected=self.efsm.expected_labels(self.current_state),
                message=f"Role {self.efsm.role}: terminated in non-accepting "
                        f"state {self.current_state}, expected one of "
                        f"{self.efsm.expected_labels(self.current_state)}")
            self.violations.append(v)
            return v
        return None

    def _rebind_observed(self, norm_label: str, payload: str) -> None:
        """Bind a consumed label with an occurrence/version marker."""
        self._evidence_version += 1
        status = (EvidenceStatus.USABLE_CURRENT if payload
                  else EvidenceStatus.CONSUMED_EMPTY)
        self._evidence_bindings[norm_label] = EvidenceBinding(
            status=status, version=self._evidence_version,
            step=self.steps_checked, value=payload,
        )
        if payload:
            self.observed_values[norm_label] = payload
        else:
            self.observed_values.pop(norm_label, None)

    def _guard_values(self, guard_index: int, guard) -> dict:
        baseline = self._guard_baselines[guard_index]
        values = {}
        for label in guard.referenced_labels():
            binding = self._evidence_bindings.get(label)
            if (binding is not None
                    and binding.version > baseline.get(label, 0)
                    and binding.status is EvidenceStatus.USABLE_CURRENT):
                values[label] = binding.value
        return values

    def _evidence_status(self, guard_index: int, label: str,
                         *, evaluation_error: bool = False) -> EvidenceStatus:
        baseline = self._guard_baselines[guard_index].get(label, 0)
        if any(
            _normalize_label(event.label) == label
            for queue in self._inbox.values()
            for event in queue
        ):
            return EvidenceStatus.QUEUED_NOT_CONSUMED
        binding = self._evidence_bindings.get(label)
        if binding is None:
            return EvidenceStatus.ABSENT
        if binding.version <= baseline:
            return EvidenceStatus.STALE_PRIOR_OCCURRENCE
        if binding.status is EvidenceStatus.CONSUMED_EMPTY:
            return EvidenceStatus.CONSUMED_EMPTY
        if evaluation_error:
            return EvidenceStatus.CONSUMED_UNUSABLE
        return EvidenceStatus.USABLE_CURRENT

    def evidence_statuses_for(self, guard_index: int) -> dict:
        guard = self.choice_guards[guard_index]
        return {
            label: self._evidence_status(guard_index, label)
            for label in sorted(guard.referenced_labels())
        }

    def _receive_only_reaches(self, target_states: set) -> bool:
        pending = [self.current_state]
        seen = set()
        while pending:
            state = pending.pop()
            if state in seen:
                continue
            seen.add(state)
            if state in target_states:
                return True
            transitions = self.efsm.transitions_from(state)
            if any(t.direction == "send" for t in transitions):
                continue
            pending.extend(t.target for t in transitions
                           if t.direction == "receive")
        return False

    def _guard_applies(self, guard_index: int,
                       attempted_label: Optional[str] = None) -> bool:
        if guard_index in self._guard_suspended_in_output_block:
            return False
        guard = self.choice_guards[guard_index]
        guarded = {guard.require, *guard.over}
        candidates = self._output_candidates or self._output_plans(
            self.current_state)
        remaining = {
            transition.label
            for candidate in candidates
            for transition in candidate.remaining
        }
        if self._output_candidates:
            return bool(remaining & guarded)
        if self.current_state in self._guard_choice_states[guard_index]:
            return True
        return (
            attempted_label in guarded
            and self._receive_only_reaches(
                self._guard_choice_states[guard_index])
        )

    def _evaluate_guard(self, guard_index: int, guard) -> GuardEvaluation:
        return guard.evaluate_result(self._guard_values(guard_index, guard))

    def _complete_guard_occurrences_for(self, guard_indices: list) -> None:
        for index in guard_indices:
            guard = self.choice_guards[index]
            self._guard_baselines[index] = {
                label: (
                    self._evidence_bindings[label].version
                    if label in self._evidence_bindings else 0
                )
                for label in guard.referenced_labels()
            }
            self._guard_occurrences[index] += 1
            if self._output_candidates:
                self._guard_suspended_in_output_block.add(index)

    def _branch_selection_closes_guards(
            self, receiver: str, norm_label: str) -> list:
        candidates = (
            self._output_candidates or self._output_plans(self.current_state)
        )
        if len(candidates) <= 1:
            return []
        matching = [
            candidate for candidate in candidates
            if candidate.remaining
            and candidate.remaining[0].peer == receiver
            and candidate.remaining[0].label == norm_label
        ]
        if not matching or len(matching) == len(candidates):
            return []
        return [
            index for index in range(len(self.choice_guards))
            if self._guard_applies(index, norm_label)
        ]

    def enabled_sends(self) -> list[Transition]:
        if self._drain_inputs() is not None:
            return []
        candidates = [
            candidate
            for candidate in (
                self._output_candidates or self._output_plans(
                    self.current_state)
            )
            if self._candidate_choice_allowed(candidate)
        ]
        frontier_only = self._unresolved_choice_frontier(candidates)
        enabled = []
        seen = set()
        for candidate in candidates:
            for index, trans in enumerate(candidate.remaining):
                if frontier_only and index != 0:
                    continue
                key = (trans.peer, trans.label)
                if (self._send_is_enabled(candidate.remaining, index)
                        and self._choice_guards_allow(trans.label)
                        and key not in seen):
                    enabled.append(trans)
                    seen.add(key)
        return enabled

    def _candidate_choice_allowed(
            self, candidate: _OutputCandidate,
            attempted_label: Optional[str] = None) -> bool:
        remaining_labels = {transition.label for transition in candidate.remaining}
        for index, guard in enumerate(self.choice_guards):
            if not self._guard_applies(index, attempted_label):
                continue
            guarded_labels = {guard.require, *guard.over}
            discriminants = remaining_labels & guarded_labels
            if not discriminants:
                continue
            if attempted_label in discriminants:
                continue
            if not all(self._choice_guards_allow(label)
                       for label in discriminants):
                return False
        return True

    def _choice_guards_allow(self, norm_label: str) -> bool:
        for index, guard in enumerate(self.choice_guards):
            if not self._guard_applies(index, norm_label):
                continue
            result = self._evaluate_guard(index, guard)
            if result.status not in (
                    GuardEvaluationStatus.TRUE,
                    GuardEvaluationStatus.FALSE):
                if guard.over and norm_label == guard.require:
                    return False
                continue
            verdict = result.value
            if ((verdict is True and norm_label in guard.over)
                    or (verdict is False and guard.over
                        and norm_label == guard.require)):
                return False
        return True

    def is_complete(self) -> bool:
        if self._drain_inputs() is not None:
            return False
        return (not self._output_candidates and not any(self._inbox.values())
                and self.efsm.is_accepting(self.current_state))


class SessionMonitor:
    """All roles' monitors, stepped together."""

    def __init__(self, efsms: dict[str, EFSM], payload_guards: dict,
                 choice_guards: list):
        self.monitors = {role: RoleMonitor(efsm, payload_guards, choice_guards)
                         for role, efsm in efsms.items()}

    def process_event(self, event: TraceEvent) -> Optional[Violation]:
        """Advance every role's monitor; return the first violation seen."""
        first: Optional[Violation] = None
        for mon in self.monitors.values():
            v = mon.process_event(event)
            if v is not None and first is None:
                first = v
        return first

    def all_accepting(self) -> bool:
        return all(m.is_complete() for m in self.monitors.values())

    def is_globally_conformant(self) -> bool:
        return all(len(m.violations) == 0 for m in self.monitors.values())
