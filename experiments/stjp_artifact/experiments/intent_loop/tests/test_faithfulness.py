from __future__ import annotations

import json

from experiments.intent_loop import mockdata
from experiments.intent_loop.faithfulness import (back_translate,
                                                  check_requirement_coverage,
                                                  evaluate_faithfulness,
                                                  rerank_faithfulness_report,
                                                  SCORING_POLICY_VERSION)
from experiments.intent_loop.llm import MockChat
from experiments.intent_loop.schema import DistilledIntent, Requirement


def _distilled() -> DistilledIntent:
    raw = json.loads(mockdata.INTERROGATOR_DONE)["distilled"]
    return DistilledIntent.from_dict(raw)


def test_faithful_episode_aggregates_true():
    llm = MockChat(mockdata.EVAL_SCRIPT)
    report = evaluate_faithfulness(llm, _distilled(), mockdata.FIXED_DRAFT)
    assert report.recall == 1.0
    assert report.ungrounded == []
    assert report.backtranslation["score"] == 92
    assert report.faithful
    assert report.gold_equivalent is None
    ranking = report.scope["ranking"]
    assert ranking["overall_coverage_pct"] == 100
    assert ranking["roles"]["score_pct"] == 100
    assert ranking["directions"]["score_pct"] == 100
    assert ranking["interaction_constraints"]["score_pct"] == 100


def test_missing_requirement_fails_verdict():
    coverage = json.loads(mockdata.COVERAGE_REPLY)
    coverage["verdicts"] = coverage["verdicts"][:-1]  # drop R5's verdict
    llm = MockChat([json.dumps(coverage), mockdata.BACKTRANSLATION_REPLY,
                    mockdata.COMPARE_REPLY])
    report = evaluate_faithfulness(llm, _distilled(), mockdata.FIXED_DRAFT)
    # Unverdicted requirement counts as a miss, never a free pass.
    r5 = next(v for v in report.coverage if v.rid == "R5")
    assert r5.covered == "no"
    assert report.recall == 0.8
    assert not report.faithful


def test_direction_ranking_detects_a_reversed_handover():
    from experiments.intent_loop.schema import Interaction
    distilled = _distilled()
    distilled.interactions = [
        Interaction("I1", "Requester", "Analyst", "request"),
    ]
    reversed_protocol = """global protocol Reversed(
        role Requester, role Analyst, role Approver) {
        WrongWay(String) from Analyst to Requester;
        ApproverNotified(String) from Analyst to Approver;
    }"""
    report = evaluate_faithfulness(
        MockChat(mockdata.EVAL_SCRIPT), distilled, reversed_protocol)

    directions = report.scope["ranking"]["directions"]
    assert directions["recall_pct"] == 0
    assert "I1" in directions["missing_interactions"]
    assert "analyst -> requester" in directions["unexpected_pairs"]
    assert not report.faithful


def test_low_backtranslation_score_fails_verdict():
    llm = MockChat([mockdata.COVERAGE_REPLY, mockdata.BACKTRANSLATION_REPLY,
                    json.dumps({"score": 40, "missing": ["the audit rule"],
                                "added": []})])
    report = evaluate_faithfulness(llm, _distilled(), mockdata.FIXED_DRAFT)
    assert report.recall == 1.0
    assert not report.faithful


def test_back_translator_never_sees_the_intent():
    llm = MockChat([mockdata.BACKTRANSLATION_REPLY])
    back_translate(llm, mockdata.FIXED_DRAFT)
    stage, system, user = llm.calls[0]
    assert stage == "backtranslate"
    combined = system + user
    # The intent/mission text must be absent from everything the
    # back-translator was shown (the J-back isolation property).
    assert "quarterly report workflow" not in combined.lower()
    assert "mission" not in combined.lower()


def test_policy_requirements_are_reported_not_scored():
    """A separation-of-duties rule ("the approver and the payer must be
    different people") cannot be expressed as a session type. It must not
    be sent to the coverage checker, must not drag recall down, and must
    still appear in the report as a deployment-layer obligation."""
    distilled = _distilled()
    distilled.requirements.append(Requirement(
        rid="R6", kind="policy",
        text="The Approver and the Analyst must be different people.",
        who=["Approver", "Analyst"], source="answer"))
    llm = MockChat(mockdata.EVAL_SCRIPT)
    report = evaluate_faithfulness(llm, distilled, mockdata.FIXED_DRAFT)

    # The checker never saw the policy requirement.
    _stage, _system, coverage_user = llm.calls[0]
    assert "different people" not in coverage_user
    # It is reported, but excluded from recall — so the verdict still stands.
    r6 = next(v for v in report.coverage if v.rid == "R6")
    assert r6.covered == "out_of_scope"
    assert report.recall == 1.0
    assert report.faithful
    assert "Reported but NOT scored: 1 policy" in report.rule
    assert report.scope["policy"] == 1 and report.scope["graded"] == 5


def test_policy_requirements_excluded_from_backtranslation_reference():
    distilled = _distilled()
    distilled.requirements.append(Requirement(
        rid="R6", kind="policy",
        text="The Approver and the Analyst must be different people.",
        who=[], source="answer"))
    md = distilled.to_markdown(include_policy=False)
    assert "different people" not in md
    assert "different people" in distilled.to_markdown()


def test_interaction_payloads_and_cardinality_reach_the_spec():
    """Payload constraints and repeat bounds must survive into the text the
    drafter is given — a constraint that never reaches the prompt is a rule
    nothing will enforce."""
    from experiments.intent_loop.schema import Field, Interaction
    d = _distilled()
    d.interactions = [
        Interaction(iid="I1", sender="Analyst", receiver="Approver",
                    what="the analysis for sign-off", when="after review",
                    carries=[Field("amount", "double", "greater than 500"),
                             Field("justification", "string", "non-empty")],
                    cardinality="at most 3 times"),
        Interaction(iid="I2", sender="Approver", receiver="Analyst",
                    what="a rejection", optional=True,
                    cardinality="unbounded"),
    ]
    md = d.to_markdown()
    assert "Analyst → Approver" in md
    assert "amount: double (greater than 500)" in md
    assert "how often: at most 3 times" in md
    # The constraints are also collected as guard material.
    assert [f.name for _iid, f in d.value_constraints()] == ["amount",
                                                             "justification"]
    assert "compile to refinement guards" in md
    # An unbounded repeat is surfaced, not silently accepted.
    assert [i.iid for i in d.unbounded_repeats()] == ["I2"]


def test_drafter_asks_for_guards_only_when_constraints_exist():
    from experiments.intent_loop.drafter_llm import ChatDrafter
    from experiments.seam_bench.t0.drafter import GUARD_SIDECAR_SENTINEL
    plain = MockChat([mockdata.FIXED_DRAFT])
    ChatDrafter(plain).draft("a spec with no constraints", 1)
    assert GUARD_SIDECAR_SENTINEL not in plain.calls[0][1]

    withc = MockChat([mockdata.FIXED_DRAFT])
    ChatDrafter(withc).draft(
        "spec\n### Value constraints these payloads must satisfy "
        "(compile to refinement guards)\n- I1.amount: > 500", 1)
    assert GUARD_SIDECAR_SENTINEL in withc.calls[0][1]


def test_value_requirement_requires_guards_without_interaction_constraint():
    from experiments.intent_loop.drafter_llm import ChatDrafter
    from experiments.seam_bench.t0.drafter import GUARD_SIDECAR_SENTINEL
    d = _distilled()
    d.requirements.append(Requirement(
        rid="R6", kind="value", text="The amount must exceed 500.",
        who=["Analyst"], source="document", priority="must"))
    assert not d.value_constraints()
    assert d.requires_guard_sidecar()

    chat = MockChat([mockdata.FIXED_DRAFT])
    ChatDrafter(chat, require_guard_sidecar=True).draft(d.to_markdown(), 1)
    assert GUARD_SIDECAR_SENTINEL in chat.calls[0][1]


def test_interior_requirements_are_reported_not_graded():
    """Intra-role procedure ("open that cell and fix the syntax") crosses no
    role boundary. Grading a protocol on it made recall report a failure of
    the drafter where the honest reading is "most of this document is not
    coordination"."""
    d = _distilled()
    d.requirements.append(Requirement(
        rid="R6", kind="interior",
        text="Open the failing cell only and fix its syntax.",
        who=["Analyst"], source="document"))
    llm = MockChat(mockdata.EVAL_SCRIPT)
    report = evaluate_faithfulness(llm, d, mockdata.FIXED_DRAFT)

    _stage, _system, coverage_user = llm.calls[0]
    assert "fix its syntax" not in coverage_user   # never sent to the checker
    r6 = next(v for v in report.coverage if v.rid == "R6")
    assert r6.covered == "out_of_scope"
    assert report.recall == 1.0 and report.faithful
    assert report.scope["interior"] == 1
    assert report.scope["graded"] == 5
    # 5 of 6 requirements are genuinely coordination.
    assert report.scope["typed_surface_ratio"] == round(5 / 6, 3)
    assert "intra-role interior" in report.rule


def test_joins_and_shared_resources_are_surfaced():
    from experiments.intent_loop.schema import (Interaction, Resource,
                                                SessionInvariant)
    d = _distilled()
    d.interactions = [
        Interaction(iid="I1", sender="A", receiver="B", what="x"),
        Interaction(iid="I2", sender="C", receiver="B", what="y"),
        Interaction(iid="I3", sender="B", receiver="A", what="verify",
                    waits_for=["I1", "I2"]),
    ]
    d.resources = [Resource("config.yaml", "file", "shared-write",
                            "one writer at a time"),
                   Resource("hive_table", "table", "read")]
    d.invariants = [SessionInvariant("repair_rounds", "<= 3",
                                     resets_on="pair accepted",
                                     on_breach="STOP and report")]
    assert [i.iid for i in d.joins()] == ["I3"]
    assert [r.name for r in d.shared_write_resources()] == ["config.yaml"]
    md = d.to_markdown()
    assert "waits for ALL of: I1, I2" in md
    assert "Joins" in md and "deadlocks" in md
    assert "shared-write" in md
    assert "repair_rounds" in md and "<= 3" in md


def test_distilled_intent_roundtrip_preserves_phase_two_inputs():
    from experiments.intent_loop.schema import (Field, Goal, Interaction,
                                                Resource, SessionInvariant)
    d = _distilled()
    d.roles[0].update({"kind": "tool", "must_not": ["approve its own work"]})
    d.goals = [Goal("G1", "The request is approved", marker="I1",
                    predicate="approved is true", final=True)]
    d.interactions = [Interaction(
        iid="I1", sender="Analyst", receiver="Approver",
        what="approval request",
        carries=[Field("amount", "double", "greater than 500")],
        cardinality="exactly once", waits_for=["I0"])]
    d.resources = [Resource("ledger", "table", "shared-write",
                            "one writer at a time")]
    d.invariants = [SessionInvariant("retries", "<= 3", "approval",
                                     "stop")]
    d.non_goals = ["Do not issue payment"]
    d.provenance = {"approved_by": "human"}

    restored = type(d).from_dict(d.to_dict())

    assert restored.to_dict() == d.to_dict()
    assert restored.value_constraints()[0][1].constraint == "greater than 500"


def test_gold_equivalence_uses_injected_bisim():
    calls = []
    def fake_bisim(a, b):
        calls.append((a, b))
        return True, "structurally equivalent"
    llm = MockChat(mockdata.EVAL_SCRIPT)
    report = evaluate_faithfulness(llm, _distilled(), mockdata.FIXED_DRAFT,
                                   gold_protocol="gold text",
                                   bisim_fn=fake_bisim)
    assert report.gold_equivalent is True
    assert calls == [(mockdata.FIXED_DRAFT, "gold text")]


def _expect_value_error(fn):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError("malformed evidence must raise ValueError")


def test_one_missing_critical_requirement_cannot_hide_in_high_recall():
    for state in ("no", "partial", "missing"):
        d = _distilled()
        d.requirements = [
            Requirement(f"R{i}", "authorization", f"Obligation {i}",
                        priority="must") for i in range(101)]
        rows = [{"rid": r.rid, "covered": "yes", "evidence": "approved"}
                for r in d.requirements]
        if state == "missing":
            rows.pop()
        else:
            rows[-1]["covered"] = state
        for topology in ("exact", "diagnostic"):
            report = evaluate_faithfulness(
                MockChat([json.dumps({"verdicts": rows, "ungrounded": []}),
                          mockdata.BACKTRANSLATION_REPLY,
                          mockdata.COMPARE_REPLY]),
                d, mockdata.FIXED_DRAFT, topology_policy=topology)
            assert report.scope["ranking"]["interaction_constraints"]["score_pct"] >= 99
            assert report.scope["must_unmet"] == ["R100"]
            assert not report.faithful
            assert not rerank_faithfulness_report(
                d, mockdata.FIXED_DRAFT, report.to_dict())["faithful"]


def test_diagnostic_topology_accepts_grounded_elaboration_and_missing_shoulds():
    from experiments.intent_loop.schema import Interaction
    d = _distilled()
    d.requirements[0].priority = "must"
    d.interactions = [Interaction("I1", "Requester", "Analyst", "request")]
    rows = [{"rid": r.rid, "covered": "yes" if i == 0 else "no",
             "evidence": "requirement-grounded"} for i, r in enumerate(d.requirements)]
    protocol = mockdata.FIXED_DRAFT.replace(
        "role Approver", "role Approver, role Observer").rstrip()
    protocol = protocol[:-1] + "\nNotice(String) from Analyst to Observer;\n}"
    replies = [json.dumps({"verdicts": rows, "ungrounded": []}),
               mockdata.BACKTRANSLATION_REPLY, mockdata.COMPARE_REPLY]
    report = evaluate_faithfulness(MockChat(replies), d, protocol,
                                   topology_policy="diagnostic")
    exact = evaluate_faithfulness(MockChat(replies), d, protocol)
    assert report.faithful and not exact.faithful
    assert report.scope["ranking"]["roles"]["unexpected"] == ["Observer"]
    assert report.scope["ranking"]["directions"]["unexpected_pairs"]
    constraints = report.scope["ranking"]["interaction_constraints"]
    assert constraints["score_pct"] < 90
    assert constraints["minimum_for_faithful_pct"] is None
    assert "diagnostic only" in report.rule and ">= 90%" not in report.rule
    assert report.scope["scoring_policy"]["version"] == SCORING_POLICY_VERSION


def test_coverage_rejects_duplicate_unknown_and_malformed_verdicts():
    good = {"rid": "R1", "covered": "yes", "evidence": "Request"}
    malformed = [
        [good, good],
        [{"rid": "UNKNOWN", "covered": "yes"}],
    ]
    malformed += [[{"rid": "R1", "covered": state}]
                  for state in ("YES", "maybe", "out_of_scope", None, True, 1, [])]
    malformed += [[{"rid": "R1"}], [None], {"R1": "yes"},
                  [{"rid": "R1", "covered": "yes", "evidence": []}]]
    for rows in malformed:
        _expect_value_error(lambda: check_requirement_coverage(
            MockChat([json.dumps({"verdicts": rows, "ungrounded": []})]),
            _distilled(), mockdata.FIXED_DRAFT))
    _expect_value_error(lambda: check_requirement_coverage(
        MockChat([json.dumps({"verdicts": [good], "ungrounded": "none"})]),
        _distilled(), mockdata.FIXED_DRAFT))
    verdicts, _ = check_requirement_coverage(
        MockChat(['{"verdicts": [], "ungrounded": []}']),
        _distilled(), mockdata.FIXED_DRAFT)
    assert len(verdicts) == 5 and all(v.covered == "no" for v in verdicts)


def test_backtranslation_strips_comments_but_preserves_recursion_and_predicates():
    from experiments.seam_bench.t0.drafter import GUARD_SIDECAR_SENTINEL
    protocol = '''// SECRET document intent
/* SECRET2
=== REFN ===
SECRET3 */
module Repeat;
data <java> "https://example.test/type" from "rt.jar" as String;
global protocol Repeat(role A, role B) {
    rec LOOP {
        choice at A {
            Retry(String) from A to B; // SECRET4
            continue LOOP;
        } or {
            Done(String) from A to B;
        }
    }
}
=== REFN ===
# SECRET5
[A -> B : Retry]
type: str
require: x == "https://example.test/#fragment"
require: len(x) // 2 > 0
'''
    chat = MockChat(["reconstruction"])
    back_translate(chat, protocol)
    sent = chat.calls[0][2]
    assert "SECRET" not in sent
    assert sent.count(GUARD_SIDECAR_SENTINEL) == 1
    assert sent.count("rec LOOP") == sent.count("continue LOOP;") == 1
    assert sent.count("Retry(String) from A to B;") == 1
    assert "Done(String) from A to B;" in sent and "} or {" in sent
    assert '"https://example.test/type"' in sent
    assert 'require: x == "https://example.test/#fragment"' in sent
    assert "require: len(x) // 2 > 0" in sent
    coverage_chat = MockChat([mockdata.COVERAGE_REPLY])
    check_requirement_coverage(coverage_chat, _distilled(), protocol)
    assert "SECRET" not in coverage_chat.calls[0][2]
    assert "require: len(x) // 2 > 0" in coverage_chat.calls[0][2]
    assert "<Label>.<field> ::" not in coverage_chat.calls[0][1]
    assert "[Sender -> Receiver : Label]" in coverage_chat.calls[0][1]


def test_reranking_preserves_policy_threshold_and_original_report():
    report = evaluate_faithfulness(
        MockChat(mockdata.EVAL_SCRIPT), _distilled(), mockdata.FIXED_DRAFT,
        topology_policy="diagnostic", backtranslation_threshold=95)
    saved = report.to_dict()
    before = json.dumps(saved, sort_keys=True)
    reranked = rerank_faithfulness_report(
        _distilled(), mockdata.FIXED_DRAFT, saved)
    assert not report.faithful and not reranked["faithful"]
    assert reranked["rule"] == report.rule
    assert reranked["scope"]["scoring_policy"] == report.scope["scoring_policy"]
    assert json.dumps(saved, sort_keys=True) == before
    changed = rerank_faithfulness_report(
        _distilled(), mockdata.FIXED_DRAFT, saved,
        backtranslation_threshold=80)
    assert changed["faithful"] and ">= 80 " in changed["rule"]
    assert changed["scope"]["reranking"]["previous_faithful"] is False
    assert changed["scope"]["reranking"]["threshold_source"] == "override"
    legacy = {**saved, "scope": {}, "rule": "faithful iff back-translation >= 95"}
    migrated = rerank_faithfulness_report(
        _distilled(), mockdata.FIXED_DRAFT, legacy)
    assert not migrated["faithful"]
    assert migrated["scope"]["scoring_policy"]["backtranslation_threshold"] == 95
    assert migrated["scope"]["reranking"]["previous_policy"]["version"] == "unversioned"
    assert migrated["scope"]["reranking"]["threshold_source"] == "legacy rule"


def test_reranking_rejects_duplicate_verdicts_and_fails_scoped_out_must():
    d = _distilled()
    d.requirements[0].priority = "must"
    report = evaluate_faithfulness(
        MockChat(mockdata.EVAL_SCRIPT), d, mockdata.FIXED_DRAFT,
        topology_policy="diagnostic").to_dict()
    duplicate = {**report, "coverage": report["coverage"] + [report["coverage"][0]]}
    _expect_value_error(lambda: rerank_faithfulness_report(
        d, mockdata.FIXED_DRAFT, duplicate))
    report["coverage"][0]["covered"] = "out_of_scope"
    reranked = rerank_faithfulness_report(d, mockdata.FIXED_DRAFT, report)
    assert not reranked["faithful"]
    assert reranked["scope"]["must_unmet"] == ["R1"]


def test_semantic_additions_block_and_gold_equivalence_is_informational():
    added = json.dumps({"score": 100, "missing": [], "added": ["issue payment"]})
    report = evaluate_faithfulness(
        MockChat([mockdata.COVERAGE_REPLY, mockdata.BACKTRANSLATION_REPLY, added]),
        _distilled(), mockdata.FIXED_DRAFT, topology_policy="diagnostic")
    assert not report.faithful
    coverage = json.loads(mockdata.COVERAGE_REPLY)
    coverage["ungrounded"] = ["an unrequested payment"]
    report = evaluate_faithfulness(
        MockChat([json.dumps(coverage), mockdata.BACKTRANSLATION_REPLY,
                  mockdata.COMPARE_REPLY]),
        _distilled(), mockdata.FIXED_DRAFT, topology_policy="diagnostic")
    assert not report.faithful
    for exact in (False, True):
        report = evaluate_faithfulness(
            MockChat(mockdata.EVAL_SCRIPT), _distilled(), mockdata.FIXED_DRAFT,
            topology_policy="diagnostic", gold_protocol="reference",
            bisim_fn=lambda a, b: (False, "different topology"),
            exact_reconstruction=exact)
        assert report.gold_equivalent is False
        assert report.faithful is (not exact)
        assert report.scope["scoring_policy"]["gold_role"] == (
            "required" if exact else "informational")
        assert rerank_faithfulness_report(
            _distilled(), mockdata.FIXED_DRAFT, report.to_dict())["faithful"] is (not exact)
