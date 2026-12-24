from __future__ import annotations

from experiments.intent_loop import mockdata
from experiments.intent_loop.drafter_llm import ChatDrafter, strip_fences
from experiments.intent_loop.llm import EmptyReplyError, FoundryChat, Meter, MockChat
from experiments.intent_loop.loop import (mock_validate,
                                          run_validation_waves)
from experiments.seam_bench.t0.repair_loop import run_repair_chain


def test_repair_chain_with_chat_drafter_recovers():
    drafter = ChatDrafter(MockChat(mockdata.DRAFTER_SCRIPT),
                          model_label="test-drafter")
    records = run_repair_chain(
        drafter, system="intent-loop", item_id="t1", split="train",
        intent="spec", max_rounds=3, validate_fn=mock_validate,
        bisim_fn=lambda a, b: (False, "unused"))
    assert [r.valid for r in records] == [False, True]
    assert records[0].validator_msg.startswith("mock-validator")
    assert records[-1].repair_rounds == 1
    # Usage is approx-metered, not the bare word-count fallback.
    assert "(chars/4 approx)" in records[0].model


def test_rulebook_and_exemplars_reach_the_prompt():
    chat = MockChat([mockdata.FIXED_DRAFT])
    drafter = ChatDrafter(chat, rulebook=["Always balance braces."])
    drafter.draft("spec text", 1,
                  exemplars=[("example intent", "example protocol")])
    stage, system, user = chat.calls[0]
    assert stage == "draft"
    assert "Always balance braces." in system
    assert "example protocol" in system
    assert "spec text" in user


def test_choice_subject_rule_reaches_draft_and_repair_prompts():
    chat = MockChat([mockdata.FIXED_DRAFT, mockdata.FIXED_DRAFT])
    drafter = ChatDrafter(chat, repair_examples=[{
        "admission": "dual-valid control",
        "match_signature": "Inconsistent external choice subjects",
        "broken_protocol": "broken",
        "fixed_protocol": "fixed",
    }])
    drafter.draft("spec text", 1)
    drafter.repair(
        "spec text",
        "broken",
        "Inconsistent external choice subjects for Receiver",
    )
    assert "FIRST message" in chat.calls[0][1]
    repair_user = chat.calls[1][2]
    assert "same receiver, same first sender across branches" in repair_user
    assert "one fixed informer in every branch" in repair_user


def test_guard_prompt_uses_implemented_refinement_grammar():
    chat = MockChat([mockdata.GUARDED_FIXED_DRAFT])
    drafter = ChatDrafter(chat, require_guard_sidecar=True)
    drafter.draft("value policy", 1)
    _stage, system, _user = chat.calls[0]
    assert "[Sender -> Receiver : MessageLabel]" in system
    assert "require: x > 50000" in system
    assert "[choice at DecidingRole]" in system
    assert "Do not use `<Label>.<field> :: predicate`" in system


def test_drafter_does_not_confuse_reachable_exit_with_bounded_recursion():
    chat = MockChat([mockdata.FIXED_DRAFT])
    ChatDrafter(chat).draft("Repeat at most 3 times.", 1)
    system = chat.calls[0][1]
    assert "explicit finite unrolling or an enforced counter bound" in system
    assert "reachable exit is still unbounded" in system


def test_semantic_repair_prompt_preserves_guards_and_real_grammar():
    chat = MockChat([mockdata.GUARDED_FIXED_DRAFT])
    ChatDrafter(chat, require_guard_sidecar=True).refaithful(
        "value policy", mockdata.GUARDED_FIXED_DRAFT, "restore requirement")
    system = chat.calls[0][1]
    assert "Preserve every required or existing guard sidecar" in system
    assert "[Sender -> Receiver : MessageLabel]" in system


def test_budget_managed_foundry_chat_does_not_retry_empty_reply():
    chat = FoundryChat.__new__(FoundryChat)
    chat.max_tokens = 100
    chat.retry_empty = False
    chat.label = "foundry:test"
    chat.meter = Meter()
    calls = []
    try:
        chat._guarded(
            lambda limit: calls.append(limit) or "",
            "draft",
            10,
        )
    except EmptyReplyError:
        pass
    else:
        raise AssertionError("empty reply should fail loudly")
    assert calls == [100]


def test_strip_fences():
    fenced = "```scribble\nglobal protocol P(role A, role B) { }\n```"
    assert strip_fences(fenced).startswith("global protocol")
    assert "```" not in strip_fences(fenced)
    plain = "global protocol P(role A, role B) { }"
    assert strip_fences(plain) == plain


def test_validation_starts_fresh_shape_after_repair_wave_exhausts():
    fresh = mockdata.GUARDED_FIXED_DRAFT
    chat = MockChat([fresh])
    drafter = ChatDrafter(chat, require_guard_sidecar=True)
    events = []

    records = run_validation_waves(
        drafter, intent="spec", initial_draft="not a protocol",
        item_id="review", validate_fn=mock_validate,
        bisim_fn=lambda _a, _b: (False, "unused"),
        max_repair_rounds=0, require_guard_sidecar=True,
        max_waves=2,
        progress=lambda stage, detail: events.append((stage, detail)))

    assert [record.valid for record in records] == [False, True]
    assert [record.k for record in records] == [1, 2]
    assert any(stage == "fresh_redraft_started" for stage, _ in events)
    assert chat.calls[0][0] == "fresh_redraft"


if __name__ == "__main__":
    test_repair_chain_with_chat_drafter_recovers()
    test_rulebook_and_exemplars_reach_the_prompt()
    test_choice_subject_rule_reaches_draft_and_repair_prompts()
    test_guard_prompt_uses_implemented_refinement_grammar()
    test_drafter_does_not_confuse_reachable_exit_with_bounded_recursion()
    test_semantic_repair_prompt_preserves_guards_and_real_grammar()
    test_budget_managed_foundry_chat_does_not_retry_empty_reply()
    test_strip_fences()
    test_validation_starts_fresh_shape_after_repair_wave_exhausts()
    print("ALL PASS")
