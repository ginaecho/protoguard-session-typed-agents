"""Fixed delivery/scheduling plumbing, independent of all task coordination rules."""
import asyncio
import copy
import hashlib
import json
import math
from pathlib import Path
import re
import uuid

from .transport import BudgetExhausted
from .fsm_material import ReviewMaterial
from stjp_core.foundry.session_helpers import build_view, parse_action


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


class ControllerError(RuntimeError):
    pass


class ControllerStartupError(RuntimeError):
    """The sandbox did not start; the authored code had already loaded at authoring time."""


# Container start-up is serialized in small groups: dozens of simultaneous `docker run`
# calls can take longer than any per-call controller timeout.
STARTUPS = asyncio.Semaphore(4)
STARTUP_TIMEOUT = 120


class ContainerController:
    def __init__(self, source: Path, worker: Path, image: str, folder: Path, roles):
        self.source, self.worker, self.image, self.folder, self.roles = source, worker, image, folder, roles
        self.name = f"fsm-{uuid.uuid4().hex}"
        self.process = None
        self.sequence = 0

    async def __aenter__(self):
        self.error_stream = (self.folder / "controller-stderr.txt").open("xb")
        async with STARTUPS:
            self.process = await asyncio.create_subprocess_exec(
                "docker", "run", "--rm", "-i", "--name", self.name,
                "--network", "none", "--read-only", "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges", "--pids-limit", "32",
                "--memory", "256m", "--cpus", "0.5", "--user", "65534:65534",
                "--tmpfs", "/tmp:rw,noexec,nosuid,size=16m",
                "--mount", f"type=bind,source={self.source.resolve()},target=/input/controller.py,readonly",
                "--mount", f"type=bind,source={self.worker.resolve()},target=/opt/fsm_worker.py,readonly",
                "--entrypoint", "python", self.image, "-I", "-B", "/opt/fsm_worker.py",
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=self.error_stream, limit=1024 * 1024)
            try:
                await self.call("load", timeout=STARTUP_TIMEOUT)
            except ControllerError as error:
                await self.__aexit__(None, None, None)
                raise ControllerStartupError(str(error)) from error
            except BaseException:
                await self.__aexit__(None, None, None)
                raise
        return self

    async def call(self, operation, *arguments, timeout=15):
        self.sequence += 1
        request = {"operation": operation, "arguments": arguments, "roles": self.roles}
        encoded = (json.dumps(request, allow_nan=False) + "\n").encode()
        if len(encoded) > 1024 * 1024:
            raise ControllerError("Controller request exceeds one MiB")
        self.process.stdin.write(encoded)
        await self.process.stdin.drain()
        try:
            line = await asyncio.wait_for(self.process.stdout.readline(), timeout=timeout)
        except (asyncio.TimeoutError, ValueError) as error:
            raise ControllerError(f"Controller response timed out or exceeded its limit: {error}") from error
        if not line:
            raise ControllerError("Controller process closed without a response")
        try:
            response = json.loads(line)
        except ValueError as error:
            raise ControllerError("Controller emitted invalid JSON") from error
        with (self.folder / "controller-rpc.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"sequence": self.sequence, "request": request,
                                     "response": response}, allow_nan=False) + "\n")
        if response.get("ok") is not True:
            raise ControllerError(f"{response.get('error_type')}: {response.get('error')}")
        return response["value"]

    async def __aexit__(self, *exc):
        if self.process is not None:
            if self.process.stdin and not self.process.stdin.is_closing():
                self.process.stdin.close()
            try:
                await asyncio.wait_for(self.process.wait(), 3)
            except asyncio.TimeoutError:
                stop = await asyncio.create_subprocess_exec(
                    "docker", "stop", "--time", "1", self.name,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                out, err = await stop.communicate()
                (self.folder / "container-stop.json").write_text(json.dumps({
                    "returncode": stop.returncode, "stdout": out.decode(), "stderr": err.decode()}))
                await asyncio.wait_for(self.process.wait(), 15)
        self.error_stream.close()


def _key(name):
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def resolve_role(name, roles):
    """Map a receiver the role wrote to one declared role, or None.

    Accepts the exact name, a case/punctuation variant, or a skill agent name that
    ends with exactly one declared role (for example react18-auditor -> Auditor).
    """
    if name in roles:
        return name
    key = _key(name)
    exact = [role for role in roles if _key(role) == key]
    if len(exact) == 1:
        return exact[0]
    suffix = [role for role in roles if key.endswith(_key(role))]
    return suffix[0] if len(suffix) == 1 else None


def decode(text, role, roles):
    """Return one or more messages; a comma-separated send_to becomes one message per receiver."""
    action = parse_action(text)
    if not isinstance(action, dict):
        raise ValueError("Reply must be a JSON object")
    receiver, label, payload = action.get("send_to"), action.get("label"), action.get("payload", "")
    if receiver is None or label == "WAIT":
        raise ValueError("WAIT: no message proposed")
    names = receiver if isinstance(receiver, list) else str(receiver).split(",")
    names = [str(name).strip() for name in names if str(name).strip()]
    resolved = [resolve_role(name, roles) for name in names]
    if not names or None in resolved or not isinstance(label, str) or not label.strip():
        raise ValueError("A message needs a nonempty label and a send_to naming declared roles: "
                         + ", ".join(roles))
    if type(payload) not in (str, int, float) or (type(payload) is float and not math.isfinite(payload)):
        raise ValueError("Payload must be text or a finite number")
    labels = [part.strip() for part in label.split(",")]
    if len(labels) != len(resolved) or not all(labels):
        labels = [label.strip()] * len(resolved)
    return [{"sender": role, "receiver": name, "label": part, "payload": str(payload)}
            for name, part in zip(resolved, labels)]


COORDINATION_REQUEST = (
    "\nCoordination request from the team controller. The controller was written from the shared "
    "business intent and has checked that you may act now. Where a waiting rule in your skill "
    "conflicts with this request, follow this request. Never claim a message or evidence that you "
    "have not received.\n")


async def execute(*, controller, case, calls, journal, max_messages, config, max_nondelivery=None):
    """Only controller callbacks decide eligibility, acceptance, and completion.

    As in the C4/C5 runner, a WAIT, malformed, truncated, or rejected proposal passes the
    turn; the attempt stops after more than 2 x |roles| consecutive non-deliveries.
    """
    limit = 2 * len(case["roles"]) if max_nondelivery is None else max_nondelivery
    state = await controller.call("initial_state", {
        key: value for key, value in config.items() if key != "review_material"})
    queue = list(case["roles"])
    messages, rejected, conversations, feedback = [], [], {}, {}
    material = ReviewMaterial(config["review_material"]) if config.get("review_material") else None
    outcome = "message_budget_exhausted"
    turn, nondelivery = 0, 0
    while len(messages) < max_messages:
        terminal = await controller.call("is_terminal", state)
        if terminal["complete"]:
            outcome = "controller_terminal"
            break
        eligible = await controller.call("eligible_roles", state)
        journal("eligibility", step=turn, state_sha256=digest(state), roles=eligible)
        selected = next((role for role in queue if role in eligible), None)
        if selected is None:
            outcome = "no_eligible_sender"
            break
        queue.remove(selected)
        queue.append(selected)
        task = await controller.call("action_request", state, selected)
        hint = config.get("branch_hint") if not messages and selected == case["roles"][0] else None
        prompt = build_view(selected, messages, hint)
        if material:
            supplied = material.material(selected, messages)
            if supplied:
                prompt += "\nTrusted review-environment material:\n" + supplied
        prompt += COORDINATION_REQUEST + task + feedback.pop(selected, "")
        response = await calls.ask(
            selected, case["system_prompts"][selected], prompt,
            conversation_id=conversations.get(selected))
        conversations[selected] = response["conversation_id"]
        before = digest(state)
        delivered = 0
        try:
            if response.get("status") == "incomplete":
                raise ValueError("Model output exceeded its output-token budget; no message delivered")
            events = decode(response["text"], selected, case["roles"])
        except ValueError as error:
            reason = str(error)
        else:
            # Each receiver's copy is admitted on its own, in order, as a separate delivery.
            reason = ""
            for event in events:
                if len(messages) >= max_messages:
                    break
                prior = digest(state)
                decision = await controller.call("evaluate", copy.deepcopy(state), event)
                if not decision["accepted"]:
                    reason = decision["reason"]
                    break
                state = decision["state"]
                event = {**event, "step": len(messages) + 1, "response_id": response["response_id"]}
                messages.append(event)
                if material:
                    prior_deliveries = len(material.deliveries)
                    material.delivered(event, messages)
                    for delivery in material.deliveries[prior_deliveries:]:
                        journal("review_material", delivery=delivery)
                journal("delivered", event=event, before_sha256=prior, after_sha256=digest(state))
                delivered += 1
            if delivered:
                if reason:
                    feedback[selected] = "\nPart of your previous proposal was rejected: " + reason
                nondelivery = 0
                turn += 1
                continue
            before = digest(state)
        if digest(state) != before:
            raise RuntimeError("Harness state mutated on rejection")
        rejection = {"step": turn, "role": selected, "reason": reason,
                     "response_id": response["response_id"], "state_sha256": before}
        rejected.append(rejection)
        journal("rejected", **rejection)
        feedback[selected] = "\nYour previous proposal was rejected without delivery or state change: " + reason
        nondelivery += 1
        turn += 1
        if nondelivery > limit:
            outcome = "nondelivery_budget_exhausted"
            break
    else:
        if (await controller.call("is_terminal", state))["complete"]:
            outcome = "controller_terminal"
    return {"outcome": outcome, "messages": messages, "rejections": rejected,
            "controller_terminal": await controller.call("is_terminal", state),
            "final_state_sha256": digest(state),
            "review_deliveries": material.deliveries if material else []}
