"""Offline + real-Docker tests for the separate, honest nuScr validation record.

Offline tests (parsing, status-transition logic via a monkeypatched Docker
layer) always run and never touch a real container. Docker-dependent tests
(positive and negative controls against the real ``nuscr-coind:latest``
image) are gated behind an explicit, visible skip -- never silently skipped
without a reason and never silently substituting a fake result for a real
one.

Run just this file:
  python -m pytest experiments/intent_loop/benchmark/test_nuscr_validation.py -q
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

from experiments.intent_loop.benchmark.nuscr_validation import (
    ENUM_FAILURE_CLASSIFIER_ID,
    NUSCR_VALIDATOR_ID,
    PROJECTABILITY_FAILURE_RULE_ID,
    NuscrDockerValidator,
    build_docker_nuscr_validate,
    docker_image_id,
    parse_check_output,
    parse_declared_roles,
    parse_enum_output,
)
from experiments.seam_bench.t0.artifact_validation import validate_refinement_sidecar
from experiments.seam_bench.t0.drafter import split_guard_sidecar

# ---------------------------------------------------------------------------
# Offline: pure parsing
# ---------------------------------------------------------------------------


def test_parse_check_output_both_flags_present():
    out = parse_check_output("Well-formed: yes\nBalanced: yes\n")
    assert out == {"well_formed": True, "balanced": True}


def test_parse_check_output_well_formed_but_unbalanced():
    out = parse_check_output("Well-formed: yes\nBalanced: no\n")
    assert out == {"well_formed": True, "balanced": False}


def test_parse_check_output_not_well_formed():
    out = parse_check_output("Well-formed: no\n")
    assert out["well_formed"] is False
    # Balance is not implied by well-formedness one way or the other; a
    # missing line must be reported as unknown, never inferred as success.
    assert out["balanced"] is None


def test_parse_check_output_missing_lines_are_unknown_not_success():
    out = parse_check_output("some unrelated banner\n")
    assert out == {"well_formed": None, "balanced": None}


def test_parse_enum_output():
    pairs = parse_enum_output("Buyer@AgenticPaySettlement\nSeller@AgenticPaySettlement\n\n")
    assert pairs == [
        {"role": "Buyer", "protocol": "AgenticPaySettlement"},
        {"role": "Seller", "protocol": "AgenticPaySettlement"},
    ]


def test_parse_enum_output_ignores_garbage_lines():
    pairs = parse_enum_output("not a pair\nBuyer @ Trade\n")
    assert pairs == [{"role": "Buyer", "protocol": "Trade"}]


def test_parse_declared_roles_covers_protocol_role_set():
    assert parse_declared_roles(_GOOD_CANDIDATE) == [
        {"role": "Buyer", "protocol": "Trade"},
        {"role": "Seller", "protocol": "Trade"},
    ]


# ---------------------------------------------------------------------------
# Offline: docker_image_id error paths (monkeypatched subprocess)
# ---------------------------------------------------------------------------


def test_docker_image_id_missing_executable(monkeypatch):
    def fake_run(*a, **k):
        raise FileNotFoundError("no docker")

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = docker_image_id("nuscr-coind:latest")
    assert result == {"available": False, "error": "docker executable not found on PATH"}


def test_docker_image_id_timeout(monkeypatch):
    def fake_run(*a, **k):
        raise subprocess.TimeoutExpired(cmd=["docker"], timeout=10.0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = docker_image_id("nuscr-coind:latest", timeout=10.0)
    assert result["available"] is False
    assert "timed out" in result["error"]


def test_docker_image_id_image_not_found(monkeypatch):
    class FakeProc:
        returncode = 1
        stdout = ""
        stderr = "Error: No such image: nuscr-coind:latest"

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc())
    result = docker_image_id("nuscr-coind:latest")
    assert result["available"] is False
    assert "No such image" in result["error"]


def test_docker_image_id_available(monkeypatch):
    class FakeProc:
        returncode = 0
        stdout = "sha256:deadbeef\n"
        stderr = ""

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc())
    result = docker_image_id("nuscr-coind:latest")
    assert result == {"available": True, "image_id": "sha256:deadbeef"}


# ---------------------------------------------------------------------------
# Offline: NuscrDockerValidator status transitions via a fake Docker layer
# ---------------------------------------------------------------------------

_GOOD_CANDIDATE = """module v1;

data <java> "java.lang.String" from "rt.jar" as String;
data <java> "java.lang.Double" from "rt.jar" as Double;

global protocol Trade(role Buyer, role Seller) {
    Order(Double) from Buyer to Seller;
    Confirm(String) from Seller to Buyer;
}
"""

_GOOD_CANDIDATE_WITH_SIDECAR = _GOOD_CANDIDATE + "\n=== REFN ===\nOrder.amount > 0\n"


def _fake_procs(*, check_rc=0, check_out="Well-formed: yes\nBalanced: yes\n",
                 check_err="",
                 enum_rc=0, enum_out="Buyer@Trade\nSeller@Trade\n",
                 enum_err="", enum_timed_out=False, enum_docker_missing=False,
                 project_ok=True, project_err="User error: projection error"):
    """Build a fake ``_run_docker``-shaped sequence keyed by the first arg."""

    def _dispatch(image, stage_root, args, timeout):
        if args[0] == "check":
            return {"command": ["docker", "run", "check"], "returncode": check_rc,
                    "stdout": check_out, "stderr": check_err, "timed_out": False}
        if args[0] == "--enum":
            return {"command": ["docker", "run", "--enum"], "returncode": enum_rc,
                    "stdout": enum_out, "stderr": enum_err,
                    "timed_out": enum_timed_out,
                    **({"docker_missing": True} if enum_docker_missing else {})}
        if args[0] == "project":
            if project_ok:
                return {"command": ["docker", "run", "project"], "returncode": 0,
                        "stdout": "end", "stderr": "", "timed_out": False}
            return {"command": ["docker", "run", "project"], "returncode": 1,
                    "stdout": "", "stderr": project_err,
                    "timed_out": False}
        raise AssertionError(f"unexpected docker args: {args}")

    return _dispatch


def _validator(tmp_path, monkeypatch, *, available=True, **fake_kwargs):
    v = NuscrDockerValidator(stage_root=tmp_path / "stage")
    monkeypatch.setattr(v, "availability",
                         lambda: {"available": available, "image_id": "sha256:fake"}
                         if available else {"available": False, "error": "fake unavailable"})
    import experiments.intent_loop.benchmark.nuscr_validation as mod
    monkeypatch.setattr(mod, "_run_docker", _fake_procs(**fake_kwargs))
    return v


def test_docker_unavailable_is_explicit_not_silent_ok(tmp_path, monkeypatch):
    v = _validator(tmp_path, monkeypatch, available=False)
    record = v(_GOOD_CANDIDATE)
    assert record["status"] == "docker_unavailable"
    assert record["failure_class"] == "infrastructure"
    assert record["validator_id"] == NUSCR_VALIDATOR_ID


def test_ok_all_roles_projected(tmp_path, monkeypatch):
    v = _validator(tmp_path, monkeypatch)
    record = v(_GOOD_CANDIDATE)
    assert record["status"] == "ok"
    assert record["well_formed"] is True
    assert record["balanced"] is True
    assert record["all_roles_projected"] is True
    assert record["enumerated_role_set_complete"] is True
    assert record["declared_roles"] == record["roles"]
    assert record["failure_class"] is None
    assert {p["role"] for p in record["roles"]} == {"Buyer", "Seller"}
    assert set(record["projections"]) == {"Buyer@Trade", "Seller@Trade"}
    assert record["refinement_sidecar_present"] is False


def test_refinement_sidecar_recorded_but_not_evaluated(tmp_path, monkeypatch):
    v = _validator(tmp_path, monkeypatch)
    record = v(_GOOD_CANDIDATE_WITH_SIDECAR)
    assert record["status"] == "ok"
    assert record["refinement_sidecar_present"] is True
    assert "does not evaluate refinement predicates" in record["refinement_sidecar_note"]


def test_unbalanced_status(tmp_path, monkeypatch):
    v = _validator(tmp_path, monkeypatch,
                    check_out="Well-formed: yes\nBalanced: no\n")
    record = v(_GOOD_CANDIDATE)
    assert record["status"] == "unbalanced"
    assert record["well_formed"] is True
    assert record["balanced"] is False
    assert record["failure_class"] == "semantic_invalid"


def test_check_failed_status_on_not_well_formed(tmp_path, monkeypatch):
    v = _validator(tmp_path, monkeypatch, check_rc=1,
                    check_out="Well-formed: no\n")
    record = v(_GOOD_CANDIDATE)
    assert record["status"] == "check_failed"
    assert record["well_formed"] is False
    assert record["failure_class"] == "semantic_invalid"


def test_nuscr_not_implemented_output_is_unsupported(tmp_path, monkeypatch):
    v = _validator(
        tmp_path, monkeypatch, check_rc=124, check_out="",
        check_err="User error: Non tail-recursive protocol is not implemented")
    record = v(_GOOD_CANDIDATE)
    assert record["status"] == "check_failed"
    assert record["failure_class"] == "unsupported"


def test_unclassified_nuscr_crash_is_tool_error(tmp_path, monkeypatch):
    v = _validator(
        tmp_path, monkeypatch, check_rc=139, check_out="",
        check_err="segmentation fault")
    record = v(_GOOD_CANDIDATE)
    assert record["status"] == "check_failed"
    assert record["failure_class"] == "tool_error"


def test_enum_empty_status(tmp_path, monkeypatch):
    v = _validator(tmp_path, monkeypatch, enum_out="")
    record = v(_GOOD_CANDIDATE)
    assert record["status"] == "enum_empty"
    assert record["failure_class"] == "tool_error"
    assert record["roles"] == []


def test_enum_failed_status(tmp_path, monkeypatch):
    v = _validator(tmp_path, monkeypatch, enum_rc=1)
    record = v(_GOOD_CANDIDATE)
    assert record["status"] == "enum_failed"
    assert record["failure_class"] == "tool_error"


_CAPTURED_SELLER_MERGE_ERROR = (
    "nuscr: User error: Unable to merge: PaymentReleased(String) from Escrow;\n"
    "       PaymentReceived(String) to Escrow; (end) and ReturnInitiated(String)\n"
    "       from Buyer; GoodsReturned(String) from Carrier;\n"
    "       SettlementCompleted(String) from Escrow; (end) when projecting on role\n"
    "       Seller\n"
)

_CAPTURED_SDLC_SECURITY_REVIEWER_MERGE_ERROR = (
    "nuscr: User error: Unable to merge: choice at SecurityReviewer {\n"
    "       SecurityOK(String) to Merger; choice at Merger {\n"
    "       RejectSecurityReviewer(String) from Merger; (end) } or {\n"
    "       ReviseSecurityReviewer(String) from Merger; RevisedSubmit(String) from\n"
    "       Author; continue REVIEW_ROUND; } or { ApproveSecurityReviewer(String)\n"
    "       from Merger; (end) } } or { SecurityNO(String) to Merger; choice at\n"
    "       Merger { RejectSecurityReviewer(String) from Merger; (end) } or {\n"
    "       ReviseSecurityReviewer(String) from Merger; RevisedSubmit(String) from\n"
    "       Author; continue REVIEW_ROUND; } } and choice at SecurityReviewer {\n"
    "       SecurityOK(String) to Merger; choice at Merger {\n"
    "       RejectSecurityReviewer(String) from Merger; (end) } or {\n"
    "       ReviseSecurityReviewer(String) from Merger; RevisedSubmit(String) from\n"
    "       Author; continue REVIEW_ROUND; } } or { SecurityNO(String) to Merger;\n"
    "       RejectSecurityReviewer(String) from Merger; (end) } when projecting on\n"
    "       role SecurityReviewer\n"
)


def test_enum_captured_sdlc_wrapped_before_role_is_projectability_failure(
        tmp_path, monkeypatch):
    candidate = _GOOD_CANDIDATE.replace(
        "global protocol Trade(role Buyer, role Seller)",
        "global protocol Trade(role Buyer, role Seller, "
        "role SecurityReviewer, role Merger, role Author)",
    )
    record = _validator(
        tmp_path, monkeypatch, enum_rc=124, enum_out="",
        enum_err=_CAPTURED_SDLC_SECURITY_REVIEWER_MERGE_ERROR)(candidate)

    assert record["status"] == "projectability_failed"
    assert record["failure_class"] == "semantic_invalid"
    assert record["projected_role"] == "SecurityReviewer"
    assert record["enum"]["returncode"] == 124
    assert record["enum"]["timed_out"] is False


def test_enum_captured_unmergeability_is_narrow_semantic_invalid(
        tmp_path, monkeypatch):
    candidate = _GOOD_CANDIDATE.replace(
        "global protocol Trade(role Buyer, role Seller)",
        "global protocol Trade(role Buyer, role Seller, role Escrow, role Carrier)",
    )
    v = _validator(
        tmp_path, monkeypatch, enum_rc=124, enum_out="",
        enum_err=_CAPTURED_SELLER_MERGE_ERROR)
    record = v(candidate)
    assert record["validator_id"] == NUSCR_VALIDATOR_ID
    assert record["enum_failure_classifier_id"] == ENUM_FAILURE_CLASSIFIER_ID
    assert record["enum_failure_rule_id"] == PROJECTABILITY_FAILURE_RULE_ID
    assert record["status"] == "projectability_failed"
    assert record["failure_class"] == "semantic_invalid"
    assert record["projected_role"] == "Seller"
    assert record["enum"]["returncode"] == 124
    assert record["enum"]["stderr"] == _CAPTURED_SELLER_MERGE_ERROR
    assert record["enum"]["timed_out"] is False
    assert "projections" not in record


@pytest.mark.parametrize(
    ("overrides", "expected_status", "expected_class"),
    [
        ({"enum_rc": 124, "enum_out": "", "enum_err": ""},
         "enum_failed", "tool_error"),
        ({"enum_rc": 139, "enum_out": "", "enum_err": "segmentation fault"},
         "enum_failed", "tool_error"),
        ({"enum_rc": 124, "enum_out": "",
          "enum_err": "User error: unexpected semantic error"},
         "enum_failed", "tool_error"),
        ({"enum_rc": 124, "enum_out": "",
          "enum_err": "User error: Non tail-recursive protocol is not implemented"},
         "enum_failed", "unsupported"),
        ({"enum_rc": 124, "enum_out": "",
          "enum_err": _CAPTURED_SELLER_MERGE_ERROR,
          "enum_timed_out": True},
         "timeout", "infrastructure"),
        ({"enum_rc": 124, "enum_out": "",
          "enum_err": _CAPTURED_SELLER_MERGE_ERROR,
          "enum_docker_missing": True},
         "docker_unavailable", "infrastructure"),
    ],
)
def test_enum_projectability_classifier_fail_closed_precedence(
        tmp_path, monkeypatch, overrides, expected_status, expected_class):
    candidate = _GOOD_CANDIDATE.replace(
        "global protocol Trade(role Buyer, role Seller)",
        "global protocol Trade(role Buyer, role Seller, role Escrow, role Carrier)",
    )
    record = _validator(tmp_path, monkeypatch, **overrides)(candidate)
    assert record["status"] == expected_status
    assert record["failure_class"] == expected_class


def test_enum_merge_shape_requires_passed_check(tmp_path, monkeypatch):
    record = _validator(
        tmp_path, monkeypatch, check_rc=1,
        check_out="Well-formed: no\nBalanced: no\n",
        check_err=_CAPTURED_SELLER_MERGE_ERROR)( _GOOD_CANDIDATE)
    assert record["status"] == "check_failed"
    assert record["failure_class"] == "semantic_invalid"
    assert "enum" not in record


def test_enum_merge_shape_requires_declared_projected_role(tmp_path, monkeypatch):
    record = _validator(
        tmp_path, monkeypatch, enum_rc=124, enum_out="",
        enum_err=_CAPTURED_SELLER_MERGE_ERROR.replace(
            "role\n       Seller", "role\n       Unknown"))(_GOOD_CANDIDATE)
    assert record["status"] == "enum_failed"
    assert record["failure_class"] == "tool_error"
    assert "projected_role" not in record


def test_direct_projection_merge_error_is_semantic_invalid(
        tmp_path, monkeypatch):
    record = _validator(
        tmp_path, monkeypatch, project_ok=False,
        project_err=(
            "nuscr: User error: Unable to merge: X(String) from Buyer; and "
            "Y(String) from Escrow; when projecting on role Seller\n"
        ),
    )(_GOOD_CANDIDATE)
    assert record["status"] == "projectability_failed"
    assert record["failure_class"] == "semantic_invalid"
    assert record["projected_role"] == "Seller"
    assert record["projection_failure_rule_id"] == PROJECTABILITY_FAILURE_RULE_ID


def test_enum_must_exactly_match_source_declared_roles(tmp_path, monkeypatch):
    v = _validator(tmp_path, monkeypatch, enum_out="Buyer@Trade\n")
    record = v(_GOOD_CANDIDATE)
    assert record["status"] == "enum_mismatch"
    assert record["failure_class"] == "tool_error"
    assert record["all_roles_projected"] is False
    assert record["missing_enumerated_roles"] == [
        {"role": "Seller", "protocol": "Trade"}]
    assert "projections" not in record


def test_projection_failed_status(tmp_path, monkeypatch):
    v = _validator(tmp_path, monkeypatch, project_ok=False)
    record = v(_GOOD_CANDIDATE)
    assert record["status"] == "projection_failed"
    assert record["all_roles_projected"] is False
    assert record["failure_class"] == "semantic_invalid"
    for proj in record["projections"].values():
        assert proj["ok"] is False


def test_translation_error_status(tmp_path, monkeypatch):
    v = _validator(tmp_path, monkeypatch)
    import experiments.intent_loop.benchmark.nuscr_validation as mod

    def boom(_text):
        raise ValueError("bad syntax")

    monkeypatch.setattr(mod, "scr_to_nuscr_with_source_map", boom)
    record = v(_GOOD_CANDIDATE)
    assert record["status"] == "translation_error"
    assert record["failure_class"] == "unsupported"
    assert "bad syntax" in record["translation_error"]


def test_diagnostic_maps_translated_line_to_preserved_original_source(
        tmp_path, monkeypatch):
    candidate = """module Example;

data <java> "java.lang.String" from "rt.jar" as String;
data <java> "java.lang.Integer" from "rt.jar" as Int;
data <java> "java.lang.Boolean" from "rt.jar" as Bool;
data <java> "java.lang.Double" from "rt.jar" as Double;

global protocol QuarterlyFinanceReportPipeline(role Fetcher, role RevenueAnalyst, role ExpenseAnalyst, role Writer, role TaxVerifier, role TaxSpecialist) {
    FetchRevenueData(String) from Fetcher to RevenueAnalyst;
    FetchExpenseData(String) from Fetcher to ExpenseAnalyst;
    rec ENTRIES {
        RevenueAmount(Double) from Fetcher to RevenueAnalyst;
        RevenueAnalysis(String) from RevenueAnalyst to Writer;
        choice at RevenueAnalyst {
            HighRevenueClassification(String) from RevenueAnalyst to TaxSpecialist;
            HighRevenueClassificationNotice(String) from RevenueAnalyst to TaxVerifier;
            TaxAuditFindings(String) from TaxSpecialist to TaxVerifier;
            TaxAuditApproved(Bool) from TaxVerifier to Writer;
            RevenueClassificationApproved(Bool) from TaxVerifier to Writer;
            continue ENTRIES;
        } or {
            StandardRevenueClassification(String) from RevenueAnalyst to TaxVerifier;
            RevenueClassificationApproved(Bool) from TaxVerifier to Writer;
            continue ENTRIES;
        } or {
            NoMoreRevenueEntries(Bool) from RevenueAnalyst to Writer;
            ExpenseAnalysis(String) from ExpenseAnalyst to Writer;
            FinalReport(String) from Writer to Fetcher;
        }
    }
}"""
    raw = ("check: User error: Expecting role TaxSpecialist, but got TaxVerifier "
           "at 15:74\n       to 15:85 in: /work/candidate.nuscr\n")
    v = _validator(
        tmp_path, monkeypatch, check_rc=1, check_out="Well-formed: no\n",
        check_err=raw)
    record = v(candidate)
    diagnostic = record["diagnostics"]
    assert diagnostic["raw_stderr"] == raw
    location = diagnostic["locations"][0]
    assert location["translated"]["line_start"] == 15
    assert "StandardRevenueClassification" in location["translated"]["excerpt"]
    assert location["source"]["line_start"] == 22
    assert "StandardRevenueClassification" in location["source"]["excerpt"]
    assert location["confidence"] == "exact_line_and_columns"
    assert location["ambiguity"] is None
    assert diagnostic["compiler_error_class"] == "role_progression_mismatch"


def test_diagnostic_marks_columns_ambiguous_when_sort_translation_changes_line(
        tmp_path, monkeypatch):
    candidate = """module Example;
data <java> "java.lang.Double" from "rt.jar" as Double;
global protocol P(role A, role B) {
  Amount(Double) from A to B;
}
"""
    v = _validator(
        tmp_path, monkeypatch, check_rc=1, check_out="Well-formed: no\n",
        check_err="check: User error at 2:10 to 2:16 in /work/p.nuscr\n")
    location = v(candidate)["diagnostics"]["locations"][0]
    assert location["source"]["line_start"] == 4
    assert location["source"]["column_start"] is None
    assert location["confidence"] == "exact_line_column_ambiguous"
    assert "columns are not projected" in location["ambiguity"]


@pytest.mark.parametrize("surface", [
    'import Child from "child.scr";',
    '// @use Child from "child.scr";',
    'aux protocol Child(role A, role B) { X(String) from A to B; }',
    'local protocol Child at A(role A, role B) { X(String) from A to B; }',
    'do Child(A, B);',
    'interruptible by A { X(String) from A to B; }',
    'global protocol P instantiates Q(role A, role B) { }',
])
def test_excluded_authoring_envelope_fails_closed_before_docker(
        tmp_path, monkeypatch, surface):
    v = _validator(tmp_path, monkeypatch)
    record = v(surface)
    assert record["status"] == "unsupported_feature"
    assert record["failure_class"] == "unsupported"


def test_abstract_refinement_contract_accepts_python_boolean_literals():
    candidate = _GOOD_CANDIDATE + """\n=== REFN ===
[Buyer -> Seller : Order]
type: float
require: x > 0 and True
[Seller -> Buyer : Confirm]
type: str
require: len(x) > 0 and False is False
"""
    protocol, sidecar = split_guard_sidecar(candidate)
    assert candidate.count("=== REFN ===") == 1
    assert validate_refinement_sidecar(
        protocol, sidecar, required=True)[0] is True


def test_timeout_status_on_check(tmp_path, monkeypatch):
    v = NuscrDockerValidator(stage_root=tmp_path / "stage")
    monkeypatch.setattr(v, "availability", lambda: {"available": True, "image_id": "x"})
    import experiments.intent_loop.benchmark.nuscr_validation as mod

    def fake_run_docker(image, stage_root, args, timeout):
        return {"command": [], "returncode": None, "stdout": "", "stderr": "",
                "timed_out": True, "timeout_s": timeout}

    monkeypatch.setattr(mod, "_run_docker", fake_run_docker)
    record = v(_GOOD_CANDIDATE)
    assert record["status"] == "timeout"
    assert record["failure_class"] == "infrastructure"


def test_stage_root_never_touches_vendored_nuscr_dir(tmp_path, monkeypatch):
    v = _validator(tmp_path, monkeypatch)
    v(_GOOD_CANDIDATE)
    staged = list((tmp_path / "stage").glob("*.nuscr"))
    assert len(staged) == 1
    assert "nuscr-coinduction" not in str(staged[0])
    assert len(list((tmp_path / "stage").glob("*.scr"))) == 1


def test_known_unsupported_feature_is_not_mislabeled_semantic_invalid(
        tmp_path, monkeypatch):
    v = _validator(tmp_path, monkeypatch)
    record = v("""global protocol P(role A, role B) {
      do Child(A, B);
    }""")
    assert record["status"] == "unsupported_feature"
    assert record["failure_class"] == "unsupported"


def test_build_docker_nuscr_validate_factory(tmp_path):
    fn = build_docker_nuscr_validate(stage_root=tmp_path / "stage2")
    assert isinstance(fn, NuscrDockerValidator)
    assert fn.image == "nuscr-coind:latest"
    assert fn.mode == "coinductive-full"


# ---------------------------------------------------------------------------
# Real Docker: positive + negative controls
# ---------------------------------------------------------------------------


def _docker_ok() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        r = subprocess.run(["docker", "image", "inspect", "nuscr-coind:latest"],
                            capture_output=True, text=True)
        return r.returncode == 0
    except Exception:
        return False


_DOCKER_SKIP_REASON = "Docker or nuscr-coind:latest image unavailable"

# Positive control: adapted from the already-validated AgenticPaySettlement
# escrow protocol (session-state evidence: nuscr-preflight/_stjp_tmp/v1.nuscr),
# reconstructed as a Scribble-style benchmark candidate (module/data preamble
# + global protocol body) with 4 roles.
_POSITIVE_CANDIDATE = """module v1;

data <java> "java.lang.Double" from "rt.jar" as Double;
data <java> "java.lang.String" from "rt.jar" as String;

global protocol AgenticPaySettlement(role Buyer, role Seller, role Escrow, role Carrier) {
    FundEscrow(Double) from Buyer to Escrow;
    FundsSecured(String) from Escrow to Seller;
    ShipGoods(String) from Seller to Carrier;
    DeliverGoods(String) from Carrier to Buyer;
    ConfirmReceipt(String) from Buyer to Escrow;
    ReleasePayment(Double) from Escrow to Seller;
    PaymentReceived(String) from Seller to Buyer;
    SettlementComplete(String) from Escrow to Carrier;
}
"""

# Negative control: duplicate labels in the same choice. nuScr reports a
# concrete user protocol error, not its "feature not implemented" path.
_NEGATIVE_CANDIDATE = """module v1;

data <java> "java.lang.String" from "rt.jar" as String;

global protocol BrokenChoice(role A, role B) {
    choice at A {
        Duplicate(String) from A to B;
    } or {
        Duplicate(String) from A to B;
    }
}
"""

_CAPTURED_PROJECTABILITY_CANDIDATE = """module AgenticPaySettlement;

data <java> "java.lang.String" from "rt.jar" as String;

global protocol AgenticPaySettlement(role Buyer, role Seller, role Escrow, role Carrier) {
    PaymentDeposited(String) from Buyer to Escrow;
    PaymentSecured(String) from Escrow to Seller;
    GoodsReleasedToCarrier(String) from Seller to Carrier;
    PickupConfirmed(String) from Carrier to Seller;
    choice at Carrier {
        GoodsDelivered(String) from Carrier to Buyer;
        DeliveryConfirmed(String) from Buyer to Escrow;
        PaymentReleased(String) from Escrow to Seller;
        PaymentReceived(String) from Seller to Escrow;
        SettlementCompleted(String) from Escrow to Buyer;
    } or {
        DeliveryFailed(String) from Carrier to Buyer;
        ReturnInitiated(String) from Buyer to Seller;
        GoodsReturned(String) from Carrier to Seller;
        PaymentRefunded(String) from Escrow to Buyer;
        RefundReceived(String) from Buyer to Escrow;
        SettlementCompleted(String) from Escrow to Seller;
    }
}"""


@pytest.mark.skipif(not _docker_ok(), reason=_DOCKER_SKIP_REASON)
def test_real_docker_positive_control(tmp_path):
    v = build_docker_nuscr_validate(stage_root=tmp_path / "stage")
    record = v(_POSITIVE_CANDIDATE)
    assert record["status"] == "ok", record
    assert record["well_formed"] is True
    assert record["balanced"] is True
    assert record["all_roles_projected"] is True
    assert record["enumerated_role_set_complete"] is True
    assert {p["role"] for p in record["roles"]} == {"Buyer", "Seller", "Escrow", "Carrier"}


@pytest.mark.skipif(not _docker_ok(), reason=_DOCKER_SKIP_REASON)
def test_real_docker_negative_control(tmp_path):
    v = build_docker_nuscr_validate(stage_root=tmp_path / "stage")
    record = v(_NEGATIVE_CANDIDATE)
    # The exact rejection reason is whatever nuscr's real checker reports;
    # the only invariant this benchmark can assert a priori is that it must
    # NOT be a silent "ok".
    assert record["status"] != "ok", record
    assert record["status"] == "check_failed", record
    assert record["failure_class"] == "semantic_invalid", record


@pytest.mark.skipif(not _docker_ok(), reason=_DOCKER_SKIP_REASON)
def test_real_docker_captured_projectability_failure_is_semantic_invalid(tmp_path):
    assert hashlib.sha256(
        _CAPTURED_PROJECTABILITY_CANDIDATE.encode()).hexdigest() == (
        "3df106e2fe94984d31e88387ba8ca6bfda938f6d6c20bbcc11c2e29096618689"
    )
    v = build_docker_nuscr_validate(stage_root=tmp_path / "stage")
    record = v(_CAPTURED_PROJECTABILITY_CANDIDATE)
    assert record["check"]["returncode"] == 0
    assert record["well_formed"] is True
    assert record["balanced"] is True
    assert record["enum"]["returncode"] == 124
    assert record["enum"]["timed_out"] is False
    assert record["status"] == "projectability_failed"
    assert record["failure_class"] == "semantic_invalid"
    assert record["projected_role"] == "Seller"
    assert record["enum_failure_rule_id"] == PROJECTABILITY_FAILURE_RULE_ID
    assert "projections" not in record


@pytest.mark.skipif(not _docker_ok(), reason=_DOCKER_SKIP_REASON)
def test_real_docker_roundwise_preflight_records_supported_core_and_capability(
        tmp_path):
    from experiments.intent_loop.benchmark.roundwise import run_tool_preflight

    evidence = tmp_path / "tool_preflight.json"
    result = run_tool_preflight(
        build_docker_nuscr_validate(stage_root=tmp_path / "stage"), evidence)
    assert result["status"] == "pass", result
    assert result["supported_core"]["status"] == "ok"
    assert result["supported_core"]["all_roles_projected"] is True
    assert result["supported_core_refinement"]["valid"] is True
    capability = result["common_receiver_unordered_fan_in_capability"]
    assert capability["result"]["failure_class"] == "unsupported"
    assert capability["campaign_gate"] is False
    assert "not a claim of universal impossibility" in capability["interpretation"]
    assert evidence.exists()
