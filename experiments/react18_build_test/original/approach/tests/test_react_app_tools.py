import json
import os
from pathlib import Path
import shutil
import uuid

import pytest

from experiments.rebuttal_bench import react_app_tools as tools


@pytest.fixture
def run_dir():
    # Evidence goes under the fixture's git-ignored verification/runs, not a system temp dir.
    path = tools.FIXTURE / "verification" / "runs" / f"pytest-{uuid.uuid4().hex[:8]}"
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_artifact_hash_is_canonical_and_order_independent():
    files = {"src/b.js": "b", "package.json": "{}\n", "src/ä.js": "ü"}
    reordered = dict(reversed(list(files.items())))
    assert tools.artifact_sha256(files) == tools.artifact_sha256(reordered)
    rows = [[p, len(files[p].encode()), tools.sha256(files[p].encode())] for p in sorted(files)]
    expected = tools.sha256(json.dumps(rows, separators=(",", ":")).encode())
    assert tools.artifact_sha256(files) == expected
    assert tools.artifact_sha256({**files, "src/b.js": "b "}) != expected


def test_workspaces_cover_exactly_the_owned_and_read_only_files():
    expected = set(tools.EDITABLE) | set(tools.READ_ONLY)
    assert set(tools.EDITABLE.values()) == set(tools.SPECIALISTS)
    for kind in ("legacy", "reference"):
        files = tools.load_workspace(kind)
        assert set(files) == expected
        assert all(len(text.encode()) < 6 * 1024 for text in files.values())
    legacy, reference = tools.load_workspace("legacy"), tools.load_workspace("reference")
    assert all(legacy[p] == reference[p] for p in tools.READ_ONLY)
    assert all(legacy[p] != reference[p] for p in tools.EDITABLE)
    assert tools.deps_ok(reference) and not tools.deps_ok(legacy)


def test_controls_and_reversions_only_touch_editable_files():
    reference = tools.load_workspace("reference")
    for name in tools.CONTROLS:
        changed = {p for p, text in tools.apply_control(name).items() if reference[p] != text}
        assert changed and changed <= set(tools.EDITABLE), name
    for role in tools.SPECIALISTS:
        changed = {p for p, text in tools.specialist_reversion(role).items() if reference[p] != text}
        assert changed == {p for p, owner in tools.EDITABLE.items() if owner == role}


def test_read_only_files_are_forced_and_unknown_paths_ignored():
    files = tools.load_workspace("reference")
    files["src/stockStore.js"] = "export const tampered = 1;"
    files["../escape.js"] = "x"
    files["src/extra.js"] = "x"
    effective, modified, ignored = tools._effective_files(files)
    assert effective["src/stockStore.js"] == tools.load_workspace("legacy")["src/stockStore.js"]
    assert modified == ["src/stockStore.js"]
    assert ignored == ["../escape.js", "src/extra.js"]
    assert set(effective) == set(tools.EDITABLE) | set(tools.READ_ONLY)


def test_candidate_runs_only_in_an_isolated_container():
    command = tools._docker_command("sha256:abc", Path("input"), "n", "test")
    for flag in ("--network=none", "--read-only", "--cap-drop=ALL", "--user=65534:65534",
                 "--security-opt=no-new-privileges", "--memory=512m", "--cpus=1",
                 "--pids-limit=128"):
        assert flag in command
    assert command[command.index("--mount") + 1].endswith("target=/input,readonly")
    assert command[-3:] == ["sha256:abc", "node", "/opt/fixture/test-driver.cjs"]
    with pytest.raises(ValueError):
        tools._docker_command("sha256:abc", Path("input"), "n", "npm run test")


def test_result_block_uses_last_complete_block():
    fake = '@@B@@{"x": 1}@@E@@ candidate noise @@B@@{"x": 2}@@E@@'
    assert tools._block(fake, "@@B@@", "@@E@@") == {"x": 2}
    assert tools._block('@@B@@{"x": 1}', "@@B@@", "@@E@@") is None


def test_timeout_never_yields_a_pass(monkeypatch, run_dir):
    monkeypatch.setattr(tools, "_image_id", lambda: "sha256:test")
    monkeypatch.setattr(tools, "_run_container", lambda *a, **k: (None, True))
    evidence = tools.check_workspace(tools.load_workspace("reference"), out_dir=run_dir)
    assert evidence["status"] == "timeout"
    assert evidence["oracle_pass"] is False
    assert evidence["summary"] == "tests_failed=12; build=fail; warnings=0"
    assert (run_dir / "evidence.json").exists()


INTEGRATION = pytest.mark.skipif(os.environ.get("REACT_APP_TOOLS_INTEGRATION") != "1",
                                 reason="Requires Docker and the trusted checker image")


@INTEGRATION
def test_reference_passes_and_legacy_fails(run_dir):
    reference = tools.check_workspace(tools.load_workspace("reference"), out_dir=run_dir)
    assert reference["oracle_pass"] is True, reference["diagnostics"]
    assert reference["warnings"]["total"] == 0
    assert reference["tests"]["passed_ids"] == tools.required_ids()
    assert reference["summary"] == "tests_failed=0; build=pass; warnings=0"
    saved = tools._read_tree(run_dir / "input")
    assert tools.artifact_sha256(saved) == reference["artifact_sha256"]
    legacy = tools.check_workspace(tools.load_workspace("legacy"))
    assert legacy["build"]["exit_code"] == 0
    assert legacy["oracle_pass"] is False
    assert legacy["warnings"]["total"] > 0


@INTEGRATION
@pytest.mark.parametrize("name", tools.CONTROLS)
def test_every_control_fails(name):
    evidence = tools.check_workspace(tools.apply_control(name))
    assert evidence["status"] == "complete"
    assert evidence["oracle_pass"] is False


@INTEGRATION
@pytest.mark.parametrize("role", tools.SPECIALISTS)
def test_every_specialist_reversion_fails(role):
    evidence = tools.check_workspace(tools.specialist_reversion(role))
    assert evidence["status"] == "complete"
    assert evidence["oracle_pass"] is False
    assert evidence["tests"]["failed_ids"]
