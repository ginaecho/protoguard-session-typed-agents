import asyncio
from types import SimpleNamespace
from pathlib import Path

import pytest

from experiments.rebuttal_bench.fsm_transport import BudgetAwareClient
from experiments.rebuttal_bench.transport import AuditedClient, DeploymentPool, TrialCalls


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
