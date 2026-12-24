"""Offline tests. They need no API key. Tests that need nuScr are skipped until it is installed."""
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from protoguard import compiler  # noqa: E402
from protoguard.case import Case  # noqa: E402
from protoguard.grading import grade, replay  # noqa: E402
from protoguard.models import RecordedTeam, load_records  # noqa: E402
from protoguard.runtime import parse_action, run_attempt  # noqa: E402

BENCHMARKS = ["sdlc", "finance", "agenticpay", "react18"]
NUSCR = Path(os.environ.get("STJP_NUSCR_DIR") or Path.home() / ".stjp" / "nuscr") / "live.bc.js"
needs_nuscr = pytest.mark.skipif(not NUSCR.exists(), reason="nuScr is not installed")


def attempt(name, config, scenario=None):
    case = Case.load(name)
    scenario = case.scenario(scenario)
    result = run_attempt(case, config, RecordedTeam(case, scenario), scenario=scenario)
    return result, grade(case, config, result.events, scenario=scenario)


@pytest.mark.parametrize("name", BENCHMARKS)
def test_the_gate_blocks_every_early_message_and_the_team_still_finishes(name):
    scenario = "S4" if name == "sdlc" else None
    result, verdict = attempt(name, "C4", scenario)
    assert result.blocked and verdict["goals_reached"]
    assert not any(e["violation"] for e in result.events)


@pytest.mark.parametrize("name", BENCHMARKS)
def test_the_scheduler_asks_only_roles_that_may_act(name):
    result, verdict = attempt(name, "C5", "S4" if name == "sdlc" else None)
    assert verdict["goals_reached"] and not result.blocked
    assert result.calls == len(result.events)


def test_without_the_gate_the_same_team_breaks_the_protocol():
    result, _ = attempt("sdlc", "C3", "S2")
    assert any(e["violation"] for e in result.events) and not result.blocked


def test_the_merger_cannot_approve_while_a_reviewer_objects():
    case = Case.load("sdlc")
    reviewers = {"QualityReviewer": "QualityVerdict", "SecurityReviewer": "SecurityVerdict",
                 "ArchReviewer": "ArchVerdict", "ResponsibleAIReviewer": "RaiVerdict"}
    events = [{"sender": "Author", "receiver": r, "label": "Submit", "payload": "ready for review"} for r in reviewers]
    events += [{"sender": r, "receiver": "Merger", "label": label,
                "payload": "NO: the admin endpoint is open" if r == "SecurityReviewer" else "OK: evidence is clean"}
               for r, label in reviewers.items()]
    decision = {"sender": "Merger", "receiver": "Author", "payload": "one objection, please revise"}
    assert replay(case, [*events, {**decision, "label": "ReviseAuthor"}])["violations"] == 0
    assert replay(case, [*events, {**decision, "label": "ApprovedAuthor", "payload": "approved"}])["violations"] > 0
    assert replay(case, [*events[:-1], {**decision, "label": "ReviseAuthor"}])["violations"] > 0   # one verdict missing


def test_a_failed_guard_check_blocks():
    case = Case.load("agenticpay")
    pay = {"sender": "Buyer", "receiver": "Escrow", "label": "FundEscrow"}
    assert replay(case, [{**pay, "payload": "100.0"}])["violations"] == 0
    assert replay(case, [{**pay, "payload": "-5"}])["violations"] > 0


@pytest.mark.parametrize("name", BENCHMARKS)
def test_recorded_c5_trials_follow_the_contracts(name):
    case = Case.load(name)
    for record in [r for r in load_records(name) if r["arm"] == "localvalid_sched"][:40]:
        events = [{**e, "payload": e["payload"]["preview"]} for e in record["events"] if e["gate_verdict"] == "delivered"]
        assert replay(case, events)["violations"] == 0, record["source"]


def test_replies_are_read_with_or_without_a_code_fence():
    assert parse_action('```json\n{"label": "WAIT"}\n```') == {"label": "WAIT"}
    assert parse_action('Sure: {"label": "WAIT"} done') == {"label": "WAIT"}
    with pytest.raises(ValueError):
        parse_action("I will wait")


@pytest.mark.parametrize("folder", [*(ROOT / "benchmarks" / b for b in BENCHMARKS), ROOT / "examples" / "refund"])
def test_guards_json_is_up_to_date(folder):
    text = (folder / "guards.refn").read_text(encoding="utf-8")
    assert compiler.parse_guards(text) == json.loads((folder / "guards.json").read_text(encoding="utf-8"))


@needs_nuscr
@pytest.mark.parametrize("folder", [*(ROOT / "benchmarks" / b for b in ("sdlc", "finance", "agenticpay")),
                                    ROOT / "examples" / "refund", ROOT / "experiments" / "react18_build_test" / "protocol"])
def test_nuscr_accepts_the_protocol_and_projects_the_same_contracts(folder):
    contracts, stored = compiler.project(folder / "protocol.scr"), Case.load(folder).contracts
    assert set(contracts) == set(stored) and all(compiler.same_contract(contracts[r], stored[r]) for r in stored)


@needs_nuscr
def test_nuscr_rejects_a_missing_branch_notice():
    with pytest.raises(compiler.InvalidProtocol):
        compiler.project(ROOT / "experiments" / "defective_protocols" / "protocols" / "sdlc_bad_devops_not_told.scr")
