import asyncio
import json

import pytest

from experiments.rebuttal_bench.transport import DeploymentPool, TrialCalls
from experiments.rebuttal_bench import transport
from types import SimpleNamespace


class Client:
    def __init__(self, **kwargs):
        pass

    def generate(self, system, prompt):
        return {"text": "answer", "response_id": "response-test", "conversation_id": "conversation-test",
                "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}}


def calls(tmp_path, factory=Client):
    return TrialCalls(folder=tmp_path / "calls", model="test",
                      pool=DeploymentPool(concurrency=2, requests_per_minute=10, tokens_per_minute=100000),
                      max_calls=2, max_tokens=20000, max_output_tokens=100, factory=factory)


def test_parallel_calls_preserve_independent_evidence_and_count_actual_tokens(tmp_path):
    trial = calls(tmp_path)

    async def run():
        return await asyncio.gather(trial.ask("Buyer", "rules", "facts"),
                                    trial.ask("Seller", "rules", "other facts"))

    assert len(asyncio.run(run())) == 2
    assert trial.tokens == 30
    assert trial.reserved == 0
    assert (trial.folder / "call-001" / "response.json").is_file()
    assert (trial.folder / "call-002" / "response.json").is_file()
    with pytest.raises(RuntimeError, match="budget"):
        asyncio.run(trial.ask("Buyer", "rules", "facts"))


def test_missing_usage_is_not_a_zero_cost_success(tmp_path):
    class NoUsage(Client):
        def generate(self, system, prompt):
            return {"text": "answer", "usage": {}}

    trial = calls(tmp_path, NoUsage)
    with pytest.raises(ValueError, match="accounting"):
        asyncio.run(trial.ask("Buyer", "rules", "facts"))
    assert (trial.folder / "call-001" / "response.json").is_file()
    saved = json.loads((trial.folder / "call-001" / "error.json").read_text())
    assert saved["provider_response_saved"]


def test_failure_is_recorded_not_retried_or_converted_to_an_answer(tmp_path):
    class Broken(Client):
        def generate(self, system, prompt):
            raise TimeoutError("test timeout")

    trial = calls(tmp_path, Broken)
    with pytest.raises(TimeoutError):
        asyncio.run(trial.ask("Buyer", "rules", "facts"))
    assert trial.calls == 1
    assert trial.reserved == 0
    assert not (trial.folder / "call-001" / "response.json").exists()
    assert not trial.usage_complete
    with pytest.raises(RuntimeError, match="reconciliation"):
        asyncio.run(trial.ask("Buyer", "rules", "facts"))


def test_registration_failure_is_not_unknown_model_expenditure(tmp_path):
    class RegistrationFailed(Client):
        inference_requested = False

        def generate(self, system, prompt):
            raise RuntimeError("registration failed before any response POST")

    trial = calls(tmp_path, RegistrationFailed)
    with pytest.raises(RuntimeError, match="registration"):
        asyncio.run(trial.ask("Buyer", "rules", "facts"))
    assert trial.usage_complete
    assert trial.tokens == 0


def test_persistent_conversation_reservation_includes_preceding_provider_context(tmp_path):
    class Persistent(Client):
        def generate(self, system, prompt, conversation_id=None):
            return super().generate(system, prompt)

    trial = calls(tmp_path, Persistent)

    async def run():
        first = await trial.ask("Buyer", "rules", "facts")
        await trial.ask("Buyer", "rules", "facts", conversation_id=first["conversation_id"])

    asyncio.run(run())
    first = json.loads((trial.folder / "call-001" / "intent.json").read_text())
    second = json.loads((trial.folder / "call-002" / "intent.json").read_text())
    assert second["server_history_token_bound"] == 15
    assert second["reserved_tokens"] == first["reserved_tokens"] + 15


def test_untracked_conversation_cannot_silently_bypass_quota_accounting(tmp_path):
    trial = calls(tmp_path)
    with pytest.raises(ValueError, match="unknown conversation"):
        asyncio.run(trial.ask("Buyer", "rules", "facts", conversation_id="untracked"))
    assert trial.calls == 0


def test_waiting_large_reservation_cannot_be_starved_by_later_small_requests(monkeypatch):
    async def run():
        now = [0.0]
        sleeping, release = asyncio.Event(), asyncio.Event()
        yield_now = asyncio.sleep

        async def sleep(seconds):
            sleeping.set()
            await release.wait()

        monkeypatch.setattr(transport, "time", SimpleNamespace(monotonic=lambda: now[0]))
        monkeypatch.setattr(transport.asyncio, "sleep", sleep)
        pool = DeploymentPool(concurrency=4, requests_per_minute=10, tokens_per_minute=100)
        pool.window.append((0.0, 80))
        order = []

        async def reserve(name, tokens):
            await pool.admit(tokens)
            order.append(name)

        first = asyncio.create_task(reserve("large", 90))
        await sleeping.wait()
        later = asyncio.create_task(reserve("small", 5))
        await yield_now(0)
        try:
            assert not later.done(), "A later small request bypassed the already waiting reservation"
        finally:
            now[0] = 61.0
            release.set()
            await asyncio.gather(first, later)
        assert order == ["large", "small"]

    asyncio.run(run())


def test_rate_limited_request_is_resent_with_receipts_but_server_errors_are_not(tmp_path, monkeypatch):
    from protoguard_maf.foundry import FoundryClient, FoundryHTTPError
    statuses = [429, 429, None]

    def fake(self, route, method="GET", body=None):
        status = statuses.pop(0)
        if status:
            raise FoundryHTTPError(status, route)
        return {"ok": True}

    monkeypatch.setattr(FoundryClient, "_request", fake)
    monkeypatch.setattr(transport.time, "sleep", lambda seconds: None)
    monkeypatch.setenv("AZURE_AI_PROJECT_ENDPOINT", "https://example.services.ai.azure.com/api/projects/test")
    client = transport.AuditedClient(folder=tmp_path, model="test", max_output_tokens=10)
    assert client._request("/responses", "POST", {}) == {"ok": True}
    assert len(list(tmp_path.glob("http-*.error.json"))) == 2
    statuses[:] = [500]
    with pytest.raises(FoundryHTTPError):
        client._request("/responses", "POST", {})
    assert json.loads((tmp_path / "http-004.error.json").read_text())["requires_reconciliation"]