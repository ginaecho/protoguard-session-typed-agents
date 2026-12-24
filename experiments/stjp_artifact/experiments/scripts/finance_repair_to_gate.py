"""Run a semantic-feedback repair-to-gate prototype with paid Azure calls."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments.intent_loop import settings
from experiments.intent_loop.benchmark.dataset import digest, load_dataset
from experiments.intent_loop.benchmark.live import make_generate
from experiments.intent_loop.benchmark.nuscr_validation import (
    DEFAULT_IMAGE, NuscrDockerValidator,
)
from experiments.intent_loop.benchmark.repair_to_gate import (
    REPAIR_TO_GATE_VERSION, compose_faithful_valid_gate, run_repair_to_gate,
)
from experiments.intent_loop.benchmark.roundwise_metric import extract_commitments
from experiments.intent_loop.llm import ApiChat, Meter
from experiments.scripts.roundwise_v5 import (
    FROZEN_API_VERSION, FROZEN_JUDGE_MODEL, V5ApiChat,
    build_v5_evaluation_plan, evaluate_v5_candidate, v5_execution_contract,
)
from experiments.seam_bench.t0.artifact_validation import (
    validate_refinement_sidecar,
)
from experiments.seam_bench.t0.drafter import split_guard_sidecar


DEFAULT_ANNOTATIONS = (
    ROOT / "experiments" / "intent_loop" / "benchmark" / "annotations.json")
DEFAULT_PROJECT_ENDPOINT = (
    "https://your-resource.services.ai.azure.com/api/projects/your-project")


def normalize_azure_openai_endpoint(endpoint: str) -> str:
    """Return the Azure resource root required by the AzureOpenAI client."""
    normalized = endpoint.strip().rstrip("/")
    suffix = "/openai/v1"
    if normalized.endswith(suffix):
        normalized = normalized[:-len(suffix)]
    return normalized.rstrip("/") + "/"


def load_reused_assessment(
        path: Path, initial_sha256: str, item_id: str) -> tuple[dict, dict]:
    """Load one exact candidate-bound v5 assessment with provenance."""
    source = json.loads(path.read_text(encoding="utf-8"))
    if (
            source.get("status") == "complete"
            and source.get("candidate_sha256") == initial_sha256):
        assessment = source
    else:
        matching = [
            attempt["assessment"]
            for attempt in source.get("attempts", [])
            if attempt.get("candidate_sha256") == initial_sha256
            and isinstance(attempt.get("assessment"), dict)
            and attempt["assessment"].get("status") == "complete"
        ]
        if len(matching) != 1:
            raise ValueError(
                "reuse source must contain exactly one complete assessment "
                "for the initial candidate")
        assessment = matching[0]
    combined = (assessment.get("aggregate") or {}).get(
        "combined_judgment") or {}
    if combined.get("item_id") != item_id:
        raise ValueError(
            "reused assessment item differs from the selected item")
    return assessment, {
        "source_path": str(path),
        "source_result_sha256": digest(path.read_bytes()),
        "candidate_sha256": initial_sha256,
        "assessment_plan_sha256": assessment.get("plan_sha256"),
        "policy": (
            "Reused only as the repair-review assessment. The independent "
            "final assessment remains a new live request."),
    }


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--item-id", default="finance")
    parser.add_argument("--initial", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--annotations", type=Path, default=DEFAULT_ANNOTATIONS)
    parser.add_argument(
        "--endpoint", default="https://your-resource.openai.azure.com/")
    parser.add_argument(
        "--project-endpoint", default=DEFAULT_PROJECT_ENDPOINT)
    parser.add_argument("--generator", default="gpt-5.4")
    parser.add_argument("--judge", default=FROZEN_JUDGE_MODEL)
    parser.add_argument("--max-repairs", type=int, default=5)
    parser.add_argument("--max-tokens", type=int, default=16384)
    parser.add_argument("--image", default=DEFAULT_IMAGE)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument(
        "--reuse-repair-result", "--reuse-assessment",
        dest="reuse_assessment",
        type=Path,
        help=(
            "Reuse a completed, candidate-hash-matched v5 assessment or prior "
            "repair result. Independent final verification remains live."
        ),
    )
    parser.add_argument("--authorized-live", action="store_true")
    return parser


def main() -> int:
    args = create_parser().parse_args()
    if not args.authorized_live:
        raise SystemExit("Refusing paid model calls without --authorized-live")
    if args.judge != FROZEN_JUDGE_MODEL:
        raise ValueError(
            f"v5 assessment requires judge {FROZEN_JUDGE_MODEL!r}")
    requested_endpoint = args.endpoint
    endpoint = normalize_azure_openai_endpoint(requested_endpoint)
    if endpoint != v5_execution_contract()["endpoint"]:
        raise ValueError("endpoint differs from the frozen v5 contract")
    if args.out.exists():
        raise FileExistsError(f"output already exists: {args.out}")

    items = [
        item for item in load_dataset(args.annotations, ROOT)
        if item.item_id == args.item_id
    ]
    if len(items) != 1:
        raise ValueError(
            "approved annotations must contain exactly one selected item")
    item = items[0]
    initial = args.initial.read_text(encoding="utf-8")
    initial_sha256 = digest(initial.encode())
    reused_assessment = None
    reused_assessment_provenance = None
    if args.reuse_assessment:
        reused_assessment, reused_assessment_provenance = (
            load_reused_assessment(
                args.reuse_assessment, initial_sha256, item.item_id))
    validator = NuscrDockerValidator(
        args.out / "nuscr-stage",
        image=args.image,
        timeout_s=args.timeout,
    )
    image_identity = validator.availability()
    if not image_identity.get("available"):
        raise RuntimeError(
            "nuScr Docker image is unavailable; refusing paid model calls: "
            f"{image_identity.get('error', image_identity)}")

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "initial.txt").write_text(initial, encoding="utf-8")

    generator_settings = settings.Settings(
        provider="azure",
        endpoint=endpoint,
        model=args.generator,
        max_tokens=args.max_tokens,
        api_version=FROZEN_API_VERSION,
    )
    judge_settings = settings.Settings(
        provider="azure",
        endpoint=endpoint,
        model=args.judge,
        max_tokens=args.max_tokens,
        api_version=FROZEN_API_VERSION,
    )
    generator_meter = Meter()
    judge_meter = Meter()
    generator = make_generate(
        ApiChat(generator_settings, meter=generator_meter),
        generator_meter,
        method="source_grounded",
    )
    judge_llm = V5ApiChat(judge_settings, meter=judge_meter)
    def validate(candidate: str) -> dict:
        nuscr = validator(candidate)
        protocol, sidecar = split_guard_sidecar(candidate)
        refinement_ok, refinement_diagnostic = validate_refinement_sidecar(
            protocol, sidecar, required=False)
        return {
            "valid": nuscr.get("status") == "ok" and refinement_ok,
            "nuscr": nuscr,
            "refinement": {
                "valid": refinement_ok,
                "diagnostic": refinement_diagnostic,
            },
        }

    def assess(current_item, candidate, inventory, round_no):
        if reused_assessment is not None and round_no == 0:
            if digest(candidate.encode()) != initial_sha256:
                raise ValueError(
                    "reused repair assessment applies only to round 0 candidate")
            return reused_assessment
        plan = build_v5_evaluation_plan(current_item, candidate, inventory)
        write_json(args.out / "plans" / f"round_{round_no}.json", plan)
        return evaluate_v5_candidate(
            current_item,
            candidate,
            inventory,
            plan,
            judge_llm,
            judge_meter,
            judge_id=f"{item.item_id}-repair-review-{args.judge}-v5",
            cache_root=args.out / "assessment-cache" / f"round_{round_no}",
            transport=v5_execution_contract(),
        )

    config = {
        "schema_version": 1,
        "purpose": (
            f"{item.item_id} development prototype. Semantic assessments are "
            "returned to generation and are not unbiased benchmark evidence."
        ),
        "version": REPAIR_TO_GATE_VERSION,
        "item_id": item.item_id,
        "initial_candidate_sha256": initial_sha256,
        "generator": args.generator,
        "repair_reviewer": args.judge,
        "project_endpoint": args.project_endpoint,
        "requested_api_endpoint": requested_endpoint,
        "endpoint": endpoint,
        "api_version": FROZEN_API_VERSION,
        "max_repairs": args.max_repairs,
        "semantic_f1_policy": (
            "reported as a continuous metric, not used as a threshold"),
        "compatible_order_policy": (
            "A syntax-inventory control_dependency with grounding other than "
            "yes is non-blocking only when compatibility is yes. Messages, "
            "branches, and guards follow the compatible-elaboration policy. "
            "Incompatible orderings remain blocking."
        ),
        "compatible_elaboration_policy": (
            "Precision grounding partial is non-blocking when compatibility "
            "is yes. Grounding no or unknown remains blocking, except for a "
            "compatible participant-local control dependency."
        ),
        "formal_validator": {
            "image": args.image,
            "image_identity": image_identity,
            "timeout_seconds": args.timeout,
        },
        "evaluator_leakage_disclosure": (
            "The v5 semantic assessment supplies learning points to the next "
            "repair. Do not compare this result as a blinded repair arm."
        ),
        "reused_repair_assessment": reused_assessment_provenance,
    }
    write_json(args.out / "config.json", config)

    def checkpoint(attempt: dict) -> None:
        round_no = attempt["round"]
        candidate_sha256 = attempt["candidate_sha256"]
        candidate_path = (
            args.out / "candidates" /
            f"round_{round_no}_{candidate_sha256}.txt")
        candidate_path.parent.mkdir(parents=True, exist_ok=True)
        candidate_path.write_text(attempt["candidate"], encoding="utf-8")
        record = dict(attempt)
        record.pop("candidate")
        write_json(args.out / "attempts" / f"round_{round_no}.json", record)

    try:
        result = run_repair_to_gate(
            item,
            initial,
            generate=generator,
            validate=validate,
            assess=assess,
            max_repairs=args.max_repairs,
            checkpoint=checkpoint,
        )
        for attempt in result["attempts"]:
            attempt.pop("candidate")

        if result["status"] == "passed":
            final_candidate = result["final_candidate"]
            final_inventory = extract_commitments(final_candidate)
            final_plan = build_v5_evaluation_plan(
                item, final_candidate, final_inventory)
            independent = evaluate_v5_candidate(
                item,
                final_candidate,
                final_inventory,
                final_plan,
                judge_llm,
                judge_meter,
                judge_id=f"{item.item_id}-independent-final-{args.judge}-v5",
                cache_root=args.out / "independent-final-cache",
                transport=v5_execution_contract(),
            )
            result["independent_verification"] = {
                "assessment": independent,
                "gate": compose_faithful_valid_gate(
                    result["attempts"][-1]["formal"],
                    independent,
                    {
                        row["rid"] for row in item.annotation["requirements"]
                        if row["scope"] == "protocol"
                        and row["priority"] == "must"
                    }),
                "note": (
                    "Separate post-repair request. It did not provide feedback "
                    "to generation, but uses the same deployment."),
            }
        result.pop("final_candidate", None)
        result["usage"] = {
            "generator": generator_meter.to_dict(),
            "semantic_assessor": judge_meter.to_dict(),
        }
        write_json(args.out / "result.json", result)
    except Exception as exc:
        write_json(args.out / "failure.json", {
            "schema_version": 1,
            "error": f"{type(exc).__name__}: {exc}",
            "generator_usage": generator_meter.to_dict(),
            "semantic_assessor_usage": judge_meter.to_dict(),
        })
        raise

    print(json.dumps({
        "item_id": item.item_id,
        "status": result["status"],
        "repairs_used": result["repairs_used"],
        "final_candidate_sha256": result.get("final_candidate_sha256"),
        "independent_gate": (
            result.get("independent_verification", {}).get("gate", {}).get(
                "passed")),
        "out": str(args.out),
    }, indent=2))
    return 0 if result["status"] == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
