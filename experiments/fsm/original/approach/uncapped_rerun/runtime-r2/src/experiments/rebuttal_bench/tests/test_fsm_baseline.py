import asyncio
import copy
import json
import hashlib

import pytest

from experiments.rebuttal_bench.fsm_harness import decode, execute
from experiments.rebuttal_bench.fsm_worker import check_source, validate_result
from experiments.rebuttal_bench.fsm_prompt import SYSTEM
from experiments.rebuttal_bench.fsm_material import ReviewMaterial
from experiments.rebuttal_bench.fsm_audit import CHECKLIST, decode as decode_audit
from experiments.rebuttal_bench.fsm_source import python_source


def test_controller_cannot_import_coordination_or_access_host():
    check_source("import re\nfrom decimal import Decimal\nx = {'phase': 0}")
    for source in ("import os", "from stjp_core.monitor import monitor",
                   "import protoguard_maf.engine", "open('/tmp/key')", "x.__class__"):
        with pytest.raises(ValueError):
            check_source(source)
    assert "original C1 skills" in SYSTEM
    assert "seven repair drafts" in SYSTEM


def test_submission_comment_may_precede_the_optional_code_fence():
    expected = "# SUBMIT\nx = 1\n"
    assert python_source("# SUBMIT\n```python\nx = 1\n```") == expected
    assert python_source("```python\n# SUBMIT\nx = 1\n```") == expected
    assert python_source(expected) == expected
    with pytest.raises(ValueError):
        python_source("# SUBMIT\n```python\nx = 1")
    with pytest.raises(SyntaxError):
        python_source("# SUBMIT\n```python\nx = (\n```")


def test_role_identity_and_envelope_are_harness_owned():
    result = decode('{"sender":"Fake","send_to":"B","label":"Offer","payload":10}', "A", ["A", "B"])
    assert result == [{"sender": "A", "receiver": "B", "label": "Offer", "payload": "10"}]
    for text in ('{"send_to":"Other","label":"Offer"}', '{"label":"WAIT"}',
                 '{"send_to":"B","label":"Offer","payload":{}}'):
        with pytest.raises(ValueError):
            decode(text, "A", ["A", "B"])
    with pytest.raises(ValueError):
        validate_result("eligible_roles", ["A", "A"], ["A", "B"])


def test_skill_agent_names_and_multiple_receivers_resolve_to_declared_roles():
    roles = ["Commander", "Auditor", "DepSurgeon", "ClassSurgeon"]
    assert decode('{"send_to":"react18-auditor","label":"start","payload":"x"}', "Commander", roles)[0]["receiver"] == "Auditor"
    assert decode('{"send_to":"react18-dep-surgeon","label":"go"}', "Commander", roles)[0]["receiver"] == "DepSurgeon"
    with pytest.raises(ValueError, match="Commander, Auditor"):
        decode('{"send_to":"react18-surgeon","label":"go"}', "Commander", roles)
    split = decode('{"send_to":"Auditor, DepSurgeon","label":"a,b","payload":"p"}', "Commander", roles)
    assert [(e["receiver"], e["label"]) for e in split] == [("Auditor", "a"), ("DepSurgeon", "b")]


class Controller:
    def __init__(self):
        self.observed = []

    async def call(self, operation, *arguments):
        if operation == "initial_state":
            assert "review_material" not in arguments[0]
            return {"phase": 0}
        if operation == "is_terminal":
            return {"complete": arguments[0]["phase"] == 2, "outcome": "done"}
        if operation == "eligible_roles":
            return ["A"] if arguments[0]["phase"] == 0 else ["B"]
        if operation == "action_request":
            return "Send the next real business message."
        state, message = arguments
        self.observed.append(copy.deepcopy(state))
        if message["payload"] == "bad":
            state["phase"] = 100
            return {"accepted": False, "reason": "bad value", "state": state}
        return {"accepted": True, "reason": "", "state": {"phase": state["phase"] + 1}}


class Calls:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.roles, self.prompts = [], []

    async def ask(self, role, system, prompt, **kwargs):
        self.roles.append(role)
        self.prompts.append(prompt)
        return {"text": json.dumps(next(self.replies)), "conversation_id": "c", "response_id": str(len(self.roles))}


def test_fixed_harness_eligibility_rejection_isolation_and_atomic_delivery():
    controller = Controller()
    calls = Calls([{"send_to": "B", "label": "x", "payload": "bad"},
                   {"send_to": "B", "label": "x", "payload": "good"},
                   {"send_to": "A", "label": "y", "payload": "finished"}])
    journal = []
    result = asyncio.run(execute(
        controller=controller, case={"roles": ["A", "B"], "system_prompts": {"A": "skill A", "B": "skill B"}},
        calls=calls, journal=lambda kind, **value: journal.append((kind, value)),
        max_messages=2, config={"roles": ["A", "B"]}))
    assert calls.roles == ["A", "A", "B"]
    assert controller.observed == [{"phase": 0}, {"phase": 0}, {"phase": 1}]
    assert [event["payload"] for event in result["messages"]] == ["good", "finished"]
    assert result["outcome"] == "controller_terminal"
    assert len(result["rejections"]) == 1
    assert "bad value" in calls.prompts[1]


def test_repeated_nondelivery_passes_the_turn_then_stops_after_twice_the_roles():
    calls = Calls([{"label": "WAIT"}] * 5)
    result = asyncio.run(execute(
        controller=Controller(), case={"roles": ["A", "B"], "system_prompts": {"A": "a", "B": "b"}},
        calls=calls, journal=lambda *args, **kw: None, max_messages=3, config={}))
    assert result["outcome"] == "nondelivery_budget_exhausted"
    assert result["messages"] == []
    assert len(result["rejections"]) == 5


def test_rejected_role_does_not_block_other_eligible_roles():
    class Both(Controller):
        async def call(self, operation, *arguments):
            if operation == "eligible_roles":
                return ["A", "B"]
            if operation == "is_terminal":
                return {"complete": arguments[0]["phase"] == 1, "outcome": "done"}
            return await super().call(operation, *arguments)
    calls = Calls([{"label": "WAIT"}, {"send_to": "A", "label": "Message", "payload": "good"}])
    result = asyncio.run(execute(
        controller=Both(), case={"roles": ["A", "B"], "system_prompts": {"A": "a", "B": "b"}},
        calls=calls, journal=lambda *args, **kw: None, max_messages=3, config={}))
    assert calls.roles == ["A", "B"]
    assert result["outcome"] == "controller_terminal"
    assert "Coordination request from the team controller" in calls.prompts[0]


def test_author_prompt_resolves_conflicting_waits_from_the_intent():
    assert "Resolve them from the business intent" in SYSTEM
    assert "Expose a remaining deadlock" not in SYSTEM


def test_cut_off_author_reply_is_continued_before_parsing():
    from experiments.rebuttal_bench.fsm_campaign import ask_author

    class Author:
        def __init__(self):
            self.prompts = []
            self.replies = iter([("```python\nx = (1,\n", "incomplete"), ("```python\n 2)\n```", "completed")])

        async def ask(self, role, system, prompt, **kwargs):
            self.prompts.append(prompt)
            text, status = next(self.replies)
            return {"text": text, "status": status, "response_id": str(len(self.prompts)), "usage": {}}

    calls = Author()
    raw, parts = asyncio.run(ask_author(calls, "REQUEST"))
    assert [part["status"] for part in parts] == ["incomplete", "completed"]
    assert "Continue exactly where the reply stopped" in calls.prompts[1]
    assert python_source(raw) == "x = (1,\n 2)\n"


def test_source_assessment_requires_all_obligations_and_valid_verdicts():
    result = {"obligations": {key: {"verdict": "not_assessable", "reason": "State space unresolved"}
                              for key in CHECKLIST}}
    assert decode_audit(json.dumps(result)) == result
    result["obligations"].pop("C03")
    with pytest.raises(ValueError):
        decode_audit(json.dumps(result))


def test_round_robin_among_continuously_eligible_roles():
    class Concurrent(Controller):
        async def call(self, operation, *arguments):
            if operation == "initial_state":
                return {"phase": 0}
            if operation == "is_terminal":
                return {"complete": arguments[0]["phase"] == 4, "outcome": "done"}
            if operation == "eligible_roles":
                return ["A", "B"]
            return await super().call(operation, *arguments)
    calls = Calls([{"send_to": "B" if i % 2 == 0 else "A", "label": "Message", "payload": "good"}
                   for i in range(4)])
    result = asyncio.run(execute(
        controller=Concurrent(), case={"roles": ["A", "B"], "system_prompts": {"A": "a", "B": "b"}},
        calls=calls, journal=lambda *args, **kw: None, max_messages=4, config={}))
    assert calls.roles == ["A", "B", "A", "B"]
    assert result["outcome"] == "controller_terminal"


def test_fixture_revision_requires_actual_directive_and_keeps_role_scope():
    text = "Shared world facts.\n## Quality evidence\nQuality facts.\n## Security evidence\nPrivate facts.\n"
    fixture = {"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest()}
    material = ReviewMaterial({"artifact_rounds": [fixture, fixture],
                               "artifact_scoping": {"QualityReviewer": "## Quality evidence",
                                                    "SecurityReviewer": "## Security evidence"}})
    assert material.material("QualityReviewer", []) == ""
    for role in ("QualityReviewer", "SecurityReviewer", "QualityReviewer"):
        material.delivered({"sender": "Author", "receiver": role, "step": 1}, [])
    assert material.round == 1
    supplied = material.material("QualityReviewer", [])
    assert "Shared world facts." in supplied
    assert "Quality facts." in supplied
    assert "Private facts." not in supplied
    material.delivered({"sender": "Merger", "receiver": "Author", "label": "Decision",
                        "payload": "Revise: one blocker. Do not deploy.", "step": 2}, [])
    assert material.round == 2
    assert material.material("QualityReviewer", []) == ""


def test_truncated_output_is_not_delivered_even_if_its_partial_json_parses():
    class Truncated(Calls):
        async def ask(self, *args, **kwargs):
            response = await super().ask(*args, **kwargs)
            response["status"] = "incomplete" if len(self.roles) == 1 else "completed"
            return response
    calls = Truncated([{"send_to": "B", "label": "Message", "payload": "good"}] * 2)
    controller = Controller()
    result = asyncio.run(execute(
        controller=controller, case={"roles": ["A", "B"], "system_prompts": {"A": "a", "B": "b"}},
        calls=calls, journal=lambda *args, **kw: None, max_messages=1, config={}))
    assert calls.roles == ["A", "A"]
    assert len(result["messages"]) == 1 and len(result["rejections"]) == 1
    assert controller.observed == [{"phase": 0}]


def test_active_time_budget_excludes_own_admission_queueing():
    from experiments.rebuttal_bench.fsm_campaign import ActiveTimeExhausted, within_active_time

    class Queue:
        queued_seconds = 0.0

    async def work(calls, seconds):
        calls.queued_seconds = seconds  # all elapsed time was spent queued
        await asyncio.sleep(seconds)
        return "done"

    queued = Queue()
    assert asyncio.run(within_active_time(work(queued, 0.3), queued, 0.2)) == "done"

    async def busy():
        await asyncio.sleep(1)
    with pytest.raises(ActiveTimeExhausted):
        asyncio.run(within_active_time(busy(), Queue(), 0.1))


def test_revision_labels_and_resubmission_advance_the_review_round():
    text = "World.\n## Quality evidence\nQ1.\n"
    fixture = {"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest()}
    scenario = {"artifact_rounds": [fixture, fixture], "artifact_scoping": {"QualityReviewer": "## Quality evidence"}}
    labelled = ReviewMaterial(scenario)
    labelled.delivered({"sender": "Author", "receiver": "QualityReviewer", "step": 1}, [])
    labelled.delivered({"sender": "Merger", "receiver": "Author", "label": "correction_requested",
                        "payload": "Exactly one NO received. Revision required.", "step": 2}, [])
    assert labelled.round == 2
    resubmitted = ReviewMaterial(scenario)
    resubmitted.delivered({"sender": "Author", "receiver": "QualityReviewer", "step": 1}, [])
    resubmitted.delivered({"sender": "Merger", "receiver": "Author", "label": "decision",
                           "payload": "One NO: please fix the cycle.", "step": 2}, [])
    assert resubmitted.round == 1
    resubmitted.delivered({"sender": "Author", "receiver": "QualityReviewer", "step": 3}, [])
    assert resubmitted.round == 2 and resubmitted.assigned["QualityReviewer"][0] == 2
    approved = ReviewMaterial(scenario)
    approved.delivered({"sender": "Author", "receiver": "QualityReviewer", "step": 1}, [])
    approved.delivered({"sender": "Author", "receiver": "QualityReviewer", "step": 2}, [])
    assert approved.round == 1


def test_material_receipt_survives_a_later_execution_exception():
    class FailingCalls(Calls):
        async def ask(self, *args, **kwargs):
            if self.roles:
                raise RuntimeError("provider failed after artifact delivery")
            return await super().ask(*args, **kwargs)

    text = "World.\n## Evidence\nCurrent facts.\n"
    records = []
    # This uses the real Author-triggered artifact delivery path.
    class AuthorController(Controller):
        async def call(self, operation, *arguments):
            if operation == "eligible_roles":
                return ["Author"] if arguments[0]["phase"] == 0 else ["B"]
            return await super().call(operation, *arguments)

    fixture = {"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest()}
    with pytest.raises(RuntimeError, match="provider failed"):
        asyncio.run(execute(
            controller=AuthorController(),
            case={"roles": ["Author", "B"], "system_prompts": {"Author": "a", "B": "b"}},
            calls=FailingCalls([{"send_to": "B", "label": "start", "payload": "good"}]),
            journal=lambda kind, **value: records.append({"kind": kind, **value}),
            max_messages=3,
            config={"review_material": {"artifact_rounds": [fixture],
                                         "artifact_scoping": {"B": "## Evidence"}}}))
    receipt = next(r["delivery"] for r in records if r["kind"] == "review_material")
    assert receipt["artifact_sha256"] == fixture["sha256"]
    assert receipt["role"] == "B" and receipt["trigger_step"] == 1
