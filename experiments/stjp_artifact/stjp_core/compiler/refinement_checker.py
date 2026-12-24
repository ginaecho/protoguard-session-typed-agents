"""
Refinement Checker

Parses .refn sidecar files and evaluates payload predicates at runtime.
Predicates are sandboxed Python expressions over a bound variable `x`.

Message-payload format:
  [Sender -> Receiver : Label]
  type: int
  require: x > 0
  require: x <= 1000000

Choice-point format (value-dependent internal choice — the rule that decides
WHICH branch a role must take, given values it has already seen). Predicates
range over previously observed message payloads, bound by their label name:
  [choice at RevenueAnalyst]
  when: float(RawRevenueData) > 50000
  require: HighRevenueNotification
  over: StandardRevenueNotification

Semantics (enforced at execution time, outside this artifact):
  - when TRUE  and the role sends a label in `over`    -> choice_guard_violation
  - when TRUE  and the role sends `require`            -> OK
  - when FALSE and the role sends `require`            -> choice_guard_violation
    (only if `over` is non-empty — i.e. an alternative existed)
  - a guard that cannot be evaluated fails closed on the guarded `require`
    action; this artifact only parses and statically checks the sidecar

Research basis:
  - Bocchi et al. CONCUR'10 (asserted MPST — assertions at choice points)
  - Bocchi, Chen, Demangeon, Honda, Yoshida FORTE'13 (monitored session types)
  - "Specifying Stateful Asynchronous Properties for Distributed Programs"
    (stateful assertions over previously received values)
  - Zhou et al. OOPSLA'20 (refinement-typed payloads)
  - Das & Pfenning CONCUR'20 (undecidability of full arithmetic refinements)
"""

import ast
from decimal import Decimal, InvalidOperation
import math
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class RefinementViolation(Exception):
    """Raised when a payload fails the refinement predicate at the call site."""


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


# ─── verdict classification for no_count() ───────────────────────────────────
# THE VERDICT IS THE LEADING TOKEN, NEVER THE FINDINGS BODY: a thorough PASSING
# review routinely names failure verbs and problem nouns while explaining what
# it checked, so scanning the body false-fails approvals.

# Decoration a model wraps the token in before writing it: markdown emphasis,
# straight/curly quotes, backticks, leading whitespace ("**NO** - ...").
_LEAD_DECOR_RE = re.compile(r'^[\s*_`"\'‘’“”]+')
# Prefixes that sit in FRONT of the token in real transcripts:
#   "Security verdict: NO ...", "verdict:NO ...", "Round 1 NO - ...".
# The lookahead stops a verdict token from being consumed as a prefix word, so
# "NO verdict: ..." keeps its leading NO.
_VERDICT_PREFIX_RE = re.compile(
    r'^(?:(?!(?:no|not|ok|pass|fail|reject)\b)[a-z][\w-]*[ \t]+){0,3}'
    r'verdict\b[ \t]*:?[ \t]*', re.IGNORECASE)
_ROUND_PREFIX_RE = re.compile(r'^round[ \t]+\d+[ \t]*[-:.,]?[ \t]*', re.IGNORECASE)
# A leading "no <problem-noun>" NEGATES findings — the review PASSED ("No
# issues found; evidence is clean"). Mirrors `_PASS_NONE` in the sibling
# stjp_core/evaluation/scenario_grade.py, which learned the same trap; copied
# rather than imported because compiler code must not depend on evaluation
# code.
#
# CASE MATTERS on the leading token (D4). Prefer canonical payloads
# ``OK: ...`` / ``NO: ...``. When free prose is used:
#   - sentence-case / lowercase ``No`` / ``no`` + problem noun is ordinary
#     findings-negation, including singular clean phrases ("No blocker.",
#     "No issue.", "No risk.") — those are approvals, not blockers;
#   - uppercase verdict-token ``NO`` + singular problem noun without an
#     absence verb is a rejection headline ("NO blocker", "NO blocking
#     issue"); plurals ("NO blockers") or singular+verb ("NO blocker found")
#     remain findings-negation.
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
# Prose "No blocker." / "no issues" — not a verdict token.
_LEAD_NO_FINDINGS_PROSE_RE = re.compile(
    r'^(?:No|no)[ \t]+' + _PROBLEM_ADJ + _PROBLEM_NOUN_ANY + r'\b'
)
# Verdict-token "NO ..." — fail closed on bare singular headlines.
_LEAD_NO_FINDINGS_VERDICT_RE = re.compile(
    r'^NO[ \t]+' + _PROBLEM_ADJ + r'(?:'
    + _PROBLEM_NOUN_PLURAL + r'\b|'
    + _PROBLEM_NOUN_SINGULAR + r'\b[ \t]+' + _ABSENCE_VERB + r'\b'
    r')'
)
# A leading NEGATED COUNT OF VERDICTS is the same trap one genre further out.
# The sibling findings-negation rules cover a review that opens by saying what
# it did not FIND; this covers a DECISION that opens by saying how many NO
# verdicts it did not RECEIVE — "NO verdicts: zero, approving", "No NO verdicts
# were recorded", "Not a single NO verdict; approving". Those are clean
# approvals whose first token is the rejection token, and `ApprovedAuthor` is
# guarded by `no_count(x) == 0`, so without this they are refused for saying
# exactly what the guard wants to hear (v3 harness n3, fault D1).
#
# NARROW ON PURPOSE — SINGULAR "verdict" IS NOT ENOUGH BY ITSELF. "NO verdict:
# review FAILED, reject" is a real reviewer rejection (4 such payloads in the
# recorded run corpus) and `_VERDICT_PREFIX_RE`'s lookahead deliberately keeps
# its leading NO. So the singular noun is only accepted as a negated count when
# an explicit second "NO" token ("No NO verdict was returned") or an
# unambiguous "not a single / not one" head makes the counting sense certain.
# Measured over all 59,789 payloads recorded under experiments/cases/**/runs/:
# ZERO reclassifications.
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
# The negative verdict tokens themselves. A bare "NO" followed by a delimiter
# (- : . , newline, end) or by non-problem-noun words is a REJECTION.
_LEAD_NO_TOKEN_RE = re.compile(
    r'^(?:no|not|reject\w*|fail\w*|missing|block\w*|deny|denied)\b',
    re.IGNORECASE)


def _verdict_is_no(value: str) -> bool:
    """True when a reviewer payload reads as an explicit NEGATIVE verdict."""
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
    """Count explicit negative verdict payloads in a choice predicate."""
    return sum(
        1 for value in values
        if isinstance(value, str) and _verdict_is_no(value)
    )


SAFE_HELPERS = {
    'matches': _matches,
    'startswith': _startswith,
    'endswith': _endswith,
    'contains': _contains,
    'no_count': _no_count,
}

# AST nodes allowed in predicates
_ALLOWED_NODES = (
    ast.Expression, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare,
    ast.Call, ast.Constant, ast.Name, ast.Load, ast.IfExp,
    ast.Tuple, ast.List, ast.Attribute,
    # Operators
    ast.And, ast.Or, ast.Not,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow,
    ast.UAdd, ast.USub,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn,
    ast.Is, ast.IsNot,
)

# Safe string methods allowed on `x`
_SAFE_ATTRS = {'lower', 'upper', 'strip', 'lstrip', 'rstrip', 'startswith', 'endswith', 'replace'}


def _validate_ast(node: ast.AST) -> bool:
    """Reject anything outside the safe subset."""
    if isinstance(node, ast.Attribute):
        # Allow only safe string method calls on the bound variable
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
    """Refinement contract for one message."""
    sender: str
    receiver: str
    label: str
    declared_type: str = ""
    predicates: list[str] = field(default_factory=list)

    def check(self, payload_str: str) -> tuple[bool, str]:
        """Evaluate all predicates against a payload value. Returns (ok, error)."""
        # Type coercion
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

    def __str__(self):
        parts = [f"[{self.sender} -> {self.receiver} : {self.label}]"]
        if self.declared_type:
            parts.append(f"type: {self.declared_type}")
        for p in self.predicates:
            parts.append(f"require: {p}")
        return "\n".join(parts)


class GuardEvaluationStatus(Enum):
    """Typed outcome of evaluating one choice guard."""

    TRUE = "true"
    FALSE = "false"
    MISSING_EVIDENCE = "missing_evidence"
    INVALID_GUARD = "invalid_guard"
    EVALUATION_ERROR = "evaluation_error"


@dataclass(frozen=True)
class GuardEvaluation:
    """A choice-guard result that never conflates missing data with False."""

    status: GuardEvaluationStatus
    missing_labels: tuple[str, ...] = ()
    error_type: str = ""

    @property
    def value(self) -> bool | None:
        if self.status is GuardEvaluationStatus.TRUE:
            return True
        if self.status is GuardEvaluationStatus.FALSE:
            return False
        return None


@dataclass
class ChoiceGuard:
    """Value-dependent choice rule for one role's internal choice.

    `when` is a sandboxed predicate over previously observed payloads,
    referenced by message label (e.g. ``float(RawRevenueData) > 50000``).
    If it evaluates True the role MUST take `require`; sending any label in
    `over` instead is a choice_guard_violation (and vice versa when False).
    """
    role: str
    when: str = ""
    require: str = ""
    over: list[str] = field(default_factory=list)

    def evaluate_result(self, values: dict[str, str]) -> GuardEvaluation:
        """Evaluate ``when`` and preserve why no Boolean result was produced.

        Payload values are intentionally absent from the result. Callers can
        safely put the status and label names in feedback or telemetry without
        disclosing evidence content.
        """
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
            # Exception text can quote the evidence value. Keep only its type.
            return GuardEvaluation(
                GuardEvaluationStatus.EVALUATION_ERROR,
                error_type=type(exc).__name__,
            )
        return GuardEvaluation(
            GuardEvaluationStatus.TRUE if value
            else GuardEvaluationStatus.FALSE
        )

    def evaluate(self, values: dict[str, str]) -> bool | None:
        """Compatibility projection of :meth:`evaluate_result`.

        New diagnostic code must use ``evaluate_result``. ``None`` remains for
        older API consumers, but it can represent missing evidence, an invalid
        guard, or an evaluation error and must never be reported as ``False``.
        """
        return self.evaluate_result(values).value

    def referenced_labels(self) -> set[str]:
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

    def __str__(self):
        alt = f" (instead of {', '.join(self.over)})" if self.over else ""
        return (f"[choice at {self.role}] when {self.when} "
                f"require {self.require}{alt}")


def choice_guards_for(refinements: dict, role: str) -> list["ChoiceGuard"]:
    """Extract the ChoiceGuards for one role from a parsed .refn dict."""
    return [g for k, g in refinements.items()
            if isinstance(g, ChoiceGuard) and g.role == role]


def guard_evidence_labels(refinements: dict) -> set[str]:
    """Labels read by ANY choice guard in a parsed .refn dict, any role.

    An empty payload on one of these labels is consumed as typed
    ``consumed_empty`` evidence so occurrence-aware guard evaluation fails
    closed. It is not rejected as a content refinement failure, which would
    leave the endpoint unable to distinguish transport absence from an empty
    value it actually consumed.
    """
    labels: set[str] = set()
    for value in refinements.values():
        if isinstance(value, ChoiceGuard):
            labels |= value.referenced_labels()
    return labels


# Parser for .refn files
_HEADER_RE = re.compile(r'\[\s*(\w+)\s*->\s*(\w+)\s*:\s*(\w+)\s*\]')
_CHOICE_HEADER_RE = re.compile(r'\[\s*choice\s+at\s+(\w+)\s*\]', re.IGNORECASE)


def parse_refn_file(path: Path) -> dict[tuple[str, str, str], Refinement]:
    """Parse a .refn file. Returns dict keyed by (sender, receiver, label)."""
    text = path.read_text(encoding='utf-8')
    return parse_refn_text(text)


def parse_refn_text(text: str) -> dict:
    """Parse refinement text content.

    Returns a dict containing both kinds of entries:
      (sender, receiver, label) -> Refinement          (payload guards)
      ('__choice__', role, idx) -> ChoiceGuard          (choice-point guards)
    The special first element '__choice__' can never collide with a real
    sender role name, so existing ``refinements.get((s, r, label))`` callers
    are unaffected. Use ``choice_guards_for(refinements, role)`` to extract
    the guards for one role.
    """
    refinements: dict = {}
    current: Refinement | None = None
    current_choice: ChoiceGuard | None = None
    n_choice = 0

    def _flush():
        nonlocal current, current_choice, n_choice
        if current:
            refinements[(current.sender, current.receiver, current.label)] = current
            current = None
        if current_choice:
            refinements[('__choice__', current_choice.role, n_choice)] = current_choice
            n_choice += 1
            current_choice = None

    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue

        choice_header = _CHOICE_HEADER_RE.match(line)
        if choice_header:
            _flush()
            current_choice = ChoiceGuard(role=choice_header.group(1))
            continue

        header = _HEADER_RE.match(line)
        if header:
            _flush()
            current = Refinement(
                sender=header.group(1),
                receiver=header.group(2),
                label=header.group(3),
            )
            continue

        if current_choice is not None:
            if line.startswith('when:'):
                current_choice.when = line.split(':', 1)[1].strip()
            elif line.startswith('require:'):
                current_choice.require = line.split(':', 1)[1].strip()
            elif line.startswith('over:'):
                current_choice.over = [s.strip() for s in
                                       line.split(':', 1)[1].split(',') if s.strip()]
            continue

        if current is None:
            continue

        if line.startswith('type:'):
            current.declared_type = line.split(':', 1)[1].strip()
        elif line.startswith('require:'):
            current.predicates.append(line.split(':', 1)[1].strip())

    _flush()

    return refinements


def load_refinements_for_protocol(protocol_path: Path) -> dict[tuple[str, str, str], Refinement]:
    """Auto-discover sibling .refn file for a .scr file."""
    refn_path = protocol_path.with_suffix('.refn')
    if not refn_path.exists():
        return {}
    refinements = parse_refn_file(refn_path)
    from stjp_core.critic.protocol_paths import paths_for_protocol
    pathset = paths_for_protocol(protocol_path.read_text(encoding='utf-8'))
    identities: dict[str, set[tuple[str, str]]] = {}
    for path in pathset.paths:
        for message in path:
            identities.setdefault(message.label, set()).add(
                (message.sender, message.receiver))
    choice_errors: list[str] = []
    for value in refinements.values():
        if not isinstance(value, ChoiceGuard):
            continue
        if not value.when or not value.require:
            choice_errors.append(
                f"choice at {value.role}: when and require are mandatory")
        if not value.over:
            choice_errors.append(
                f"choice at {value.role}: require '{value.require}' needs at "
                "least one safe 'over' alternative")
        for label in [value.require, *value.over]:
            senders = {sender for sender, _receiver
                       in identities.get(label, set())}
            if value.role not in senders:
                choice_errors.append(
                    f"choice at {value.role}: label '{label}' is not sent by "
                    "that role in the protocol")
    if choice_errors:
        raise ValueError(
            "choice guard is not enforceable:\n  "
            + "\n  ".join(choice_errors)
        )
    return refinements
