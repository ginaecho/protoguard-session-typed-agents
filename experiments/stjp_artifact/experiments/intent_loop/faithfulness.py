"""faithfulness.py — does the validated protocol say what the intent said?

Validity (Scribble accepts it) and faithfulness (it means what the user
meant) are different properties; the seam plans call the second one the
hard one. This suite scores faithfulness with three graded instruments,
cheapest first, and never lets a single LLM opinion be the whole verdict:

  1. Requirement coverage (primary). The interrogation produced ATOMIC,
     typed requirements; a checker LLM must locate each one in the
     protocol and cite evidence, and must list protocol interactions that
     no requirement grounds. Decomposed checks beat one holistic "is it
     faithful?" question: omissions are exactly the failure mode holistic
     similarity scoring is blind to. Recall over requirements + a
     hallucination list, each item auditable by a human.
  2. Back-translation comparison (the round-trip idea; same shape as the
     judge panel's J-back class and data/d2_backtranslate's round-trip
     probe). One call sees ONLY the protocol and reconstructs the intent
     it encodes — `back_translate()`'s signature has no intent parameter,
     which is the isolation mechanism, not a convention — then a separate
     comparator scores the reconstruction against the distilled intent
     (0-100, with missing/added lists). An external similarity scorer
     (e.g. azure-ai-evaluation's SimilarityEvaluator) can replace the
     comparator seat via `compare_fn` without touching anything else.
  3. Gold EFSM-equivalence (exact, mechanical, optional). When a known-
     correct reference protocol exists (benchmark cases), the E5 checker
     (eval/validity.bisim_equivalent) gives a judge-free verdict. Not
     available for genuinely new intents — which is why 1 and 2 exist.

For calibrated headline numbers, the seam_bench judge panel (J-fwd /
J-back / J-probe with human-audit calibration) remains the reference
instrument; `run_seam_panel` is a thin optional bridge to it. This
module's suite is the fast in-loop signal the training corpus records for
every episode.
"""
from __future__ import annotations

import re
from typing import Callable, Optional

from experiments.intent_loop.llm import ChatLLM
from experiments.intent_loop.schema import (CoverageVerdict, DistilledIntent,
                                            FaithfulnessReport,
                                            parse_json_block)

DEFAULT_BACKTRANSLATION_THRESHOLD = 70
STJP_RANKING_WEIGHTS = {"roles": 20, "directions": 40,
                        "interaction_constraints": 40}
MIN_INTERACTION_CONSTRAINT_SCORE = 90
SCORING_POLICY_VERSION = "intent-faithfulness-v2"

_COVERAGE_SYSTEM = """You audit whether a Scribble global protocol realizes \
a checklist of requirements.

A protocol has TWO parts, and they answer different kinds of requirement:
  * the STRUCTURE (roles, message order, `choice`, `rec`) answers ordering, \
authorization-before-an-act, branching, termination and role requirements;
  * the GUARD SIDECAR (`[Sender -> Receiver : Label]` sections with \
`type: float` and `require: x > 50000`; branch sections use \
`[choice at Role]`, `when:`, `require:`, `over:`) answers VALUE \
requirements — thresholds, non-empty fields, "accept only when the verdict \
is MATCH", "the compared count must exceed zero".

Judge a VALUE requirement against the SIDECAR, never against the message \
structure. No arrangement of messages can express "the count must be greater \
than zero", so demanding that of the structure is a category error. If the \
sidecar is missing or lacks the predicate, the requirement is not realized — \
say so AND say that a guard is what it needs.

For EVERY requirement, decide:
- "yes": the protocol clearly realizes it (cite the message(s)/structure),
- "partial": partly realized or realized ambiguously,
- "no": absent or contradicted.
Also list substantive protocol behavior that NO requirement justifies under \
"ungrounded". Coordination elaborations (e.g. branch notifications) that \
implement a requirement without adding a business obligation are grounded; \
cite that justification, rather than demanding exact message topology.
Reply with EXACTLY ONE JSON object:
{"verdicts": [{"rid": "R1", "covered": "yes|partial|no", "evidence": "..."}],
 "ungrounded": ["<interaction and why it is not grounded>", ...]}"""

_BACKTRANSLATE_SYSTEM = """You are shown ONLY a Scribble global protocol \
and its optional refinement sidecar. Preserve the sidecar's value constraints \
and the protocol's recursion and exit conditions in the reconstruction. \
Write the natural-language task request a stakeholder would have given to \
get exactly this coordination: who is involved, what happens in what \
order, what is decided where, what needs approval, and how it ends. Plain \
business language; do not mention Scribble, protocols, message labels, or \
state machines. Reply with the request text only."""

_COMPARE_SYSTEM = """You compare two task descriptions: the ORIGINAL \
distilled intent and a RECONSTRUCTION written by someone who only saw the \
formal protocol. Score how completely the reconstruction preserves the \
original's requirements (coverage of meaning, not wording): 0 = unrelated, \
100 = every requirement preserved, nothing substantive added.
Reply with EXACTLY ONE JSON object:
{"score": <0-100>, "missing": ["<requirement absent from the \
reconstruction>", ...], "added": ["<substantive claim the original never \
made>", ...]}"""


def check_requirement_coverage(
        llm: ChatLLM, distilled: DistilledIntent, protocol_text: str
) -> tuple[list[CoverageVerdict], list[str]]:
    """Audit the PROTOCOL-EXPRESSIBLE requirements only. Policy requirements
    (POLICY_KIND) are never sent to the checker: asking whether a session
    type enforces "the approver and payer must be different people" invites
    a meaningless verdict either way."""
    scored = distilled.protocol_requirements()
    reqs_text = "\n".join(
        f"- [{r.rid}][{r.kind}] {r.text}"
        + (f" (roles: {', '.join(r.who)})" if r.who else "")
        for r in scored)
    # Split structure from guards so the checker can judge each requirement
    # against the part that can possibly satisfy it.
    from experiments.seam_bench.t0.drafter import split_guard_sidecar
    structure, guards = split_guard_sidecar(_evaluation_surface(protocol_text))
    user = (f"=== REQUIREMENTS ===\n{reqs_text}\n\n"
            f"=== PROTOCOL STRUCTURE ===\n{structure}\n\n"
            + (f"=== GUARD SIDECAR (value constraints) ===\n{guards}\n"
               if guards else "=== GUARD SIDECAR ===\n(none emitted — so "
                              "every VALUE requirement is unenforced)\n"))
    obj = parse_json_block(llm.complete(_COVERAGE_SYSTEM, user,
                                        stage="coverage"))
    if not isinstance(obj, dict):
        raise ValueError("coverage response must be an object")
    verdicts = _coverage_rows(obj.get("verdicts", []), distilled)
    ungrounded = _string_list(obj.get("ungrounded", []), "ungrounded")
    return verdicts, ungrounded


def _string_list(value, name: str) -> list[str]:
    if not isinstance(value, list) or any(
            not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f"{name} must be a list of non-empty strings")
    return list(value)


def _coverage_rows(rows, distilled: DistilledIntent, *,
                   saved: bool = False) -> list[CoverageVerdict]:
    """Reject corrupt evidence; only a deliberately omitted row means 'no'."""
    known = {r.rid: r for r in distilled.requirements}
    if len(known) != len(distilled.requirements):
        raise ValueError("requirement ids must be unique")
    if not isinstance(rows, list):
        raise ValueError("coverage verdicts must be a list")
    by_id = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("coverage verdict must be an object")
        rid, covered = row.get("rid"), row.get("covered")
        if not isinstance(rid, str) or rid not in known:
            raise ValueError(f"unknown coverage requirement: {rid!r}")
        if rid in by_id:
            raise ValueError(f"duplicate coverage requirement: {rid}")
        ungraded = known[rid].kind in distilled.UNGRADED_KINDS
        allowed = ("yes", "partial", "no")
        if saved:
            allowed += ("out_of_scope",)
        if not isinstance(covered, str) or covered not in allowed:
            raise ValueError(f"invalid coverage verdict for {rid}: {covered!r}")
        if ungraded and not (saved and covered == "out_of_scope"):
            raise ValueError(f"checker must not grade excluded requirement: {rid}")
        evidence = row.get("evidence", "")
        if not isinstance(evidence, str):
            raise ValueError(f"coverage evidence for {rid} must be a string")
        by_id[rid] = CoverageVerdict(rid, covered, evidence)
    verdicts = []
    for req in distilled.requirements:
        if req.kind in distilled.UNGRADED_KINDS:
            verdicts.append(CoverageVerdict(
                req.rid, "out_of_scope",
                "policy requirement — enforced by the deployment/identity layer"
                if req.kind == "policy" else
                "intra-role procedure — untyped interior, not graded"))
        else:
            verdicts.append(by_id.get(req.rid, CoverageVerdict(
                req.rid, "no", "checker returned no verdict")))
    return verdicts


def _evaluation_surface(protocol_text: str) -> str:
    """Remove comments lexically, never parse/unroll/rewrite the protocol.

    Recognize the sidecar boundary outside comments and strings, so a comment
    cannot smuggle the original intent into the back-translator as a sidecar.
    Quoted literals and predicate operators are retained.
    """
    from experiments.seam_bench.t0.drafter import GUARD_SIDECAR_SENTINEL

    tokens = re.compile(
        r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\''
        r'|(?P<comment>//[^\r\n]*|/\*.*?(?:\*/|\Z))'
        r'|(?P<sidecar>^[ \t]*=== REFN ===[ \t]*\r?$)',
        re.MULTILINE | re.DOTALL)
    parts, pos = [], 0
    for match in tokens.finditer(protocol_text):
        parts.append(protocol_text[pos:match.start()])
        if match.lastgroup == "sidecar":
            guards = protocol_text[match.end():]
            # .refn comments use '#'; do not strip Python floor division.
            guards = re.sub(
                r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|(?P<c>\#[^\r\n]*)',
                lambda m: "" if m.lastgroup == "c" else m.group(), guards)
            return "".join(parts) + GUARD_SIDECAR_SENTINEL + guards
        if match.lastgroup == "comment":
            parts.append(re.sub(r"[^\r\n]", " ", match.group()))
        else:
            parts.append(match.group())
        pos = match.end()
    parts.append(protocol_text[pos:])
    return "".join(parts)


def back_translate(llm: ChatLLM, protocol_text: str) -> str:
    """Reconstruct the intent from the protocol ALONE (no intent parameter
    — the J-back isolation property, enforced by this signature)."""
    return llm.complete(_BACKTRANSLATE_SYSTEM,
                        f"=== PROTOCOL ===\n{_evaluation_surface(protocol_text)}",
                        stage="backtranslate").strip()


def compare_intents(llm: ChatLLM, original: str, reconstructed: str) -> dict:
    user = (f"=== ORIGINAL ===\n{original}\n\n"
            f"=== RECONSTRUCTION ===\n{reconstructed}")
    obj = parse_json_block(llm.complete(_COMPARE_SYSTEM, user,
                                        stage="compare"))
    return {"score": int(obj.get("score", 0)),
            "missing": [str(m) for m in obj.get("missing", [])],
            "added": [str(a) for a in obj.get("added", [])]}


def _by_priority(verdicts, distilled) -> dict:
    """covered/partial/missing per priority, so "what did we fail" is
    answerable at a glance rather than by reading twenty rows."""
    by_rid = {r.rid: r for r in distilled.requirements}
    out: dict[str, dict[str, int]] = {}
    for v in verdicts:
        r = by_rid.get(v.rid)
        if r is None or r.kind in distilled.UNGRADED_KINDS:
            continue
        d = out.setdefault(r.priority, {"yes": 0, "partial": 0, "no": 0})
        d[v.covered if v.covered in d else "no"] += 1
    for d in out.values():
        t = sum(d.values()) or 1
        d["total"] = sum(d.values())
        d["recall_pct"] = round(d["yes"] / t * 100)
    return out


def _normalized_role(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _ratio_pct(numerator: int, denominator: int) -> int:
    return round(numerator / denominator * 100) if denominator else 100


def _ranked_stjp_score(distilled: DistilledIntent, protocol_text: str,
                       verdicts: list[CoverageVerdict], *,
                       topology_policy: str = "exact") -> dict:
    """Score the formal surface STJP is responsible for, in priority order.

    Roles and directed role pairs are mechanical. Interaction constraints
    reuse the per-requirement semantic verdicts because ordering,
    authorization, branching, value predicates, and termination are the
    constraints on those handovers. Partial evidence earns half credit in
    the displayed score but never counts as fully covered.
    """
    from experiments.intent_loop.protocol_graph import parse_protocol
    from experiments.seam_bench.t0.drafter import split_guard_sidecar

    protocol_only, _guards = split_guard_sidecar(_evaluation_surface(protocol_text))
    ir = parse_protocol(protocol_only)

    expected_roles = {_normalized_role(r["name"]): r["name"]
                      for r in distilled.roles}
    actual_roles = {_normalized_role(role): role for role in ir.roles}
    matched_roles = set(expected_roles) & set(actual_roles)
    missing_roles = [expected_roles[key]
                     for key in sorted(set(expected_roles) - matched_roles)]
    unexpected_roles = [actual_roles[key]
                        for key in sorted(set(actual_roles) - matched_roles)]
    role_recall = _ratio_pct(len(matched_roles), len(expected_roles))
    role_precision = _ratio_pct(len(matched_roles), len(actual_roles))
    role_score = round((role_recall + role_precision) / 2)

    expected_pairs: dict[tuple[str, str], list[str]] = {}
    for interaction in distilled.interactions:
        pair = (_normalized_role(interaction.sender),
                _normalized_role(interaction.receiver))
        expected_pairs.setdefault(pair, []).append(interaction.iid)
    actual_pairs = {
        (_normalized_role(message.sender), _normalized_role(receiver))
        for message in ir.messages() for receiver in message.receivers}
    matched_pairs = set(expected_pairs) & actual_pairs
    covered_interactions = sum(len(expected_pairs[pair])
                               for pair in matched_pairs)
    expected_interactions = sum(len(iids)
                                for iids in expected_pairs.values())
    missing_interactions = [iid for pair, iids in expected_pairs.items()
                            if pair not in actual_pairs for iid in iids]
    unexpected_pairs = ([
        f"{sender} -> {receiver}"
        for sender, receiver in sorted(actual_pairs - set(expected_pairs))]
        if expected_pairs else [])
    direction_recall = _ratio_pct(covered_interactions,
                                  expected_interactions)
    direction_precision = (_ratio_pct(len(matched_pairs), len(actual_pairs))
                           if expected_pairs else 100)
    direction_score = round((direction_recall + direction_precision) / 2)

    by_id = {verdict.rid: verdict for verdict in verdicts}
    constraint_requirements = [
        requirement for requirement in distilled.protocol_requirements()
        if requirement.kind != "role"]
    yes = partial = no = 0
    unmet = []
    for requirement in constraint_requirements:
        covered = by_id.get(requirement.rid)
        state = covered.covered if covered is not None else "no"
        if state == "yes":
            yes += 1
        elif state == "partial":
            partial += 1
            unmet.append(requirement.rid)
        else:
            no += 1
            unmet.append(requirement.rid)
    constraint_total = len(constraint_requirements)
    constraint_score = (round((yes + 0.5 * partial) / constraint_total * 100)
                        if constraint_total else 100)

    overall = round(
        role_score * STJP_RANKING_WEIGHTS["roles"] / 100
        + direction_score * STJP_RANKING_WEIGHTS["directions"] / 100
        + constraint_score
        * STJP_RANKING_WEIGHTS["interaction_constraints"] / 100)
    return {
        "overall_coverage_pct": overall,
        "weights": STJP_RANKING_WEIGHTS,
        "roles": {
            "priority": "critical",
            "weight_pct": STJP_RANKING_WEIGHTS["roles"],
            "expected": len(expected_roles), "matched": len(matched_roles),
            "missing": missing_roles, "unexpected": unexpected_roles,
            "recall_pct": role_recall, "precision_pct": role_precision,
            "score_pct": role_score},
        "directions": {
            "priority": "critical",
            "weight_pct": STJP_RANKING_WEIGHTS["directions"],
            "expected": expected_interactions,
            "covered": covered_interactions,
            "rankable": bool(expected_pairs),
            "missing_interactions": missing_interactions,
            "unexpected_pairs": unexpected_pairs,
            "recall_pct": direction_recall,
            "precision_pct": direction_precision,
            "score_pct": direction_score},
        "interaction_constraints": {
            "priority": "high",
            "weight_pct": STJP_RANKING_WEIGHTS["interaction_constraints"],
            "expected": constraint_total, "yes": yes,
            "partial": partial, "no": no, "unmet": unmet,
            "score_pct": constraint_score,
            "minimum_for_faithful_pct": (
                MIN_INTERACTION_CONSTRAINT_SCORE
                if topology_policy == "exact" else None)},
    }


def _scoring_policy(topology_policy: str, backtranslation_threshold: float,
                    exact_reconstruction: bool) -> dict:
    if topology_policy not in ("exact", "diagnostic"):
        raise ValueError("topology_policy must be 'exact' or 'diagnostic'")
    if (isinstance(backtranslation_threshold, bool)
            or not isinstance(backtranslation_threshold, (int, float))
            or not 0 <= backtranslation_threshold <= 100):
        raise ValueError("backtranslation_threshold must be between 0 and 100")
    if not isinstance(exact_reconstruction, bool):
        raise ValueError("exact_reconstruction must be a boolean")
    return {
        "version": SCORING_POLICY_VERSION,
        "topology_policy": topology_policy,
        "backtranslation_threshold": backtranslation_threshold,
        "interaction_constraint_threshold": (
            MIN_INTERACTION_CONSTRAINT_SCORE
            if topology_policy == "exact" else None),
        "must_rule": "all protocol-expressible MUST verdicts must be yes",
        "no_must_fallback": "all protocol-expressible requirements",
        "additions_rule": "no ungrounded interactions or comparator additions",
        "exact_reconstruction": exact_reconstruction,
        "gold_role": "required" if exact_reconstruction else "informational",
        "scope": "protocol-expressible requirements only; not full user intent",
        "reference_authority": "caller-supplied DistilledIntent; independence not inferred",
        "validity": "not established by this evaluator",
        "gold_scope": "injected equivalence checker; EFSM equality alone does not prove guard equality",
    }


def _decision(distilled, verdicts, ungrounded, backtranslation,
              ranking, policy, gold_equivalent):
    musts = distilled.must_requirements() or distilled.protocol_requirements()
    by_id = {v.rid: v for v in verdicts}
    unmet = [r.rid for r in musts
             if r.rid not in by_id or by_id[r.rid].covered != "yes"]
    must_scope = {
        "must_total": len(musts), "must_covered": len(musts) - len(unmet),
        "must_unmet": unmet,
        "must_recall_pct": (_ratio_pct(len(musts) - len(unmet), len(musts))
                            if musts else None),
        "must_fallback_applied": not bool(distilled.must_requirements()),
    }
    score = backtranslation.get("score", 0)
    if (isinstance(score, bool) or not isinstance(score, (int, float))
            or not 0 <= score <= 100):
        raise ValueError("backtranslation score must be between 0 and 100")
    added = _string_list(backtranslation.get("added", []), "added")
    roles, directions = ranking["roles"], ranking["directions"]
    constraints = ranking["interaction_constraints"]
    exact = policy["topology_policy"] == "exact"
    topology_ok = (not exact or (
        not roles["missing"] and not roles["unexpected"]
        and not directions["missing_interactions"]
        and not directions["unexpected_pairs"]
        and constraints["score_pct"] >= policy["interaction_constraint_threshold"]))
    faithful = (bool(musts) and not unmet and topology_ok
                and not ungrounded and not added
                and score >= policy["backtranslation_threshold"]
                and (not policy["exact_reconstruction"]
                     or gold_equivalent is True))
    excluded = []
    if distilled.policy_requirements():
        excluded.append(f"{len(distilled.policy_requirements())} policy")
    if distilled.interior_requirements():
        excluded.append(
            f"{len(distilled.interior_requirements())} intra-role interior")
    rule = (
        f"{policy['version']}: faithful iff a non-empty protocol-expressible "
        "obligation set is entirely yes (MUST; all requirements if no MUST "
        f"was assigned; unmet: {unmet}), no ungrounded interactions "
        f"(got {len(ungrounded)}) or semantic additions (got {len(added)}), "
        f"and back-translation >= {policy['backtranslation_threshold']} "
        f"(got {score}). "
        + (f"Exact role set and directed topology required; interaction "
           f"constraints >= {policy['interaction_constraint_threshold']}%. "
           if exact else
           "Role set, directed topology and ranked constraint scores are "
           "diagnostic only; no SHOULD-percentage gate. ")
        + ("Gold equivalence must be true for exact reconstruction. "
           if policy["exact_reconstruction"] else
           "Gold equivalence is informational, not a faithfulness gate. ")
        + f"Ranked STJP coverage: {ranking['overall_coverage_pct']}%. "
        "Scope: protocol-expressible requirements, not full user intent"
        + (f". Reported but NOT scored: {'; '.join(excluded)}"
           if excluded else ""))
    return faithful, rule, must_scope


def rerank_faithfulness_report(distilled: DistilledIntent,
                               protocol_text: str,
                               report: dict, *,
                               topology_policy: Optional[str] = None,
                               backtranslation_threshold: Optional[int] = None,
                               exact_reconstruction: Optional[bool] = None) -> dict:
    """Explicitly rescore saved evidence without model calls or input mutation.

    Versioned reports retain their policy/threshold unless overridden. Legacy
    thresholds are read from the historical rule where possible; any fallback
    and the old verdict/rule are disclosed in ``scope.reranking``.
    """
    updated = dict(report)
    scope = dict(report.get("scope") or {})
    previous = scope.get("scoring_policy") or {}
    if previous and previous.get("version") != SCORING_POLICY_VERSION:
        raise ValueError("unsupported scoring policy version; explicit migration required")
    threshold_source = "override"
    resolved_threshold: float
    if backtranslation_threshold is None:
        if "backtranslation_threshold" in previous:
            resolved_threshold = previous["backtranslation_threshold"]
            threshold_source = "saved scoring policy"
        else:
            match = re.search(r"back-translation\s*>=\s*(\d+(?:\.\d+)?)",
                              report.get("rule", ""), re.IGNORECASE)
            resolved_threshold = (float(match.group(1)) if match
                                  else DEFAULT_BACKTRANSLATION_THRESHOLD)
            threshold_source = ("legacy rule" if match else
                                "legacy default assumed; threshold was not recorded")
    else:
        resolved_threshold = backtranslation_threshold
    policy = _scoring_policy(
        topology_policy if topology_policy is not None
        else previous.get("topology_policy", "exact"),
        resolved_threshold,
        exact_reconstruction if exact_reconstruction is not None
        else previous.get("exact_reconstruction", False))
    verdicts = _coverage_rows(report.get("coverage", []), distilled, saved=True)
    ranking = _ranked_stjp_score(
        distilled, protocol_text, verdicts,
        topology_policy=policy["topology_policy"])
    ungrounded = _string_list(report.get("ungrounded", []), "ungrounded")
    faithful, rule, must_scope = _decision(
        distilled, verdicts, ungrounded, report.get("backtranslation") or {},
        ranking, policy, report.get("gold_equivalent"))
    scope["ranking"] = ranking
    scope["scoring_policy"] = policy
    scope.update(must_scope)
    graded = distilled.protocol_requirements()
    recall = (sum(v.covered == "yes" for v in verdicts) / len(graded)
              if graded else 0.0)
    scope["all_recall_pct"] = round(recall * 100)
    scope["by_priority"] = _by_priority(verdicts, distilled)
    scope["reranking"] = {
        "previous_policy": dict(previous) if previous else {"version": "unversioned"},
        "previous_faithful": report.get("faithful"),
        "previous_rule": report.get("rule"),
        "threshold_source": threshold_source,
        "evidence_reused": True,
        "note": "Explicit rescore, not a historical verdict or new judge evidence",
    }
    updated["scope"] = scope
    updated.update(coverage=[v.to_dict() for v in verdicts],
                   recall=recall, faithful=faithful, rule=rule)
    return updated


def evaluate_faithfulness(
        llm: ChatLLM, distilled: DistilledIntent, protocol_text: str, *,
        gold_protocol: Optional[str] = None,
        bisim_fn: Optional[Callable[[str, str], tuple[bool, str]]] = None,
        compare_fn: Optional[Callable[[str, str], dict]] = None,
        backtranslation_threshold: int = DEFAULT_BACKTRANSLATION_THRESHOLD,
        topology_policy: str = "exact",
        exact_reconstruction: bool = False,
) -> FaithfulnessReport:
    """Run the suite and aggregate.

    MUST coverage and no substantive additions are always gates. ``exact``
    retains the legacy topology and 90% ranked-constraint gates; ``diagnostic``
    reports those scores without requiring one arbitrary implementation.
    ``distilled`` is the reference, not necessarily the drafter's target.
    Gold equivalence only gates an explicit ``exact_reconstruction`` claim.
    The complete versioned policy is persisted in ``scope.scoring_policy``.
    """
    policy = _scoring_policy(topology_policy, backtranslation_threshold,
                             exact_reconstruction)
    from experiments.seam_bench.t0.drafter import split_guard_sidecar
    _structure, guards_text = split_guard_sidecar(_evaluation_surface(protocol_text))
    verdicts, ungrounded = check_requirement_coverage(llm, distilled,
                                                      protocol_text)
    # Recall is over PROTOCOL-EXPRESSIBLE requirements only; policy
    # requirements are reported, never scored (schema.POLICY_KIND).
    n = len(distilled.protocol_requirements())
    n_policy = len(distilled.policy_requirements())
    n_interior = len(distilled.interior_requirements())
    covered = sum(1 for v in verdicts if v.covered == "yes")
    recall = (covered / n) if n else 0.0

    reconstructed = back_translate(llm, protocol_text)
    original_md = distilled.to_markdown(include_policy=False)
    comparison = (compare_fn(original_md, reconstructed) if compare_fn
                  else compare_intents(llm, original_md, reconstructed))
    comparison.setdefault("scorer", "built-in comparator prompt")
    comparison.setdefault("judged_by", getattr(llm, "label", "?"))
    backtranslation = {"reconstructed": reconstructed, **comparison}

    gold_equivalent: Optional[bool] = None
    if gold_protocol is not None and bisim_fn is not None:
        gold_equivalent, _reason = bisim_fn(protocol_text, gold_protocol)

    ranking = _ranked_stjp_score(distilled, protocol_text, verdicts,
                                topology_policy=topology_policy)
    faithful, rule, must_scope = _decision(
        distilled, verdicts, ungrounded, backtranslation,
        ranking, policy, gold_equivalent)
    # TWO DIMENSIONS, reported separately, because they are satisfied by
    # different parts of the artifact and conflating them produced a single
    # number nobody could act on. "16% faithful" hid the real finding: the
    # INTERACTIONS were largely right and the VALUE GUARDS were absent.
    #
    #   structure  ordering / authorization / branch / termination / role
    #              — what the protocol's shape can express
    #   values     value requirements — only the .refn guard sidecar can
    #              express these; no arrangement of messages will do
    STRUCTURE_KINDS = ("ordering", "authorization", "branch", "termination",
                       "role", "other")
    by_rid = {r.rid: r for r in distilled.requirements}
    dims: dict[str, dict[str, int]] = {}
    for v in verdicts:
        req = by_rid.get(v.rid)
        if req is None or req.kind in distilled.UNGRADED_KINDS:
            continue
        dim = "values" if req.kind == "value" else "structure"
        d = dims.setdefault(dim, {"yes": 0, "partial": 0, "no": 0})
        d[v.covered if v.covered in d else "no"] += 1
    for dim, d in dims.items():
        total = sum(d.values()) or 1
        d["total"] = sum(d.values())
        d["recall_pct"] = round(d["yes"] / total * 100)
    # Per-kind detail, so a reader can see WHICH kind of requirement failed.
    per_kind: dict[str, dict[str, int]] = {}
    for v in verdicts:
        req = by_rid.get(v.rid)
        if req is None or req.kind in distilled.UNGRADED_KINDS:
            continue
        k = per_kind.setdefault(req.kind, {"yes": 0, "partial": 0, "no": 0})
        k[v.covered if v.covered in k else "no"] += 1

    report = FaithfulnessReport(
        coverage=verdicts, recall=recall, ungrounded=ungrounded,
        backtranslation=backtranslation, gold_equivalent=gold_equivalent,
        faithful=faithful, rule=rule)
    # The share of the checklist that is genuinely coordination. A low
    # figure is a fact about the DOCUMENT, not a failure of the drafter,
    # and reporting recall without it invites the wrong conclusion.
    report.scope = {"graded": n, "policy": n_policy, "interior": n_interior,
                    "typed_surface_ratio":
                        round(distilled.typed_surface_ratio(), 3),
                    **must_scope,
                    "all_recall_pct": round(recall * 100),
                    "dimensions": dims, "per_kind": per_kind,
                    "ranking": ranking,
                    "scoring_policy": policy,
                    "by_priority": _by_priority(verdicts, distilled),
                    "guards_emitted": bool(guards_text),
                    "note": "`dimensions` splits what the protocol SHAPE can "
                            "express from what only a refinement guard can. "
                            "A low overall recall with high structure recall "
                            "means the interactions are right and the value "
                            "guards are missing — a different repair from a "
                            "wrong interaction."}
    return report


def run_seam_panel(intent_text: str, protocol_text: str, cache_dir=None):
    """Optional bridge to the calibrated seam_bench judge panel (J-fwd /
    J-back / J-probe; requires ANTHROPIC_API_KEY). Returns the PanelResult,
    or None with a printed reason when the panel cannot run here. Kept
    lazy: the loop must stay usable in environments without the Anthropic
    SDK or key."""
    import os
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("run_seam_panel: ANTHROPIC_API_KEY not set - skipping panel.")
        return None
    try:
        import anthropic
        from pathlib import Path
        from experiments.seam_bench.judge.cache import VerdictCache
        from experiments.seam_bench.judge.run_panel import judge_case
    except Exception as e:  # pragma: no cover - environment-dependent
        print(f"run_seam_panel: panel unavailable ({e}) - skipping.")
        return None
    cache = VerdictCache(Path(cache_dir) if cache_dir
                         else Path("experiments/intent_loop/.panel_cache"))
    result, _verdicts, _payload = judge_case(anthropic.Anthropic(), cache,
                                             intent_text, protocol_text)
    return result
