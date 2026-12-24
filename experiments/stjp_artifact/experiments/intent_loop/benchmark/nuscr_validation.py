"""Real Docker nuScr (coinductive fork) validation.

An honest validation record for the roundwise faithfulness benchmark, where
it is the formal validity signal used during repair. The legacy runner can
also attach it as an optional post-final audit record. It NEVER falls back to
Scribble when nuScr is unavailable: unavailable Docker, timeout, unsupported
syntax, translation failure, or tool failure remains explicit.

Reuses the existing tested primitives rather than reimplementing them:
  - stjp_core.compiler.nuscr_syntax.scr_to_nuscr_with_source_map
    (.scr -> .nuscr translation plus exact line provenance)
  - experiments.seam_bench.t0.drafter.split_guard_sidecar (candidate text ->
    protocol text + optional refinement sidecar)

and drives ``docker run ... nuscr-coind:latest ...`` directly, with an
explicit per-invocation timeout (which
``stjp_core.compiler.nuscr_compiler.NuscrCompiler`` does not provide),
rather than reimplementing nuscr's CLI surface a second time.

Staging is intentionally NOT under the vendored ``nuscr-coinduction/``
tree (a checkout, never to be written into by this benchmark); every
translated ``.nuscr`` file this module produces is written under a
caller-supplied ``stage_root`` that lives inside the benchmark's own
output directory.
"""
from __future__ import annotations

import hashlib
from copy import deepcopy
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from stjp_core.compiler.nuscr_syntax import scr_to_nuscr_with_source_map

try:
    from experiments.seam_bench.t0.drafter import split_guard_sidecar
except Exception:  # pragma: no cover - seam_bench is always importable in this repo
    def split_guard_sidecar(draft_text: str):
        return draft_text, None


LEGACY_NUSCR_VALIDATOR_ID = "docker-nuscr-coind-coinductive-full-v3"
PRIOR_NUSCR_VALIDATOR_ID = "docker-nuscr-coind-coinductive-full-v4"
NUSCR_VALIDATOR_ID = "docker-nuscr-coind-coinductive-full-v5"
PRIOR_ENUM_FAILURE_CLASSIFIER_ID = "nuscr-enum-failure-classifier-v1"
PRIOR_PROJECTABILITY_FAILURE_RULE_ID = "user-error-unable-to-merge-role-v1"
ENUM_FAILURE_CLASSIFIER_ID = "nuscr-enum-failure-classifier-v2"
PROJECTABILITY_FAILURE_RULE_ID = "user-error-unable-to-merge-role-v2"
DEFAULT_IMAGE = "nuscr-coind:latest"
DEFAULT_MODE = "coinductive-full"
DEFAULT_TIMEOUT_S = 60.0

_ENUM_RE = re.compile(r"^\s*([A-Za-z_]\w*)\s*@\s*([A-Za-z_]\w*)\s*$")
_DECLARED_PROTOCOL_RE = re.compile(
    r"\bglobal\s+protocol\s+([A-Za-z_]\w*)\s*\(([^)]*)\)",
    re.IGNORECASE | re.DOTALL,
)
_UNSUPPORTED_RE = re.compile(
    r"//\s*@use\b|"
    r"^\s*import\b|"
    r"\b(?:aux|local)\s+protocol\b|"
    r"\b(?:do|interruptible|parallel|par|unordered)\b|"
    r"\bglobal\s+protocol\b.*\binstantiates\b",
    re.IGNORECASE | re.DOTALL | re.MULTILINE,
)
_NUSCR_UNSUPPORTED_OUTPUT_RE = re.compile(
    r"\bnot implemented\b|\bnon[- ]tail[- ]recursive\b|\bunsupported\b",
    re.IGNORECASE,
)
_NUSCR_USER_ERROR_RE = re.compile(r"\buser error\b", re.IGNORECASE)
_PROJECTABILITY_FAILURE_RE = re.compile(
    r"\A\s*(?:nuscr:\s*)?User error:\s*Unable to merge:\s*"
    r".+?\s+when projecting on\s+role\s+([A-Za-z_][A-Za-z0-9_]*)\s*\Z",
    re.DOTALL,
)
_PRIOR_PROJECTABILITY_FAILURE_RE = re.compile(
    r"\A\s*(?:nuscr:\s*)?User error:\s*Unable to merge:\s*"
    r".+?\s+when projecting on role\s+([A-Za-z_][A-Za-z0-9_]*)\s*\Z",
    re.DOTALL,
)
_LOCATION_RE = re.compile(
    r"\bat\s+(\d+):(\d+)(?:\s*(?:\r?\n)?\s*to\s+(\d+):(\d+))?",
    re.IGNORECASE,
)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _projectability_failure_role(
        stderr: str, declared_roles: list[dict]) -> str | None:
    match = _PROJECTABILITY_FAILURE_RE.fullmatch(stderr)
    if not match:
        return None
    role = match.group(1)
    return role if role in {item["role"] for item in declared_roles} else None


def classify_enum_failure(*, check: dict, well_formed: bool | None,
                          balanced: bool | None, enum: dict,
                          declared_roles: list[dict]) -> dict:
    """Classify a completed enum failure without widening semantic invalidity."""
    if enum.get("docker_missing"):
        return {"status": "docker_unavailable", "failure_class": "infrastructure"}
    if enum.get("timed_out"):
        return {"status": "timeout", "failure_class": "infrastructure"}
    output = f"{enum.get('stdout', '')}\n{enum.get('stderr', '')}"
    if _NUSCR_UNSUPPORTED_OUTPUT_RE.search(output):
        return {"status": "enum_failed", "failure_class": "unsupported"}
    projected_role = _projectability_failure_role(
        enum.get("stderr", ""), declared_roles)
    if (
        check.get("returncode") == 0
        and well_formed is True
        and balanced is True
        and enum.get("returncode") not in (None, 0)
        and not enum.get("stdout", "")
        and projected_role is not None
    ):
        return {
            "status": "projectability_failed",
            "failure_class": "semantic_invalid",
            "projected_role": projected_role,
            "enum_failure_classifier_id": ENUM_FAILURE_CLASSIFIER_ID,
            "enum_failure_rule_id": PROJECTABILITY_FAILURE_RULE_ID,
        }
    return {"status": "enum_failed", "failure_class": "tool_error"}


def reclassify_captured_nuscr_record(
        raw: dict, *, raw_record_sha256: str) -> dict:
    """Derive a v4 decision from immutable v3 evidence without invoking nuScr."""
    if raw.get("validator_id") != LEGACY_NUSCR_VALIDATOR_ID:
        raise ValueError("captured formal record is not validator v3")
    derived = deepcopy(raw)
    old_status = raw.get("status")
    old_failure_class = raw.get("failure_class")
    if "enum" in raw and raw["enum"].get("returncode") != 0:
        enum = raw["enum"]
        output = f"{enum.get('stdout', '')}\n{enum.get('stderr', '')}"
        match = _PRIOR_PROJECTABILITY_FAILURE_RE.fullmatch(
            enum.get("stderr", ""))
        role = match.group(1) if match else None
        if enum.get("docker_missing"):
            decision = {
                "status": "docker_unavailable",
                "failure_class": "infrastructure"}
        elif enum.get("timed_out"):
            decision = {"status": "timeout", "failure_class": "infrastructure"}
        elif _NUSCR_UNSUPPORTED_OUTPUT_RE.search(output):
            decision = {"status": "enum_failed", "failure_class": "unsupported"}
        elif (
            raw.get("check", {}).get("returncode") == 0
            and raw.get("well_formed") is True
            and raw.get("balanced") is True
            and enum.get("returncode") not in (None, 0)
            and not enum.get("stdout", "")
            and role in {entry["role"] for entry in raw.get("declared_roles", [])}
        ):
            decision = {
                "status": "projectability_failed",
                "failure_class": "semantic_invalid",
                "projected_role": role,
                "enum_failure_classifier_id": PRIOR_ENUM_FAILURE_CLASSIFIER_ID,
                "enum_failure_rule_id": PRIOR_PROJECTABILITY_FAILURE_RULE_ID,
            }
        else:
            decision = {"status": "enum_failed", "failure_class": "tool_error"}
        derived.update(decision)
    derived["validator_id"] = PRIOR_NUSCR_VALIDATOR_ID
    derived["classification_provenance"] = {
        "kind": "deterministic_reclassification_of_immutable_raw_record",
        "source_validator_id": LEGACY_NUSCR_VALIDATOR_ID,
        "derived_validator_id": PRIOR_NUSCR_VALIDATOR_ID,
        "classifier_id": PRIOR_ENUM_FAILURE_CLASSIFIER_ID,
        "raw_record_sha256": raw_record_sha256,
        "old_status": old_status,
        "old_failure_class": old_failure_class,
        "new_status": derived.get("status"),
        "new_failure_class": derived.get("failure_class"),
        "matched_rule_id": derived.get("enum_failure_rule_id"),
        "allowed_difference": (
            "classification metadata only; raw command/stdout/stderr/return "
            "code/timing remain in the immutable linked record"
        ),
    }
    return derived


def reclassify_prior_captured_nuscr_record(
        raw: dict, *, raw_record_sha256: str) -> dict:
    """Derive a v5 decision from immutable v4 evidence without invoking nuScr."""
    if raw.get("validator_id") != PRIOR_NUSCR_VALIDATOR_ID:
        raise ValueError("captured formal record is not validator v4")
    derived = deepcopy(raw)
    old_status = raw.get("status")
    old_failure_class = raw.get("failure_class")
    if "enum" in raw and raw["enum"].get("returncode") != 0:
        derived.update(classify_enum_failure(
            check=raw.get("check", {}),
            well_formed=raw.get("well_formed"),
            balanced=raw.get("balanced"),
            enum=raw["enum"],
            declared_roles=raw.get("declared_roles", []),
        ))
    derived["validator_id"] = NUSCR_VALIDATOR_ID
    derived["classification_provenance"] = {
        "kind": "deterministic_reclassification_of_immutable_raw_record",
        "source_validator_id": PRIOR_NUSCR_VALIDATOR_ID,
        "derived_validator_id": NUSCR_VALIDATOR_ID,
        "classifier_id": ENUM_FAILURE_CLASSIFIER_ID,
        "raw_record_sha256": raw_record_sha256,
        "old_status": old_status,
        "old_failure_class": old_failure_class,
        "new_status": derived.get("status"),
        "new_failure_class": derived.get("failure_class"),
        "matched_rule_id": derived.get("enum_failure_rule_id"),
        "allowed_difference": (
            "classification metadata only; raw command/stdout/stderr/return "
            "code/timing remain in the immutable linked record"
        ),
    }
    return derived


def docker_image_id(image: str, timeout: float = 10.0) -> dict:
    """Best-effort, explicit Docker/image availability probe.

    Never raises: always returns a JSON-serializable dict with
    ``available`` and either ``image_id`` or ``error``.
    """
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", image],
            capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return {"available": False, "error": "docker executable not found on PATH"}
    except subprocess.TimeoutExpired:
        return {"available": False,
                "error": f"docker image inspect timed out after {timeout}s"}
    if proc.returncode != 0:
        return {"available": False,
                "error": (proc.stderr or proc.stdout or "").strip()[:2000]}
    return {"available": True, "image_id": proc.stdout.strip()}


def _run_docker(image: str, stage_root: Path, args: list[str], timeout: float) -> dict:
    cmd = ["docker", "run", "--rm", "-v", f"{stage_root}:/work", image, *args]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return {"command": cmd, "returncode": proc.returncode,
                "stdout": proc.stdout, "stderr": proc.stderr, "timed_out": False}
    except subprocess.TimeoutExpired as exc:
        return {"command": cmd, "returncode": None,
                "stdout": (exc.stdout or b"").decode("utf-8", "replace")
                if isinstance(exc.stdout, (bytes, bytearray)) else (exc.stdout or ""),
                "stderr": (exc.stderr or b"").decode("utf-8", "replace")
                if isinstance(exc.stderr, (bytes, bytearray)) else (exc.stderr or ""),
                "timed_out": True, "timeout_s": timeout}
    except FileNotFoundError:
        return {"command": cmd, "returncode": None, "stdout": "",
                "stderr": "docker executable not found on PATH",
                "timed_out": False, "docker_missing": True}


def parse_check_output(stdout: str) -> dict:
    """Parse nuscr's ``check`` stdout.

    Well-formedness and balance are two INDEPENDENT flags in nuscr's
    output; well-formed does not imply the balanced line is present, and
    a missing line is treated as unknown (``None``), never as success.
    """
    def _flag(pattern: str):
        m = re.search(pattern, stdout, re.IGNORECASE)
        if not m:
            return None
        return m.group(1).strip().lower() == "yes"

    return {
        "well_formed": _flag(r"well[- ]formed\s*:\s*(\w+)"),
        "balanced": _flag(r"balanced\s*:\s*(\w+)"),
    }


def parse_enum_output(stdout: str) -> list[dict]:
    """Parse ``nuscr --enum`` stdout into a list of ``{role, protocol}``."""
    pairs = []
    for line in stdout.splitlines():
        m = _ENUM_RE.match(line.strip())
        if m:
            pairs.append({"role": m.group(1), "protocol": m.group(2)})
    return pairs


def parse_declared_roles(protocol: str) -> list[dict]:
    """Return every role/protocol pair declared by source headers."""
    pairs = []
    for match in _DECLARED_PROTOCOL_RE.finditer(protocol):
        protocol_name = match.group(1)
        roles = re.findall(
            r"\brole\s+([A-Za-z_]\w*)\b", match.group(2), re.IGNORECASE)
        pairs.extend({"role": role, "protocol": protocol_name} for role in roles)
    return pairs


def source_addressable_diagnostics(
        stdout: str, stderr: str, source_map: list[dict]) -> dict:
    """Package raw nuScr output with exact translated-to-source locations."""
    line_index = {row["translated_line"]: row for row in source_map}
    locations = []
    for match in _LOCATION_RE.finditer(f"{stdout}\n{stderr}"):
        translated_start = int(match.group(1))
        translated_end = int(match.group(3) or translated_start)
        start = line_index.get(translated_start)
        end = line_index.get(translated_end)
        if start is not None and end is not None:
            mapped_rows = [
                row for row in source_map
                if translated_start <= row["translated_line"] <= translated_end
            ]
            columns_exact = all(
                row["source_text"] == row["translated_text"] for row in mapped_rows)
            confidence = (
                "exact_line_and_columns" if columns_exact
                else "exact_line_column_ambiguous")
            ambiguity = (
                None if columns_exact else
                "payload-sort replacement changed text on the located line; "
                "line is exact but translated columns are not projected")
            source = {
                "line_start": start["source_line"],
                "column_start": int(match.group(2)) if columns_exact else None,
                "line_end": end["source_line"],
                "column_end": (
                    int(match.group(4) or match.group(2))
                    if columns_exact else None),
                "excerpt": start["source_text"] if start is end else [
                    row["source_text"] for row in mapped_rows
                ],
            }
            translated_excerpt = (
                start["translated_text"] if start is end else [
                    row["translated_text"] for row in mapped_rows
                ]
            )
        else:
            confidence = "unmapped"
            ambiguity = "nuScr location is outside translated source line map"
            source = None
            translated_excerpt = None
        locations.append({
            "translated": {
                "line_start": translated_start,
                "column_start": int(match.group(2)),
                "line_end": translated_end,
                "column_end": int(match.group(4) or match.group(2)),
                "excerpt": translated_excerpt,
            },
            "source": source,
            "confidence": confidence,
            "ambiguity": ambiguity,
        })

    output = f"{stdout}\n{stderr}"
    if re.search(r"\bexpecting role\b.*\bbut got\b", output, re.IGNORECASE):
        error_class = "role_progression_mismatch"
        explanation = (
            "nuScr rejected participant-local role progression. Follow the "
            "reported expected and observed roles within the supported core; "
            "this diagnostic does not decide task faithfulness."
        )
    elif _NUSCR_UNSUPPORTED_OUTPUT_RE.search(output):
        error_class = "unsupported_nuscr_feature"
        explanation = (
            "nuScr reported a construct outside its implemented fragment. "
            "Do not disguise it as semantic invalidity or erase a source requirement."
        )
    elif re.search(r"\b(?:duplicate|distinct label)\b", output, re.IGNORECASE):
        error_class = "choice_label_error"
        explanation = (
            "nuScr requires distinct first labels for alternatives from one "
            "selector output state."
        )
    else:
        error_class = "nuscr_check_error"
        explanation = (
            "nuScr rejected the candidate. Repair only the reported formal "
            "condition within the shared supported syntax contract."
        )
    return {
        "raw_stdout": stdout,
        "raw_stderr": stderr,
        "compiler_error_class": error_class,
        "case_neutral_rule_explanation": explanation,
        "locations": locations,
        "source_mapping_note": (
            "Line provenance is exact for this adapter because it removes whole "
            "preamble lines and performs only same-line payload-sort replacements."
        ),
    }


@dataclass
class NuscrDockerValidator:
    """Callable ``candidate -> record`` real-Docker nuScr validator.

    One instance amortizes the (cached) Docker/image availability probe
    across every candidate it validates in a run; every other Docker
    invocation is per-candidate and fully recorded (command, return
    code, stdout, stderr, timeout).
    """

    stage_root: Path
    image: str = DEFAULT_IMAGE
    mode: str = DEFAULT_MODE
    timeout_s: float = DEFAULT_TIMEOUT_S
    _availability: dict | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self.stage_root = Path(self.stage_root)
        self.stage_root.mkdir(parents=True, exist_ok=True)

    def availability(self) -> dict:
        if self._availability is None:
            self._availability = docker_image_id(self.image)
        return self._availability

    def __call__(self, candidate: str) -> dict:
        """Validate one candidate protocol's text.

        Never raises for expected failure modes (Docker unavailable,
        timeout, translation failure, malformed/unbalanced protocol,
        projection failure); returns a fully JSON-serializable record
        with an explicit ``status`` in every case. Only a genuine
        programmer error (not any of the above) propagates.
        """
        record: dict = {
            "validator_id": NUSCR_VALIDATOR_ID, "image": self.image, "mode": self.mode,
            "candidate_sha256": _sha256(candidate),
        }
        avail = self.availability()
        record["docker"] = avail
        if not avail.get("available"):
            record["status"] = "docker_unavailable"
            record["failure_class"] = "infrastructure"
            return record
        resolved_image = avail.get("image_id") or self.image
        record["resolved_image"] = resolved_image

        protocol_text, refn_text = split_guard_sidecar(candidate)
        declared_roles = parse_declared_roles(protocol_text)
        record["declared_roles"] = declared_roles
        unsupported = _UNSUPPORTED_RE.search(protocol_text)
        if unsupported:
            record.update(
                status="unsupported_feature",
                failure_class="unsupported",
                unsupported_syntax=unsupported.group(0)[:200],
            )
            return record
        record["refinement_sidecar_present"] = refn_text is not None
        record["refinement_sidecar_note"] = (
            "nuScr does not evaluate refinement predicates; sidecar presence "
            "is recorded here for audit only. Refinement predicates are "
            "checked separately by the Scribble-based refinement validator "
            "used for repair feedback and the post-generation final "
            "validation, never by this record.")
        try:
            nuscr_text, source_map = scr_to_nuscr_with_source_map(protocol_text)
        except Exception as exc:  # translation is a pure regex transform;
            record["status"] = "translation_error"            # still guarded.
            record["failure_class"] = "unsupported"
            record["translation_error"] = str(exc)
            return record
        record["translated_nuscr_sha256"] = _sha256(nuscr_text)
        stem = record["candidate_sha256"][:16]
        source = self.stage_root / f"{stem}.scr"
        source.write_text(protocol_text, encoding="utf-8")
        record["source_scr"] = str(source)
        if refn_text is not None:
            sidecar = self.stage_root / f"{stem}.refn"
            sidecar.write_text(refn_text, encoding="utf-8")
            record["refinement_sidecar"] = str(sidecar)
        staged = self.stage_root / f"{stem}.nuscr"
        staged.write_text(nuscr_text, encoding="utf-8")
        record["translated_nuscr"] = str(staged)
        record["translation"] = {
            "adapter": "stjp_core.compiler.nuscr_syntax.scr_to_nuscr_with_source_map",
            "line_map": source_map,
            "limitations": (
                "Strips Scribble module/data declarations and maps selected payload "
                "types; does not rewrite unsupported protocol constructs."
            ),
        }
        container_path = f"/work/{staged.name}"

        check = _run_docker(resolved_image, self.stage_root, ["check", container_path],
                             self.timeout_s)
        record["check"] = check
        if check.get("docker_missing"):
            record["status"] = "docker_unavailable"
            record["failure_class"] = "infrastructure"
            return record
        if check.get("timed_out"):
            record["status"] = "timeout"
            record["failure_class"] = "infrastructure"
            return record
        flags = parse_check_output(check["stdout"])
        record["well_formed"] = flags["well_formed"]
        record["balanced"] = flags["balanced"]
        if check["returncode"] != 0 or flags["well_formed"] is not True:
            record["status"] = "check_failed"
            record["diagnostics"] = source_addressable_diagnostics(
                check.get("stdout", ""), check.get("stderr", ""), source_map)
            output = f"{check.get('stdout', '')}\n{check.get('stderr', '')}"
            if _NUSCR_UNSUPPORTED_OUTPUT_RE.search(output):
                failure_class = "unsupported"
            elif flags["well_formed"] is False or _NUSCR_USER_ERROR_RE.search(output):
                failure_class = "semantic_invalid"
            else:
                failure_class = "tool_error"
            record["failure_class"] = failure_class
            return record
        if flags["balanced"] is not True:
            record["status"] = "unbalanced"
            record["failure_class"] = (
                "tool_error" if flags["balanced"] is None else "semantic_invalid"
            )
            return record

        enum = _run_docker(resolved_image, self.stage_root, ["--enum", container_path],
                            self.timeout_s)
        record["enum"] = enum
        if enum.get("docker_missing"):
            record["status"] = "docker_unavailable"
            record["failure_class"] = "infrastructure"
            return record
        if enum.get("timed_out"):
            record["status"] = "timeout"
            record["failure_class"] = "infrastructure"
            return record
        if enum["returncode"] != 0:
            record.update(classify_enum_failure(
                check=check,
                well_formed=flags["well_formed"],
                balanced=flags["balanced"],
                enum=enum,
                declared_roles=declared_roles,
            ))
            return record
        pairs = parse_enum_output(enum["stdout"])
        record["roles"] = pairs
        if not pairs:
            record["status"] = "enum_empty"
            record["failure_class"] = "tool_error"
            return record
        declared_set = {
            (pair["role"], pair["protocol"]) for pair in declared_roles
        }
        enumerated_set = {(pair["role"], pair["protocol"]) for pair in pairs}
        complete = (
            bool(declared_set)
            and len(declared_set) == len(declared_roles)
            and len(enumerated_set) == len(pairs)
            and declared_set == enumerated_set
        )
        record["enumerated_role_set_complete"] = complete
        record["missing_enumerated_roles"] = [
            {"role": role, "protocol": protocol}
            for role, protocol in sorted(declared_set - enumerated_set)
        ]
        record["unexpected_enumerated_roles"] = [
            {"role": role, "protocol": protocol}
            for role, protocol in sorted(enumerated_set - declared_set)
        ]
        if not complete:
            record["status"] = "enum_mismatch"
            record["failure_class"] = "tool_error"
            record["all_roles_projected"] = False
            return record

        projections: dict[str, dict] = {}
        all_ok = True
        for pair in pairs:
            key = f"{pair['role']}@{pair['protocol']}"
            proc = _run_docker(
                resolved_image, self.stage_root,
                ["project", f"--mode={self.mode}", container_path, key],
                self.timeout_s)
            ok = (not proc.get("timed_out")) and proc["returncode"] == 0 and bool(
                proc["stdout"].strip())
            if not ok:
                all_ok = False
            projections[key] = {
                "ok": bool(ok), "local_type": proc["stdout"] if ok else None,
                "command": proc.get("command"), "stdout": proc.get("stdout"),
                "returncode": proc.get("returncode"), "stderr": proc.get("stderr"),
                "timed_out": proc.get("timed_out", False),
                "docker_missing": proc.get("docker_missing", False),
            }
        record["projections"] = projections
        record["all_roles_projected"] = complete and all_ok
        if all_ok:
            record["status"] = "ok"
            record["failure_class"] = None
        else:
            record["status"] = "projection_failed"
            failed_output = "\n".join(
                f"{p.get('stdout', '')}\n{p.get('stderr', '')}"
                for p in projections.values() if not p["ok"])
            if any(p["timed_out"] or p["docker_missing"]
                   for p in projections.values()):
                record["failure_class"] = "infrastructure"
            elif _NUSCR_UNSUPPORTED_OUTPUT_RE.search(failed_output):
                record["status"] = "projection_failed"
                record["failure_class"] = "unsupported"
            elif (projected_role := next(
                (
                    _projectability_failure_role(
                        p.get("stderr", ""), declared_roles)
                    for p in projections.values() if not p["ok"]
                ),
                None,
            )):
                record["status"] = "projectability_failed"
                record["failure_class"] = "semantic_invalid"
                record["projected_role"] = projected_role
                record["projection_failure_rule_id"] = PROJECTABILITY_FAILURE_RULE_ID
            elif _NUSCR_USER_ERROR_RE.search(failed_output):
                record["status"] = "projection_failed"
                record["failure_class"] = "semantic_invalid"
            else:
                record["status"] = "projection_failed"
                record["failure_class"] = "tool_error"
        return record


def build_docker_nuscr_validate(
        stage_root: Path, image: str = DEFAULT_IMAGE, mode: str = DEFAULT_MODE,
        timeout_s: float = DEFAULT_TIMEOUT_S) -> Callable[[str], dict]:
    """Factory for the callable passed as ``runner.run(nuscr_validate=...)``."""
    return NuscrDockerValidator(stage_root=stage_root, image=image, mode=mode,
                                 timeout_s=timeout_s)
