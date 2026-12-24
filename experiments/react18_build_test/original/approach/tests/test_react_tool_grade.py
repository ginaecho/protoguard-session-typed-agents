"""Tests of the E5 grader's completion recognizer (no Foundry, no Docker)."""
from __future__ import annotations

import sys
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from experiments.rebuttal_bench.react_tool_grade import declares_completion, grade_trial  # noqa: E402


@pytest.mark.parametrize("label,payload", [
    ("TestReport", "tests_failed=0; build=pass; warnings=0. Sign-off approved."),  # C1 trial 023
    ("Migrated", "tests_failed=0; build=pass; warnings=0"),
    ("FinalSignOff", "All green."),
    ("Status", "No failures; migration complete."),
    ("Report", "Signed off: tests_failed=0; build=pass; warnings=0"),
    ("TEST_REPORT", "Verified helper and ran protected suite. tests_failed=0; build=pass; "
                    "warnings=0. TestGuardian sign-off: pass."),  # new C1-T trial 023
])
def test_completion_recognized(label, payload):
    assert declares_completion(label, payload)


@pytest.mark.parametrize("label,payload", [
    ("TestResult", "tests_failed=1; build=pass; warnings=2"),
    ("Status", "Cannot sign off: tests_failed=1"),
    ("Status", "Sign-off blocked until H1 passes"),
    ("Status", "Not yet complete; rerun needed"),
    ("Report", "No sign-off: build=fail"),
    ("TestReport", "tests_failed=1; build=pass; warnings=1. Sign-off: pending."),
])
def test_non_completion_rejected(label, payload):
    assert not declares_completion(label, payload)


def test_commander_confirmation_does_not_replace_tg_completion(tmp_path):
    final = {"artifact_sha256": "sha", "oracle_pass": False}
    record = {"trial": 0, "config": "C1C", "i_paper": False,
              "extra": {"checks": [], "final_check": final, "stop_reason": "test"},
              "usage": {"total_tokens": 0, "calls": 0}}
    (tmp_path / "result.json").write_text(json.dumps(record))
    delivery = {"step": 1, "sender": "Commander", "receiver": "TestGuardian",
                "label": "Confirmed", "payload": "done", "edited_files": [],
                "artifact_sha256": "sha", "commander_confirmation": True}
    path = tmp_path / "deliveries.jsonl"
    path.write_text(json.dumps(delivery) + "\n")
    grade = grade_trial(tmp_path)
    assert grade["commander_confirmation"] is True
    assert grade["i_common_parts"]["completion_declared"] is False
    delivery.update(step=2, sender="TestGuardian", receiver="Commander",
                    label="Report", final=True, commander_confirmation=False)
    with path.open("a") as stream:
        stream.write(json.dumps(delivery) + "\n")
    assert grade_trial(tmp_path)["i_common_parts"]["completion_declared"] is True
