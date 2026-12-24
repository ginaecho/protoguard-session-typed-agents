"""Immutable, evaluator-only recovery for interrupted roundwise campaigns.

Recovery validates and imports generation/formal evidence, then deterministically
replays the original retention policy into a pre-judge checkpoint.  It never
calls a model or Docker.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import asdict
from importlib.metadata import version
import json
from pathlib import Path
import re
import shutil
from urllib.parse import urlsplit, urlunsplit

from experiments.intent_loop.benchmark.campaign import (
    DiskMemo, read_json, source_hashes, write_json,
)
from experiments.intent_loop.benchmark.dataset import digest, json_digest, load_dataset
from experiments.intent_loop.benchmark.live import (
    METHOD_VERSIONS, _DRAFT_SYSTEM, _FAITHFUL_REVISE_SYSTEM,
    _FEEDBACK_SYSTEM, _REVISE_SYSTEM, _SOURCE_REVIEW, _SOURCE_REVISE,
    generation_prompt_identity,
)
from experiments.intent_loop.benchmark.nuscr_validation import (
    ENUM_FAILURE_CLASSIFIER_ID,
    LEGACY_NUSCR_VALIDATOR_ID,
    NUSCR_VALIDATOR_ID,
    PRIOR_ENUM_FAILURE_CLASSIFIER_ID,
    PRIOR_NUSCR_VALIDATOR_ID,
    PRIOR_PROJECTABILITY_FAILURE_RULE_ID,
    PROJECTABILITY_FAILURE_RULE_ID,
    reclassify_captured_nuscr_record,
    reclassify_prior_captured_nuscr_record,
)
from experiments.intent_loop.benchmark.roundwise import (
    DEFAULT_ANNOTATIONS, DEFAULT_CASES,
    KNOWN_UNSUPPORTED_REPAIR_CANDIDATE_SHA256,
    KNOWN_UNSUPPORTED_REPAIR_FORMAL_RECORD,
    KNOWN_UNSUPPORTED_REPAIR_FORMAL_SHA256,
    KNOWN_UNSUPPORTED_REPAIR_ITEM, KNOWN_UNSUPPORTED_REPAIR_POLICY_ID,
    KNOWN_UNSUPPORTED_REPAIR_POLICY_VERSION, KNOWN_UNSUPPORTED_REPAIR_STDERR,
    ROOT, ROUNDWISE_VERSION, _generate_trial, generation_semantics_identity,
    is_known_unsupported_repair_eligible, known_unsupported_feature_policy,
)
from experiments.intent_loop.benchmark.roundwise_metric import (
    INVENTORY_VERSION, METRIC_VERSION, InventoryError, extract_commitments,
)
from experiments.intent_loop.benchmark.roundwise_live import (
    EVALUATOR_VERSION, JUDGE_SCHEMA_VERSION, build_evidence_catalog,
    judge_frozen_config, legacy_judge_frozen_config,
)
from experiments.intent_loop.benchmark.runner import CONDITIONS, Request, Response

RECOVERY_VERSION = "roundwise-evaluator-recovery-v1"
RECLASSIFICATION_VERSION = "roundwise-formal-reclassification-v1"
JUDGMENT_DISPOSITION_VERSION = "roundwise-completed-judge-error-disposition-v1"
CONTINUATION_COMPATIBILITY_VERSION = "known-parent-generation-compatibility-v1"
JUDGMENT_DISPOSITION_COMPATIBILITY_VERSION = (
    "reviewed-judgment-disposition-compatibility-v1")
KNOWN_UNSUPPORTED_RECOVERY_VERSION = "roundwise-known-unsupported-recovery-v1"
KNOWN_UNSUPPORTED_COMPATIBILITY_VERSION = (
    "reviewed-known-unsupported-repair-compatibility-v1")
PROJECTABILITY_RECLASSIFICATION_VERSION = (
    "roundwise-projectability-whitespace-reclassification-v1")
PROJECTABILITY_RECLASSIFICATION_COMPATIBILITY_VERSION = (
    "reviewed-projectability-whitespace-reclassification-compatibility-v1")
KNOWN_UNSUPPORTED_FEATURE_RECOVERY_VERSION = (
    "roundwise-known-unsupported-feature-disposition-recovery-v1")
KNOWN_UNSUPPORTED_FEATURE_COMPATIBILITY_VERSION = (
    "reviewed-known-unsupported-feature-disposition-compatibility-v1")
_FEATURE_DISPOSITION_PARENT_MANIFEST_SHA256 = (
    "2c26f82745c41e05f332b948aedf88f406ed29c6892a8cb2109acbdee07a9449")
_FEATURE_DISPOSITION_PARENT_IDENTITY_SHA256 = (
    "4cfdb0193911dfb0cf6364249e0f3f7f26f8e6d9626abd6c53cd923ecd5e2e5e")
_FEATURE_DISPOSITION_PARENT_INCOMPLETE_SHA256 = (
    "54f85fdcaf82b59c78a4660dd9f731f4695bfc32e50a324117fd70144e1ea0af")
_FEATURE_DISPOSITION_TARGET_CANDIDATE_SHA256 = (
    "1a261626a972533a2fa0793969227c10f20e151500087b5f855fe886006f889a")
_FEATURE_DISPOSITION_TARGET_FORMAL_RECORD = (
    "cache/nuscr/"
    "034d8af8c4894dfb4eec9f6cef2122cae98fd6e8134bab2ed3fd4a7037b3f2a2.json")
_FEATURE_DISPOSITION_TARGET_FORMAL_SHA256 = (
    "459f6f007c0c47614eb9a54d99ee79300169c9bf6f710603e9eb59c9b8ef6076")
_FEATURE_DISPOSITION_PARENT_GENERATION_SEMANTICS = {
    "schema_version": 1,
    "request_construction_version": "roundwise-request-orchestration-v1",
    "request_construction_sha256":
        "d622694cc2faa7af76e9fc62d71197640008731f236e5250af4aca291499ed1f",
    "request_function_sha256": {
        "_response_call":
            "b31fc22c7e93eff8b742347426325c7addc2e76e815aef7bd0a95cd208f3d909",
        "_compiler_feedback":
            "ca3fd2a59f2dfccb4111d48e94630d326fb3074e3be40e55556c3861339e42dd",
        "_generate_trial":
            "cd1db51652cc321496b54d5fbfbc17f93a5feeeed08debd4af76ed9ccb3ca036",
    },
    "proposal_retention_version": "formal-validity-regression-only-v1",
    "proposal_retention_sha256":
        "b4540c2cf0b108eb28591faae601db2c196b89f0fac80898af15e8c484489213",
    "proposal_retention_rule": (
        "reject iff retained candidate is formally valid and proposal is "
        "formally invalid; semantic judgments never select candidates"),
}
_KNOWN_PARENT_MANIFEST_SHA256 = (
    "ed7d9f11d7f7f191454ad97ee48e4e7c594284d273423d9e550eb9651a0bccca")
_KNOWN_PARENT_IDENTITY_SHA256 = (
    "7d79e17d10fdbc1a0de3544d28c67d409d57ec3a47b7e2f0216acf3c82bbc4d5")
_KNOWN_STOPPED_CHILD_MANIFEST_SHA256 = (
    "acc88513627f37435e6ffaf719e4d4b7a941de238638274db8272c755c60fb30")
_KNOWN_STOPPED_CHILD_IDENTITY_SHA256 = (
    "f9eff9060485a0af04a2596d37976dba19576ffd384c8805f2b0e7b277a94c8d")
_KNOWN_OFFLINE_RECOVERY_MANIFEST_SHA256 = (
    "b50b1e70e1732e6f4744dfd8079a14ba163797de5ad18a32fe0e69a2d5e8fb39")
_KNOWN_OFFLINE_RECOVERY = (
    ROOT / ".copilot" /
    "faithfulness_roundwise_recovery_offline_20260915T181211Z"
)
_REVIEWED_GENERATION_SEMANTICS = {
    "schema_version": 1,
    "request_construction_version": "roundwise-request-orchestration-v1",
    "request_construction_sha256":
        "97776a217873fd50388fa87343d11bb5e7ebba77bf6faa061bfe28abf9eb580b",
    "request_function_sha256": {
        "_response_call":
            "b31fc22c7e93eff8b742347426325c7addc2e76e815aef7bd0a95cd208f3d909",
        "_compiler_feedback":
            "ca3fd2a59f2dfccb4111d48e94630d326fb3074e3be40e55556c3861339e42dd",
        "_generate_trial":
            "64bbf3ccf3019a872b0fe8ee903227dba4409751c50ceac1d7350b9c0e5dae55",
    },
    "proposal_retention_version": "formal-validity-regression-only-v1",
    "proposal_retention_sha256":
        "b4540c2cf0b108eb28591faae601db2c196b89f0fac80898af15e8c484489213",
    "proposal_retention_rule": (
        "reject iff retained candidate is formally valid and proposal is "
        "formally invalid; semantic judgments never select candidates"
    ),
}
_REVIEWED_PARENT_CHANGED_SOURCES = {
    "experiments\\intent_loop\\benchmark\\roundwise.py":
        "1694efc15a1474aaf93c1a2af9b12a8ac054400e689f009f8ccf84864f418c2e",
    "experiments\\intent_loop\\benchmark\\roundwise_live.py":
        "b22f08ac92fd36aa2f8b0e5fd987f01e2e19dbea55ba59a4d91fcaf859f8db6d",
    "experiments\\intent_loop\\benchmark\\roundwise_metric.py":
        "d60370112877d92ee7f99c7b0ca7af8969936db3fadcda95718cd5a961334748",
}
_REVIEWED_ADDED_SOURCES = {
    "experiments\\intent_loop\\benchmark\\evidence_catalog.py",
    "experiments\\intent_loop\\benchmark\\roundwise_recovery.py",
}
_REVIEWED_CURRENT_SOURCE_HASHES = {
    "experiments\\intent_loop\\benchmark\\roundwise.py":
        "063a0c84f72e81262da8ea4594ce2d2e50696662d90fb8165a17f4b154e68cad",
    "experiments\\intent_loop\\benchmark\\roundwise_live.py":
        "6ee1da528278dd9bd31245c98fb30237da437ec706d5e43e0fb56661cdf6ce77",
    "experiments\\intent_loop\\benchmark\\roundwise_metric.py":
        "3934bf792aaa17baa7cb42b98c9764420ef72ed76242ff8c936e550583e89cd0",
    "experiments\\intent_loop\\benchmark\\evidence_catalog.py":
        "35d4d23ca2da146de791983c7c1aea78e9bf9c2ce07d69599841824245eaeeb3",
}
_REVIEWED_RECOVERY_SOURCE_SHA256 = "0989ce8fdee89aed0f78a5ede7b11707f09176e4ab237add97261fcf459ad6c1"
_GENERATOR_ID = (
    f"live-generator-gpt-5.4-{METHOD_VERSIONS['source_grounded']}")
_EXPECTED_STAGES = {
    ("shared", 0, "draft"),
    *(("compiler_repair", n, "compiler_repair") for n in range(1, 4)),
    *((arm, n, stage) for arm in ("faithfulness_repair", "generic_revision")
      for n in range(1, 4)
      for stage in (
          ("faithfulness_feedback", "faithfulness_repair")
          if arm == "faithfulness_repair"
          else ("generic_feedback", "generic_revision"))),
}

_GENERATION_CONFIG_FIELDS = (
    "method",
    "method_version",
    "generator_transport",
    "generation_prompts",
    "generation_prompt_identity",
    "generation_prompt_sha256",
    "paid_call_authorized",
)
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_JUDGMENT_ERROR_PARENT_IDENTITY_SHA256 = (
    "df005875390f889988e5180c8335646dd1243fb6bc0e76e26c6312ccaa6a3ea4")
_JUDGMENT_DISPOSITION = {
    "disposition_id": "react18-compiler-r1-fixed-precision-id-error-v1",
    "item_id": "react18_migration",
    "candidate_sha256":
        "2df264e60f90cf2873ea3c6f628669fb848d9bee74aeaf27e7352be66ead2e86",
    "cache_record":
        "cache/judging/"
        "01bea31f48de19892c6fabed88bf227f740129a111b7aabfaf0da42e64de4c4e.json",
    "error": (
        "ValueError: precision IDs must exactly match fixed denominator; "
        "missing=['scribble-syntax-commitments-v3:control_dependency:"
        "779cd06ac35e73125f2c'], unknown=['scribble-syntax-commitments-v3:"
        "control_dependencycaf0e18d15348935521']"
    ),
    "evaluator_version": EVALUATOR_VERSION,
    "judge_schema_version": JUDGE_SCHEMA_VERSION,
}
_CONTINUATION_IDENTITY_FIELDS = {
    "generator",
    "generation_config",
    "generation_semantics",
    "validator_config",
    "judge",
    "judge_transport",
    "judge_config",
    "roundwise_version",
    "metric_version",
    "inventory_version",
    "sources",
    "annotations",
    "implementation_source_hashes",
}
_KNOWN_UNSUPPORTED_PARENT_IDENTITY_SHA256 = (
    "d6d113396cdbb5c342482f6665c71177c49a68abdc020593e66563e593e53988")
_KNOWN_UNSUPPORTED_PARENT_TRIAL_SHA256 = {
    "finance":
        "c0194d8c336e4f2a4554a1808c88093f2f2e74c4953b3d2386f3f6a06b977f19",
    "agenticpay_settlement":
        "7d95daf581fc1310316bd2b506f72f92e2e95f49859c2e758f11bdd8b5422823",
    "react18_migration":
        "29bec11ba3f700167e88f30f22d73a4ef3093258c867451a6e1a84625bad368a",
}
_KNOWN_UNSUPPORTED_INCOMPLETE_SHA256 = (
    "18a999e93b9a2a9481ea416435468caf03fe1798722fa160c406fdd5c5d8b22b")
_PROJECTABILITY_PARENT_MANIFEST_SHA256 = (
    "75db41fa6f563b54fe04730547ccce216095ea7129076d9def8279a0f3e068b8")
_PROJECTABILITY_PARENT_IDENTITY_SHA256 = (
    "72c02006b0616bc84511068d8b331bc73b2494ca5d5d4cf2f2cc17f2b0def130")
_PROJECTABILITY_PARENT_INCOMPLETE_SHA256 = (
    "abbaf091ad78399faee54f076f1740386cb9526d8231b78aab05e4ccda1e7c20")
_PROJECTABILITY_TARGET_CANDIDATE_SHA256 = (
    "12b1b10ab0b52b8bebe77811d744721c24ae623dae59d0122c4e0a490059f457")
_PROJECTABILITY_TARGET_RAW_RECORD = (
    "cache/nuscr/"
    "38430568fe1b934355dca1b07ca513931a6fc40232623421537d5bc5b5021cef.json")
_PROJECTABILITY_TARGET_RAW_RECORD_SHA256 = (
    "ebf67e5bba6b3dbcb8d9d7bdfcf380a662e9ff3dcff5955eb13160ca4e4f0302")


def planned_transport_config(*, provider: str, endpoint: str, model: str,
                             api_version: str | None,
                             max_tokens: int) -> dict:
    """Freeze ApiChat transport settings without constructing a live client."""
    from openai import DEFAULT_MAX_RETRIES

    parsed = urlsplit(endpoint)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError(
            "Endpoint must not contain credentials, query parameters or fragments")
    return {
        "adapter": "experiments.intent_loop.llm.ApiChat",
        "provider": provider,
        "model": model,
        "endpoint": urlunsplit(parsed),
        "api_version": api_version if provider == "azure" else None,
        "max_tokens": max_tokens,
        "empty_reply_retry_max_tokens": max_tokens * 2,
        "token_parameter":
            "max_tokens; fallback max_completion_tokens on provider rejection",
        "sampling": {
            "temperature": "provider default (not sent)",
            "top_p": "provider default (not sent)",
            "seed": "not sent",
            "reasoning_effort": "provider default (not sent)",
        },
        "sdk_retries": DEFAULT_MAX_RETRIES,
        "openai_sdk_version": version("openai"),
    }


def generation_frozen_config(generator_transport: dict) -> dict:
    """Build the generation-only identity shared by live and recovery gates."""
    config = {
        "method": "source_grounded",
        "method_version": METHOD_VERSIONS["source_grounded"],
        "generator_transport": generator_transport,
        "generation_prompts": {
            "draft": _DRAFT_SYSTEM,
            "revise": _REVISE_SYSTEM,
            "faithful_revise": _FAITHFUL_REVISE_SYSTEM,
            "feedback": _FEEDBACK_SYSTEM,
            "source_review": _SOURCE_REVIEW,
            "source_revise": _SOURCE_REVISE,
        },
        "generation_prompt_identity": generation_prompt_identity(),
        "paid_call_authorized": True,
    }
    config["generation_prompt_sha256"] = json_digest(
        config["generation_prompts"])
    return config


def _generation_config_view(config: dict) -> dict:
    missing = [key for key in _GENERATION_CONFIG_FIELDS if key not in config]
    if missing:
        raise ValueError(
            f"continuation generation regime drift: missing config {missing}")
    return {key: config[key] for key in _GENERATION_CONFIG_FIELDS}


def _validate_source_compatibility(parent_hashes: dict[str, str],
                                   current_hashes: dict[str, str]) -> dict:
    old_paths = set(parent_hashes)
    current_paths = set(current_hashes)
    removed = old_paths - current_paths
    added = current_paths - old_paths
    changed = {
        path for path in old_paths & current_paths
        if parent_hashes[path] != current_hashes[path]
    }
    if (removed or added != _REVIEWED_ADDED_SOURCES
            or changed != set(_REVIEWED_PARENT_CHANGED_SOURCES)
            or any(parent_hashes.get(path) != expected
                   for path, expected in _REVIEWED_PARENT_CHANGED_SOURCES.items())
            or any(current_hashes.get(path) != expected
                   for path, expected in _REVIEWED_CURRENT_SOURCE_HASHES.items())
            or current_hashes.get(
                "experiments\\intent_loop\\benchmark\\roundwise_recovery.py")
            != digest(Path(__file__).read_bytes())
            or _normalized_recovery_source_sha256()
            != _REVIEWED_RECOVERY_SOURCE_SHA256):
        raise ValueError(
            "unexpected implementation source drift from reviewed legacy parent: "
            f"removed={sorted(removed)}, added={sorted(added)}, "
            f"changed={sorted(changed)}")
    return {
        "parent_source_files": len(parent_hashes),
        "unchanged_source_files": len(old_paths - changed),
        "reviewed_changed_sources": sorted(changed),
        "reviewed_added_sources": sorted(added),
    }


def _normalized_recovery_source_sha256() -> str:
    source = Path(__file__).read_text(encoding="utf-8")
    normalized, replacements = re.subn(
        r'(?m)^_REVIEWED_RECOVERY_SOURCE_SHA256 = "[0-9a-f]{64}"$',
        '_REVIEWED_RECOVERY_SOURCE_SHA256 = "' + "0" * 64 + '"',
        source,
    )
    if replacements != 1:
        raise ValueError("recovery source self-fingerprint marker drift")
    return digest(normalized.encode("utf-8"))


def assert_continuation_compatible(
        parent: Path,
        items,
        *,
        generator_id: str,
        frozen_config: dict,
        validator_config: dict,
        generation_semantics: dict | None = None,
        current_source_hashes: dict[str, str] | None = None) -> dict:
    """Prove a continuation matches the one reviewed legacy generation regime."""
    parent = parent.resolve()
    parent_manifest_sha = json_digest(file_manifest(parent))
    if parent_manifest_sha != _KNOWN_PARENT_MANIFEST_SHA256:
        raise ValueError(
            "unsupported legacy parent: immutable manifest is not the reviewed run")

    approved = tuple(load_dataset(DEFAULT_ANNOTATIONS, ROOT))
    approved_by_id = {item.item_id: item for item in approved}
    if tuple(approved_by_id) != DEFAULT_CASES:
        raise ValueError("approved dataset case order drift")
    finance = approved_by_id[DEFAULT_CASES[0]]
    verified = validate_parent(parent, finance)
    parent_identity = verified["identity"]
    if parent_identity.get("identity_sha256") is not None:
        raise ValueError("unexpected nested parent identity hash")
    campaign = read_json(parent / "campaign.json")
    if campaign.get("identity_sha256") != _KNOWN_PARENT_IDENTITY_SHA256:
        raise ValueError("unsupported legacy parent identity")

    if ({item.item_id: item.intent for item in approved}
            != parent_identity.get("sources")
            or [item.annotation for item in approved]
            != parent_identity.get("annotations")):
        raise ValueError("approved source or annotation drift")
    for item in items:
        approved_item = approved_by_id.get(item.item_id)
        if (approved_item is None or item.intent != approved_item.intent
                or item.annotation != approved_item.annotation):
            raise ValueError(
                f"continuation source/annotation drift: {item.item_id}")

    expected_generation = _generation_config_view(
        parent_identity["frozen_config"])
    actual_generation = _generation_config_view(frozen_config)
    expected_validator = {
        "validator_id": parent_identity["validator"],
        "image": parent_identity["image"],
        "image_identity": parent_identity["image_identity"],
        "mode": parent_identity["validator_mode"],
        "timeout_s": parent_identity["validator_timeout_s"],
    }
    semantics = (
        generation_semantics
        if generation_semantics is not None
        else generation_semantics_identity()
    )
    drift = {}
    if generator_id != parent_identity["generator"]:
        drift["generator_id"] = {
            "expected": parent_identity["generator"], "actual": generator_id}
    if actual_generation != expected_generation:
        drift["generation_config"] = {
            "expected_sha256": json_digest(expected_generation),
            "actual_sha256": json_digest(actual_generation),
        }
    if validator_config != expected_validator:
        drift["validator_config"] = {
            "expected": expected_validator, "actual": validator_config}
    if semantics != _REVIEWED_GENERATION_SEMANTICS:
        drift["generation_semantics"] = {
            "expected_sha256": json_digest(_REVIEWED_GENERATION_SEMANTICS),
            "actual_sha256": json_digest(semantics),
        }
    if drift:
        raise ValueError(
            "continuation generation regime drift: "
            + ", ".join(sorted(drift)))

    source_result = _validate_source_compatibility(
        parent_identity["source_hashes"],
        current_source_hashes
        if current_source_hashes is not None else source_hashes(ROOT),
    )
    return {
        "compatible": True,
        "compatibility_version": CONTINUATION_COMPATIBILITY_VERSION,
        "legacy_parent_manifest_sha256": parent_manifest_sha,
        "legacy_parent_identity_sha256": campaign["identity_sha256"],
        "generation_config_sha256": json_digest(actual_generation),
        "generation_semantics": semantics,
        "validator_config": validator_config,
        "source_compatibility": source_result,
        "allowed_differences": [
            "judge/evaluator interface",
            "evaluator-only recovery persistence",
        ],
    }


def file_manifest(root: Path) -> dict[str, dict]:
    """Return a stable recursive byte manifest without modifying ``root``."""
    return {
        path.relative_to(root).as_posix(): {
            "bytes": path.stat().st_size,
            "sha256": digest(path.read_bytes()),
        }
        for path in sorted(root.rglob("*")) if path.is_file()
    }


def _records(directory: Path) -> list[tuple[Path, dict]]:
    return [(path, read_json(path)) for path in sorted(directory.glob("*.json"))]


def _copy_records_exact(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=False)
    for path in sorted(source.glob("*.json")):
        shutil.copy2(path, destination / path.name)


def _validate_complete_cache(path: Path, record: dict) -> dict:
    key = record.get("key")
    if (record.get("status") != "complete" or not isinstance(key, dict)
            or path.stem != json_digest(key)):
        raise ValueError(f"uncertain or mismatched cache record: {path.name}")
    return key


def validate_stopped_reclassification_parent(
        parent: Path, items) -> dict:
    """Validate the one reviewed stopped child and all three immutable roots."""
    parent = parent.resolve()
    parent_manifest = file_manifest(parent)
    if json_digest(parent_manifest) != _KNOWN_STOPPED_CHILD_MANIFEST_SHA256:
        raise ValueError(
            "unsupported stopped child: immutable manifest is not the reviewed run")
    campaign = read_json(parent / "campaign.json")
    identity = campaign.get("identity", {})
    if (campaign.get("identity_sha256") != _KNOWN_STOPPED_CHILD_IDENTITY_SHA256
            or campaign.get("identity_sha256") != json_digest(identity)):
        raise ValueError("stopped child campaign identity mismatch")
    if ([item.item_id for item in items] != list(DEFAULT_CASES)
            or identity.get("cases") != list(DEFAULT_CASES)
            or identity.get("trials") != 1
            or identity.get("revisions") != 3
            or identity.get("conditions") != list(CONDITIONS)):
        raise ValueError("stopped child benchmark envelope drift")
    if ({item.item_id: item.intent for item in items} != identity.get("sources")
            or [item.annotation for item in items] != identity.get("annotations")):
        raise ValueError("stopped child source or annotation drift")

    root_parent = Path(read_json(parent / "recovery.json")["parent"]).resolve()
    offline_parent = _KNOWN_OFFLINE_RECOVERY.resolve()
    lineage = {
        "source_live_parent": {
            "path": str(root_parent),
            "manifest_sha256": json_digest(file_manifest(root_parent)),
        },
        "offline_evaluator_recovery": {
            "path": str(offline_parent),
            "manifest_sha256": json_digest(file_manifest(offline_parent)),
        },
        "stopped_live_child": {
            "path": str(parent),
            "manifest_sha256": json_digest(parent_manifest),
        },
    }
    if (lineage["source_live_parent"]["manifest_sha256"]
            != _KNOWN_PARENT_MANIFEST_SHA256):
        raise ValueError("source live parent lineage drift")
    if (lineage["offline_evaluator_recovery"]["manifest_sha256"]
            != _KNOWN_OFFLINE_RECOVERY_MANIFEST_SHA256):
        raise ValueError("offline evaluator recovery lineage drift")

    generation = _records(parent / "cache" / "generation")
    judging = _records(parent / "cache" / "judging")
    formal = _records(parent / "cache" / "nuscr")
    artifacts = sorted((parent / "artifacts").glob("*.txt"))
    if (len(generation), len(judging), len(formal), len(artifacts)) != (25, 9, 14, 14):
        raise ValueError("stopped child evidence counts differ from reviewed run")
    observed: dict[str, set[tuple[str, int, str]]] = {
        "finance": set(), "agenticpay_settlement": set()}
    for path, record in generation:
        key = _validate_complete_cache(path, record)
        request = key.get("request")
        if (set(key) != {
                "regime", "item", "trial", "arm", "round", "stage", "request"}
                or key.get("regime") != ROUNDWISE_VERSION
                or key.get("item") not in observed or key.get("trial") != 1
                or not isinstance(request, dict)
                or set(request) != set(asdict(Request("", "", 0)))
                or request.get("intent") != identity["sources"][key["item"]]
                or request.get("stage") != key.get("stage")
                or request.get("round") != key.get("round")):
            raise ValueError(f"generation request identity drift: {path.name}")
        Response(**record["value"])
        observed[key["item"]].add(
            (key["arm"], key["round"], key["stage"]))
    expected_agentic = {
        ("shared", 0, "draft"),
        *(("faithfulness_repair", n, stage) for n in range(1, 4)
          for stage in ("faithfulness_feedback", "faithfulness_repair")),
        *(("generic_revision", 1, stage)
          for stage in ("generic_feedback", "generic_revision")),
    }
    if observed["finance"] != _EXPECTED_STAGES:
        raise ValueError("recovered Finance generation stage envelope drift")
    if observed["agenticpay_settlement"] != expected_agentic:
        raise ValueError("stopped AgenticPay generation stage envelope drift")

    artifact_hashes = set()
    for artifact in artifacts:
        sha = digest(artifact.read_text(encoding="utf-8").encode())
        if artifact.stem != sha:
            raise ValueError(f"artifact content hash mismatch: {artifact.name}")
        artifact_hashes.add(sha)
    for path, record in formal:
        key = _validate_complete_cache(path, record)
        value = record.get("value", {})
        if (key.get("validator") != LEGACY_NUSCR_VALIDATOR_ID
                or key.get("candidate") not in artifact_hashes
                or value.get("validator_id") != LEGACY_NUSCR_VALIDATOR_ID
                or value.get("candidate_sha256") != key.get("candidate")
                or not isinstance(value.get("check"), dict)):
            raise ValueError(f"raw formal evidence drift: {path.name}")
    for path, record in judging:
        key = _validate_complete_cache(path, record)
        value = record.get("value", {})
        if (key.get("item") != "finance"
                or value.get("item_id") != "finance"
                or value.get("evaluator_version")
                != "blind-syntax-inventory-judge-v4"
                or value.get("error")):
            raise ValueError(f"completed Finance v4 judgment drift: {path.name}")

    incomplete_path = (
        parent / "jobs" / "agenticpay_settlement" / "001" /
        "incomplete_trial.json")
    incomplete = read_json(incomplete_path)
    if (incomplete.get("status") != "incomplete_formal_circuit_breaker"
            or incomplete.get("arm") != "generic_revision"
            or incomplete.get("stopped_round") != 1
            or incomplete.get("proposal", {}).get("candidate_sha256")
            != "3df106e2fe94984d31e88387ba8ca6bfda938f6d6c20bbcc11c2e29096618689"
            or incomplete.get("prior_retained", {}).get("candidate_sha256")
            != "de83c3d682256bf4ab4caffc70656f19c897d48f7f6e2a0cc413c1f3dfa29d3d"
            or len(incomplete.get("partial_rows", [])) != 14):
        raise ValueError("stopped AgenticPay trial state drift")
    return {
        "identity": identity,
        "generation": generation,
        "judging": judging,
        "formal": formal,
        "artifacts": artifacts,
        "incomplete": incomplete,
        "lineage": lineage,
        "manifest": parent_manifest,
    }


def _write_reclassified_formal_cache(
        raw_records: list[tuple[Path, dict]], destination: Path) -> tuple[dict, list]:
    destination.mkdir(parents=True, exist_ok=False)
    by_candidate = {}
    changes = []
    for raw_path, raw_record in raw_records:
        raw_key = raw_record["key"]
        raw_sha = digest(raw_path.read_bytes())
        derived_value = reclassify_captured_nuscr_record(
            raw_record["value"], raw_record_sha256=raw_sha)
        derived_key = {**raw_key, "validator": PRIOR_NUSCR_VALIDATOR_ID}
        derived_record = {
            **raw_record,
            "key": derived_key,
            "value": derived_value,
            "derived_from": {
                "path": str(raw_path),
                "record_sha256": raw_sha,
                "key_sha256": json_digest(raw_key),
                "reclassification_version": RECLASSIFICATION_VERSION,
            },
        }
        write_json(destination / f"{json_digest(derived_key)}.json", derived_record)
        by_candidate[derived_key["candidate"]] = derived_value
        provenance = derived_value["classification_provenance"]
        if (provenance["old_status"] != provenance["new_status"]
                or provenance["old_failure_class"]
                != provenance["new_failure_class"]):
            changes.append({
                "candidate_sha256": derived_key["candidate"],
                "raw_record_sha256": raw_sha,
                "old_status": provenance["old_status"],
                "old_failure_class": provenance["old_failure_class"],
                "new_status": provenance["new_status"],
                "new_failure_class": provenance["new_failure_class"],
                "matched_rule_id": provenance["matched_rule_id"],
                "projected_role": derived_value.get("projected_role"),
            })
    return by_candidate, changes


def _usage(records: list[tuple[Path, dict]], *, nested: bool = False) -> dict:
    calls = input_tokens = output_tokens = 0
    known_usd = 0.0
    usd_unknown = False
    for _path, record in records:
        if record.get("status") != "complete":
            continue
        value = record["value"]
        usage = value.get("usage", {}) if nested else value
        calls += 1
        input_tokens += usage.get("tokens_in") or 0
        output_tokens += usage.get("tokens_out") or 0
        if usage.get("usd") is None:
            usd_unknown = True
        else:
            known_usd += usage["usd"]
    return {
        "calls": calls,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "known_usd": known_usd,
        "usd_unknown": usd_unknown,
    }


def _require_sha256(value: str | None, label: str) -> str:
    if not isinstance(value, str) or not _SHA256_PATTERN.fullmatch(value):
        raise ValueError(f"{label} must be 64 lowercase hex")
    return value


def _assert_known_unsupported_semantics_delta(current: dict) -> None:
    old_functions = _REVIEWED_GENERATION_SEMANTICS["request_function_sha256"]
    new_functions = current.get("request_function_sha256", {})
    if (current.get("schema_version")
            != _REVIEWED_GENERATION_SEMANTICS["schema_version"]
            or set(new_functions) != set(old_functions)
            or any(new_functions[name] != old_functions[name]
                   for name in ("_response_call", "_compiler_feedback"))
            or new_functions.get("_generate_trial") == old_functions["_generate_trial"]
            or current.get("proposal_retention_sha256")
            != _REVIEWED_GENERATION_SEMANTICS["proposal_retention_sha256"]
            or current.get("proposal_retention_version")
            != _REVIEWED_GENERATION_SEMANTICS["proposal_retention_version"]
            or current.get("proposal_retention_rule")
            != _REVIEWED_GENERATION_SEMANTICS["proposal_retention_rule"]
            or current.get("request_construction_version")
            != _REVIEWED_GENERATION_SEMANTICS["request_construction_version"]):
        raise ValueError(
            "known-unsupported policy changed prompts, feedback, or retention")


def _validate_judgment_error_parent(
        parent: Path, items, *, reviewed_parent_manifest_sha256: str,
        reviewed_failed_cache_sha256: str) -> dict:
    parent = parent.resolve()
    expected_parent = _require_sha256(
        reviewed_parent_manifest_sha256, "reviewed stopped-parent manifest SHA-256")
    expected_failed = _require_sha256(
        reviewed_failed_cache_sha256, "reviewed failed-cache SHA-256")
    before = file_manifest(parent)
    actual_parent = json_digest(before)
    if actual_parent != expected_parent:
        raise ValueError(
            "reviewed stopped-parent manifest mismatch: "
            f"expected {expected_parent}, got {actual_parent}")

    campaign = read_json(parent / "campaign.json")
    identity = campaign.get("identity")
    if (not isinstance(identity, dict)
            or campaign.get("identity_sha256") != json_digest(identity)
            or campaign.get("identity_sha256")
            != _JUDGMENT_ERROR_PARENT_IDENTITY_SHA256):
        raise ValueError("unsupported stopped campaign identity")
    expected_items = tuple(item.item_id for item in items)
    if (expected_items != DEFAULT_CASES
            or identity.get("cases") != list(DEFAULT_CASES)
            or identity.get("trials") != 1
            or identity.get("revisions") != 3
            or identity.get("conditions") != list(CONDITIONS)
            or identity.get("roundwise_version") != ROUNDWISE_VERSION
            or identity.get("metric_version") != METRIC_VERSION
            or identity.get("inventory_version") != INVENTORY_VERSION
            or identity.get("sources")
            != {item.item_id: item.intent for item in items}
            or identity.get("annotations")
            != [item.annotation for item in items]):
        raise ValueError("stopped campaign scope/source/annotation identity mismatch")
    if identity.get("generation_regime", {}).get(
            "semantics") != _REVIEWED_GENERATION_SEMANTICS:
        raise ValueError("stopped campaign generation/retention semantics drift")
    _assert_known_unsupported_semantics_delta(generation_semantics_identity())
    if identity.get("frozen_config", {}).get(
            "judge") != judge_frozen_config(items):
        raise ValueError("stopped campaign evaluator configuration drift")
    stop = read_json(parent / "grading_or_infrastructure_stop.json")
    expected_stop_error = (
        "RuntimeError: Independent grading error circuit breaker: "
        f"{_JUDGMENT_DISPOSITION['error']}")
    incomplete = stop.get("incomplete_trials", [])
    if (stop.get("error") != expected_stop_error
            or len(incomplete) != 1
            or incomplete[0].get("item_id") != "react18_migration"
            or incomplete[0].get("status")
            != "generation_complete_grading_incomplete"):
        raise ValueError("stopped campaign root error/checkpoint mismatch")

    current_sources = source_hashes(ROOT)
    recorded_sources = identity.get("source_hashes")
    if not isinstance(recorded_sources, dict):
        raise ValueError("stopped campaign source hashes missing")
    changed = {
        path for path in set(current_sources) | set(recorded_sources)
        if current_sources.get(path) != recorded_sources.get(path)
    }
    allowed_runtime_changes = {
        "experiments\\intent_loop\\benchmark\\nuscr_validation.py",
        "experiments\\intent_loop\\benchmark\\roundwise.py",
        "experiments\\intent_loop\\benchmark\\roundwise_recovery.py",
        "experiments\\intent_loop\\benchmark\\test_nuscr_validation.py",
    }
    if not changed.issubset(allowed_runtime_changes):
        raise ValueError(
            "unexpected runtime generation/metric/evaluator source drift: "
            f"{sorted(changed - allowed_runtime_changes)}")

    generation = _records(parent / "cache" / "generation")
    formal = _records(parent / "cache" / "nuscr")
    judging = _records(parent / "cache" / "judging")
    if (len(generation), len(formal), len(judging)) != (45, 26, 17):
        raise ValueError("stopped campaign cache record counts mismatch")
    for path, record in generation + formal + judging:
        _validate_complete_cache(path, record)
    for _path, record in generation:
        Response(**record["value"])

    failed = [
        (path, record) for path, record in judging
        if record.get("value", {}).get("error")
    ]
    successful = [
        (path, record) for path, record in judging
        if not record.get("value", {}).get("error")
    ]
    if len(failed) != 1 or len(successful) != 16:
        raise ValueError("expected exactly one completed failed judgment")
    failed_path, failed_record = failed[0]
    relative_failed = failed_path.relative_to(parent).as_posix()
    failed_value = failed_record.get("value", {})
    if relative_failed != _JUDGMENT_DISPOSITION["cache_record"]:
        raise ValueError("failed judgment cache path mismatch")
    actual_failed_sha = digest(failed_path.read_bytes())
    if actual_failed_sha != expected_failed:
        raise ValueError(
            "reviewed failed-cache SHA-256 mismatch: "
            f"expected {expected_failed}, got {actual_failed_sha}")
    expected_value = {
        "item_id": _JUDGMENT_DISPOSITION["item_id"],
        "candidate_sha256": _JUDGMENT_DISPOSITION["candidate_sha256"],
        "error": _JUDGMENT_DISPOSITION["error"],
        "evaluator_version": _JUDGMENT_DISPOSITION["evaluator_version"],
        "judge_schema_version": _JUDGMENT_DISPOSITION["judge_schema_version"],
    }
    if any(failed_value.get(key) != value for key, value in expected_value.items()):
        raise ValueError("failed judgment identity/error/version mismatch")
    if ("validated_score" in failed_value
            or not isinstance(failed_value.get("raw_reply"), str)
            or not failed_value["raw_reply"]
            or not isinstance(failed_value.get("usage"), dict)
            or not isinstance(failed_value["usage"].get("tokens_in"), int)
            or not isinstance(failed_value["usage"].get("tokens_out"), int)):
        raise ValueError("failed judgment is uncertain, malformed, or previously accepted")
    key = failed_record["key"]
    if (key.get("item") != expected_value["item_id"]
            or key.get("candidate") != expected_value["candidate_sha256"]
            or key.get("judge_identity", {}).get("evaluator_version")
            != EVALUATOR_VERSION
            or key.get("judge_identity", {}).get("judge_schema_version")
            != JUDGE_SCHEMA_VERSION
            or failed_path.stem != json_digest(key)):
        raise ValueError("failed judgment request/cache key identity mismatch")
    if any(
            record["value"].get("candidate_sha256")
            == _JUDGMENT_DISPOSITION["candidate_sha256"]
            for _path, record in successful):
        raise ValueError("failed candidate already has a successful judgment")

    for item_id in ("finance", "agenticpay_settlement"):
        job = parent / "jobs" / item_id / "001"
        completion = read_json(job / "complete.json")
        trial_path = job / completion.get("record", "")
        if (not trial_path.is_file()
                or completion.get("sha256") != digest(trial_path.read_bytes())):
            raise ValueError(f"completed {item_id} trial evidence mismatch")
    react_job = parent / "jobs" / "react18_migration" / "001"
    generation_completion = read_json(react_job / "generation_complete.json")
    generation_path = react_job / generation_completion.get("record", "")
    if (not generation_path.is_file()
            or generation_completion.get("sha256")
            != digest(generation_path.read_bytes())):
        raise ValueError("React generation checkpoint mismatch")
    react_generation = read_json(generation_path)
    candidate_shas = {
        row.get("candidate_sha256") for row in react_generation.get("candidates", [])
    }
    affected_rows = [
        row for row in react_generation.get("rows", [])
        if (row.get("proposal") or {}).get("candidate_sha256")
        == _JUDGMENT_DISPOSITION["candidate_sha256"]
    ]
    if (react_generation.get("status") != "generation_complete"
            or len(react_generation.get("rows", [])) != 16
            or react_generation.get("unique_candidates") != 10
            or _JUDGMENT_DISPOSITION["candidate_sha256"] not in candidate_shas
            or len(affected_rows) != 1
            or affected_rows[0].get("condition") != "compiler_repair"
            or affected_rows[0].get("round") != 1
            or affected_rows[0].get("retained") != affected_rows[0].get("proposal")
            or (react_job / "complete.json").exists()
            or (parent / "jobs" / DEFAULT_CASES[3]).exists()):
        raise ValueError("React stopped-generation/disposition mapping mismatch")
    if file_manifest(parent) != before:
        raise RuntimeError("validation modified immutable stopped parent")
    return {
        "manifest": before,
        "identity": identity,
        "generation": generation,
        "formal": formal,
        "judging": judging,
        "successful": successful,
        "failed_path": failed_path,
        "failed_record": failed_record,
        "react_generation": react_generation,
        "current_source_hashes": current_sources,
    }


def dispose_stopped_judgment(
        parent: Path, out: Path, items, *,
        reviewed_parent_manifest_sha256: str,
        reviewed_failed_cache_sha256: str) -> dict:
    """Create an immutable offline unknown disposition for one captured error."""
    parent, out = parent.resolve(), out.resolve()
    before = file_manifest(parent)
    verified = _validate_judgment_error_parent(
        parent, items,
        reviewed_parent_manifest_sha256=reviewed_parent_manifest_sha256,
        reviewed_failed_cache_sha256=reviewed_failed_cache_sha256)
    if out.exists():
        raise FileExistsError(f"judgment-disposition destination exists: {out}")
    out.mkdir(parents=True)
    for relative in (
            "cache", "artifacts", "jobs", "imported_reclassification",
            "recovered_parent_nuscr_stage"):
        source = parent / relative
        if source.exists():
            shutil.copytree(source, out / relative)

    failed_value = verified["failed_record"]["value"]
    failed_usage = _usage(
        [(verified["failed_path"], verified["failed_record"])], nested=True)
    finance_judging = [
        row for row in verified["successful"]
        if row[1]["value"].get("item_id") == "finance"
    ]
    nonfinance_success = [
        row for row in verified["successful"]
        if row[1]["value"].get("item_id") != "finance"
    ]
    prior_reclassification = read_json(
        parent / "imported_reclassification" / "reclassification.json")
    prior_ledgers = prior_reclassification["usage_ledgers"]
    total_generation = _usage(verified["generation"])
    inherited_generation_calls = (
        prior_ledgers["inherited_finance_generation"]["calls"]
        + prior_ledgers["prior_agenticpay_generation"]["calls"])
    prior_continuation_generation = {
        "calls": total_generation["calls"] - inherited_generation_calls,
        "input_tokens": (
            total_generation["input_tokens"]
            - prior_ledgers["inherited_finance_generation"]["input_tokens"]
            - prior_ledgers["prior_agenticpay_generation"]["input_tokens"]),
        "output_tokens": (
            total_generation["output_tokens"]
            - prior_ledgers["inherited_finance_generation"]["output_tokens"]
            - prior_ledgers["prior_agenticpay_generation"]["output_tokens"]),
        "known_usd": total_generation["known_usd"],
        "usd_unknown": True,
    }
    continuation_identity = {
        "generator": verified["identity"]["generator"],
        "generation_config": {
            key: verified["identity"]["frozen_config"][key]
            for key in _GENERATION_CONFIG_FIELDS
        },
        "generation_semantics": generation_semantics_identity(),
        "validator_config": verified["identity"]["generation_regime"]["validator"],
        "judge": verified["identity"]["judge"],
        "judge_transport": verified["identity"]["frozen_config"]["judge_transport"],
        "judge_config": verified["identity"]["frozen_config"]["judge"],
        "roundwise_version": ROUNDWISE_VERSION,
        "metric_version": METRIC_VERSION,
        "inventory_version": INVENTORY_VERSION,
        "sources": verified["identity"]["sources"],
        "annotations": verified["identity"]["annotations"],
        "implementation_source_hashes": verified["current_source_hashes"],
        "disposition": {
            **_JUDGMENT_DISPOSITION,
            "cache_record_sha256": reviewed_failed_cache_sha256,
            "cache_key_sha256": json_digest(verified["failed_record"]["key"]),
            "raw_reply_sha256": digest(failed_value["raw_reply"].encode()),
        },
    }
    disposition = {
        "schema_version": 1,
        "disposition_version": JUDGMENT_DISPOSITION_VERSION,
        "label": (
            "agent-selected calibration disposition; evaluator unchanged; "
            "not a human regrade or method improvement"),
        "parent": str(parent),
        "parent_manifest_sha256": reviewed_parent_manifest_sha256,
        "parent_file_count": len(before),
        "failed_cache_sha256": reviewed_failed_cache_sha256,
        "disposition": {
            **continuation_identity["disposition"],
            "decision": "unknown_without_retry",
            "human_approved": False,
            "reason": (
                "User was unavailable; conservative calibration disposition "
                "preserves the completed schema-invalid reply and imputes no score."),
            "original_error": failed_value["error"],
            "original_usage": failed_value["usage"],
            "evaluation_error_mask": (
                "semantic_f1, recall, and precision unknown for every row mapped "
                "to this candidate"),
        },
        "imported": {
            "generation_records": len(verified["generation"]),
            "formal_records": len(verified["formal"]),
            "judging_records": len(verified["judging"]),
            "successful_judgments": len(verified["successful"]),
            "disposed_judgment_errors": 1,
        },
        "react_generation_checkpoint": {
            "rows": len(verified["react_generation"]["rows"]),
            "unique_candidates": verified["react_generation"]["unique_candidates"],
            "oracle_boundary": verified["react_generation"]["oracle_boundary"],
        },
        "continuation_identity": continuation_identity,
        "usage_ledgers": {
            **prior_ledgers,
            "prior_continuation_generation": prior_continuation_generation,
            "prior_continuation_successful_v4_judging": _usage(
                nonfinance_success, nested=True),
            "completed_disposed_v4_judgment": failed_usage,
            "offline_disposition": {
                "calls": 0, "input_tokens": 0, "output_tokens": 0,
                "known_usd": 0.0, "usd_unknown": False,
            },
            "future_generation": {
                "calls": 0, "input_tokens": 0, "output_tokens": 0,
                "known_usd": 0.0, "usd_unknown": False,
            },
            "future_v4_judging": {
                "calls": 0, "input_tokens": 0, "output_tokens": 0,
                "known_usd": 0.0, "usd_unknown": False,
            },
        },
        "accounting": {
            "physical_generation_records": len(verified["generation"]),
            "physical_judging_records": len(verified["judging"]),
            "completed_finance_v4_judgments": len(finance_judging),
            "unknown_usd_is_not_zero": True,
        },
        "parent_unchanged": file_manifest(parent) == before,
    }
    if not disposition["parent_unchanged"]:
        raise RuntimeError("disposition modified immutable stopped parent")
    record_path = out / "judgment_disposition.json"
    write_json(record_path, disposition)
    write_json(out / "judgment_disposition_complete.json", {
        "record": record_path.name,
        "sha256": digest(record_path.read_bytes()),
        "provider_calls": 0,
        "docker_calls": 0,
    })
    return disposition


def validate_judgment_disposition_child(
        child: Path, items, *, reviewed_manifest_sha256: str) -> dict:
    """Validate a separately reviewed disposition artifact and every consumed byte."""
    child = child.resolve()
    expected_manifest = _require_sha256(
        reviewed_manifest_sha256, "reviewed judgment-disposition manifest SHA-256")
    manifest = file_manifest(child)
    actual_manifest = json_digest(manifest)
    if actual_manifest != expected_manifest:
        raise ValueError(
            "reviewed judgment-disposition manifest mismatch: "
            f"expected {expected_manifest}, got {actual_manifest}")
    completion = read_json(child / "judgment_disposition_complete.json")
    record_path = child / completion.get("record", "")
    if (set(completion) != {
            "record", "sha256", "provider_calls", "docker_calls"}
            or completion.get("provider_calls") != 0
            or completion.get("docker_calls") != 0
            or not record_path.is_file()
            or completion.get("sha256") != digest(record_path.read_bytes())):
        raise ValueError("judgment-disposition completion checkpoint mismatch")
    record = read_json(record_path)
    required_record_keys = {
        "schema_version", "disposition_version", "label", "parent",
        "parent_manifest_sha256", "parent_file_count", "failed_cache_sha256",
        "disposition", "imported", "react_generation_checkpoint",
        "continuation_identity", "usage_ledgers", "accounting",
        "parent_unchanged",
    }
    if (set(record) != required_record_keys
            or record.get("schema_version") != 1
            or record.get("disposition_version") != JUDGMENT_DISPOSITION_VERSION
            or record.get("parent_unchanged") is not True
            or record.get("imported") != {
                "generation_records": 45,
                "formal_records": 26,
                "judging_records": 17,
                "successful_judgments": 16,
                "disposed_judgment_errors": 1,
            }
            or record.get("react_generation_checkpoint", {}).get("rows") != 16
            or record.get("react_generation_checkpoint", {}).get(
                "unique_candidates") != 10):
        raise ValueError("malformed judgment-disposition record")
    disposition = record.get("disposition")
    required_disposition_keys = {
        *set(_JUDGMENT_DISPOSITION),
        "cache_record_sha256", "cache_key_sha256", "raw_reply_sha256",
        "decision", "human_approved", "reason", "original_error",
        "original_usage", "evaluation_error_mask",
    }
    if (not isinstance(disposition, dict)
            or set(disposition) != required_disposition_keys
            or any(disposition.get(key) != value
                   for key, value in _JUDGMENT_DISPOSITION.items())
            or disposition.get("decision") != "unknown_without_retry"
            or disposition.get("human_approved") is not False
            or disposition.get("original_error")
            != _JUDGMENT_DISPOSITION["error"]):
        raise ValueError("malformed or unauthorized judgment disposition")
    for key in ("cache_record_sha256", "cache_key_sha256", "raw_reply_sha256"):
        _require_sha256(disposition.get(key), f"disposition {key}")

    cache_path = child / disposition["cache_record"]
    if (not cache_path.is_file()
            or digest(cache_path.read_bytes())
            != disposition["cache_record_sha256"]):
        raise ValueError("disposed failed cache bytes mismatch")
    failed_record = read_json(cache_path)
    cache_key = _validate_complete_cache(cache_path, failed_record)
    value = failed_record.get("value", {})
    if (json_digest(cache_key) != disposition["cache_key_sha256"]
            or value.get("item_id") != disposition["item_id"]
            or value.get("candidate_sha256") != disposition["candidate_sha256"]
            or value.get("error") != disposition["error"]
            or value.get("evaluator_version") != disposition["evaluator_version"]
            or value.get("judge_schema_version")
            != disposition["judge_schema_version"]
            or "validated_score" in value
            or digest(value.get("raw_reply", "").encode())
            != disposition["raw_reply_sha256"]
            or value.get("usage") != disposition["original_usage"]):
        raise ValueError("disposed failed judgment provenance mismatch")

    expected_items = tuple(item.item_id for item in items)
    continuation = record.get("continuation_identity")
    if (expected_items != DEFAULT_CASES
            or not isinstance(continuation, dict)
            or continuation.get("sources")
            != {item.item_id: item.intent for item in items}
            or continuation.get("annotations")
            != [item.annotation for item in items]
            or continuation.get("disposition") != {
                key: disposition[key] for key in (
                    *tuple(_JUDGMENT_DISPOSITION),
                    "cache_record_sha256", "cache_key_sha256",
                    "raw_reply_sha256")
            }):
        raise ValueError("judgment-disposition continuation/source identity mismatch")
    for kind, expected_count in (
            ("generation", 45), ("nuscr", 26), ("judging", 17)):
        records = _records(child / "cache" / kind)
        if len(records) != expected_count:
            raise ValueError(f"disposition {kind} cache count mismatch")
        for path, cached in records:
            _validate_complete_cache(path, cached)
    if file_manifest(child) != manifest:
        raise RuntimeError("validation modified immutable disposition artifact")
    return {
        "record": record,
        "manifest_sha256": actual_manifest,
        "manifest": manifest,
        "failed_record": failed_record,
    }


def assert_judgment_disposition_continuation_compatible(
        child: Path, items, *, generator_id: str, frozen_config: dict,
        validator_config: dict, judge_id: str, judge_transport: dict,
        judge_config: dict, reviewed_manifest_sha256: str,
        generation_semantics: dict) -> dict:
    """Fail before adapters unless the reviewed disposition regime is exact."""
    verified = validate_judgment_disposition_child(
        child, items, reviewed_manifest_sha256=reviewed_manifest_sha256)
    record = verified["record"]
    disposition = record["disposition"]
    actual = {
        "generator": generator_id,
        "generation_config": {
            key: frozen_config.get(key) for key in _GENERATION_CONFIG_FIELDS
        },
        "generation_semantics": generation_semantics,
        "validator_config": validator_config,
        "judge": judge_id,
        "judge_transport": judge_transport,
        "judge_config": judge_config,
        "roundwise_version": ROUNDWISE_VERSION,
        "metric_version": METRIC_VERSION,
        "inventory_version": INVENTORY_VERSION,
        "sources": {item.item_id: item.intent for item in items},
        "annotations": [item.annotation for item in items],
        "implementation_source_hashes": source_hashes(ROOT),
        "disposition": {
            key: disposition[key] for key in (
                *tuple(_JUDGMENT_DISPOSITION),
                "cache_record_sha256", "cache_key_sha256", "raw_reply_sha256")
        },
    }
    if actual != record["continuation_identity"]:
        raise ValueError(
            "judgment-disposition continuation regime/configuration drift")
    return {
        "compatible": True,
        "compatibility_version": JUDGMENT_DISPOSITION_COMPATIBILITY_VERSION,
        "judgment_disposition_manifest_sha256": reviewed_manifest_sha256,
        "disposed_candidate_sha256": disposition["candidate_sha256"],
        "disposed_cache_record_sha256": disposition["cache_record_sha256"],
        "generation_semantics": generation_semantics,
        "validator_config": validator_config,
        "allowed_difference": (
            "one exact completed cached judge schema error maps to unknown; "
            "all authoring, formal validity, retention, metric, and evaluator behavior "
            "remain unchanged"),
    }


def prepare_judgment_disposition_continuation(
        child: Path, out: Path, items, *, reviewed_manifest_sha256: str) -> dict:
    """Copy reviewed evidence exactly into a fresh continuation root."""
    child, out = child.resolve(), out.resolve()
    before = file_manifest(child)
    verified = validate_judgment_disposition_child(
        child, items, reviewed_manifest_sha256=reviewed_manifest_sha256)
    allowed_existing = {"tool_preflight.json", "nuscr_stage"}
    if out.exists():
        unexpected = {
            path.name for path in out.iterdir() if path.name not in allowed_existing
        }
        if unexpected:
            raise FileExistsError(
                f"judgment-disposition continuation destination contains evidence: {out}")
    else:
        out.mkdir(parents=True)
    for relative in (
            "cache", "artifacts", "jobs", "imported_reclassification",
            "recovered_parent_nuscr_stage"):
        source = child / relative
        if source.exists():
            shutil.copytree(source, out / relative)
    for name in (
            "judgment_disposition.json", "judgment_disposition_complete.json"):
        shutil.copy2(child / name, out / name)
    if file_manifest(child) != before:
        raise RuntimeError("copy modified immutable disposition artifact")
    return verified["record"]


def _known_unsupported_policy() -> dict:
    return {
        "policy_version": KNOWN_UNSUPPORTED_REPAIR_POLICY_VERSION,
        "decision_id": KNOWN_UNSUPPORTED_REPAIR_POLICY_ID,
        "item_id": KNOWN_UNSUPPORTED_REPAIR_ITEM,
        "trial": 1,
        "candidate_sha256": KNOWN_UNSUPPORTED_REPAIR_CANDIDATE_SHA256,
        "validator_id": PRIOR_NUSCR_VALIDATOR_ID,
        "status": "check_failed",
        "returncode": 124,
        "timed_out": False,
        "stdout": "",
        "stderr": KNOWN_UNSUPPORTED_REPAIR_STDERR,
        "formal_record": KNOWN_UNSUPPORTED_REPAIR_FORMAL_RECORD,
        "formal_record_sha256": KNOWN_UNSUPPORTED_REPAIR_FORMAL_SHA256,
        "failure_class_preserved": "unsupported",
        "formal_valid_preserved": False,
        "repair_budget": 3,
        "human_approved": False,
    }


def _validate_known_unsupported_parent(
        parent: Path, items, *, reviewed_parent_manifest_sha256: str) -> dict:
    """Validate every consumed byte of the exact stopped SDLC calibration run."""
    parent = parent.resolve()
    expected_manifest = _require_sha256(
        reviewed_parent_manifest_sha256,
        "reviewed known-unsupported stopped-parent manifest SHA-256")
    manifest = file_manifest(parent)
    actual_manifest = json_digest(manifest)
    if actual_manifest != expected_manifest:
        raise ValueError(
            "reviewed known-unsupported stopped-parent manifest mismatch: "
            f"expected {expected_manifest}, got {actual_manifest}")

    campaign = read_json(parent / "campaign.json")
    identity = campaign.get("identity")
    expected_items = tuple(item.item_id for item in items)
    if (not isinstance(identity, dict)
            or campaign.get("identity_sha256") != json_digest(identity)
            or campaign.get("identity_sha256")
            != _KNOWN_UNSUPPORTED_PARENT_IDENTITY_SHA256
            or expected_items != DEFAULT_CASES
            or identity.get("cases") != list(DEFAULT_CASES)
            or identity.get("trials") != 1
            or identity.get("revisions") != 3
            or identity.get("conditions") != list(CONDITIONS)
            or identity.get("roundwise_version") != ROUNDWISE_VERSION
            or identity.get("metric_version") != METRIC_VERSION
            or identity.get("inventory_version") != INVENTORY_VERSION
            or identity.get("sources")
            != {item.item_id: item.intent for item in items}
            or identity.get("annotations")
            != [item.annotation for item in items]):
        raise ValueError("unsupported known-unsupported parent identity")
    if identity.get("generation_regime", {}).get(
            "semantics") != _REVIEWED_GENERATION_SEMANTICS:
        raise ValueError("strict-stop parent generation semantics drift")
    if identity.get("frozen_config", {}).get(
            "judge") != judge_frozen_config(items):
        raise ValueError("known-unsupported parent evaluator configuration drift")

    current_semantics = generation_semantics_identity()
    _assert_known_unsupported_semantics_delta(current_semantics)

    current_sources = source_hashes(ROOT)
    recorded_sources = identity.get("source_hashes")
    if not isinstance(recorded_sources, dict):
        raise ValueError("known-unsupported parent source hashes missing")
    changed = {
        path for path in set(current_sources) | set(recorded_sources)
        if current_sources.get(path) != recorded_sources.get(path)
    }
    allowed_changes = {
        "experiments\\intent_loop\\benchmark\\nuscr_validation.py",
        "experiments\\intent_loop\\benchmark\\roundwise.py",
        "experiments\\intent_loop\\benchmark\\roundwise_recovery.py",
        "experiments\\intent_loop\\benchmark\\test_nuscr_validation.py",
    }
    if changed != allowed_changes:
        raise ValueError(
            "known-unsupported recovery source change set mismatch: "
            f"expected {sorted(allowed_changes)}, got {sorted(changed)}")

    generation = _records(parent / "cache" / "generation")
    formal = _records(parent / "cache" / "nuscr")
    judging = _records(parent / "cache" / "judging")
    if (len(generation), len(formal), len(judging)) != (46, 27, 25):
        raise ValueError("known-unsupported parent cache counts mismatch")
    generation_counts = {
        item_id: sum(
            record.get("key", {}).get("item") == item_id
            for _path, record in generation)
        for item_id in DEFAULT_CASES
    }
    if generation_counts != {
            "finance": 16, "agenticpay_settlement": 13,
            "react18_migration": 16,
            "sdlc_release_gate_concurrent_withhold_v3": 1}:
        raise ValueError("known-unsupported generation schedule drift")
    for path, record in generation + formal + judging:
        _validate_complete_cache(path, record)
    for path, record in generation:
        key = record["key"]
        request = key.get("request")
        if (key.get("regime") != ROUNDWISE_VERSION
                or key.get("item") not in DEFAULT_CASES
                or key.get("trial") != 1
                or not isinstance(request, dict)
                or request.get("intent") != identity["sources"][key["item"]]
                or request.get("stage") != key.get("stage")
                or request.get("round") != key.get("round")):
            raise ValueError(f"known-unsupported generation key drift: {path.name}")
        Response(**record["value"])
    failed_judging = [
        record for _path, record in judging if record.get("value", {}).get("error")]
    if (len(failed_judging) != 1
            or failed_judging[0]["value"].get("candidate_sha256")
            != _JUDGMENT_DISPOSITION["candidate_sha256"]
            or failed_judging[0]["value"].get("error")
            != _JUDGMENT_DISPOSITION["error"]):
        raise ValueError("React exact unknown judgment disposition drift")

    completed_rows = 0
    for item_id, expected_sha in _KNOWN_UNSUPPORTED_PARENT_TRIAL_SHA256.items():
        job = parent / "jobs" / item_id / "001"
        completion = read_json(job / "complete.json")
        trial_path = job / completion.get("record", "")
        trial_sha = digest(trial_path.read_bytes()) if trial_path.is_file() else None
        trial_record = read_json(trial_path) if trial_path.is_file() else {}
        if (completion.get("sha256") != trial_sha
                or trial_sha != expected_sha
                or len(trial_record.get("rows", [])) != 16):
            raise ValueError(f"completed {item_id} trial tree drift")
        completed_rows += len(trial_record["rows"])
    react_rows = read_json(
        parent / "jobs" / "react18_migration" / "001" / "trial.json")["rows"]
    react_unknown = [
        row for row in react_rows
        if (row.get("retained_evaluation") or {}).get(
            "score", {}).get("semantic_f1") is None]
    if (len(react_unknown) != 1
            or react_unknown[0].get("condition") != "compiler_repair"
            or react_unknown[0].get("round") != 1):
        raise ValueError("React unknown row mapping drift")

    incomplete_path = (
        parent / "jobs" / DEFAULT_CASES[3] / "001" / "incomplete_trial.json")
    if digest(incomplete_path.read_bytes()) != _KNOWN_UNSUPPORTED_INCOMPLETE_SHA256:
        raise ValueError("SDLC stopped checkpoint bytes mismatch")
    incomplete = read_json(incomplete_path)
    proposal_formal = incomplete.get("proposal_formal", {})
    nuscr = proposal_formal.get("nuscr", {})
    check = nuscr.get("check", {})
    if (incomplete.get("status") != "incomplete_formal_circuit_breaker"
            or incomplete.get("arm") != "shared"
            or incomplete.get("stopped_round") != 0
            or incomplete.get("proposal", {}).get("candidate_sha256")
            != KNOWN_UNSUPPORTED_REPAIR_CANDIDATE_SHA256
            or len(incomplete.get("partial_rows", [])) != 4
            or proposal_formal.get("valid") is not False
            or nuscr.get("candidate_sha256")
            != KNOWN_UNSUPPORTED_REPAIR_CANDIDATE_SHA256
            or nuscr.get("validator_id") != PRIOR_NUSCR_VALIDATOR_ID
            or nuscr.get("status") != "check_failed"
            or nuscr.get("failure_class") != "unsupported"
            or check.get("returncode") != 124
            or check.get("timed_out") is not False
            or check.get("stdout") != ""
            or check.get("stderr") != KNOWN_UNSUPPORTED_REPAIR_STDERR):
        raise ValueError("SDLC unsupported diagnostic identity mismatch")
    formal_path = parent / KNOWN_UNSUPPORTED_REPAIR_FORMAL_RECORD
    if digest(formal_path.read_bytes()) != KNOWN_UNSUPPORTED_REPAIR_FORMAL_SHA256:
        raise ValueError("SDLC raw formal cache bytes mismatch")
    raw_formal = read_json(formal_path)
    if raw_formal.get("value") != nuscr:
        raise ValueError("SDLC raw and stopped formal evidence differ")
    if file_manifest(parent) != manifest:
        raise RuntimeError("validation modified immutable known-unsupported parent")
    return {
        "manifest": manifest,
        "identity": identity,
        "generation": generation,
        "formal": formal,
        "judging": judging,
        "incomplete": incomplete,
        "completed_rows": completed_rows,
        "current_semantics": current_semantics,
        "current_source_hashes": current_sources,
    }


def _reconstructed_unsupported_initial_rows(incomplete: dict) -> list[dict]:
    rows = []
    for row in incomplete["partial_rows"]:
        proposal = row["proposal"]
        proposal_formal = row["proposal_formal"]
        rows.append({
            **{key: value for key, value in row.items()
               if key not in {
                   "formal_circuit_breaker_mask", "proposal_evaluation",
                   "retained_evaluation"}},
            "retained": proposal,
            "retained_formal": proposal_formal,
            "accepted": True,
            "acceptance_reason":
                "shared_initial_known_unsupported_repair_eligible",
            "known_unsupported_repair_eligible": True,
            "proposal_evaluation": None,
            "retained_evaluation": None,
        })
    return rows


def allow_known_unsupported_repair(
        parent: Path, out: Path, items, *,
        reviewed_parent_manifest_sha256: str) -> dict:
    """Create a zero-call child allowing one exact unsupported draft to repair."""
    parent, out = parent.resolve(), out.resolve()
    before = file_manifest(parent)
    verified = _validate_known_unsupported_parent(
        parent, items,
        reviewed_parent_manifest_sha256=reviewed_parent_manifest_sha256)
    if out.exists():
        raise FileExistsError(f"known-unsupported recovery destination exists: {out}")
    out.mkdir(parents=True)
    for relative in ("cache", "artifacts", "jobs", "imported_reclassification"):
        source = parent / relative
        if source.exists():
            shutil.copytree(source, out / relative)
    if (parent / "nuscr_stage").exists():
        shutil.copytree(
            parent / "nuscr_stage", out / "imported_parent_nuscr_stage")
    for name in ("judgment_disposition.json",
                 "judgment_disposition_complete.json"):
        shutil.copy2(parent / name, out / name)

    policy = _known_unsupported_policy()
    reconstructed = _reconstructed_unsupported_initial_rows(
        verified["incomplete"])
    continuation_identity = {
        "generator": verified["identity"]["generator"],
        "generation_config": {
            key: verified["identity"]["frozen_config"][key]
            for key in _GENERATION_CONFIG_FIELDS
        },
        "strict_parent_generation_semantics": _REVIEWED_GENERATION_SEMANTICS,
        "generation_semantics": verified["current_semantics"],
        "validator_config": verified["identity"]["generation_regime"]["validator"],
        "judge": verified["identity"]["judge"],
        "judge_transport": verified["identity"]["frozen_config"]["judge_transport"],
        "judge_config": verified["identity"]["frozen_config"]["judge"],
        "roundwise_version": ROUNDWISE_VERSION,
        "metric_version": METRIC_VERSION,
        "inventory_version": INVENTORY_VERSION,
        "sources": verified["identity"]["sources"],
        "annotations": verified["identity"]["annotations"],
        "implementation_source_hashes": verified["current_source_hashes"],
        "operational_policy": policy,
        "judgment_disposition_sha256": digest(
            (out / "judgment_disposition.json").read_bytes()),
    }
    record = {
        "schema_version": 1,
        "recovery_version": KNOWN_UNSUPPORTED_RECOVERY_VERSION,
        "label": (
            "agent-selected calibration-only repair eligibility; not human "
            "approval, formal validity, semantic invalidity, or method improvement"),
        "parent": str(parent),
        "parent_manifest_sha256": reviewed_parent_manifest_sha256,
        "parent_file_count": len(before),
        "imported": {
            "generation_records": len(verified["generation"]),
            "formal_records": len(verified["formal"]),
            "judging_records": len(verified["judging"]),
            "completed_case_rows": verified["completed_rows"],
            "sdlc_reconstructed_initial_rows": len(reconstructed),
        },
        "sdlc_reconstructed_initial_rows": reconstructed,
        "continuation_identity": continuation_identity,
        "offline_calls": {"provider_calls": 0, "docker_calls": 0},
        "usage_ledgers": {
            "inherited_generation": _usage(verified["generation"]),
            "inherited_judging": _usage(verified["judging"], nested=True),
            "offline_policy_recovery": {
                "calls": 0, "input_tokens": 0, "output_tokens": 0,
                "known_usd": 0.0, "usd_unknown": False,
            },
            "future_generation": {
                "calls": 0, "input_tokens": 0, "output_tokens": 0,
                "known_usd": 0.0, "usd_unknown": False,
            },
            "future_v4_judging": {
                "calls": 0, "input_tokens": 0, "output_tokens": 0,
                "known_usd": 0.0, "usd_unknown": False,
            },
        },
        "allowed_change": (
            "only the exact completed cached non-tail-recursion unsupported "
            "diagnostic may enter the existing three-round repair schedule; "
            "classification, formal validity, prompts, retention, metric, judge, "
            "sources, and annotations remain unchanged"),
        "parent_unchanged": file_manifest(parent) == before,
    }
    if not record["parent_unchanged"]:
        raise RuntimeError("known-unsupported recovery modified immutable parent")
    record_path = out / "known_unsupported_repair.json"
    write_json(record_path, record)
    write_json(out / "known_unsupported_repair_complete.json", {
        "record": record_path.name,
        "sha256": digest(record_path.read_bytes()),
        "provider_calls": 0,
        "docker_calls": 0,
    })
    return record


def validate_known_unsupported_repair_child(
        child: Path, items, *, reviewed_manifest_sha256: str) -> dict:
    """Validate the externally reviewed full child before any adapter exists."""
    child = child.resolve()
    expected = _require_sha256(
        reviewed_manifest_sha256,
        "reviewed known-unsupported repair manifest SHA-256")
    manifest = file_manifest(child)
    actual = json_digest(manifest)
    if actual != expected:
        raise ValueError(
            "reviewed known-unsupported repair manifest mismatch: "
            f"expected {expected}, got {actual}")
    completion = read_json(child / "known_unsupported_repair_complete.json")
    record_path = child / completion.get("record", "")
    if (set(completion) != {
            "record", "sha256", "provider_calls", "docker_calls"}
            or completion.get("provider_calls") != 0
            or completion.get("docker_calls") != 0
            or not record_path.is_file()
            or completion.get("sha256") != digest(record_path.read_bytes())):
        raise ValueError("known-unsupported completion checkpoint mismatch")
    record = read_json(record_path)
    if (record.get("schema_version") != 1
            or record.get("recovery_version")
            != KNOWN_UNSUPPORTED_RECOVERY_VERSION
            or record.get("parent_unchanged") is not True
            or record.get("offline_calls")
            != {"provider_calls": 0, "docker_calls": 0}
            or record.get("imported") != {
                "generation_records": 46,
                "formal_records": 27,
                "judging_records": 25,
                "completed_case_rows": 48,
                "sdlc_reconstructed_initial_rows": 4,
            }):
        raise ValueError("malformed known-unsupported recovery record")
    continuation = record.get("continuation_identity")
    policy = continuation.get("operational_policy") if isinstance(
        continuation, dict) else None
    if (policy != _known_unsupported_policy()
            or continuation.get("sources")
            != {item.item_id: item.intent for item in items}
            or continuation.get("annotations")
            != [item.annotation for item in items]
            or continuation.get("strict_parent_generation_semantics")
            != _REVIEWED_GENERATION_SEMANTICS
            or continuation.get("generation_semantics")
            != generation_semantics_identity()
            or continuation.get("implementation_source_hashes")
            != source_hashes(ROOT)
            or continuation.get("judgment_disposition_sha256")
            != digest((child / "judgment_disposition.json").read_bytes())):
        raise ValueError(
            "known-unsupported continuation source/policy identity mismatch")
    if record.get("sdlc_reconstructed_initial_rows") != (
            _reconstructed_unsupported_initial_rows(read_json(
                child / "jobs" / DEFAULT_CASES[3] / "001" /
                "incomplete_trial.json"))):
        raise ValueError("SDLC reconstructed initial rows drift")
    raw_path = child / policy["formal_record"]
    if (not raw_path.is_file()
            or digest(raw_path.read_bytes()) != policy["formal_record_sha256"]):
        raise ValueError("known-unsupported raw formal record mismatch")
    for namespace, count in (
            ("generation", 46), ("nuscr", 27), ("judging", 25)):
        records = _records(child / "cache" / namespace)
        if len(records) != count:
            raise ValueError(f"known-unsupported {namespace} cache count mismatch")
        for path, cached in records:
            _validate_complete_cache(path, cached)
    if file_manifest(child) != manifest:
        raise RuntimeError("validation modified immutable known-unsupported child")
    return {
        "record": record, "manifest": manifest,
        "manifest_sha256": actual,
    }


def assert_known_unsupported_repair_continuation_compatible(
        child: Path, items, *, generator_id: str, frozen_config: dict,
        validator_config: dict, judge_id: str, judge_transport: dict,
        judge_config: dict, reviewed_manifest_sha256: str,
        generation_semantics: dict) -> dict:
    """Fail closed unless only the reviewed operational policy changed."""
    verified = validate_known_unsupported_repair_child(
        child, items, reviewed_manifest_sha256=reviewed_manifest_sha256)
    record = verified["record"]
    continuation = record["continuation_identity"]
    actual = {
        "generator": generator_id,
        "generation_config": {
            key: frozen_config.get(key) for key in _GENERATION_CONFIG_FIELDS
        },
        "strict_parent_generation_semantics": _REVIEWED_GENERATION_SEMANTICS,
        "generation_semantics": generation_semantics,
        "validator_config": validator_config,
        "judge": judge_id,
        "judge_transport": judge_transport,
        "judge_config": judge_config,
        "roundwise_version": ROUNDWISE_VERSION,
        "metric_version": METRIC_VERSION,
        "inventory_version": INVENTORY_VERSION,
        "sources": {item.item_id: item.intent for item in items},
        "annotations": [item.annotation for item in items],
        "implementation_source_hashes": source_hashes(ROOT),
        "operational_policy": _known_unsupported_policy(),
        "judgment_disposition_sha256": continuation[
            "judgment_disposition_sha256"],
    }
    if actual != continuation:
        raise ValueError(
            "known-unsupported continuation regime/configuration drift")
    return {
        "compatible": True,
        "compatibility_version": KNOWN_UNSUPPORTED_COMPATIBILITY_VERSION,
        "known_unsupported_repair_manifest_sha256":
            reviewed_manifest_sha256,
        "candidate_sha256": KNOWN_UNSUPPORTED_REPAIR_CANDIDATE_SHA256,
        "operational_policy": continuation["operational_policy"],
        "generation_semantics": generation_semantics,
        "validator_config": validator_config,
        "allowed_difference": record["allowed_change"],
    }


def prepare_known_unsupported_repair_continuation(
        child: Path, out: Path, items, *,
        reviewed_manifest_sha256: str) -> dict:
    """Copy the reviewed evidence exactly into a fresh continuation root."""
    child, out = child.resolve(), out.resolve()
    before = file_manifest(child)
    verified = validate_known_unsupported_repair_child(
        child, items, reviewed_manifest_sha256=reviewed_manifest_sha256)
    allowed_existing = {"tool_preflight.json", "nuscr_stage"}
    if out.exists():
        unexpected = {
            path.name for path in out.iterdir()
            if path.name not in allowed_existing
        }
        if unexpected:
            raise FileExistsError(
                "known-unsupported continuation destination contains evidence: "
                f"{out}")
    else:
        out.mkdir(parents=True)
    for relative in (
            "cache", "artifacts", "jobs", "imported_reclassification",
            "imported_parent_nuscr_stage"):
        source = child / relative
        if source.exists():
            shutil.copytree(source, out / relative)
    for name in ("judgment_disposition.json",
                 "judgment_disposition_complete.json"):
        shutil.copy2(child / name, out / name)
    imported = out / "imported_known_unsupported_repair"
    imported.mkdir()
    for name in ("known_unsupported_repair.json",
                 "known_unsupported_repair_complete.json"):
        shutil.copy2(child / name, imported / name)
    if file_manifest(child) != before:
        raise RuntimeError("copy modified immutable known-unsupported artifact")
    return verified["record"]


def _projectability_reclassification_policy() -> dict:
    return {
        "reclassification_version": PROJECTABILITY_RECLASSIFICATION_VERSION,
        "item_id": DEFAULT_CASES[3],
        "trial": 1,
        "arm": "compiler_repair",
        "round": 2,
        "candidate_sha256": _PROJECTABILITY_TARGET_CANDIDATE_SHA256,
        "raw_record": _PROJECTABILITY_TARGET_RAW_RECORD,
        "raw_record_sha256": _PROJECTABILITY_TARGET_RAW_RECORD_SHA256,
        "source_validator_id": PRIOR_NUSCR_VALIDATOR_ID,
        "derived_validator_id": NUSCR_VALIDATOR_ID,
        "classifier_id": ENUM_FAILURE_CLASSIFIER_ID,
        "rule_id": PROJECTABILITY_FAILURE_RULE_ID,
        "old_status": "enum_failed",
        "old_failure_class": "tool_error",
        "new_status": "projectability_failed",
        "new_failure_class": "semantic_invalid",
        "projected_role": "SecurityReviewer",
        "allowed_difference": (
            "accept arbitrary whitespace only between the exact anchored words "
            "'on' and 'role'; preserve every raw nuScr execution byte"),
    }


def _projectability_operational_policy() -> dict:
    policy = _known_unsupported_policy()
    policy["validator_id"] = NUSCR_VALIDATOR_ID
    return policy


def _validate_projectability_reclassification_parent(
        parent: Path, items, *, reviewed_parent_manifest_sha256: str) -> dict:
    """Validate the exact stopped run before deriving the whitespace fix."""
    parent = parent.resolve()
    expected = _require_sha256(
        reviewed_parent_manifest_sha256,
        "reviewed projectability stopped-parent manifest SHA-256")
    if expected != _PROJECTABILITY_PARENT_MANIFEST_SHA256:
        raise ValueError("unsupported projectability stopped-parent manifest")
    manifest = file_manifest(parent)
    if json_digest(manifest) != expected:
        raise ValueError("reviewed projectability stopped-parent manifest mismatch")

    campaign = read_json(parent / "campaign.json")
    identity = campaign.get("identity")
    if (not isinstance(identity, dict)
            or campaign.get("identity_sha256") != json_digest(identity)
            or campaign.get("identity_sha256")
            != _PROJECTABILITY_PARENT_IDENTITY_SHA256
            or tuple(item.item_id for item in items) != DEFAULT_CASES
            or identity.get("cases") != list(DEFAULT_CASES)
            or identity.get("trials") != 1
            or identity.get("revisions") != 3
            or identity.get("conditions") != list(CONDITIONS)
            or identity.get("roundwise_version") != ROUNDWISE_VERSION
            or identity.get("metric_version") != METRIC_VERSION
            or identity.get("inventory_version") != INVENTORY_VERSION
            or identity.get("sources")
            != {item.item_id: item.intent for item in items}
            or identity.get("annotations")
            != [item.annotation for item in items]):
        raise ValueError("projectability stopped-parent identity drift")
    if (identity.get("validator") != PRIOR_NUSCR_VALIDATOR_ID
            or identity.get("generation_regime", {}).get(
                "validator", {}).get("validator_id")
            != PRIOR_NUSCR_VALIDATOR_ID
            or identity.get("frozen_config", {}).get("judge")
            != judge_frozen_config(items)
            or identity.get("generation_regime", {}).get("semantics")
            != _FEATURE_DISPOSITION_PARENT_GENERATION_SEMANTICS):
        raise ValueError("projectability stopped-parent frozen regime drift")
    compatibility = identity.get("continuation_compatibility", {})
    if compatibility.get("known_unsupported_repair_manifest_sha256") != (
            "979ba85dfa62f776497cc934991b854c20246070c603174493cb4c567b4a12ec"):
        raise ValueError("projectability stopped-parent lineage drift")

    generation = _records(parent / "cache" / "generation")
    formal = _records(parent / "cache" / "nuscr")
    judging = _records(parent / "cache" / "judging")
    if (len(generation), len(formal), len(judging)) != (48, 29, 25):
        raise ValueError("projectability stopped-parent cache counts mismatch")
    for path, cached in generation + formal + judging:
        _validate_complete_cache(path, cached)
    generation_counts = {
        item_id: sum(
            record["key"].get("item") == item_id
            for _path, record in generation)
        for item_id in DEFAULT_CASES
    }
    if generation_counts != {
            "finance": 16, "agenticpay_settlement": 13,
            "react18_migration": 16,
            "sdlc_release_gate_concurrent_withhold_v3": 3}:
        raise ValueError("projectability stopped-parent generation schedule drift")
    for path, cached in generation:
        key = cached["key"]
        request = key.get("request")
        if (key.get("regime") != ROUNDWISE_VERSION
                or key.get("item") not in DEFAULT_CASES
                or key.get("trial") != 1
                or not isinstance(request, dict)
                or request.get("intent") != identity["sources"][key["item"]]
                or request.get("stage") != key.get("stage")
                or request.get("round") != key.get("round")):
            raise ValueError(
                f"projectability generation request identity drift: {path.name}")
        Response(**cached["value"])
    for path, cached in formal:
        if (cached["key"].get("validator") != PRIOR_NUSCR_VALIDATOR_ID
                or cached.get("value", {}).get("validator_id")
                != PRIOR_NUSCR_VALIDATOR_ID):
            raise ValueError(
                f"projectability raw formal validator drift: {path.name}")

    target_path = parent / _PROJECTABILITY_TARGET_RAW_RECORD
    if (not target_path.is_file()
            or digest(target_path.read_bytes())
            != _PROJECTABILITY_TARGET_RAW_RECORD_SHA256):
        raise ValueError("projectability exact raw formal record drift")
    target = read_json(target_path)
    raw = target["value"]
    enum = raw.get("enum", {})
    if (target["key"].get("candidate")
            != _PROJECTABILITY_TARGET_CANDIDATE_SHA256
            or raw.get("candidate_sha256")
            != _PROJECTABILITY_TARGET_CANDIDATE_SHA256
            or raw.get("status") != "enum_failed"
            or raw.get("failure_class") != "tool_error"
            or raw.get("check", {}).get("returncode") != 0
            or raw.get("well_formed") is not True
            or raw.get("balanced") is not True
            or enum.get("returncode") != 124
            or enum.get("timed_out") is not False
            or enum.get("stdout") != ""
            or "when projecting on\n       role SecurityReviewer"
            not in enum.get("stderr", "")
            or "SecurityReviewer" not in {
                row.get("role") for row in raw.get("declared_roles", [])}):
        raise ValueError("projectability exact completed diagnostic drift")

    completed_rows = 0
    for item_id in DEFAULT_CASES[:3]:
        job = parent / "jobs" / item_id / "001"
        marker = read_json(job / "complete.json")
        trial_path = job / marker.get("record", "")
        if (not trial_path.is_file()
                or marker.get("sha256") != digest(trial_path.read_bytes())):
            raise ValueError(f"projectability completed {item_id} trial drift")
        rows = read_json(trial_path).get("rows", [])
        if len(rows) != 16:
            raise ValueError(f"projectability completed {item_id} row drift")
        completed_rows += len(rows)
    react_rows = read_json(
        parent / "jobs" / DEFAULT_CASES[2] / "001" / "trial.json")["rows"]
    if len([
            row for row in react_rows
            if (row.get("retained_evaluation") or {}).get(
                "score", {}).get("semantic_f1") is None]) != 1:
        raise ValueError("projectability React unknown disposition drift")

    incomplete_path = parent / "jobs" / DEFAULT_CASES[3] / "001" / (
        "incomplete_trial.json")
    if digest(incomplete_path.read_bytes()) != (
            _PROJECTABILITY_PARENT_INCOMPLETE_SHA256):
        raise ValueError("projectability stopped checkpoint bytes mismatch")
    incomplete = read_json(incomplete_path)
    if (incomplete.get("status") != "incomplete_formal_circuit_breaker"
            or incomplete.get("arm") != "compiler_repair"
            or incomplete.get("stopped_round") != 2
            or incomplete.get("proposal", {}).get("candidate_sha256")
            != _PROJECTABILITY_TARGET_CANDIDATE_SHA256
            or len(incomplete.get("partial_rows", [])) != 7
            or incomplete.get("proposal_formal", {}).get("nuscr") != raw
            or incomplete.get("prior_retained_formal", {}).get("valid") is not False):
        raise ValueError("projectability stopped checkpoint identity drift")
    if file_manifest(parent) != manifest:
        raise RuntimeError(
            "validation modified immutable projectability stopped parent")
    return {
        "manifest": manifest,
        "identity": identity,
        "generation": generation,
        "formal": formal,
        "judging": judging,
        "target": target,
        "incomplete": incomplete,
        "completed_rows": completed_rows,
    }


def _write_v5_formal_cache(
        raw_records: list[tuple[Path, dict]], destination: Path) -> tuple[dict, list]:
    destination.mkdir(parents=True, exist_ok=False)
    by_candidate = {}
    changes = []
    for raw_path, raw_record in raw_records:
        raw_key = raw_record["key"]
        raw_sha = digest(raw_path.read_bytes())
        value = reclassify_prior_captured_nuscr_record(
            raw_record["value"], raw_record_sha256=raw_sha)
        key = {**raw_key, "validator": NUSCR_VALIDATOR_ID}
        derived = {
            **raw_record,
            "key": key,
            "value": value,
            "derived_from": {
                "path": str(raw_path),
                "record_sha256": raw_sha,
                "key_sha256": json_digest(raw_key),
                "source_record_provenance": raw_record.get("derived_from"),
                "reclassification_version":
                    PROJECTABILITY_RECLASSIFICATION_VERSION,
            },
        }
        write_json(destination / f"{json_digest(key)}.json", derived)
        by_candidate[key["candidate"]] = value
        provenance = value["classification_provenance"]
        if (provenance["old_status"] != provenance["new_status"]
                or provenance["old_failure_class"]
                != provenance["new_failure_class"]):
            changes.append({
                "candidate_sha256": key["candidate"],
                "raw_record_sha256": raw_sha,
                "old_status": provenance["old_status"],
                "old_failure_class": provenance["old_failure_class"],
                "new_status": provenance["new_status"],
                "new_failure_class": provenance["new_failure_class"],
                "matched_rule_id": provenance["matched_rule_id"],
                "projected_role": value.get("projected_role"),
            })
    return by_candidate, changes


def _derive_projectability_partial_state(
        incomplete: dict, derived_nuscr: dict) -> dict:
    result = deepcopy(incomplete)
    formal = deepcopy(incomplete["proposal_formal"])
    formal["nuscr"] = derived_nuscr
    formal["valid"] = False

    def accept(row: dict) -> None:
        row["proposal_formal"] = formal
        row["retained"] = deepcopy(row["proposal"])
        row["retained_formal"] = formal
        row["accepted"] = True
        row["acceptance_reason"] = "accepted_without_semantic_oracle"
        row["known_unsupported_repair_eligible"] = False
        row.pop("formal_circuit_breaker_mask", None)

    target = result["trajectories"]["compiler_repair"][-1]
    if target.get("round") != 2:
        raise ValueError("projectability trajectory target round drift")
    accept(target)
    partial = result["partial_rows"][-1]
    if (partial.get("condition"), partial.get("round")) != (
            "compiler_repair", 2):
        raise ValueError("projectability partial-row target drift")
    accept(partial)
    result["proposal_formal"] = formal
    result["status"] = "reclassified_ready_for_continuation"
    result["stop_reason"] = {
        "failure_class": "semantic_invalid",
        "validator_status": "projectability_failed",
        "action": (
            "accept under unchanged formal-regression-only retention and "
            "continue remaining fixed generation budget"),
    }
    result["mask"] = {
        "acceptance": "accepted_without_semantic_oracle",
        "proposal_semantic_evaluation": "not_run_generation_incomplete",
        "retained_semantic_evaluation": "not_run_generation_incomplete",
        "independent_judge_feedback_to_authoring": False,
    }
    result["reclassification_provenance"] = (
        derived_nuscr["classification_provenance"])
    return result


def reclassify_projectability_whitespace_stop(
        parent: Path, out: Path, items, *,
        reviewed_parent_manifest_sha256: str) -> dict:
    """Create a zero-call linked child for the exact wrapped-role diagnostic."""
    parent, out = parent.resolve(), out.resolve()
    before = file_manifest(parent)
    verified = _validate_projectability_reclassification_parent(
        parent, items,
        reviewed_parent_manifest_sha256=reviewed_parent_manifest_sha256)
    if out.exists():
        raise FileExistsError(
            f"projectability reclassification destination exists: {out}")
    out.mkdir(parents=True)
    for relative in (
            "cache/generation", "cache/judging", "artifacts", "jobs",
            "imported_known_unsupported_repair", "imported_parent_nuscr_stage",
            "imported_reclassification"):
        source = parent / relative
        if source.exists():
            shutil.copytree(source, out / relative)
    for name in ("judgment_disposition.json",
                 "judgment_disposition_complete.json"):
        shutil.copy2(parent / name, out / name)

    raw_destination = out / "imported_projectability_raw_nuscr"
    _copy_records_exact(parent / "cache" / "nuscr", raw_destination)
    by_candidate, changes = _write_v5_formal_cache(
        verified["formal"], out / "cache" / "nuscr")
    policy = _projectability_reclassification_policy()
    if changes != [{
            "candidate_sha256": policy["candidate_sha256"],
            "raw_record_sha256": policy["raw_record_sha256"],
            "old_status": policy["old_status"],
            "old_failure_class": policy["old_failure_class"],
            "new_status": policy["new_status"],
            "new_failure_class": policy["new_failure_class"],
            "matched_rule_id": policy["rule_id"],
            "projected_role": policy["projected_role"],
    }]:
        raise ValueError(
            f"projectability classification delta not exact: {changes}")
    derived_incomplete = _derive_projectability_partial_state(
        verified["incomplete"], by_candidate[policy["candidate_sha256"]])
    incomplete_path = (
        out / "jobs" / DEFAULT_CASES[3] / "001" / "incomplete_trial.json")
    raw_stopped = (
        out / "imported_projectability_stopped" / "incomplete_trial.json")
    raw_stopped.parent.mkdir()
    shutil.copy2(incomplete_path, raw_stopped)
    write_json(incomplete_path, derived_incomplete)

    old_validator = verified["identity"]["generation_regime"]["validator"]
    validator_config = {
        **old_validator,
        "validator_id": NUSCR_VALIDATOR_ID,
    }
    frozen = verified["identity"]["frozen_config"]
    continuation_identity = {
        "generator": verified["identity"]["generator"],
        "generation_config": {
            key: frozen[key] for key in _GENERATION_CONFIG_FIELDS
        },
        "generation_semantics": generation_semantics_identity(),
        "validator_config": validator_config,
        "judge": verified["identity"]["judge"],
        "judge_transport": frozen["judge_transport"],
        "judge_config": frozen["judge"],
        "roundwise_version": ROUNDWISE_VERSION,
        "metric_version": METRIC_VERSION,
        "inventory_version": INVENTORY_VERSION,
        "sources": verified["identity"]["sources"],
        "annotations": verified["identity"]["annotations"],
        "implementation_source_hashes": source_hashes(ROOT),
        "operational_policy": _projectability_operational_policy(),
        "source_operational_policy": _known_unsupported_policy(),
        "judgment_disposition_sha256": digest(
            (out / "judgment_disposition.json").read_bytes()),
        "projectability_reclassification_policy": policy,
    }
    record = {
        "schema_version": 1,
        "recovery_version": PROJECTABILITY_RECLASSIFICATION_VERSION,
        "label": (
            "deterministic whitespace-only classifier correction; no model, "
            "Docker, metric, prompt, source, annotation, or semantic oracle"),
        "parent": str(parent),
        "parent_manifest_sha256": reviewed_parent_manifest_sha256,
        "parent_file_count": len(before),
        "lineage": {
            "known_unsupported_offline_manifest_sha256":
                "979ba85dfa62f776497cc934991b854c20246070c603174493cb4c567b4a12ec",
            "stopped_live_manifest_sha256": reviewed_parent_manifest_sha256,
        },
        "imported": {
            "generation_records": len(verified["generation"]),
            "raw_formal_records": len(verified["formal"]),
            "derived_formal_records": len(by_candidate),
            "judging_records": len(verified["judging"]),
            "completed_case_rows": verified["completed_rows"],
            "sdlc_partial_rows": len(derived_incomplete["partial_rows"]),
        },
        "classification_changes": changes,
        "derived_sdlc_partial_state": derived_incomplete,
        "continuation_identity": continuation_identity,
        "offline_calls": {"provider_calls": 0, "docker_calls": 0},
        "usage_ledgers": {
            "inherited_generation": _usage(verified["generation"]),
            "inherited_judging": _usage(verified["judging"], nested=True),
            "offline_reclassification": {
                "calls": 0, "input_tokens": 0, "output_tokens": 0,
                "known_usd": 0.0, "usd_unknown": False,
            },
        },
        "parent_unchanged": file_manifest(parent) == before,
    }
    if not record["parent_unchanged"]:
        raise RuntimeError(
            "projectability reclassification modified immutable parent")
    record_path = out / "projectability_reclassification.json"
    write_json(record_path, record)
    write_json(out / "projectability_reclassification_complete.json", {
        "record": record_path.name,
        "sha256": digest(record_path.read_bytes()),
        "provider_calls": 0,
        "docker_calls": 0,
    })
    return record


def validate_projectability_reclassification_child(
        child: Path, items, *, reviewed_manifest_sha256: str) -> dict:
    """Validate the externally reviewed full child before adapter construction."""
    child = child.resolve()
    expected = _require_sha256(
        reviewed_manifest_sha256,
        "reviewed projectability reclassification manifest SHA-256")
    manifest = file_manifest(child)
    actual = json_digest(manifest)
    if actual != expected:
        raise ValueError(
            "reviewed projectability reclassification manifest mismatch: "
            f"expected {expected}, got {actual}")
    completion = read_json(
        child / "projectability_reclassification_complete.json")
    record_path = child / completion.get("record", "")
    if (set(completion) != {
            "record", "sha256", "provider_calls", "docker_calls"}
            or completion.get("provider_calls") != 0
            or completion.get("docker_calls") != 0
            or not record_path.is_file()
            or completion.get("sha256") != digest(record_path.read_bytes())):
        raise ValueError(
            "projectability reclassification completion checkpoint mismatch")
    record = read_json(record_path)
    if (record.get("schema_version") != 1
            or record.get("recovery_version")
            != PROJECTABILITY_RECLASSIFICATION_VERSION
            or record.get("parent_unchanged") is not True
            or record.get("offline_calls")
            != {"provider_calls": 0, "docker_calls": 0}
            or record.get("imported") != {
                "generation_records": 48,
                "raw_formal_records": 29,
                "derived_formal_records": 29,
                "judging_records": 25,
                "completed_case_rows": 48,
                "sdlc_partial_rows": 7,
            }
            or record.get("classification_changes") != [{
                "candidate_sha256": _PROJECTABILITY_TARGET_CANDIDATE_SHA256,
                "raw_record_sha256":
                    _PROJECTABILITY_TARGET_RAW_RECORD_SHA256,
                "old_status": "enum_failed",
                "old_failure_class": "tool_error",
                "new_status": "projectability_failed",
                "new_failure_class": "semantic_invalid",
                "matched_rule_id": PROJECTABILITY_FAILURE_RULE_ID,
                "projected_role": "SecurityReviewer",
            }]):
        raise ValueError("malformed projectability reclassification record")

    continuation = record.get("continuation_identity")
    expected_continuation = {
        **continuation,
        "generation_semantics": generation_semantics_identity(),
        "sources": {item.item_id: item.intent for item in items},
        "annotations": [item.annotation for item in items],
        "implementation_source_hashes": source_hashes(ROOT),
        "operational_policy": _projectability_operational_policy(),
        "source_operational_policy": _known_unsupported_policy(),
        "judgment_disposition_sha256": digest(
            (child / "judgment_disposition.json").read_bytes()),
        "projectability_reclassification_policy":
            _projectability_reclassification_policy(),
    } if isinstance(continuation, dict) else None
    if continuation != expected_continuation:
        raise ValueError(
            "projectability continuation source/policy identity mismatch")
    for namespace, count in (
            ("generation", 48), ("nuscr", 29), ("judging", 25)):
        records = _records(child / "cache" / namespace)
        if len(records) != count:
            raise ValueError(
                f"projectability {namespace} cache count mismatch")
        for path, cached in records:
            key = _validate_complete_cache(path, cached)
            if (namespace == "nuscr"
                    and (key.get("validator") != NUSCR_VALIDATOR_ID
                         or cached.get("value", {}).get("validator_id")
                         != NUSCR_VALIDATOR_ID)):
                raise ValueError(
                    f"projectability derived formal identity drift: {path.name}")
    raw_records = _records(child / "imported_projectability_raw_nuscr")
    if len(raw_records) != 29:
        raise ValueError("projectability raw formal record count mismatch")
    for path, cached in raw_records:
        key = _validate_complete_cache(path, cached)
        if (key.get("validator") != PRIOR_NUSCR_VALIDATOR_ID
                or cached.get("value", {}).get("validator_id")
                != PRIOR_NUSCR_VALIDATOR_ID):
            raise ValueError(
                f"projectability raw formal identity drift: {path.name}")
    derived = record.get("derived_sdlc_partial_state", {})
    disk_derived = read_json(
        child / "jobs" / DEFAULT_CASES[3] / "001" /
        "incomplete_trial.json")
    if (derived != disk_derived
            or derived.get("status") != "reclassified_ready_for_continuation"
            or derived.get("partial_rows", [])[-1].get("accepted") is not True
            or derived.get("partial_rows", [])[-1].get(
                "retained", {}).get("candidate_sha256")
            != _PROJECTABILITY_TARGET_CANDIDATE_SHA256):
        raise ValueError("projectability derived partial state drift")
    raw_stopped = (
        child / "imported_projectability_stopped" / "incomplete_trial.json")
    if digest(raw_stopped.read_bytes()) != _PROJECTABILITY_PARENT_INCOMPLETE_SHA256:
        raise ValueError("projectability raw stopped checkpoint drift")
    if file_manifest(child) != manifest:
        raise RuntimeError(
            "validation modified immutable projectability reclassification child")
    return {
        "record": record,
        "manifest": manifest,
        "manifest_sha256": actual,
    }


def assert_projectability_reclassification_continuation_compatible(
        child: Path, items, *, generator_id: str, frozen_config: dict,
        validator_config: dict, judge_id: str, judge_transport: dict,
        judge_config: dict, reviewed_manifest_sha256: str,
        generation_semantics: dict) -> dict:
    verified = validate_projectability_reclassification_child(
        child, items, reviewed_manifest_sha256=reviewed_manifest_sha256)
    continuation = verified["record"]["continuation_identity"]
    actual = {
        "generator": generator_id,
        "generation_config": {
            key: frozen_config.get(key) for key in _GENERATION_CONFIG_FIELDS
        },
        "generation_semantics": generation_semantics,
        "validator_config": validator_config,
        "judge": judge_id,
        "judge_transport": judge_transport,
        "judge_config": judge_config,
        "roundwise_version": ROUNDWISE_VERSION,
        "metric_version": METRIC_VERSION,
        "inventory_version": INVENTORY_VERSION,
        "sources": {item.item_id: item.intent for item in items},
        "annotations": [item.annotation for item in items],
        "implementation_source_hashes": source_hashes(ROOT),
        "operational_policy": _projectability_operational_policy(),
        "source_operational_policy": _known_unsupported_policy(),
        "judgment_disposition_sha256": continuation[
            "judgment_disposition_sha256"],
        "projectability_reclassification_policy":
            _projectability_reclassification_policy(),
    }
    if actual != continuation:
        raise ValueError(
            "projectability continuation regime/configuration drift")
    return {
        "compatible": True,
        "compatibility_version":
            PROJECTABILITY_RECLASSIFICATION_COMPATIBILITY_VERSION,
        "projectability_reclassification_manifest_sha256":
            reviewed_manifest_sha256,
        "operational_policy": continuation["operational_policy"],
        "projectability_reclassification_policy":
            continuation["projectability_reclassification_policy"],
        "validator_config": validator_config,
        "allowed_difference":
            continuation["projectability_reclassification_policy"][
                "allowed_difference"],
    }


def prepare_projectability_reclassification_continuation(
        child: Path, out: Path, items, *,
        reviewed_manifest_sha256: str) -> dict:
    """Copy the reviewed derived state into a fresh continuation root."""
    child, out = child.resolve(), out.resolve()
    before = file_manifest(child)
    verified = validate_projectability_reclassification_child(
        child, items, reviewed_manifest_sha256=reviewed_manifest_sha256)
    allowed_existing = {"tool_preflight.json", "nuscr_stage"}
    if out.exists():
        unexpected = {
            path.name for path in out.iterdir()
            if path.name not in allowed_existing}
        if unexpected:
            raise FileExistsError(
                "projectability continuation destination contains evidence: "
                f"{out}")
    else:
        out.mkdir(parents=True)
    for relative in (
            "cache", "artifacts", "jobs",
            "imported_known_unsupported_repair",
            "imported_parent_nuscr_stage", "imported_reclassification",
            "imported_projectability_raw_nuscr",
            "imported_projectability_stopped"):
        source = child / relative
        if source.exists():
            shutil.copytree(source, out / relative)
    for name in ("judgment_disposition.json",
                 "judgment_disposition_complete.json"):
        shutil.copy2(child / name, out / name)
    imported = out / "imported_projectability_reclassification"
    imported.mkdir()
    for name in ("projectability_reclassification.json",
                 "projectability_reclassification_complete.json"):
        shutil.copy2(child / name, imported / name)
    if file_manifest(child) != before:
        raise RuntimeError(
            "copy modified immutable projectability reclassification artifact")
    return verified["record"]


def _feature_disposition_source_delta(parent_hashes: dict[str, str],
                                      current_hashes: dict[str, str]) -> dict:
    """Allow only the policy seam and its immutable recovery implementation."""
    allowed = {
        "experiments\\intent_loop\\benchmark\\roundwise.py",
        "experiments\\intent_loop\\benchmark\\roundwise_recovery.py",
    }
    if set(parent_hashes) != set(current_hashes):
        raise ValueError("feature disposition source file set drift")
    changed = {
        path for path in parent_hashes
        if parent_hashes[path] != current_hashes[path]
    }
    if changed != allowed:
        raise ValueError(
            f"feature disposition unexpected source drift: {sorted(changed)}")
    return {
        "parent_source_files": len(parent_hashes),
        "unchanged_source_files": len(parent_hashes) - len(changed),
        "changed_sources": sorted(changed),
    }


def _assert_feature_generation_semantics_delta(parent: dict,
                                               current: dict) -> None:
    if (parent != _FEATURE_DISPOSITION_PARENT_GENERATION_SEMANTICS
            or set(parent) != set(current)
            or parent["schema_version"] != current["schema_version"]
            or parent["request_construction_version"]
            != current["request_construction_version"]
            or current["request_construction_sha256"]
            != json_digest(current["request_function_sha256"])
            or parent["proposal_retention_version"]
            != current["proposal_retention_version"]
            or parent["proposal_retention_sha256"]
            != current["proposal_retention_sha256"]
            or parent["proposal_retention_rule"]
            != current["proposal_retention_rule"]
            or set(parent["request_function_sha256"])
            != set(current["request_function_sha256"])
            or any(
                parent["request_function_sha256"][name]
                != current["request_function_sha256"][name]
                for name in ("_response_call", "_compiler_feedback"))
            or parent["request_function_sha256"]["_generate_trial"]
            == current["request_function_sha256"]["_generate_trial"]):
        raise ValueError(
            "feature disposition changed more than the reviewed policy call seam")


def _validate_known_unsupported_feature_parent(
        parent: Path, items, *, reviewed_parent_manifest_sha256: str) -> dict:
    """Validate the exact stopped calibration before deriving its disposition."""
    parent = parent.resolve()
    expected = _require_sha256(
        reviewed_parent_manifest_sha256,
        "reviewed feature-disposition stopped-parent manifest SHA-256")
    if expected != _FEATURE_DISPOSITION_PARENT_MANIFEST_SHA256:
        raise ValueError("unsupported feature-disposition stopped-parent manifest")
    manifest = file_manifest(parent)
    if json_digest(manifest) != expected:
        raise ValueError("reviewed feature-disposition parent manifest mismatch")

    campaign = read_json(parent / "campaign.json")
    identity = campaign.get("identity")
    if (not isinstance(identity, dict)
            or campaign.get("identity_sha256") != json_digest(identity)
            or campaign.get("identity_sha256")
            != _FEATURE_DISPOSITION_PARENT_IDENTITY_SHA256
            or tuple(item.item_id for item in items) != DEFAULT_CASES
            or identity.get("cases") != list(DEFAULT_CASES)
            or identity.get("trials") != 1
            or identity.get("revisions") != 3
            or identity.get("conditions") != list(CONDITIONS)
            or identity.get("roundwise_version") != ROUNDWISE_VERSION
            or identity.get("metric_version") != METRIC_VERSION
            or identity.get("inventory_version") != INVENTORY_VERSION
            or identity.get("sources")
            != {item.item_id: item.intent for item in items}
            or identity.get("annotations")
            != [item.annotation for item in items]):
        raise ValueError("feature-disposition stopped-parent identity drift")
    parent_semantics = identity.get("generation_regime", {}).get("semantics")
    current_semantics = generation_semantics_identity()
    _assert_feature_generation_semantics_delta(parent_semantics, current_semantics)
    if (identity.get("validator") != NUSCR_VALIDATOR_ID
            or identity.get("generation_regime", {}).get(
                "validator", {}).get("validator_id") != NUSCR_VALIDATOR_ID
            or identity.get("known_unsupported_repair_policy")
            != _projectability_operational_policy()
            or identity.get("frozen_config", {}).get("judge")
            != judge_frozen_config(items)):
        raise ValueError("feature-disposition frozen parent regime drift")
    source_delta = _feature_disposition_source_delta(
        identity["source_hashes"], source_hashes(ROOT))

    generation = _records(parent / "cache" / "generation")
    formal = _records(parent / "cache" / "nuscr")
    judging = _records(parent / "cache" / "judging")
    if (len(generation), len(formal), len(judging)) != (57, 34, 25):
        raise ValueError("feature-disposition parent cache counts mismatch")
    for path, cached in generation + formal + judging:
        _validate_complete_cache(path, cached)
    generation_counts = {
        item_id: sum(
            record["key"].get("item") == item_id
            for _path, record in generation)
        for item_id in DEFAULT_CASES
    }
    if generation_counts != {
            "finance": 16, "agenticpay_settlement": 13,
            "react18_migration": 16,
            "sdlc_release_gate_concurrent_withhold_v3": 12}:
        raise ValueError("feature-disposition generation schedule drift")
    for path, cached in generation:
        key = cached["key"]
        request = key.get("request")
        if (key.get("regime") != ROUNDWISE_VERSION
                or key.get("item") not in DEFAULT_CASES
                or key.get("trial") != 1
                or not isinstance(request, dict)
                or request.get("intent") != identity["sources"][key["item"]]
                or request.get("stage") != key.get("stage")
                or request.get("round") != key.get("round")):
            raise ValueError(
                f"feature-disposition generation identity drift: {path.name}")
        Response(**cached["value"])
    for path, cached in formal:
        if (cached["key"].get("validator") != NUSCR_VALIDATOR_ID
                or cached.get("value", {}).get("validator_id")
                != NUSCR_VALIDATOR_ID):
            raise ValueError(
                f"feature-disposition formal identity drift: {path.name}")

    target_path = parent / _FEATURE_DISPOSITION_TARGET_FORMAL_RECORD
    if (not target_path.is_file()
            or digest(target_path.read_bytes())
            != _FEATURE_DISPOSITION_TARGET_FORMAL_SHA256):
        raise ValueError("feature-disposition target formal bytes drift")
    target = read_json(target_path)
    formal_target = {
        "nuscr": target["value"],
        "refinement": {
            "present": False, "valid": True,
            "diagnostic": "No refinement sidecar supplied.",
            "scope": (
                "supplied-sidecar validation; absence is not inferred as success"),
        },
        "valid": False,
    }
    if not is_known_unsupported_repair_eligible(
            DEFAULT_CASES[3], 1, _FEATURE_DISPOSITION_TARGET_CANDIDATE_SHA256,
            formal_target, known_unsupported_feature_policy(),
            arm="generic_revision", stage="generic_revision", round_no=1):
        raise ValueError("feature-disposition exact completed diagnostic drift")

    completed_rows = 0
    for item_id in DEFAULT_CASES[:3]:
        job = parent / "jobs" / item_id / "001"
        marker = read_json(job / "complete.json")
        trial_path = job / marker.get("record", "")
        if (not trial_path.is_file()
                or marker.get("sha256") != digest(trial_path.read_bytes())):
            raise ValueError(f"feature-disposition completed {item_id} trial drift")
        rows = read_json(trial_path).get("rows", [])
        if len(rows) != 16:
            raise ValueError(f"feature-disposition completed {item_id} row drift")
        completed_rows += len(rows)
    react_rows = read_json(
        parent / "jobs" / DEFAULT_CASES[2] / "001" / "trial.json")["rows"]
    if len([
            row for row in react_rows
            if (row.get("retained_evaluation") or {}).get(
                "score", {}).get("semantic_f1") is None]) != 1:
        raise ValueError("feature-disposition React unknown disposition drift")

    incomplete_path = (
        parent / "jobs" / DEFAULT_CASES[3] / "001" /
        "incomplete_trial.json")
    if digest(incomplete_path.read_bytes()) != (
            _FEATURE_DISPOSITION_PARENT_INCOMPLETE_SHA256):
        raise ValueError("feature-disposition stopped checkpoint bytes mismatch")
    incomplete = read_json(incomplete_path)
    if (incomplete.get("status") != "incomplete_formal_circuit_breaker"
            or incomplete.get("arm") != "generic_revision"
            or incomplete.get("stage") != "generic_revision"
            or incomplete.get("stopped_round") != 1
            or incomplete.get("proposal", {}).get("candidate_sha256")
            != _FEATURE_DISPOSITION_TARGET_CANDIDATE_SHA256
            or len(incomplete.get("partial_rows", [])) != 14
            or incomplete.get("proposal_formal", {}).get("nuscr")
            != target["value"]
            or incomplete.get("prior_retained_formal", {}).get("valid") is not False):
        raise ValueError("feature-disposition stopped checkpoint identity drift")
    if file_manifest(parent) != manifest:
        raise RuntimeError(
            "validation modified immutable feature-disposition parent")
    return {
        "manifest": manifest, "identity": identity,
        "generation": generation, "formal": formal, "judging": judging,
        "target": target, "incomplete": incomplete,
        "completed_rows": completed_rows, "source_delta": source_delta,
    }


def _derive_known_unsupported_feature_partial_state(incomplete: dict) -> dict:
    result = deepcopy(incomplete)

    def accept(row: dict) -> None:
        if row.get("proposal", {}).get("candidate_sha256") != (
                _FEATURE_DISPOSITION_TARGET_CANDIDATE_SHA256):
            raise ValueError("feature-disposition target row drift")
        row["retained"] = deepcopy(row["proposal"])
        row["retained_formal"] = deepcopy(row["proposal_formal"])
        row["accepted"] = True
        row["acceptance_reason"] = (
            "accepted_known_unsupported_without_semantic_oracle")
        row["known_unsupported_repair_eligible"] = True
        row.pop("formal_circuit_breaker_mask", None)

    target = result["trajectories"]["generic_revision"][-1]
    if target.get("round") != 1:
        raise ValueError("feature-disposition trajectory target drift")
    accept(target)
    partial = result["partial_rows"][-1]
    if (partial.get("condition"), partial.get("round")) != (
            "generic_revision", 1):
        raise ValueError("feature-disposition partial-row target drift")
    accept(partial)
    result["status"] = "feature_disposition_ready_for_continuation"
    result["stop_reason"] = {
        "failure_class": "unsupported",
        "validator_status": "check_failed",
        "action": (
            "consume only the remaining fixed calibration repair budget; "
            "unsupported remains formally invalid"),
    }
    result["mask"] = {
        "acceptance": "accepted_known_unsupported_without_semantic_oracle",
        "proposal_semantic_evaluation": "not_run_generation_incomplete",
        "retained_semantic_evaluation": "not_run_generation_incomplete",
        "independent_judge_feedback_to_authoring": False,
    }
    result["feature_disposition"] = known_unsupported_feature_policy()
    return result


def apply_known_unsupported_feature_disposition(
        parent: Path, out: Path, items, *,
        reviewed_parent_manifest_sha256: str) -> dict:
    """Create a zero-call child for the exact known unsupported feature."""
    parent, out = parent.resolve(), out.resolve()
    before = file_manifest(parent)
    verified = _validate_known_unsupported_feature_parent(
        parent, items,
        reviewed_parent_manifest_sha256=reviewed_parent_manifest_sha256)
    if out.exists():
        raise FileExistsError(
            f"feature-disposition destination exists: {out}")
    out.mkdir(parents=True)
    for relative in ("cache", "artifacts", "jobs"):
        source = parent / relative
        if source.exists():
            shutil.copytree(source, out / relative)
    for source in parent.iterdir():
        if source.is_dir() and source.name.startswith("imported_"):
            shutil.copytree(source, out / source.name)
    for name in ("judgment_disposition.json",
                 "judgment_disposition_complete.json"):
        shutil.copy2(parent / name, out / name)

    incomplete_path = (
        out / "jobs" / DEFAULT_CASES[3] / "001" / "incomplete_trial.json")
    raw_stopped = (
        out / "imported_feature_disposition_stopped" /
        "incomplete_trial.json")
    raw_stopped.parent.mkdir()
    shutil.copy2(incomplete_path, raw_stopped)
    derived_incomplete = _derive_known_unsupported_feature_partial_state(
        verified["incomplete"])
    write_json(incomplete_path, derived_incomplete)

    frozen = verified["identity"]["frozen_config"]
    continuation_identity = {
        "generator": verified["identity"]["generator"],
        "generation_config": {
            key: frozen[key] for key in _GENERATION_CONFIG_FIELDS
        },
        "generation_semantics": generation_semantics_identity(),
        "validator_config":
            verified["identity"]["generation_regime"]["validator"],
        "judge": verified["identity"]["judge"],
        "judge_transport": frozen["judge_transport"],
        "judge_config": frozen["judge"],
        "roundwise_version": ROUNDWISE_VERSION,
        "metric_version": METRIC_VERSION,
        "inventory_version": INVENTORY_VERSION,
        "sources": verified["identity"]["sources"],
        "annotations": verified["identity"]["annotations"],
        "implementation_source_hashes": source_hashes(ROOT),
        "operational_policy": known_unsupported_feature_policy(),
        "source_operational_policy": _projectability_operational_policy(),
        "judgment_disposition_sha256": digest(
            (out / "judgment_disposition.json").read_bytes()),
        "parent_campaign_identity_sha256":
            _FEATURE_DISPOSITION_PARENT_IDENTITY_SHA256,
        "parent_continuation_compatibility_sha256": json_digest(
            verified["identity"]["continuation_compatibility"]),
    }
    record = {
        "schema_version": 1,
        "recovery_version": KNOWN_UNSUPPORTED_FEATURE_RECOVERY_VERSION,
        "label": (
            "agent-selected calibration-only feature disposition after user "
            "unavailable; no model, Docker, metric, prompt, or annotation change"),
        "human_approved": False,
        "selected_by": "agent-after-user-unavailable",
        "scope": "one existing n=1 four-case calibration only; not the 20-trial run",
        "parent": str(parent),
        "parent_manifest_sha256": reviewed_parent_manifest_sha256,
        "parent_file_count": len(before),
        "lineage": {
            "stopped_live_manifest_sha256":
                reviewed_parent_manifest_sha256,
            "stopped_live_identity_sha256":
                _FEATURE_DISPOSITION_PARENT_IDENTITY_SHA256,
        },
        "imported": {
            "generation_records": len(verified["generation"]),
            "formal_records": len(verified["formal"]),
            "judging_records": len(verified["judging"]),
            "completed_case_rows": verified["completed_rows"],
            "sdlc_partial_rows": len(derived_incomplete["partial_rows"]),
        },
        "source_delta": verified["source_delta"],
        "feature_disposition": known_unsupported_feature_policy(),
        "target": {
            "candidate_sha256":
                _FEATURE_DISPOSITION_TARGET_CANDIDATE_SHA256,
            "formal_record": _FEATURE_DISPOSITION_TARGET_FORMAL_RECORD,
            "formal_record_sha256":
                _FEATURE_DISPOSITION_TARGET_FORMAL_SHA256,
            "failure_class_preserved": "unsupported",
            "formal_valid_preserved": False,
        },
        "derived_sdlc_partial_state": derived_incomplete,
        "continuation_identity": continuation_identity,
        "offline_calls": {"provider_calls": 0, "docker_calls": 0},
        "usage_ledgers": {
            "inherited_generation": _usage(verified["generation"]),
            "inherited_judging": _usage(verified["judging"], nested=True),
            "offline_feature_disposition": {
                "calls": 0, "input_tokens": 0, "output_tokens": 0,
                "known_usd": 0.0, "usd_unknown": False,
            },
        },
        "parent_unchanged": file_manifest(parent) == before,
    }
    if not record["parent_unchanged"]:
        raise RuntimeError("feature disposition modified immutable parent")
    record_path = out / "known_unsupported_feature_disposition.json"
    write_json(record_path, record)
    write_json(
        out / "known_unsupported_feature_disposition_complete.json", {
            "record": record_path.name,
            "sha256": digest(record_path.read_bytes()),
            "provider_calls": 0,
            "docker_calls": 0,
        })
    return record


def validate_known_unsupported_feature_child(
        child: Path, items, *, reviewed_manifest_sha256: str) -> dict:
    """Validate the externally reviewed whole child before adapters exist."""
    child = child.resolve()
    expected = _require_sha256(
        reviewed_manifest_sha256,
        "reviewed known-unsupported feature-disposition manifest SHA-256")
    manifest = file_manifest(child)
    actual = json_digest(manifest)
    if actual != expected:
        raise ValueError(
            "reviewed known-unsupported feature-disposition manifest mismatch: "
            f"expected {expected}, got {actual}")
    completion = read_json(
        child / "known_unsupported_feature_disposition_complete.json")
    record_path = child / completion.get("record", "")
    if (set(completion) != {
            "record", "sha256", "provider_calls", "docker_calls"}
            or completion.get("provider_calls") != 0
            or completion.get("docker_calls") != 0
            or not record_path.is_file()
            or completion.get("sha256") != digest(record_path.read_bytes())):
        raise ValueError("feature-disposition completion checkpoint mismatch")
    record = read_json(record_path)
    if (record.get("schema_version") != 1
            or record.get("recovery_version")
            != KNOWN_UNSUPPORTED_FEATURE_RECOVERY_VERSION
            or record.get("human_approved") is not False
            or record.get("selected_by") != "agent-after-user-unavailable"
            or record.get("parent_unchanged") is not True
            or record.get("feature_disposition")
            != known_unsupported_feature_policy()
            or record.get("offline_calls")
            != {"provider_calls": 0, "docker_calls": 0}
            or record.get("imported") != {
                "generation_records": 57,
                "formal_records": 34,
                "judging_records": 25,
                "completed_case_rows": 48,
                "sdlc_partial_rows": 14,
            }):
        raise ValueError("malformed known-unsupported feature disposition")
    continuation = record.get("continuation_identity")
    required = {
        "generator", "generation_config", "generation_semantics",
        "validator_config", "judge", "judge_transport", "judge_config",
        "roundwise_version", "metric_version", "inventory_version",
        "sources", "annotations", "implementation_source_hashes",
        "operational_policy", "source_operational_policy",
        "judgment_disposition_sha256", "parent_campaign_identity_sha256",
        "parent_continuation_compatibility_sha256",
    }
    if (not isinstance(continuation, dict)
            or set(continuation) != required
            or continuation["generation_semantics"]
            != generation_semantics_identity()
            or continuation["roundwise_version"] != ROUNDWISE_VERSION
            or continuation["metric_version"] != METRIC_VERSION
            or continuation["inventory_version"] != INVENTORY_VERSION
            or continuation["sources"]
            != {item.item_id: item.intent for item in items}
            or continuation["annotations"]
            != [item.annotation for item in items]
            or continuation["implementation_source_hashes"]
            != source_hashes(ROOT)
            or continuation["operational_policy"]
            != known_unsupported_feature_policy()
            or continuation["source_operational_policy"]
            != _projectability_operational_policy()
            or continuation["judgment_disposition_sha256"]
            != digest((child / "judgment_disposition.json").read_bytes())
            or continuation["parent_campaign_identity_sha256"]
            != _FEATURE_DISPOSITION_PARENT_IDENTITY_SHA256):
        raise ValueError(
            "feature-disposition continuation source/config identity mismatch")
    for namespace, count in (
            ("generation", 57), ("nuscr", 34), ("judging", 25)):
        records = _records(child / "cache" / namespace)
        if len(records) != count:
            raise ValueError(
                f"feature-disposition {namespace} cache count mismatch")
        for path, cached in records:
            _validate_complete_cache(path, cached)
    target_path = child / _FEATURE_DISPOSITION_TARGET_FORMAL_RECORD
    if digest(target_path.read_bytes()) != (
            _FEATURE_DISPOSITION_TARGET_FORMAL_SHA256):
        raise ValueError("feature-disposition target formal record drift")
    raw_stopped = (
        child / "imported_feature_disposition_stopped" /
        "incomplete_trial.json")
    if digest(raw_stopped.read_bytes()) != (
            _FEATURE_DISPOSITION_PARENT_INCOMPLETE_SHA256):
        raise ValueError("feature-disposition raw stopped checkpoint drift")
    derived = record["derived_sdlc_partial_state"]
    disk_derived = read_json(
        child / "jobs" / DEFAULT_CASES[3] / "001" /
        "incomplete_trial.json")
    last = derived.get("partial_rows", [])[-1]
    if (derived != disk_derived
            or derived.get("status")
            != "feature_disposition_ready_for_continuation"
            or last.get("accepted") is not True
            or last.get("known_unsupported_repair_eligible") is not True
            or last.get("retained", {}).get("candidate_sha256")
            != _FEATURE_DISPOSITION_TARGET_CANDIDATE_SHA256
            or last.get("retained_formal", {}).get("valid") is not False
            or last.get("retained_formal", {}).get(
                "nuscr", {}).get("failure_class") != "unsupported"):
        raise ValueError("feature-disposition derived partial state drift")
    if file_manifest(child) != manifest:
        raise RuntimeError("validation modified immutable feature-disposition child")
    return {"record": record, "manifest": manifest,
            "manifest_sha256": actual}


def assert_known_unsupported_feature_continuation_compatible(
        child: Path, items, *, generator_id: str, frozen_config: dict,
        validator_config: dict, judge_id: str, judge_transport: dict,
        judge_config: dict, reviewed_manifest_sha256: str,
        generation_semantics: dict) -> dict:
    verified = validate_known_unsupported_feature_child(
        child, items, reviewed_manifest_sha256=reviewed_manifest_sha256)
    continuation = verified["record"]["continuation_identity"]
    actual = {
        "generator": generator_id,
        "generation_config": {
            key: frozen_config.get(key) for key in _GENERATION_CONFIG_FIELDS
        },
        "generation_semantics": generation_semantics,
        "validator_config": validator_config,
        "judge": judge_id,
        "judge_transport": judge_transport,
        "judge_config": judge_config,
        "roundwise_version": ROUNDWISE_VERSION,
        "metric_version": METRIC_VERSION,
        "inventory_version": INVENTORY_VERSION,
        "sources": {item.item_id: item.intent for item in items},
        "annotations": [item.annotation for item in items],
        "implementation_source_hashes": source_hashes(ROOT),
        "operational_policy": known_unsupported_feature_policy(),
        "source_operational_policy": continuation["source_operational_policy"],
        "judgment_disposition_sha256":
            continuation["judgment_disposition_sha256"],
        "parent_campaign_identity_sha256":
            continuation["parent_campaign_identity_sha256"],
        "parent_continuation_compatibility_sha256":
            continuation["parent_continuation_compatibility_sha256"],
    }
    if actual != continuation:
        raise ValueError(
            "known-unsupported feature continuation regime/configuration drift")
    return {
        "compatible": True,
        "compatibility_version":
            KNOWN_UNSUPPORTED_FEATURE_COMPATIBILITY_VERSION,
        "known_unsupported_feature_manifest_sha256":
            reviewed_manifest_sha256,
        "operational_policy": continuation["operational_policy"],
        "validator_config": validator_config,
        "allowed_difference": (
            "feature identity replaces candidate identity only for the exact "
            "non-tail-recursion diagnostic in remaining fixed calibration rounds"),
    }


def prepare_known_unsupported_feature_continuation(
        child: Path, out: Path, items, *,
        reviewed_manifest_sha256: str) -> dict:
    """Copy the reviewed disposition into a fresh live continuation root."""
    child, out = child.resolve(), out.resolve()
    before = file_manifest(child)
    verified = validate_known_unsupported_feature_child(
        child, items, reviewed_manifest_sha256=reviewed_manifest_sha256)
    allowed_existing = {"tool_preflight.json", "nuscr_stage"}
    if out.exists():
        unexpected = {
            path.name for path in out.iterdir()
            if path.name not in allowed_existing}
        if unexpected:
            raise FileExistsError(
                "feature-disposition continuation destination contains evidence: "
                f"{out}")
    else:
        out.mkdir(parents=True)
    for source in child.iterdir():
        if (source.is_dir()
                and (source.name in {"cache", "artifacts", "jobs"}
                     or source.name.startswith("imported_"))):
            shutil.copytree(source, out / source.name)
    for name in ("judgment_disposition.json",
                 "judgment_disposition_complete.json"):
        shutil.copy2(child / name, out / name)
    imported = out / "imported_known_unsupported_feature_disposition"
    imported.mkdir()
    for name in ("known_unsupported_feature_disposition.json",
                 "known_unsupported_feature_disposition_complete.json"):
        shutil.copy2(child / name, imported / name)
    if file_manifest(child) != before:
        raise RuntimeError(
            "copy modified immutable feature-disposition artifact")
    return verified["record"]


def _derived_formal(old_formal: dict | None, by_candidate: dict,
                    candidate_sha256: str | None) -> dict | None:
    if old_formal is None or candidate_sha256 is None:
        return old_formal
    nuscr = by_candidate.get(candidate_sha256)
    if nuscr is None:
        raise ValueError(
            f"missing raw formal evidence for candidate {candidate_sha256}")
    result = deepcopy(old_formal)
    result["nuscr"] = nuscr
    result["valid"] = (
        nuscr.get("status") == "ok"
        and result.get("refinement", {}).get("valid") is True
    )
    return result


def _derive_partial_state(incomplete: dict, by_candidate: dict) -> dict:
    derived = deepcopy(incomplete)
    derived["schema_version"] = 3
    derived["status"] = "reclassified_ready_for_authorized_continuation"
    derived["parent_stop_reason"] = derived.pop("stop_reason")
    derived["reclassification"] = {
        "version": RECLASSIFICATION_VERSION,
        "validator_id": NUSCR_VALIDATOR_ID,
        "classifier_id": ENUM_FAILURE_CLASSIFIER_ID,
        "allowed_change": (
            "the captured generic round-1 enum merge failure is now a "
            "semantic-invalid proposal, not a campaign circuit breaker"
        ),
    }

    proposal_sha = derived["proposal"]["candidate_sha256"]
    retained_sha = derived["prior_retained"]["candidate_sha256"]
    derived["proposal_formal"] = _derived_formal(
        derived["proposal_formal"], by_candidate, proposal_sha)
    derived["prior_retained_formal"] = _derived_formal(
        derived["prior_retained_formal"], by_candidate, retained_sha)

    def update_rows(rows: list[dict]) -> None:
        for row in rows:
            proposal = row.get("proposal")
            retained = row.get("retained")
            row["proposal_formal"] = _derived_formal(
                row.get("proposal_formal"), by_candidate,
                proposal.get("candidate_sha256") if proposal else None)
            row["retained_formal"] = _derived_formal(
                row.get("retained_formal"), by_candidate,
                retained.get("candidate_sha256") if retained else None)
            if row.get("condition") == "generic_revision" and row.get("round") == 1:
                row["accepted"] = False
                row["acceptance_reason"] = "rejected_formal_validity_regression"
                row["retained"] = deepcopy(derived["prior_retained"])
                row["retained_formal"] = deepcopy(derived["prior_retained_formal"])
                row["formal_circuit_breaker_mask"] = False
                row["proposal_evaluation"] = None
                row["retained_evaluation"] = None

    update_rows(derived["partial_rows"])
    for arm, rows in derived.get("trajectories", {}).items():
        for row in rows:
            row.setdefault("condition", arm)
        update_rows(rows)
        for row in rows:
            row.pop("condition", None)
    derived["stop_reason"] = None
    derived["continuation_budget"] = {
        "agenticpay_generic_revision_rounds_remaining": [2, 3],
        "generator_calls_already_complete": 9,
        "semantic_judging_calls_already_complete_for_agenticpay": 0,
        "next_action": (
            "only after separate authorization, replay cached generation/formal "
            "records, generate generic rounds 2-3, then grade AgenticPay"
        ),
    }
    return derived


def reclassify_stopped_campaign(parent: Path, out: Path, items) -> dict:
    """Create a linked, provider-free v4 classification child."""
    parent = parent.resolve()
    out = out.resolve()
    roots = [parent, Path(read_json(parent / "recovery.json")["parent"]).resolve(),
             _KNOWN_OFFLINE_RECOVERY.resolve()]
    before = {str(root): file_manifest(root) for root in roots}
    verified = validate_stopped_reclassification_parent(parent, items)
    if (verified["identity"].get("frozen_config", {}).get("judge")
            != legacy_judge_frozen_config()):
        raise ValueError("stopped child judge configuration drift")
    if out.exists():
        raise FileExistsError(
            f"reclassification destination must be new and empty: {out}")
    out.mkdir(parents=True)
    try:
        shutil.copytree(parent, out / "raw_parent")
        _copy_records_exact(
            parent / "cache" / "generation", out / "cache" / "generation")
        _copy_records_exact(
            parent / "cache" / "judging", out / "cache" / "judging")
        shutil.copytree(parent / "artifacts", out / "artifacts")
        by_candidate, changes = _write_reclassified_formal_cache(
            verified["formal"], out / "cache" / "nuscr")
        shutil.copytree(
            parent / "jobs" / "finance", out / "jobs" / "finance")

        derived_incomplete = _derive_partial_state(
            verified["incomplete"], by_candidate)
        agentic_job = out / "jobs" / "agenticpay_settlement" / "001"
        agentic_job.mkdir(parents=True)
        write_json(agentic_job / "incomplete_trial.json", derived_incomplete)
        write_json(agentic_job / "reclassification_complete.json", {
            "record": "incomplete_trial.json",
            "sha256": digest(
                (agentic_job / "incomplete_trial.json").read_bytes()),
            "status": derived_incomplete["status"],
        })

        if len(changes) != 1:
            raise ValueError(
                f"expected exactly one reviewed classification change, got {len(changes)}")
        change = changes[0]
        if (change["candidate_sha256"]
                != "3df106e2fe94984d31e88387ba8ca6bfda938f6d6c20bbcc11c2e29096618689"
                or change["old_status"] != "enum_failed"
                or change["old_failure_class"] != "tool_error"
                or change["new_status"] != "projectability_failed"
                or change["new_failure_class"] != "semantic_invalid"
                or change["matched_rule_id"]
                != PRIOR_PROJECTABILITY_FAILURE_RULE_ID
                or change["projected_role"] != "Seller"):
            raise ValueError("classification change is outside reviewed envelope")

        finance_generation = [
            row for row in verified["generation"]
            if row[1]["key"]["item"] == "finance"]
        agentic_generation = [
            row for row in verified["generation"]
            if row[1]["key"]["item"] == "agenticpay_settlement"]
        source_v3 = _records(
            Path(verified["lineage"]["source_live_parent"]["path"])
            / "cache" / "judging")
        usage_ledgers = {
            "inherited_finance_generation": _usage(finance_generation),
            "sunk_failed_v3_judge": _usage(source_v3, nested=True),
            "completed_finance_v4_judge": _usage(
                verified["judging"], nested=True),
            "prior_agenticpay_generation": _usage(agentic_generation),
            "classifier_replay": {
                "calls": 0, "input_tokens": 0, "output_tokens": 0,
                "known_usd": 0.0, "usd_unknown": False,
            },
            "future_generation": {
                "calls": 0, "input_tokens": 0, "output_tokens": 0,
                "known_usd": 0.0, "usd_unknown": False,
            },
            "future_v4_judging": {
                "calls": 0, "input_tokens": 0, "output_tokens": 0,
                "known_usd": 0.0, "usd_unknown": False,
            },
        }
        result = {
            "schema_version": 1,
            "reclassification_version": RECLASSIFICATION_VERSION,
            "label": (
                "validator-failure-classification recovery; not a method "
                "change or improvement estimate"
            ),
            "parent": str(parent),
            "lineage": verified["lineage"],
            "source_parent_file_count": len(verified["manifest"]),
            "source_parent_manifest_sha256": json_digest(verified["manifest"]),
            "classifier_id": PRIOR_ENUM_FAILURE_CLASSIFIER_ID,
            "validator_transition": {
                "from": LEGACY_NUSCR_VALIDATOR_ID,
                "to": PRIOR_NUSCR_VALIDATOR_ID,
            },
            "imported": {
                "generation_records": len(verified["generation"]),
                "raw_formal_records": len(verified["formal"]),
                "completed_v4_judgments": len(verified["judging"]),
                "artifacts": len(verified["artifacts"]),
                "partial_rows": len(verified["incomplete"]["partial_rows"]),
            },
            "classification_changes": len(changes),
            "changes": changes,
            "continuation": {
                "generic_round_1": {
                    "accepted": False,
                    "acceptance_reason": "rejected_formal_validity_regression",
                    "proposal_candidate_sha256":
                        change["candidate_sha256"],
                },
                "retained_candidate_sha256":
                    "de83c3d682256bf4ab4caffc70656f19c897d48f7f6e2a0cc413c1f3dfa29d3d",
                "remaining_agenticpay_generic_revisions": [2, 3],
                "live_calls_authorized": False,
            },
            "usage_ledgers": usage_ledgers,
            "continuation_identity": {
                "generator": verified["identity"]["generator"],
                "generation_config": _generation_config_view(
                    verified["identity"]["frozen_config"]),
                "generation_semantics": generation_semantics_identity(),
                "validator_config": {
                    "validator_id": PRIOR_NUSCR_VALIDATOR_ID,
                    "image": verified["identity"]["image"],
                    "image_identity": verified["identity"]["image_identity"],
                    "mode": verified["identity"]["validator_mode"],
                    "timeout_s": verified["identity"]["validator_timeout_s"],
                },
                "judge": verified["identity"]["judge"],
                "judge_transport":
                    verified["identity"]["frozen_config"]["judge_transport"],
                "judge_config": judge_frozen_config(items),
                "roundwise_version": verified["identity"]["roundwise_version"],
                "metric_version": verified["identity"]["metric_version"],
                "inventory_version": verified["identity"]["inventory_version"],
                "sources": verified["identity"]["sources"],
                "annotations": verified["identity"]["annotations"],
                "implementation_source_hashes": source_hashes(ROOT),
            },
            "metric_evaluator_generation_unchanged": True,
            "formal_validity_must_remain_adjacent_to_semantic_f1": True,
            "audit_caveat": (
                "Finance v4 semantic judgments are preserved unchanged; "
                "same-unit calibration inconsistency remains auditable."
            ),
        }
    except Exception:
        shutil.rmtree(out, ignore_errors=True)
        raise
    for root in roots:
        if file_manifest(root) != before[str(root)]:
            raise RuntimeError(f"reclassification modified immutable lineage: {root}")
    result["lineage_unchanged"] = True
    write_json(out / "reclassification.json", result)
    write_json(out / "reclassification_complete.json", {
        "record": "reclassification.json",
        "sha256": digest((out / "reclassification.json").read_bytes()),
        "provider_calls": 0,
        "docker_calls": 0,
    })
    return result


def validate_reclassification_child(
        child: Path, items, *,
        reviewed_manifest_sha256: str) -> dict:
    """Validate an immutable offline reclassification before any live adapter."""
    child = child.resolve()
    if (not isinstance(reviewed_manifest_sha256, str)
            or not _SHA256_PATTERN.fullmatch(reviewed_manifest_sha256)):
        raise ValueError(
            "reviewed reclassification manifest SHA-256 must be 64 lowercase hex")
    manifest_sha256 = json_digest(file_manifest(child))
    if manifest_sha256 != reviewed_manifest_sha256:
        raise ValueError(
            "reviewed reclassification manifest mismatch: "
            f"expected {reviewed_manifest_sha256}, got {manifest_sha256}")
    completion = read_json(child / "reclassification_complete.json")
    record_path = child / completion.get("record", "")
    if (completion.get("provider_calls") != 0
            or completion.get("docker_calls") != 0
            or not record_path.is_file()
            or completion.get("sha256") != digest(record_path.read_bytes())):
        raise ValueError("reclassification completion checkpoint mismatch")
    record = read_json(record_path)
    if (record.get("reclassification_version") != RECLASSIFICATION_VERSION
            or record.get("classification_changes") != 1
            or record.get("continuation", {}).get(
                "remaining_agenticpay_generic_revisions") != [2, 3]
            or record.get("continuation", {}).get("live_calls_authorized") is not False):
        raise ValueError("reclassification state is outside reviewed envelope")
    raw_parent = child / "raw_parent"
    if json_digest(file_manifest(raw_parent)) != _KNOWN_STOPPED_CHILD_MANIFEST_SHA256:
        raise ValueError("reclassification raw parent manifest mismatch")
    approved_sources = {item.item_id: item.intent for item in items}
    approved_annotations = [item.annotation for item in items]
    continuation = record.get("continuation_identity", {})
    if set(continuation) != _CONTINUATION_IDENTITY_FIELDS:
        raise ValueError("reclassification continuation identity fields drift")
    if (approved_sources != continuation.get("sources")
            or approved_annotations != continuation.get("annotations")):
        raise ValueError("reclassification source or annotation drift")

    for kind, count in (("generation", 25), ("judging", 9)):
        copied = _records(child / "cache" / kind)
        raw = _records(raw_parent / "cache" / kind)
        if len(copied) != count or len(raw) != count:
            raise ValueError(f"reclassification {kind} record count mismatch")
        if ({path.name: path.read_bytes() for path, _ in copied}
                != {path.name: path.read_bytes() for path, _ in raw}):
            raise ValueError(f"reclassification altered {kind} records")
        for path, cache_record in copied:
            _validate_complete_cache(path, cache_record)

    raw_formal = _records(raw_parent / "cache" / "nuscr")
    derived_formal = _records(child / "cache" / "nuscr")
    if len(raw_formal) != 14 or len(derived_formal) != 14:
        raise ValueError("reclassification formal record count mismatch")
    raw_by_candidate = {
        raw_record["key"]["candidate"]: (raw_path, raw_record)
        for raw_path, raw_record in raw_formal
    }
    for path, cache_record in derived_formal:
        key = _validate_complete_cache(path, cache_record)
        candidate = key.get("candidate")
        if (key.get("validator") != PRIOR_NUSCR_VALIDATOR_ID
                or candidate not in raw_by_candidate):
            raise ValueError(f"derived formal identity mismatch: {path.name}")
        raw_path, raw_record = raw_by_candidate[candidate]
        provenance = cache_record.get("derived_from", {})
        classification = cache_record.get("value", {}).get(
            "classification_provenance", {})
        if (provenance.get("record_sha256") != digest(raw_path.read_bytes())
                or classification.get("raw_record_sha256")
                != digest(raw_path.read_bytes())
                or classification.get("source_validator_id")
                != LEGACY_NUSCR_VALIDATOR_ID
                or classification.get("derived_validator_id")
                != PRIOR_NUSCR_VALIDATOR_ID):
            raise ValueError(f"derived formal provenance mismatch: {path.name}")
    return {
        "record": record,
        "completion": completion,
        "manifest_sha256": manifest_sha256,
    }


def assert_reclassification_continuation_compatible(
        child: Path, items, *, generator_id: str, frozen_config: dict,
        validator_config: dict, judge_id: str, judge_transport: dict,
        judge_config: dict, reviewed_manifest_sha256: str,
        generation_semantics: dict | None = None,
        current_source_hashes: dict[str, str] | None = None) -> dict:
    """Fail closed on every frozen live setting before adapter construction."""
    verified = validate_reclassification_child(
        child, items,
        reviewed_manifest_sha256=reviewed_manifest_sha256)
    expected = verified["record"]["continuation_identity"]
    semantics = (
        generation_semantics
        if generation_semantics is not None else generation_semantics_identity())
    actual_generation = _generation_config_view(frozen_config)
    actual_sources = (
        current_source_hashes
        if current_source_hashes is not None else source_hashes(ROOT))
    drift = {}
    comparisons = {
        "generator": (expected["generator"], generator_id),
        "generation_config": (
            expected["generation_config"], actual_generation),
        "generation_semantics": (
            expected["generation_semantics"], semantics),
        "validator_config": (
            expected["validator_config"], validator_config),
        "judge": (expected["judge"], judge_id),
        "judge_transport": (
            expected["judge_transport"], judge_transport),
        "judge_config": (
            expected["judge_config"], judge_config),
        "roundwise_version": (
            expected["roundwise_version"], ROUNDWISE_VERSION),
        "metric_version": (
            expected["metric_version"], METRIC_VERSION),
        "inventory_version": (
            expected["inventory_version"], INVENTORY_VERSION),
        "implementation_source_hashes": (
            expected["implementation_source_hashes"], actual_sources),
    }
    for name, (wanted, actual) in comparisons.items():
        if wanted != actual:
            drift[name] = {
                "expected_sha256": json_digest(wanted),
                "actual_sha256": json_digest(actual),
            }
    if drift:
        raise ValueError(
            "reclassification continuation regime drift: "
            + ", ".join(sorted(drift)))
    return {
        "compatible": True,
        "compatibility_version": "linked-formal-reclassification-v1",
        "reclassification_manifest_sha256": verified["manifest_sha256"],
        "generation_semantics": semantics,
        "validator_config": validator_config,
        "allowed_difference": (
            f"{LEGACY_NUSCR_VALIDATOR_ID} enum merge classification replaced "
            f"by {PRIOR_NUSCR_VALIDATOR_ID}/"
            f"{PRIOR_ENUM_FAILURE_CLASSIFIER_ID}; generation, "
            "judge, metric, sources, annotations and retention are unchanged"
        ),
    }


def prepare_reclassification_continuation(
        child: Path, out: Path, items, *,
        reviewed_manifest_sha256: str) -> dict:
    """Import only verified recovery state into a distinct live output root."""
    verified = validate_reclassification_child(
        child, items,
        reviewed_manifest_sha256=reviewed_manifest_sha256)
    allowed_existing = {"tool_preflight.json", "nuscr_stage"}
    if out.exists():
        unexpected = {
            path.name for path in out.iterdir()
            if path.name not in allowed_existing
        }
        if unexpected:
            raise FileExistsError(
                f"continuation destination contains campaign evidence: {out}")
    else:
        out.mkdir(parents=True)
    for relative in (
            "cache/generation", "cache/judging", "cache/nuscr", "artifacts",
            "jobs/finance", "jobs/agenticpay_settlement"):
        shutil.copytree(child / relative, out / relative)
    lineage = out / "imported_reclassification"
    lineage.mkdir()
    shutil.copy2(
        child / "reclassification.json", lineage / "reclassification.json")
    shutil.copy2(
        child / "reclassification_complete.json",
        lineage / "reclassification_complete.json")
    copied_from_manifest_sha256 = json_digest(file_manifest(child))
    if copied_from_manifest_sha256 != reviewed_manifest_sha256:
        raise ValueError(
            "reviewed reclassification manifest changed during continuation copy")
    return {
        "source": str(child.resolve()),
        "source_manifest_sha256": copied_from_manifest_sha256,
        "remaining_agenticpay_generic_revisions": [2, 3],
    }


def validate_parent(parent: Path, item, revisions: int = 3) -> dict:
    """Fail closed on generation identity or evidence drift before importing."""
    campaign = read_json(parent / "campaign.json")
    identity = campaign.get("identity")
    if not isinstance(identity, dict):
        raise ValueError("parent campaign identity missing")
    if campaign.get("identity_sha256") != json_digest(identity):
        raise ValueError("parent campaign identity hash mismatch")
    expected_identity = {
        "roundwise_version": ROUNDWISE_VERSION,
        "metric_version": METRIC_VERSION,
        "inventory_version": INVENTORY_VERSION,
        "cases": list(DEFAULT_CASES),
        "trials": 1,
        "revisions": revisions,
        "conditions": list(CONDITIONS),
    }
    for key, expected in expected_identity.items():
        if identity.get(key) != expected:
            raise ValueError(f"parent generation identity drift: {key}")
    if identity.get("generator") != _GENERATOR_ID:
        raise ValueError("parent generator identity drift")
    if identity.get("sources", {}).get(item.item_id) != item.intent:
        raise ValueError("parent source drift")
    annotation_by_id = {
        row.get("item_id"): row for row in identity.get("annotations", [])}
    if annotation_by_id.get(item.item_id) != item.annotation:
        raise ValueError("parent annotation drift")
    frozen = identity.get("frozen_config", {})
    if (frozen.get("method") != "source_grounded"
            or frozen.get("method_version")
            != METHOD_VERSIONS["source_grounded"]
            or frozen.get("generation_prompt_identity")
            != generation_prompt_identity()):
        raise ValueError("parent generation prompt/contract drift")

    generation = _records(parent / "cache" / "generation")
    if len(generation) != 16:
        raise ValueError("parent must contain exactly 16 generation records")
    observed = set()
    for path, record in generation:
        key = record.get("key")
        if (record.get("status") != "complete" or not isinstance(key, dict)
                or path.stem != json_digest(key)
                or set(key) != {
                    "regime", "item", "trial", "arm", "round", "stage", "request"}
                or key["regime"] != ROUNDWISE_VERSION
                or key["item"] != item.item_id or key["trial"] != 1):
            raise ValueError(f"invalid generation cache identity: {path.name}")
        request = key["request"]
        if (set(request) != set(asdict(Request("", "", 0)))
                or request["intent"] != item.intent
                or request["stage"] != key["stage"]
                or request["round"] != key["round"]):
            raise ValueError(f"generation request drift: {path.name}")
        Response(**record["value"])
        observed.add((key["arm"], key["round"], key["stage"]))
    if observed != _EXPECTED_STAGES:
        raise ValueError("generation stage/ordinal envelope drift")

    nuscr = _records(parent / "cache" / "nuscr")
    artifacts = sorted((parent / "artifacts").glob("*.txt"))
    if len(nuscr) != 10 or len(artifacts) != 10:
        raise ValueError("expected exactly 10 formal records and 10 artifacts")
    artifact_hashes = set()
    for artifact in artifacts:
        sha = digest(artifact.read_text(encoding="utf-8").encode())
        if artifact.stem != sha:
            raise ValueError(f"artifact content hash mismatch: {artifact.name}")
        artifact_hashes.add(sha)
    for path, record in nuscr:
        key = record.get("key")
        value = record.get("value", {})
        if (record.get("status") != "complete" or path.stem != json_digest(key)
                or key.get("regime") != ROUNDWISE_VERSION
                or key.get("candidate") not in artifact_hashes
                or key.get("validator") != LEGACY_NUSCR_VALIDATOR_ID
                or value.get("candidate_sha256") != key.get("candidate")):
            raise ValueError(f"formal cache identity mismatch: {path.name}")
        translated = Path(value.get("translated_nuscr", ""))
        if (not translated.is_file()
                or digest(translated.read_text(encoding="utf-8").encode())
                != value.get("translated_nuscr_sha256")
                or not isinstance(value.get("translation", {}).get("line_map"), list)
                or not isinstance(value.get("check"), dict)):
            raise ValueError(f"formal translation evidence mismatch: {path.name}")
    judging = _records(parent / "cache" / "judging")
    if len(judging) != 1:
        raise ValueError("expected exactly one historical failed v3 judgment")
    judge_path, judge_record = judging[0]
    judge_value = judge_record.get("value", {})
    if (judge_record.get("status") != "complete"
            or judge_path.stem != json_digest(judge_record.get("key"))
            or judge_value.get("evaluator_version")
            != "blind-syntax-inventory-judge-v3"
            or not judge_value.get("error")):
        raise ValueError("historical v3 judgment identity mismatch")
    return {
        "generation": generation, "nuscr": nuscr, "artifacts": artifacts,
        "judging": judging, "identity": identity,
    }


class _OfflineValidator:
    def __init__(self, identity: dict):
        self.image = identity["image"]
        self.mode = identity["validator_mode"]
        self.timeout_s = identity["validator_timeout_s"]
        self._identity = identity["image_identity"]

    def availability(self):
        return self._identity

    def __call__(self, _candidate):
        raise AssertionError("recovery attempted Docker validation")


def recover_generation(parent: Path, out: Path, item, revisions: int = 3) -> dict:
    """Create a new deterministic recovery artifact from one immutable parent."""
    parent = parent.resolve()
    out = out.resolve()
    before = file_manifest(parent)
    verified = validate_parent(parent, item, revisions)
    allowed_existing = {"tool_preflight.json", "nuscr_stage"}
    if out.exists():
        unexpected = {
            path.name for path in out.iterdir()
            if path.name not in allowed_existing
        }
        if unexpected:
            raise FileExistsError(
                f"recovery destination contains campaign evidence: {out}")
    else:
        out.mkdir(parents=True)

    for relative in ("cache/generation", "artifacts"):
        source = parent / relative
        if source.exists():
            shutil.copytree(source, out / relative)
    _copy_records_exact(
        parent / "cache" / "nuscr", out / "raw_parent" / "cache" / "nuscr")
    _write_reclassified_formal_cache(
        verified["nuscr"], out / "cache" / "nuscr")
    if (parent / "nuscr_stage").exists():
        shutil.copytree(
            parent / "nuscr_stage", out / "recovered_parent_nuscr_stage")
    memo = DiskMemo(out / "cache")

    def no_generator(_request):
        raise AssertionError("recovery attempted a generator call")

    # This legacy recovery reconstructs a reviewed v3->v4 artifact. Keep its
    # cache lookup pinned to v4 rather than silently treating the evidence as
    # produced by the current v5 classifier.
    from experiments.intent_loop.benchmark import roundwise as roundwise_module
    active_validator_id = roundwise_module.NUSCR_VALIDATOR_ID
    roundwise_module.NUSCR_VALIDATOR_ID = PRIOR_NUSCR_VALIDATOR_ID
    try:
        generation = _generate_trial(
            item, 1, revisions, out, memo, no_generator,
            _OfflineValidator(verified["identity"]))
    finally:
        roundwise_module.NUSCR_VALIDATOR_ID = active_validator_id
    job = out / "jobs" / item.item_id / "001"
    record_path = job / "generation.json"
    write_json(record_path, generation)
    write_json(job / "generation_complete.json", {
        "record": record_path.name,
        "sha256": digest(record_path.read_bytes()),
    })
    inventory_status = []
    for artifact in generation["candidates"]:
        candidate = (out / artifact["artifact"]).read_text(encoding="utf-8")
        try:
            inventory = extract_commitments(candidate)
            inventory_status.append({
                "candidate_sha256": artifact["candidate_sha256"],
                "status": "valid",
                "inventory_sha256": json_digest(inventory),
            })
        except InventoryError as exc:
            inventory_status.append({
                "candidate_sha256": artifact["candidate_sha256"],
                "status": "unknown",
                "reason": f"{type(exc).__name__}: {exc}",
            })
    inherited_generation = _usage(verified["generation"])
    failed_v3 = _usage(verified["judging"], nested=True)
    recovery = {
        "schema_version": 1,
        "recovery_version": RECOVERY_VERSION,
        "label": "evaluator-version recovery; not an improvement estimate",
        "parent": str(parent),
        "parent_manifest_sha256": json_digest(before),
        "parent_file_count": len(before),
        "imported": {
            "generation_records": len(verified["generation"]),
            "formal_records": len(verified["nuscr"]),
            "artifacts": len(verified["artifacts"]),
        },
        "generation_checkpoint": str(record_path.relative_to(out)),
        "reconstructed_rows": len(generation["rows"]),
        "unique_candidates": generation["unique_candidates"],
        "inventory_status": inventory_status,
        "inventory_valid_candidates": sum(
            row["status"] == "valid" for row in inventory_status),
        "inventory_unknown_candidates": sum(
            row["status"] == "unknown" for row in inventory_status),
        "usage_ledgers": {
            "inherited_generation": inherited_generation,
            "historical_failed_v3_judge": failed_v3,
            "deterministic_recovery": {
                "calls": 0, "input_tokens": 0, "output_tokens": 0,
                "known_usd": 0.0, "usd_unknown": False,
            },
            "future_v4_judge": {
                "calls": 0, "input_tokens": 0, "output_tokens": 0,
                "known_usd": 0.0, "usd_unknown": False,
            },
        },
        "parent_unchanged": file_manifest(parent) == before,
    }
    if not recovery["parent_unchanged"]:
        raise RuntimeError("recovery modified immutable parent")
    write_json(out / "recovery.json", recovery)
    return recovery


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Offline roundwise evaluator, formal reclassification, or exact "
            "completed-judgment/known-unsupported policy recovery"))
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--recover-from", type=Path)
    source.add_argument(
        "--reclassify-from", type=Path,
        help="Reclassify the reviewed stopped live child without model/Docker calls")
    source.add_argument(
        "--dispose-judgment-from", type=Path,
        help=(
            "Preserve one explicitly reviewed completed schema error as unknown; "
            "never calls a model or Docker"))
    source.add_argument(
        "--allow-known-unsupported-from", type=Path,
        help=(
            "Allow only the reviewed completed SDLC non-tail-recursion result "
            "to use the existing repair budget; never calls a model or Docker"))
    source.add_argument(
        "--reclassify-projectability-from", type=Path,
        help=(
            "Reclassify only the exact reviewed wrapped-role projectability "
            "diagnostic; never calls a model or Docker"))
    source.add_argument(
        "--allow-known-unsupported-feature-from", type=Path,
        help=(
            "Apply the calibration-only exact non-tail-recursion feature "
            "disposition; never calls a model or Docker"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--annotations", type=Path, default=DEFAULT_ANNOTATIONS)
    parser.add_argument("--reviewed-parent-manifest-sha256")
    parser.add_argument("--reviewed-failed-cache-sha256")
    parser.add_argument("--recovery-only", action="store_true", required=True)
    args = parser.parse_args(argv)
    loaded = tuple(load_dataset(args.annotations, ROOT))
    items = {item.item_id: item for item in loaded}
    if args.allow_known_unsupported_feature_from is not None:
        if args.reviewed_failed_cache_sha256 is not None:
            raise ValueError(
                "--reviewed-failed-cache-sha256 is only for judgment disposition")
        approved = tuple(items[item_id] for item_id in DEFAULT_CASES)
        result = apply_known_unsupported_feature_disposition(
            args.allow_known_unsupported_feature_from, args.out, approved,
            reviewed_parent_manifest_sha256=(
                args.reviewed_parent_manifest_sha256))
    elif args.reclassify_projectability_from is not None:
        if args.reviewed_failed_cache_sha256 is not None:
            raise ValueError(
                "--reviewed-failed-cache-sha256 is only for judgment disposition")
        approved = tuple(items[item_id] for item_id in DEFAULT_CASES)
        result = reclassify_projectability_whitespace_stop(
            args.reclassify_projectability_from, args.out, approved,
            reviewed_parent_manifest_sha256=(
                args.reviewed_parent_manifest_sha256))
    elif args.allow_known_unsupported_from is not None:
        if args.reviewed_failed_cache_sha256 is not None:
            raise ValueError(
                "--reviewed-failed-cache-sha256 is only for judgment disposition")
        approved = tuple(items[item_id] for item_id in DEFAULT_CASES)
        result = allow_known_unsupported_repair(
            args.allow_known_unsupported_from, args.out, approved,
            reviewed_parent_manifest_sha256=(
                args.reviewed_parent_manifest_sha256))
    elif args.dispose_judgment_from is not None:
        approved = tuple(items[item_id] for item_id in DEFAULT_CASES)
        result = dispose_stopped_judgment(
            args.dispose_judgment_from, args.out, approved,
            reviewed_parent_manifest_sha256=(
                args.reviewed_parent_manifest_sha256),
            reviewed_failed_cache_sha256=args.reviewed_failed_cache_sha256)
    elif args.reclassify_from is not None:
        if (args.reviewed_parent_manifest_sha256 is not None
                or args.reviewed_failed_cache_sha256 is not None):
            raise ValueError(
                "judgment disposition digests require --dispose-judgment-from")
        approved = tuple(items[item_id] for item_id in DEFAULT_CASES)
        result = reclassify_stopped_campaign(
            args.reclassify_from, args.out, approved)
    else:
        if (args.reviewed_parent_manifest_sha256 is not None
                or args.reviewed_failed_cache_sha256 is not None):
            raise ValueError(
                "judgment disposition digests require --dispose-judgment-from")
        result = recover_generation(
            args.recover_from, args.out, items[DEFAULT_CASES[0]])
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
