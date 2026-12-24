import asyncio
import json
from types import SimpleNamespace
from pathlib import Path

import pytest

from experiments.rebuttal_bench.fsm_transport import BudgetAwareClient
from experiments.rebuttal_bench import transport
from experiments.rebuttal_bench.transport import AuditedClient, BudgetExhausted, DeploymentPool, TrialCalls


def test_unlimited_cumulative_tokens_keep_call_and_quota_limits(tmp_path):
    class Client:
        def __init__(self, *, max_output_tokens, **kwargs):
            assert max_output_tokens == 1024

        def generate(self, system, prompt):
            return {"conversation_id": "conversation", "usage": {
                "input_tokens": 130000, "output_tokens": 100, "total_tokens": 130100}}

    calls = TrialCalls(folder=tmp_path / "calls", model="model", max_calls=3,
                       max_tokens=None, max_output_tokens=1024, factory=Client,
                       pool=DeploymentPool(concurrency=1, requests_per_minute=60, tokens_per_minute=1000000))

    async def run():
        await calls.ask("Worker", "System", "Prompt")
        await calls.ask("Worker", "System", "Prompt")
        assert calls.tokens == 260200
        with pytest.raises(BudgetExhausted, match="context.*admission"):
            await calls.ask("Worker", "System", "x" * 1000000)
        assert calls.calls == 2
        await calls.ask("Worker", "System", "Prompt")
        with pytest.raises(BudgetExhausted, match="call budget"):
            await calls.ask("Worker", "System", "Prompt")

    asyncio.run(run())
    assert calls.calls == 3 and calls.tokens == 390300
    assert calls.reserved == 0 and calls.usage_complete and not calls.uncertain


def test_finite_cumulative_token_cap_is_distinct_from_call_cap(tmp_path):
    class Client:
        def __init__(self, **kwargs):
            pass

        def generate(self, system, prompt):
            return {"conversation_id": "conversation", "usage": {
                "input_tokens": 2000, "output_tokens": 100, "total_tokens": 2100}}

    calls = TrialCalls(folder=tmp_path / "calls", model="model", max_calls=3,
                       max_tokens=3000, max_output_tokens=100, factory=Client,
                       pool=DeploymentPool(concurrency=1, requests_per_minute=60, tokens_per_minute=100000))

    async def run():
        await calls.ask("Worker", "System", "Prompt")
        with pytest.raises(BudgetExhausted, match="cumulative token"):
            await calls.ask("Worker", "System", "Prompt")

    asyncio.run(run())
    assert calls.calls == 1 and calls.tokens == 2100 and calls.reserved == 0


@pytest.mark.parametrize("failure", [None, "provider", "quota", "semaphore"])
def test_timing_receipt_separates_all_queue_waits_even_on_failure(monkeypatch, tmp_path, failure):
    now = [0.0]
    monkeypatch.setattr(transport, "time", SimpleNamespace(monotonic=lambda: now[0]))

    class Pool(DeploymentPool):
        async def admit(self, reservation):
            now[0] += 3
            if failure == "quota":
                raise RuntimeError("quota failed")
            return 3

    class Client:
        def __init__(self, **kwargs):
            pass

        def generate(self, system, prompt):
            now[0] += 7
            if failure == "provider":
                raise TimeoutError("provider failed")
            return {"conversation_id": "conversation", "usage": {
                "input_tokens": 10, "output_tokens": 5, "total_tokens": 15}}

    pool = Pool(concurrency=1, requests_per_minute=60, tokens_per_minute=100000)
    calls = TrialCalls(folder=tmp_path / "calls", model="model", pool=pool,
                       max_calls=1, max_tokens=20000, max_output_tokens=100, factory=Client)

    async def run():
        await pool.semaphore.acquire()
        task = asyncio.create_task(calls.ask("Worker", "System", "Prompt"))
        await asyncio.sleep(0)
        now[0] = 2
        assert calls.queued_seconds == 2
        if failure == "semaphore":
            task.cancel()
        else:
            pool.semaphore.release()
        if failure:
            error_type = asyncio.CancelledError if failure == "semaphore" else RuntimeError
            if failure == "provider":
                error_type = TimeoutError
            with pytest.raises(error_type):
                await task
        else:
            await task

    asyncio.run(run())
    receipt = json.loads((calls.folder / "call-001" / "timing.json").read_text())
    queued = 2 if failure == "semaphore" else 5
    assert receipt["semaphore_wait_seconds"] == 2
    assert receipt["admission_wait_seconds"] == (0 if failure == "semaphore" else 3)
    assert receipt["queued_seconds"] == calls.queued_seconds == queued
    assert receipt["total_seconds"] == (queued if failure in ("quota", "semaphore") else 12)
    assert calls.reserved == 0
    if failure:
        assert (calls.folder / "call-001" / "error.json").exists()
        assert calls.uncertain
        assert calls.usage_complete == (failure != "provider")


@pytest.mark.parametrize("details,valid", [
    ({}, True),
    ({"input_tokens_details": {}}, True),
    ({"input_tokens_details": {"cached_tokens": 0}}, True),
    ({"input_tokens_details": {"cached_tokens": 10}}, True),
    ({"input_tokens_details": {"cached_tokens": 11}}, False),
    ({"input_tokens_details": {"cached_tokens": -1}}, False),
    ({"input_tokens_details": {"cached_tokens": True}}, False),
    ({"input_tokens_details": {"cached_tokens": 1.5}}, False),
    ({"input_tokens_details": {"cached_tokens": None}}, False),
    ({"input_tokens_details": None}, False),
])
def test_cached_tokens_are_an_optional_validated_input_subset(tmp_path, details, valid):
    class Client:
        def __init__(self, **kwargs):
            pass

        def generate(self, system, prompt):
            return {"conversation_id": "conversation", "usage": {
                "input_tokens": 10, "output_tokens": 5, "total_tokens": 15, **details}}

    calls = TrialCalls(folder=tmp_path / "calls", model="model", max_calls=2,
                       max_tokens=20000, max_output_tokens=100, factory=Client,
                       pool=DeploymentPool(concurrency=1, requests_per_minute=60, tokens_per_minute=100000))
    if valid:
        asyncio.run(calls.ask("Worker", "System", "Prompt"))
        assert calls.tokens == 15 and calls.usage_complete and not calls.uncertain
    else:
        with pytest.raises(ValueError, match="cached token accounting"):
            asyncio.run(calls.ask("Worker", "System", "Prompt"))
        assert calls.tokens == 0 and not calls.usage_complete and calls.uncertain
        receipt = json.loads((calls.folder / "call-001" / "error.json").read_text())
        assert receipt["provider_response_saved"]
        assert receipt["error_type"] == "ValueError"
        assert "cached token accounting" in receipt["error"]
        assert (calls.folder / "call-001" / "response.json").exists()
        assert (calls.folder / "call-001" / "timing.json").exists()
        with pytest.raises(RuntimeError, match="reconciliation"):
            asyncio.run(calls.ask("Worker", "System", "Prompt"))
    assert calls.reserved == 0


def install_fake_provider(monkeypatch, response):
    monkeypatch.setenv("AZURE_AI_PROJECT_ENDPOINT", "https://example.services.ai.azure.com/api/projects/test")
    routes = []
    def request(self, route, method="GET", body=None):
        routes.append(route)
        if route == "/agents":
            return {"name": "immutable-agent"}
        if route.endswith("/conversations"):
            return {"id": "conversation-id"}
        if route.endswith("/responses"):
            return response
        raise AssertionError(route)
    monkeypatch.setattr(AuditedClient, "_request", request)
    return routes


def test_output_limit_is_known_usage_and_keeps_remaining_call_budget(monkeypatch, tmp_path):
    raw = {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"},
           "id": "response-id", "usage": {"input_tokens": 3, "output_tokens": 5, "total_tokens": 8},
           "output": [{"type": "message", "content": [{"type": "output_text", "text": "def partial("}]}]}
    routes = install_fake_provider(monkeypatch, raw)
    calls = TrialCalls(folder=tmp_path / "calls", model="model", max_calls=2,
                       max_tokens=20000, max_output_tokens=1024, factory=BudgetAwareClient,
                       pool=DeploymentPool(concurrency=1, requests_per_minute=60, tokens_per_minute=100000))
    async def run():
        response = await calls.ask("Author", "System", "Prompt")
        assert response["status"] == "incomplete"
        assert response["text"] == "def partial("
        assert calls.tokens == 8 and calls.usage_complete and not calls.uncertain
        assert sum(route.endswith("/responses") for route in routes) == 1
        await calls.ask("Author", "System", "New repair proposal")
        assert calls.calls == 2 and calls.tokens == 16
        assert sum(route.endswith("/responses") for route in routes) == 2
    asyncio.run(run())
    assert (tmp_path / "calls" / "call-001" / "output-budget.json").exists()


def test_other_incomplete_reasons_are_not_disguised_as_completed(monkeypatch, tmp_path):
    install_fake_provider(monkeypatch, {
        "status": "incomplete", "incomplete_details": {"reason": "content_filter"}, "id": "response-id"})
    client = BudgetAwareClient(folder=tmp_path, model="model", max_output_tokens=1024)
    with pytest.raises(RuntimeError, match="response incomplete"):
        client.generate("System", "Prompt")


@pytest.mark.parametrize("second_fails", [False, True])
def test_author_continues_truncation_but_never_falls_back_after_unknown_failure(
        monkeypatch, tmp_path, second_fails):
    from experiments.rebuttal_bench import fsm_campaign
    class Calls:
        def __init__(self, **kwargs):
            self.calls, self.tokens, self.usage_complete = 0, 0, True
        async def ask(self, *args):
            self.calls += 1
            if second_fails and self.calls == 2:
                self.usage_complete = False
                raise RuntimeError("Unknown provider outcome")
            self.tokens += 10
            return {"status": "incomplete" if self.calls == 1 and not second_fails else "completed",
                    "text": "x = 0" if self.calls == 1 else "# SUBMIT\nx = 1",
                    "response_id": str(self.calls), "usage": {"total_tokens": 10}}
    checked = []
    async def public(source, *args):
        checked.append(source)
        return {"accepted": True, "formal_validation": False}
    monkeypatch.setattr(fsm_campaign, "TrialCalls", Calls)
    monkeypatch.setattr(fsm_campaign, "public_check", public)
    monkeypatch.setattr(fsm_campaign, "case_inputs", lambda *args: (
        {"unchanged_C1_skills": {"A": "original skill"}, "intent": "original intent"}, {}))
    args = SimpleNamespace(out=tmp_path, image="existing-image")
    _, result = asyncio.run(fsm_campaign.author(
        args, tmp_path, {"skills": {"A": {}}}, "model", "finance", 1, None, {}))
    # A cut-off first reply is continued inside draft-00 (calls 1-2); draft-01 then submits.
    assert result["calls"] == (2 if second_fails else 3)
    assert len(checked) == (1 if second_fails else 2)
    if second_fails:
        assert not result["native_ready"]
        assert result["status"] == "authoring_infrastructure_error"
    else:
        assert result["native_ready"]
        assert Path(result["selected_source"]) == Path("draft-01") / "controller.py"
