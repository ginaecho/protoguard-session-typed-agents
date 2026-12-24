"""Offline admission checks; none of these assert semantic faithfulness."""
import pytest

from experiments.seam_bench.t0.artifact_validation import (
    validate_artifact, validate_refinement_sidecar)
from stjp_core.compiler.refinement_checker import parse_refn_text

PROTOCOL = """module Guarded;
data <java> "java.lang.Integer" from "rt.jar" as Int;
global protocol Guarded(role A, role B) {
    Amount(Int) from A to B;
    choice at B {
        Accept(Int) from B to A;
    } or {
        Reject(Int) from B to A;
    }
}"""
PAYLOAD = "[A -> B : Amount]\ntype: int\nrequire: x >= 0\nrequire: x <= 10"
CHOICE = "[choice at B]\nwhen: int(Amount) > 5\nrequire: Accept\nover: Reject"


@pytest.mark.parametrize("sidecar", [PAYLOAD, CHOICE, PAYLOAD + "\n" + CHOICE])
def test_supported_guard_formats_remain_supported(sidecar):
    ok, message = validate_refinement_sidecar(PROTOCOL, sidecar, required=True)
    assert ok, message
    assert "not a semantic proof" in message


@pytest.mark.parametrize("sidecar", [
    "", "# only a comment", "Amount.value :: value > 0",
    PAYLOAD + "\ngarbage ignored by old parser",
    "require: x > 0\n" + PAYLOAD,
    PAYLOAD.replace("[A -> B : Amount]", "[A -> B : Amount] trailing garbage"),
    PAYLOAD.replace("A -> B", "B -> A"),
    PAYLOAD.replace("Amount]", "Missing]"),
    PAYLOAD.replace("type: int", "type: unknown"),
    PAYLOAD.replace("type: int", "type: float"),
    PAYLOAD.replace("x >= 0", "x >>> 0"),
    PAYLOAD.replace("x >= 0", "unknown > 0"),
    PAYLOAD.replace("x >= 0", "__import__('os')"),
    PAYLOAD.replace("x >= 0", "x()"),
    PAYLOAD.replace("x >= 0", "x > 'wrong type'"),
    PAYLOAD.replace("x >= 0", "x + 'wrong type'"),
    PAYLOAD.replace("x >= 0", "len(x) > 0"),
    PAYLOAD.replace("x >= 0", "x.lower() == 'bad'"),
    PAYLOAD.replace("x >= 0", "len() > 0"),
    PAYLOAD.replace("x >= 0", "x.__class__"),
    PAYLOAD + "\ntype: int",
    PAYLOAD + "\n" + PAYLOAD,
    "[A -> B : Amount]",
    CHOICE.replace("int(Amount)", "int(Missing)"),
    CHOICE.replace("choice at B", "choice at A"),
    CHOICE.replace("require: Accept", "require: Amount"),
    CHOICE.replace("\nover: Reject", ""),
    CHOICE.replace("over: Reject", "over: Accept"),
    CHOICE.replace("over: Reject", "over: Reject,"),
    CHOICE + "\nwhen: True",
])
def test_malformed_detached_or_ignored_sidecars_fail_closed(sidecar):
    ok, message = validate_refinement_sidecar(PROTOCOL, sidecar)
    assert not ok, sidecar
    assert "refinement validation" in message


def test_structural_checker_sees_only_protocol_and_keeps_its_failure():
    seen = []

    def structural(text):
        seen.append(text)
        return False, "validator timed out"

    assert validate_artifact(
        PROTOCOL + "\n=== REFN ===\ninvalid", validate_fn=structural
    ) == (False, "validator timed out")
    assert seen == [PROTOCOL]


def test_absence_is_distinct_from_emitted_empty_or_duplicate_sentinel():
    assert validate_refinement_sidecar(PROTOCOL, None)[0]
    assert not validate_refinement_sidecar(PROTOCOL, None, required=True)[0]
    assert validate_artifact(PROTOCOL, validate_fn=lambda _: (True, ""))[0]
    for text in (PROTOCOL + "\n=== REFN ===",
                 PROTOCOL + "\n=== REFN ===\n" + PAYLOAD + "\n=== REFN ===",
                 PROTOCOL + "=== REFN ===" + PAYLOAD):
        assert not validate_artifact(text, validate_fn=lambda _: (True, ""))[0]


def test_attached_payload_guards_preserve_inclusive_numeric_boundaries():
    assert validate_refinement_sidecar(PROTOCOL, PAYLOAD)[0]
    guard = parse_refn_text(PAYLOAD)[("A", "B", "Amount")]
    assert guard.check("0")[0]
    assert guard.check("10")[0]
    assert not guard.check("-1")[0]
    assert not guard.check("11")[0]


def test_comments_cannot_supply_missing_attachment():
    commented = PROTOCOL.replace("Amount(Int) from A to B;",
                                 "// Amount(Int) from A to B;")
    assert not validate_refinement_sidecar(commented, PAYLOAD)[0]
