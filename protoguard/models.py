"""Who plays the roles: a language model, or a recorded trial of the paper (no model call)."""
from __future__ import annotations

import gzip
import json
import os
from pathlib import Path

from .case import Case

TRACES = Path(__file__).resolve().parent.parent / "experiments" / "main_evaluation" / "traces"


class ChatModel:
    """Any OpenAI-compatible chat endpoint.

    OpenAI or compatible server:  OPENAI_API_KEY, and OPENAI_BASE_URL if it is not OpenAI
    Azure OpenAI / AI Foundry:    AZURE_OPENAI_ENDPOINT, and AZURE_OPENAI_API_KEY or `az login`
    """

    def __init__(self, model: str, conversation: bool = False):
        from openai import OpenAI
        self.model, self.conversation, self.history = model, conversation, {}
        endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT")
        if endpoint:
            key = os.environ.get("AZURE_OPENAI_API_KEY") or _azure_token()
            self.client = OpenAI(base_url=endpoint.rstrip("/").removesuffix("/openai/v1") + "/openai/v1",
                                 api_key=key, timeout=240, max_retries=6)
        else:
            self.client = OpenAI(timeout=240, max_retries=6)

    def start_attempt(self) -> None:
        self.history = {}

    def __call__(self, role: str, system: str, view: str) -> tuple[str, int, int]:
        earlier = self.history.setdefault(role, []) if self.conversation else []
        turn = [{"role": "user", "content": view}]
        reply = self.client.chat.completions.create(
            model=self.model, messages=[{"role": "system", "content": system}, *earlier, *turn])
        text = reply.choices[0].message.content or ""
        if self.conversation:
            earlier += [*turn, {"role": "assistant", "content": text}]
        return text, reply.usage.prompt_tokens, reply.usage.completion_tokens


def _azure_token():
    """A function that returns a fresh sign-in token (needs `pip install azure-identity`)."""
    from azure.identity import DefaultAzureCredential, get_bearer_token_provider
    return get_bearer_token_provider(DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default")


class RecordedTeam:
    """Offline: every role repeats, one by one, the messages it sent in a recorded C5 trial.

    A role proposes its next message whenever it is asked, ready or not. So the same team shows
    what each mechanism does: C3 delivers a message that comes too early, C4 refuses it, and
    C5 never asks the role before its turn.
    """

    def __init__(self, case: Case, scenario: dict | None = None):
        name = case.path.name
        for record in load_records(name):
            if (record["arm"] == "localvalid_sched" and record["goal_succeeded"]
                    and record.get("scenario") == (scenario and scenario["id"])):
                self.events = [e for e in record["events"] if e["gate_verdict"] == "delivered"]
                self.source = record["source"]
                break
        else:
            raise ValueError(f"no recorded trial for {name}")

    def start_attempt(self) -> None:
        pass

    def __call__(self, role: str, system: str, view: str) -> tuple[str, int, int]:
        delivered = sum(1 for line in view.splitlines() if f". {role} -> " in line)
        mine = [e for e in self.events if e["sender"] == role]
        if delivered >= len(mine):
            return '{"send_to": null, "label": "WAIT", "payload": ""}', 0, 0
        e = mine[delivered]
        return json.dumps({"send_to": e["receiver"], "label": e["label"], "payload": e["payload"]["preview"]}), 0, 0


def load_records(benchmark: str) -> list[dict]:
    """The recorded trials of one benchmark in the main evaluation."""
    with gzip.open(TRACES / f"{benchmark}.jsonl.gz", "rt", encoding="utf-8") as file:
        return [json.loads(line) for line in file]


def make_model(name: str, case: Case, scenario: dict | None):
    if name == "recorded":
        return RecordedTeam(case, scenario)
    return ChatModel(name, conversation=case.meta.get("conversation", False))
