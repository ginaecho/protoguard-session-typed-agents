import json
from pathlib import Path

import pytest

from experiments.rebuttal_bench.fsm_replacement import build_plan, combine, validate_judgments


def baseline(tmp_path):
    root = tmp_path / "baseline"
    for number in range(3):
        trial = root / "model" / "finance" / "ep01" / "trials" / f"standard-r{number:02d}"
        trial.mkdir(parents=True)
        value = {"outcome": "controller_terminal", "usage_complete": True, "tokens": 5,
                 "calls": 1, "seconds": 2,
                 "model": "model", "case": "finance", "scenario": None,
                 "repetition": number, "artifact_sha256": "f" * 64,
                 "attempt_results": [{"outcome": "controller_terminal", "queued_seconds": 1}]}
        if number == 0:
            value["attempt_results"].insert(0, {"outcome": "runtime_budget_exhausted", "queued_seconds": 0})
        if number == 1:
            value["usage_complete"] = False
        (trial / "result.json").write_text(json.dumps(value))
    return root


def test_plan_selects_earlier_budget_stops_and_unknown_usage_not_controller_failures(tmp_path):
    root = baseline(tmp_path)
    path = root / "model" / "finance" / "ep01" / "trials" / "standard-r02" / "result.json"
    value = json.loads(path.read_text())
    value["outcome"] = "authored_controller_error"
    path.write_text(json.dumps(value))
    plan = build_plan(root, expected=3)
    assert len(plan["slots"]) == 3
    assert [s["reasons"] for s in plan["slots"]] == [
        ["runtime_budget"], ["incomplete_usage"], []]


def test_combine_refuses_gaps_and_keeps_superseded_evidence(tmp_path):
    root = baseline(tmp_path)
    plan = build_plan(root, expected=3)
    replacement = tmp_path / "replacement"
    replacement.mkdir()
    with pytest.raises(ValueError, match="Missing replacement"):
        combine(plan, root, replacement)
    for slot in plan["slots"]:
        if slot["reasons"]:
            target = replacement / slot["runtime_relative"] / "result.json"
            target.parent.mkdir(parents=True)
            original = json.loads((root / slot["original_relative"] / "result.json").read_text())
            target.write_text(json.dumps({**original, "outcome": "controller_terminal", "usage_complete": True}))
    combined = combine(plan, root, replacement)
    assert len(combined["slots"]) == 3
    assert sum(s["selected_generation"] == "replacement" for s in combined["slots"]) == 2
    assert all(s["original_sha256"] for s in combined["slots"])
    original = root / plan["slots"][0]["original_relative"] / "result.json"
    original.write_text("{}")
    with pytest.raises(ValueError, match="Original result changed"):
        combine(plan, root, replacement)


def test_invalid_or_missing_judgments_cannot_be_published():
    with pytest.raises(ValueError, match="validation"):
        validate_judgments({"case": [{"item": "bad"}]}, {"one"}, {"one"})
    with pytest.raises(ValueError, match="coverage"):
        validate_judgments({}, {"one", "two"}, {"one"})
    validate_judgments({}, {"one"}, {"one"})


def test_packaging_replaces_exact_slots_and_never_overwrites_the_baseline(tmp_path):
    import hashlib
    import zipfile
    from experiments.rebuttal_bench.fsm_package import assemble

    root = baseline(tmp_path)
    plan = build_plan(root, expected=3)
    for path in root.glob("*/*/ep*/trials/*"):
        call = path / "attempt-00" / "calls" / "call-001"
        call.mkdir(parents=True)
        (call / "intent.json").write_text("{}")
        (call / "response.json").write_text(json.dumps({"usage": {
            "input_tokens": 3, "output_tokens": 2, "total_tokens": 5,
            "input_tokens_details": {"cached_tokens": 1}}}))
    original_zip = tmp_path / "original.zip"
    hashes = {}
    with zipfile.ZipFile(original_zip, "w") as archive:
        for path in root.rglob("*.json"):
            name = "runs/" + path.relative_to(root).as_posix()
            data = path.read_bytes()
            hashes[name] = hashlib.sha256(data).hexdigest()
            archive.writestr(name, data)
    (root / "zip-member-sha256.json").write_text(json.dumps(hashes))
    replacements = tmp_path / "new"
    for slot in plan["slots"]:
        if slot["reasons"]:
            target = replacements / slot["runtime_relative"] / "result.json"
            target.parent.mkdir(parents=True)
            original = json.loads((root / slot["original_relative"] / "result.json").read_text())
            target.write_text(json.dumps({**original, "outcome": "controller_terminal",
                                          "usage_complete": True, "tokens": 7}))
            call = target.parent / "attempt-00" / "calls" / "call-001"
            call.mkdir(parents=True)
            (call / "intent.json").write_text("{}")
            (call / "response.json").write_text(json.dumps({"usage": {
                "input_tokens": 5, "output_tokens": 2, "total_tokens": 7,
                "input_tokens_details": {"cached_tokens": 1}}}))
    destination = tmp_path / "revision"
    combined = assemble(plan, root, original_zip, replacements, destination)
    assert len(list((destination / "runs").glob("*/*/ep*/trials/*/result.json"))) == 3
    assert all(not Path(s["result_path"]).is_absolute() for s in combined["slots"])
    acquisition = json.loads((destination / "acquisition.json").read_text())
    assert acquisition["superseded_recorded_tokens"] == 10
    assert acquisition["replacement_recorded_tokens"] == 14
    assert sum(s["usage"]["total_tokens"] for s in combined["slots"]) == 19
    assert json.loads((root / plan["slots"][1]["original_relative"] / "result.json").read_text())[
        "usage_complete"] is False
    with pytest.raises(ValueError, match="destination already exists"):
        assemble(plan, root, original_zip, replacements, destination)


def test_combine_refuses_a_result_from_the_wrong_controller(tmp_path):
    root = baseline(tmp_path)
    plan = build_plan(root, expected=3)
    replacements = tmp_path / "replacement"
    for slot in plan["slots"]:
        if slot["reasons"]:
            value = json.loads((root / slot["original_relative"] / "result.json").read_text())
            value.update(usage_complete=True, artifact_sha256="wrong-controller")
            path = replacements / slot["runtime_relative"] / "result.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="artifact_sha256 binding differs"):
        combine(plan, root, replacements)
