"""live.py — real-model adapter for the intent-to-protocol faithfulness
benchmark (runner.py). Bridges `Request`/`Response`/`Item` to the repo's
Foundry-first `ChatLLM` seam (`intent_loop/llm.py`, `intent_loop/settings.py`)
rather than reimplementing model transport.

Two roles, deliberately different models (same split `settings.py` already
encodes as its default):

  generator   drafts/revises the protocol. Sees only `Request.intent`, its
              own prior candidate, and its own feedback text — never the
              annotation, never the judge's schema.
  judge       reads the candidate against the full source and frozen
              annotation context and produces `grading.py`'s exact schema.
              Never the model that drafted (marking your own homework).

This module contains new prompt engineering for the draft/revise/critique
and judge stages; it is not a byte-for-byte reuse of `drafter_llm.ChatDrafter`
because that class's `draft(intent, k, exemplars)` signature does not carry
`Request.stage`/`.round`/`.feedback`, which this benchmark's four conditions
depend on. The Scribble syntax primer is reused verbatim from
`drafter_llm.SCRIBBLE_PRIMER` so the generator gets the same grammar
reminder the production loop gives it.
"""
from __future__ import annotations

import json
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from experiments.intent_loop.benchmark.dataset import (
    Item, digest, json_digest, witness_scope,
)
from experiments.intent_loop.benchmark.authoring_contract import (
    AUTHORING_CONTRACT, AUTHORING_CONTRACT_SHA256, AUTHORING_CONTRACT_VERSION,
)
from experiments.intent_loop.benchmark.grading import grade, normalize_judgment
from experiments.intent_loop.benchmark.runner import Request, Response
from experiments.intent_loop.drafter_llm import SCRIBBLE_PRIMER, strip_fences
from experiments.intent_loop.llm import ChatLLM, EmptyReplyError, Meter, build_chat
from experiments.intent_loop.schema import parse_json_block

METHOD_VERSIONS = {"legacy": "minimal-repair-v2",
                   "source_grounded": "source-obligation-repair-v4"}
EVALUATOR_VERSION = "full-source-scoped-order-v4"
REPLAY_EVALUATOR_VERSION = EVALUATOR_VERSION + "-replay-v3"
ORIGINAL_EVALUATOR_VERSION = "full-source-scoped-order-v3"
NORMALIZATION_SUFFIX = "+external-scope-normalization-v1"

_ORDERING_RULE = """Ordering rule: where the intent leaves order unspecified,
the implementation may choose an order. Do not call that choice alone an
overconstraint or fail a witness solely for another unspecified permutation.
Preserve every explicit order, causal dependency, alternative branch, and
explicit concurrency or order-independence requirement; choosing an order is
not permission to remove those behaviors. Do not infer order from list position
alone. This allowance does NOT permit invented guards, thresholds, verdict
restrictions, business preconditions, or missing required interactions."""

_DRAFT_SYSTEM = f"""You translate a task specification into ONE Scribble \
global protocol.

{SCRIBBLE_PRIMER}

Hard rules:
- Output ONLY the protocol text. No prose, no markdown fences.
- Realize EVERY requirement you can identify in the specification: orderings \
as message order, authorizations as an approval message BEFORE the act it \
authorizes, branches as `choice at <deciding role>`, termination as a final \
message that reaches whoever the completion signal names.
- NAME EVERY MESSAGE AFTER ITS MEANING (e.g. `PaymentReleased`, \
`GoodsReceived`), never a bare identifier like `M1`.
- Never write a loop that cannot terminate; every `rec` needs a reachable \
exit branch.
- If the specification lists VALUE CONSTRAINTS (thresholds, required \
verdicts, non-empty fields), emit a refinement-guard sidecar: a line \
containing exactly `=== REFN ===`, then blocks
    [Sender -> Receiver : MessageLabel]
    type: float
    require: x > 50000
  (payload variable is always `x`; map Double->float, Int->int, Bool->bool, \
String->str) and, for value-dependent branches,
    [choice at DecidingRole]
    when: float(EarlierLabel) > 50000
    require: HighBranchLabel
    over: StandardBranchLabel
  Every sender/receiver/role/label in a guard block must exist in the \
protocol above the sentinel, which must remain valid Scribble on its own.

{AUTHORING_CONTRACT}"""

_REVISE_SYSTEM = f"""You revise a Scribble global protocol (and its optional \
refinement sidecar) using compiler/reviewer feedback. Preserve everything the \
feedback does not flag as wrong. Output ONLY the corrected protocol text \
(plus sidecar if one is needed), no prose, no markdown fences.

{AUTHORING_CONTRACT}"""

_FAITHFUL_REVISE_SYSTEM = f"""You make a MINIMAL faithfulness repair to a Scribble \
global protocol. Preserve the existing module declaration, data declarations, \
role list, message labels, payload types, and valid Scribble syntax. Do not \
redesign the workflow. Do not add new roles, branches, loops, acknowledgments, \
or intermediate status messages. Remove or weaken only behavior that the \
faithfulness review explicitly identifies as ungrounded or overconstrained. \
Keep every requirement that the review says is satisfied. If the review does \
not identify a concrete repair, return the current protocol unchanged. The \
refinement sidecar is part of the protocol: preserve it unless the review \
explicitly identifies a value-level faithfulness defect. Output ONLY the \
complete corrected protocol and sidecar, with no prose or markdown fences.

{AUTHORING_CONTRACT}"""

_FEEDBACK_SYSTEM = f"""You review a Scribble global protocol candidate against \
the original task specification and report concrete, actionable findings. \
You are not the final grader; your review becomes feedback for one more \
revision attempt. Follow the specific instruction you are given for what to \
check. Reply with plain text findings, not JSON.

{AUTHORING_CONTRACT}"""

_SOURCE_REVIEW = """Build a local source-grounded obligation/evidence/gap/repair
plan from ONLY the ORIGINAL TASK SPECIFICATION, not an inferred gold workflow.
For each explicit obligation quote its source phrase, name the responsible
roles, cite the current message/branch/guard evidence, and identify any gap.
Separate externally true facts from enforceable communication obligations.
Check causal knowledge: who observes each event or value, who chooses each
branch, how affected roles learn it before acting, and who learns completion.
Check ordering, authorization, value predicates, alternative branches and exits.
Name a narrow repair for each evidenced gap; preserve already covered behavior.
Add a role/message/branch/guard ONLY when necessary for an explicit source
obligation or MPST knowledge propagation. Explain that necessity; do not invent
new policy, business preconditions, failure handling, acknowledgments or ordering
merely because they are conventional. An implementation notification must not
create a new substantive obligation. Flag unsupported restrictions separately.
Treat reviewer conclusions as hypotheses to recheck against source evidence.
Do not use evaluator annotations, witnesses, reference protocols or hidden IDs."""
_SOURCE_REVIEW += "\n" + _ORDERING_RULE

_SOURCE_REVISE = """Repair the current Scribble protocol with the smallest
source-grounded changes justified by the obligation/evidence/gap/repair plan.
Recheck every proposed change against the ORIGINAL TASK SPECIFICATION and the
compiler diagnostics; the reviewer is fallible. Cover missing explicit
obligations as well as removing unsupported restrictions. New messages, roles,
branches or guards are permitted ONLY when required by an explicit obligation
or necessary MPST branch-knowledge propagation. Do not redesign covered behavior
or invent business policy. Ensure each deciding/acting role has received the
evidence it needs, before acting; notify affected roles distinctly in branches.
Preserve valid declarations, syntax, covered obligations and attached refinements.
Compiler-rejected proposals are not the current artifact: fix their reported
cause instead of proposing them again. If no justified change is needed, return
the artifact unchanged. Output ONLY the complete protocol and optional
=== REFN === sidecar, without analysis or markdown fences."""
_SOURCE_REVISE += "\n" + _ORDERING_RULE


def generation_prompt_identity() -> dict:
    """Return the exact source-grounded stage systems frozen by live campaigns."""
    systems = {
        "draft": _DRAFT_SYSTEM,
        "compiler_repair": _REVISE_SYSTEM,
        "generic_feedback": _FEEDBACK_SYSTEM,
        "generic_revision": _REVISE_SYSTEM,
        "faithfulness_feedback": _FEEDBACK_SYSTEM + "\n" + _SOURCE_REVIEW,
        "faithfulness_repair": _DRAFT_SYSTEM + "\n\n" + _SOURCE_REVISE,
    }
    if any(system.count(AUTHORING_CONTRACT) != 1 for system in systems.values()):
        raise AssertionError("shared authoring contract must occur once in every stage")
    return {
        "authoring_contract_version": AUTHORING_CONTRACT_VERSION,
        "authoring_contract_sha256": AUTHORING_CONTRACT_SHA256,
        "stage_systems": systems,
        "stage_system_sha256": {
            stage: digest(system.encode("utf-8"))
            for stage, system in systems.items()
        },
    }

_JUDGE_SYSTEM = """You are an INDEPENDENT judge of a Scribble global protocol \
against a frozen checklist. You did not draft this protocol and must not \
reconstruct what its author intended — assess only what the text in front of \
you actually see.

Use the full original source and the frozen annotation context (approval status as recorded),
including allowed_elaborations and annotation_notes, when interpreting the
checklist. An explicitly permitted implementation elaboration is not an
overconstraint merely because it adds a message. Check whether it preserves
the required behaviors; do not grant blanket permission to restrict them.
Do not add, remove, weaken, or reinterpret acceptance criteria to favor an
artifact. External facts are context, not new protocol-scored requirements.

A protocol has TWO parts, and they answer different kinds of requirement:
  * the STRUCTURE (roles, message order, `choice`, `rec`) answers ordering, \
authorization-before-an-act, branching, termination and role requirements;
  * the GUARD SIDECAR (`[Sender -> Receiver : Label]` sections with `type:` \
and `require:`; branch sections use `[choice at Role]`, `when:`, `require:`, \
`over:`) answers VALUE requirements — thresholds, non-empty fields, "accept \
only when the verdict is MATCH". Judge a VALUE requirement against the \
SIDECAR, never against message structure; if the sidecar is missing or lacks \
the predicate, the requirement is not met.

For EVERY requirement in the PROTOCOL COVERAGE ID ALLOWLIST, and ONLY those IDs,
return exactly one coverage row. The full annotation also contains external
requirements: NEVER put their IDs in coverage. For protocol requirements decide:
  "yes"     the protocol clearly realizes it (cite the message(s)/guard),
  "partial" partly realized or realized ambiguously,
  "no"      absent or contradicted,
  "unknown" insufficient evidence to assess (blocks protocol certification).
For EVERY numbered witness (a described execution and whether it should be
allowed or rejected), use its resolved scope. For protocol and mixed witnesses,
assess ONLY the referenced protocol requirements, never external truth. A mixed
witness still requires protocol assessment even if external evidence is absent.
For external-only witnesses return "not_assessed" with an explanation: protocol
text cannot establish real-world evidence or execution of internal work. Never
mark them passed, and do not transfer their external-only failures into any
protocol fault list. External obligations remain visible, not certified.
For the protocol part, decide whether the protocol as written permits or
forbids that scenario, and report:
  "pass"    the protocol's behavior matches the witness's expectation,
  "fail"    the protocol's behavior contradicts the witness's expectation,
  "unknown" insufficient evidence to assess the protocol part (blocks certification).
Also separately list:
  "contradictions"        protocol behavior that directly conflicts with a
                           requirement (distinct from a bare miss),
  "ungrounded_additions"   substantive protocol behavior that no requirement
                           justifies (nonrestrictive acknowledgments implementing
                           a requirement without adding an obligation are NOT
                           ungrounded; cite the justification instead),
  "overconstraints"        protocol restrictions stricter than any requirement
                           asked for (not merely choosing unspecified order).
Every list entry must be a specific, evidenced sentence, not a category label.
If a list is empty, return an empty JSON array, never omit the key.
Use exact IDs from the supplied allowlists; do not invent, abbreviate or duplicate
them. Scope is fixed by the annotation, not chosen by you. All evidence values
must be nonempty strings. Missing protocol judgments block certification.
External requirements may optionally be discussed in external_assessments only,
using an EXTERNAL CONTEXT ID ALLOWLIST ID and verdict "not_assessed". Never count
external assessments as protocol coverage or claim to certify external truth.

Reply with EXACTLY ONE JSON object of this shape:
{"coverage": [{"rid": "<protocol allowlist ID>", "verdict": "yes", "evidence": "..."}],
 "external_assessments": [{"rid": "<external allowlist ID>", "verdict": "not_assessed", "evidence": "..."}],
 "witnesses": [{"wid": "<witness allowlist ID>", "verdict": "pass", "evidence": "..."}],
 "contradictions": ["..."], "ungrounded_additions": ["..."],
 "overconstraints": ["..."]}
The example values illustrate shape only; use the permitted verdict appropriate
to each assessment. No markdown, commentary, or keys other than these six."""
_JUDGE_SYSTEM += "\n" + _ORDERING_RULE


def _draft(llm: ChatLLM, intent: str) -> str:
    user = f"=== TASK SPECIFICATION ===\n{intent}\n\nWrite the protocol."
    return strip_fences(llm.complete(_DRAFT_SYSTEM, user, stage="draft"))


def _feedback(llm: ChatLLM, intent: str, candidate: str, instruction: str,
              stage: str, method: str = "source_grounded", training: str = "") -> str:
    user = (f"=== ORIGINAL TASK SPECIFICATION ===\n{intent}\n\n"
            f"=== CANDIDATE PROTOCOL ===\n{candidate}\n\n"
            f"=== INSTRUCTION ===\n{instruction}")
    system = _FEEDBACK_SYSTEM
    if stage == "faithfulness_feedback" and method == "source_grounded":
        system += "\n" + _SOURCE_REVIEW
    return llm.complete(system + training, user, stage=stage)


def _revise(llm: ChatLLM, intent: str, candidate: str, feedback: str,
            stage: str, method: str = "source_grounded", training: str = "") -> str:
    user = (f"=== ORIGINAL TASK SPECIFICATION ===\n{intent}\n\n"
            f"=== CURRENT PROTOCOL ===\n{candidate}\n\n"
            f"=== FEEDBACK TO ADDRESS ===\n{feedback}\n\n"
            "Write the corrected protocol.")
    system = (_FAITHFUL_REVISE_SYSTEM if stage == "faithfulness_repair"
              else _REVISE_SYSTEM)
    if stage == "faithfulness_repair" and method == "source_grounded":
        # Repairs can add missing interactions/guards, so they need the same
        # concrete syntax and sidecar contract as the initial draft.
        system = _DRAFT_SYSTEM + "\n\n" + _SOURCE_REVISE
    return strip_fences(llm.complete(system + training, user, stage=stage))


def make_generate(llm: ChatLLM, meter: Meter, *, method: str = "source_grounded",
                  training_pack=None):
    """Build a `Generate` callable (see runner.Generate) over one ChatLLM.

    Expected transport failures are caught and returned as `Response(error=...)`
    per the runner's contract; only truly unexpected exceptions propagate.
    """

    if method not in METHOD_VERSIONS:
        raise ValueError(f"Unknown method: {method}")

    def generate(request: Request) -> Response:
        before = (meter.tokens_in, meter.tokens_out, meter.measured_calls)
        text, error = "", None
        training = ""
        if training_pack is not None and request.stage in {
                "faithfulness_feedback", "faithfulness_repair"}:
            training = training_pack.render(request.intent)
        try:
            if request.stage == "draft":
                text = _draft(llm, request.intent)
            elif request.stage in ("faithfulness_feedback", "generic_feedback"):
                text = _feedback(llm, request.intent, request.candidate,
                                 request.feedback, request.stage, method, training)
            else:
                text = _revise(llm, request.intent, request.candidate,
                               request.feedback, request.stage, method, training)
        except EmptyReplyError as e:
            error = str(e)
        except Exception as e:  # noqa: BLE001 — expected provider failure surface
            error = f"{type(e).__name__}: {e}"
        measured = meter.measured_calls > before[2]
        tin = meter.tokens_in - before[0] if measured else None
        tout = meter.tokens_out - before[1] if measured else None
        return Response(text=text, error=error, tokens_in=tin, tokens_out=tout)

    return generate


def _requirements_block(annotation: dict) -> str:
    lines = []
    for r in annotation["requirements"]:
        if r["scope"] != "protocol":
            continue
        who = f" (roles: {', '.join(r['who'])})" if r.get("who") else ""
        lines.append(f"- [{r['rid']}][{r['kind']}][{r['priority']}] {r['text']}{who}")
    return "\n".join(lines)


def _witnesses_block(annotation: dict) -> str:
    lines = []
    for w in annotation["witnesses"]:
        scope = witness_scope(w, annotation["requirements"])
        protocol_ids = [r["rid"] for r in annotation["requirements"]
                        if r["scope"] == "protocol" and r["rid"] in w["requirement_ids"]]
        lines.append(
            f"- [{w['wid']}][scope={scope}] expected to be {w['expectation'].upper()}ED: "
            f"{w['description']} (tests requirements: {', '.join(w['requirement_ids'])}; "
            f"protocol assessment IDs: {', '.join(protocol_ids) or 'none'}"
            f"; external assessment: {'not_assessed' if scope != 'protocol' else 'not applicable'})")
    return "\n".join(lines)


def _judge_fields(item: Item, reply: str, base: dict) -> dict:
    obj = parse_json_block(reply)
    if not isinstance(obj, dict):
        raise ValueError("Judge response must be an object")
    if obj.get("error"):
        raise ValueError(f"Judge response reports an error: {obj['error']}")
    fields = ("coverage", "witnesses", "contradictions",
              "ungrounded_additions", "overconstraints")
    for field in fields:
        if not isinstance(obj.get(field), list):
            raise ValueError(f"Judge must explicitly return a list: {field}")
    parsed = {**base, **{field: obj[field] for field in fields}}
    if "external_assessments" in obj:
        parsed["external_assessments"] = obj["external_assessments"]
    return normalize_judgment(item, parsed)


def replay_judgment(item: Item, candidate: str, saved: dict) -> dict:
    """Reassess a saved v3 reply offline under unchanged scoped semantic rules.

    Preserve the actual original prompts, raw reply, usage and error provenance;
    do not claim the old reply was generated with the corrected v4 prompt.
    Replay identities deliberately do not compare with fresh v4 model judgments.
    Apply uniformly to successful and failed finals, never selectively.
    """
    if saved.get("evaluator_version") != ORIGINAL_EVALUATOR_VERSION:
        raise ValueError("Offline recovery requires the original v3 evaluator")
    for key, expected in (
        ("item_id", item.item_id),
        ("annotation_sha256", json_digest(item.annotation)),
        ("candidate_sha256", digest(candidate.encode())),
        ("source_sha256", digest(item.intent.encode())),
        ("source_file_sha256", item.annotation["source"]["sha256"]),
    ):
        if saved.get(key) != expected:
            raise ValueError(f"Saved judgment binding mismatch: {key}")
    if not isinstance(saved.get("judge"), str) or not saved["judge"].strip():
        raise ValueError("Saved judgment needs an evaluator identity")
    if (not isinstance(saved.get("raw_reply"), str)
            or (not saved["raw_reply"].strip() and not saved.get("error"))):
        raise ValueError("Saved judgment has no raw reply to recover")
    base = {k: v for k, v in saved.items() if k not in {
        "error", "coverage", "external_assessments", "witnesses",
        "contradictions", "ungrounded_additions", "overconstraints",
    }}
    base.update(
        judge=saved["judge"] + NORMALIZATION_SUFFIX,
        evaluator_version=REPLAY_EVALUATOR_VERSION,
        recovery={
            "method": "deterministic-external-scope-normalization-v1",
            "original_evaluator_version": saved["evaluator_version"],
            "original_judge": saved["judge"],
            "original_error": saved.get("error"),
            "saved_judgment_sha256": json_digest(saved),
            "new_model_calls": 0,
        },
    )
    if not saved["raw_reply"].strip():
        return {**base, "error": saved["error"]}
    try:
        parsed = _judge_fields(item, saved["raw_reply"], base)
        grade(item, candidate, parsed)
        return parsed
    except ValueError as exc:
        return {**base, "error": f"{type(exc).__name__}: {exc}"}


def _recovery_evaluator(config: dict, *, model: str | None = None) -> dict:
    """Validate caller-supplied frozen v3 settings before making any request."""
    if not isinstance(config, dict) or config.get("evaluator_version") != ORIGINAL_EVALUATOR_VERSION:
        raise ValueError("Recovery evaluator must identify the original v3 version")
    original_id = config.get("judge_id")
    suffix = "-" + ORIGINAL_EVALUATOR_VERSION
    if (not isinstance(original_id, str) or not original_id.startswith("live-judge-")
            or not original_id.endswith(suffix)
            or not original_id[len("live-judge-"):-len(suffix)]):
        raise ValueError("Recovery evaluator needs an original v3 live judge ID")
    if model is not None and original_id != f"live-judge-{model}{suffix}":
        raise ValueError("Recovery evaluator model differs from configured judge model")
    if not isinstance(config.get("system_prompt"), str) or not config["system_prompt"].strip():
        raise ValueError("Recovery evaluator needs the frozen original system prompt")
    return dict(config)


def make_judge(llm: ChatLLM, meter: Meter, judge_id: str):
    """Build the default v4 judge, preserving the public adapter signature."""
    return _make_judge(llm, meter, judge_id)


def make_continuation_judge(llm: ChatLLM, meter: Meter, recovery_evaluator: dict):
    """Build an original-v3 prompt judge with the shared replay identity."""
    recovery = _recovery_evaluator(recovery_evaluator)
    return _make_judge(
        llm, meter, recovery["judge_id"] + NORMALIZATION_SUFFIX,
        recovery_evaluator=recovery)


def _make_judge(llm: ChatLLM, meter: Meter, judge_id: str, *,
                recovery_evaluator: dict | None = None):
    """Build a `Judge` callable (see runner.Judge) over one ChatLLM.

    Binds the returned judgment to `item_id`/`annotation_sha256`/
    `candidate_sha256`/`judge` exactly as `grading.grade()` requires; a
    parse or transport failure is surfaced via the judgment's own `error`
    field so the cell stays in the denominator rather than crashing the run.
    ``recovery_evaluator`` supplies the original v3 evaluator_version, judge_id
    and system_prompt. Continuation uses the byte-identical v3 request template
    and the same deterministic normalization identity as imported saved replies.
    The caller must obtain the prompt from the frozen campaign, never recreate it.
    """
    recovery = (_recovery_evaluator(recovery_evaluator)
                if recovery_evaluator is not None else None)
    if recovery and judge_id != recovery["judge_id"] + NORMALIZATION_SUFFIX:
        raise ValueError("Continuation judge ID must match the normalized original judge")
    system = recovery["system_prompt"] if recovery else _JUDGE_SYSTEM

    def judge(item: Item, candidate: str) -> dict:
        annotation = item.annotation
        base = {
            "item_id": item.item_id,
            "annotation_sha256": json_digest(annotation),
            "candidate_sha256": digest(candidate.encode()),
            "judge": recovery["judge_id"] if recovery else judge_id,
        }
        before = (meter.tokens_in, meter.tokens_out, meter.measured_calls)
        protocol_ids = [r["rid"] for r in annotation["requirements"]
                        if r["scope"] == "protocol"]
        external_ids = [r["rid"] for r in annotation["requirements"]
                        if r["scope"] == "external"]
        witness_ids = {w["wid"]: witness_scope(w, annotation["requirements"])
                       for w in annotation["witnesses"]}
        allowlists = (f"=== PROTOCOL COVERAGE ID ALLOWLIST (coverage.rid only) ===\n"
                f"{json.dumps(protocol_ids)}\n\n"
                f"=== EXTERNAL CONTEXT ID ALLOWLIST (never coverage.rid) ===\n"
                f"{json.dumps(external_ids)}\n\n"
                f"=== WITNESS ID ALLOWLIST AND FIXED SCOPES ===\n"
                f"{json.dumps(witness_ids)}\n\n")
        user = (f"=== ORIGINAL TASK SPECIFICATION ===\n{item.intent}\n\n"
                f"=== FULL FROZEN ANNOTATION CONTEXT ===\n"
                f"{json.dumps(annotation, ensure_ascii=False, indent=2)}\n\n"
                f"{'' if recovery else allowlists}"
                f"=== REQUIREMENTS (protocol-scored only) ===\n"
                f"{_requirements_block(annotation)}\n\n"
                f"=== WITNESSES ===\n{_witnesses_block(annotation)}\n\n"
                f"=== CANDIDATE PROTOCOL ===\n{candidate}")
        base.update(evaluator_version=ORIGINAL_EVALUATOR_VERSION if recovery else EVALUATOR_VERSION,
                    source_sha256=digest(item.intent.encode()),
                    source_file_sha256=annotation["source"]["sha256"],
                    source_format=annotation["source"].get("format", "text"),
                    system_prompt_sha256=digest(system.encode()),
                    user_prompt_sha256=digest(user.encode()))
        reply = ""
        transport_error = None
        try:
            reply = llm.complete(system, user, stage="judge")
        except Exception as exc:  # noqa: BLE001 — provider failure surface only
            transport_error = f"{type(exc).__name__}: {exc}"
        tin = meter.tokens_in - before[0] if meter.measured_calls > before[2] else None
        tout = meter.tokens_out - before[1] if meter.measured_calls > before[2] else None
        raw = {
            **base,
            "raw_reply": reply,
            "usage": {"tokens_in": tin, "tokens_out": tout, "usd": None},
        }
        if transport_error:
            raw["error"] = transport_error
        if recovery:
            if not reply.strip() and not transport_error:
                raw["error"] = "ValueError: Judge response is empty"
            return replay_judgment(item, candidate, raw)
        if transport_error:
            return raw
        try:
            parsed = _judge_fields(item, reply, raw)
            grade(item, candidate, parsed)
            return parsed
        except ValueError as exc:
            return {**raw, "error": f"{type(exc).__name__}: {exc}"}

    return judge


def build_live_adapters(*, generator_meter: Meter | None = None,
                        judge_meter: Meter | None = None,
                        method: str = "source_grounded", training_pack=None,
                        evaluation_items: tuple[Item, ...] | None = None,
                        allow_training_overlap: bool = False,
                        recovery_evaluator: dict | None = None):
    """Convenience: build (generate, judge, generator_id, judge_id) using the
    settings-resolved generator/judge models (see `settings.py` defaults:
    generator=gpt-5.4, judge=gpt-5.6-sol, both via `build_chat`).

    To continue a recovered campaign, ``recovery_evaluator`` must contain its
    original ``evaluator_version`` (v3), ``judge_id``, and frozen ``system_prompt``.
    The original judge model must match the actual configured transport. The
    caller remains responsible for comparing all other frozen campaign settings.
    """
    from experiments.intent_loop import settings as settings_mod

    isolation = None
    if method not in METHOD_VERSIONS:
        raise ValueError(f"Unknown method: {method}")
    if training_pack is not None:
        if not evaluation_items:
            raise ValueError("A training pack requires explicit evaluation items for exclusion checks")
        isolation = training_pack.check_eval(
            evaluation_items, allow_overlap=allow_training_overlap)
    s = settings_mod.load()
    if not s.is_usable():
        raise ValueError("Configure explicit endpoint and distinct generator/judge models before live use")
    gen_meter = generator_meter if generator_meter is not None else Meter()
    jud_meter = judge_meter if judge_meter is not None else Meter()
    generator_llm = build_chat(gen_meter, role="learner")
    judge_llm = build_chat(jud_meter, role="judge")
    gen_config = transport_config(generator_llm)
    judge_config = transport_config(judge_llm)
    if gen_config["model"] == judge_config["model"]:
        raise ValueError("Generator and independent judge must use different models")
    recovery = (_recovery_evaluator(recovery_evaluator, model=judge_config["model"])
                if recovery_evaluator is not None else None)
    judge_id = (recovery["judge_id"] + NORMALIZATION_SUFFIX if recovery else
                f"live-judge-{judge_config['model']}-{EVALUATOR_VERSION}")
    generator_id = f"live-generator-{gen_config['model']}-{METHOD_VERSIONS[method]}"
    generate = make_generate(generator_llm, gen_meter, method=method,
                            training_pack=training_pack)
    generate.frozen_config = {
        "method": method, "method_version": METHOD_VERSIONS[method],
        "evaluator_version": REPLAY_EVALUATOR_VERSION if recovery else EVALUATOR_VERSION,
        "generator_transport": gen_config, "judge_transport": judge_config,
        "prompts": {name: value for name, value in globals().items()
                   if name in {"_DRAFT_SYSTEM", "_REVISE_SYSTEM",
                               "_FAITHFUL_REVISE_SYSTEM", "_FEEDBACK_SYSTEM",
                               "_SOURCE_REVIEW", "_SOURCE_REVISE", "_JUDGE_SYSTEM"}},
        "training_pack": training_pack.identity if training_pack else None,
        "training_pack_content": training_pack.payload if training_pack else None,
        "training_target": "faithfulness_feedback and faithfulness_repair only",
        "training_eval_isolation": isolation,
        "transport_source_sha256": digest(
            Path(__file__).parents[1].joinpath("llm.py").read_bytes()),
        "retrieval_source_sha256": digest(
            Path(__file__).parents[2].joinpath("seam_bench", "t0", "exemplars.py").read_bytes()),
    }
    if recovery:
        generate.frozen_config["prompts"]["_JUDGE_SYSTEM"] = recovery["system_prompt"]
    generate.frozen_config["prompt_sha256"] = json_digest(
        generate.frozen_config["prompts"])
    judge = (make_continuation_judge(judge_llm, jud_meter, recovery) if recovery else
             make_judge(judge_llm, jud_meter, judge_id))
    return (generate, judge,
           generator_id, judge_id, gen_meter, jud_meter)


def transport_config(llm: ChatLLM) -> dict:
    """Freeze the actual adapter, not guessed settings or secret fingerprints."""
    settings = getattr(llm, "settings", None)
    if settings is None:
        # The fallback can silently ignore role-specific deployments. Do not
        # spend on an experiment whose actual transport cannot be identified.
        raise ValueError("Live benchmark requires an explicitly configured ApiChat endpoint/model")
    endpoint = urlsplit(settings.endpoint)
    if endpoint.username or endpoint.password or endpoint.query or endpoint.fragment:
        raise ValueError("Endpoint must not contain credentials, query parameters or fragments")
    return {
        "adapter": f"{type(llm).__module__}.{type(llm).__name__}",
        "provider": settings.provider, "model": settings.model,
        "endpoint": urlunsplit(endpoint),
        "api_version": settings.api_version if settings.provider == "azure" else None,
        "max_tokens": llm.max_tokens,
        "empty_reply_retry_max_tokens": llm.max_tokens * 2,
        "token_parameter": "max_tokens; fallback max_completion_tokens on provider rejection",
        "sampling": {"temperature": "provider default (not sent)",
                    "top_p": "provider default (not sent)",
                    "seed": "not sent", "reasoning_effort": "provider default (not sent)"},
        "sdk_retries": getattr(getattr(llm, "_client", None), "max_retries", None),
        "openai_sdk_version": version("openai"),
    }
