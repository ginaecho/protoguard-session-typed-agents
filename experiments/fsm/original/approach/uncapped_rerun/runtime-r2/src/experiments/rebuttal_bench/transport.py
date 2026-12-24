"""Common auditable Foundry calls for native workflow nodes and ProtoGuard roles."""
from __future__ import annotations

import asyncio
from collections import deque
import json
from pathlib import Path
import random
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages" / "protoguard-maf" / "src"))
from protoguard_maf.foundry import FoundryClient

RATE_LIMIT_ATTEMPTS = 6


class BudgetExhausted(RuntimeError):
    pass


def save(path: Path, value: dict) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.flush()


class AuditedClient(FoundryClient):
    """Persist each write intent and response; never blindly repeat a failed POST."""

    def __init__(self, *, folder: Path, model: str, max_output_tokens: int, timeout_seconds: float = 120,
                 response_schema: dict | None = None, reasoning_effort: str | None = None):
        super().__init__(model=model, max_output_tokens=max_output_tokens,
                         timeout_seconds=timeout_seconds, http_attempts=1, response_schema=response_schema,
                         reasoning_effort=reasoning_effort)
        self.folder = folder
        self.sequence = 0
        self.inference_requested = False

    def _request(self, route, method="GET", body=None):
        if method == "POST" and route.endswith("/responses"):
            self.inference_requested = True
        for attempt in range(RATE_LIMIT_ATTEMPTS):
            self.sequence += 1
            prefix = self.folder / f"http-{self.sequence:03d}"
            save(prefix.with_suffix(".before.json"),
                 {"route": route, "method": method, "body": body, "started_unix": time.time()})
            try:
                response = super()._request(route, method, body)
            except Exception as error:
                rate_limited = getattr(error, "status", None) == 429
                save(prefix.with_suffix(".error.json"),
                     {"error_type": type(error).__name__, "error": str(error),
                      "request_id": getattr(error, "request_id", None),
                      "service_details": getattr(error, "details", ""),
                      "requires_reconciliation": (method == "POST" and not rate_limited
                                                  and getattr(error, "status", 500) >= 500),
                      "rate_limit_retry": rate_limited and attempt + 1 < RATE_LIMIT_ATTEMPTS,
                      "finished_unix": time.time()})
                # A 429 rejects the request before execution, so resending cannot duplicate work.
                if rate_limited and attempt + 1 < RATE_LIMIT_ATTEMPTS:
                    time.sleep(min(120, 10 * 2 ** attempt) * (1 + random.random() / 2))
                    continue
                raise
            save(prefix.with_suffix(".after.json"), {"response": response, "finished_unix": time.time()})
            return response


class DeploymentPool:
    """One shared rolling request/token admission window per deployment/quota pool."""

    def __init__(self, *, concurrency: int, requests_per_minute: int, tokens_per_minute: int):
        if any(type(n) is not int or n < 1 for n in (concurrency, requests_per_minute, tokens_per_minute)):
            raise ValueError("Pool limits must be positive integers")
        self.semaphore = asyncio.Semaphore(concurrency)
        self.lock = asyncio.Lock()
        self.window = deque()
        self.rpm = requests_per_minute
        self.tpm = tokens_per_minute

    async def admit(self, reservation: int) -> float:
        if reservation > self.tpm:
            raise ValueError("Request reservation exceeds the configured token window")
        started = time.monotonic()
        async with self.lock:
            while True:
                now = time.monotonic()
                while self.window and now - self.window[0][0] >= 60:
                    self.window.popleft()
                if len(self.window) < self.rpm and sum(v for _, v in self.window) + reservation <= self.tpm:
                    self.window.append((now, reservation))
                    return now - started
                wait = 60 - (now - self.window[0][0])
                await asyncio.sleep(max(wait, 0.01))


class TrialCalls:
    """Audited calls; max_tokens=None disables only the cumulative token ceiling."""

    def __init__(self, *, folder: Path, model: str, pool: DeploymentPool,
                 max_calls: int, max_tokens: int | None, max_output_tokens: int, factory=AuditedClient):
        if (any(type(n) is not int or n < 1 for n in (max_calls, max_output_tokens))
                or (max_tokens is not None and (type(max_tokens) is not int or max_tokens < 1))):
            raise ValueError("Trial limits must be positive integers; max_tokens may be None")
        folder.mkdir(parents=True, exist_ok=False)
        self.folder, self.model, self.pool, self.factory = folder, model, pool, factory
        self.max_calls, self.max_tokens, self.max_output_tokens = max_calls, max_tokens, max_output_tokens
        self.calls, self.tokens = 0, 0
        self.lock = asyncio.Lock()
        self.reserved = 0
        self.uncertain = False
        self.usage_complete = True
        self.conversation_context = {}
        self._queued = 0.0
        self._waiting = {}

    @property
    def queued_seconds(self):
        """Seconds calls spent waiting for this campaign's own concurrency/quota admission."""
        now = time.monotonic()
        return self._queued + sum(now - start for start in self._waiting.values())

    async def ask(self, role: str, system: str, prompt: str, *, conversation_id: str | None = None) -> dict:
        # A conservative admission reservation, not a measured tokenizer count.
        async with self.lock:
            if self.uncertain:
                raise RuntimeError("Trial requires provider reconciliation before further calls")
            if conversation_id is not None and conversation_id not in self.conversation_context:
                raise ValueError("Cannot bound an unknown conversation's server-side history")
            history = self.conversation_context[conversation_id] if conversation_id is not None else 0
            reservation = history + len((system + prompt).encode("utf-8")) + self.max_output_tokens + 1024
            if reservation > self.pool.tpm:
                raise BudgetExhausted("Request context reservation exceeds the configured admission window")
            if self.calls >= self.max_calls:
                raise BudgetExhausted("Trial call budget exhausted")
            if self.max_tokens is not None and self.tokens + self.reserved + reservation > self.max_tokens:
                raise BudgetExhausted("Trial cumulative token reservation budget exhausted")
            self.calls += 1
            number = self.calls
            self.reserved += reservation
        folder = self.folder / f"call-{number:03d}"
        folder.mkdir()
        save(folder / "intent.json", {"role": role, "model": self.model, "system": system, "prompt": prompt,
                                    "reserved_tokens": reservation, "max_output_tokens": self.max_output_tokens,
                                    "server_history_token_bound": history,
                                    "conversation_id": conversation_id})
        started = time.monotonic()
        semaphore_entered = admitted = None
        response = None
        client = None
        try:
            self._waiting[number] = started
            async with self.pool.semaphore:
                semaphore_entered = time.monotonic()
                await self.pool.admit(reservation)
                admitted = time.monotonic()
                self._queued += admitted - self._waiting.pop(number)
                client = self.factory(folder=folder, model=self.model, max_output_tokens=self.max_output_tokens)
                if conversation_id is None:
                    response = await asyncio.to_thread(client.generate, system, prompt)
                else:
                    response = await asyncio.to_thread(client.generate, system, prompt, conversation_id=conversation_id)
            save(folder / "response.json", response)
            usage = response["usage"]
            counts = [usage.get(k) for k in ("input_tokens", "output_tokens", "total_tokens")]
            if any(type(n) is not int or n < 0 for n in counts) or counts[0] + counts[1] != counts[2]:
                raise ValueError("Provider token accounting is missing or inconsistent")
            details = usage.get("input_tokens_details", {})
            if not isinstance(details, dict):
                raise ValueError("Provider cached token accounting is invalid")
            if "cached_tokens" in details:
                cached = details["cached_tokens"]
                if type(cached) is not int or not 0 <= cached <= counts[0]:
                    raise ValueError("Provider cached token accounting is invalid or exceeds input tokens")
            async with self.lock:
                self.tokens += counts[2]
                self.conversation_context[response["conversation_id"]] = counts[0] + counts[1]
            return response
        except (Exception, asyncio.CancelledError) as error:
            async with self.lock:
                self.uncertain = True
                if client is not None and getattr(client, "inference_requested", True):
                    self.usage_complete = False
            save(folder / "error.json", {"error_type": type(error).__name__, "error": str(error),
                                        "provider_response_saved": response is not None})
            raise
        finally:
            finished = time.monotonic()
            waiting = self._waiting.pop(number, None)
            if waiting is not None:
                self._queued += finished - waiting
            async with self.lock:
                self.reserved -= reservation
            queued_until = admitted if admitted is not None else finished
            semaphore_until = semaphore_entered if semaphore_entered is not None else queued_until
            save(folder / "timing.json", {
                "semaphore_wait_seconds": semaphore_until - started,
                "admission_wait_seconds": queued_until - semaphore_until,
                "queued_seconds": queued_until - started,
                "total_seconds": finished - started})
