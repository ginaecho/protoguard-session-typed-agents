"""Offline tests of the tool-backed React 18 runner (no Foundry, no Docker)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[3]
for p in (ROOT / "experiments" / "scripts", ROOT / "experiments", ROOT):
    sys.path.insert(0, str(p))

from experiments.rebuttal_bench import react_app_tools as rat  # noqa: E402
from experiments.rebuttal_bench import react_tool_campaign as camp  # noqa: E402
from experiments.rebuttal_bench.react_tool_runner import (  # noqa: E402
    COMMON_CONTRACT, C1C_CONTRACT, remove_web_addresses, strip_output_contract)


class FakeClient:
    """Scripted stand-in for the Foundry AgentsClient used by the runner."""

    def __init__(self, script):
        self.script = {r: list(v) for r, v in script.items()}
        self.views = []
        self._thread_role = {}
        self._last = {}
        self.deleted = []
        self.threads = SimpleNamespace(create=self._create_thread)
        self.messages = SimpleNamespace(create=self._post, list=self._list,
                                        delete=lambda **kw: self.deleted.append(kw))
        self.runs = SimpleNamespace(create_and_process=self._run)

    def _create_thread(self, metadata):
        tid = f"t{len(self._thread_role)}"
        self._thread_role[tid] = metadata["role"]
        return SimpleNamespace(id=tid)

    def _post(self, thread_id, role, content):
        self.views.append((self._thread_role[thread_id], content))
        if role == "assistant":
            self._last[thread_id] = content

    def _run(self, thread_id, agent_id):
        role = self._thread_role[thread_id]
        queue = self.script.get(role) or []
        reply = queue.pop(0) if queue else {"send_to": None, "label": "WAIT", "payload": ""}
        self._last[thread_id] = json.dumps(reply)
        return SimpleNamespace(status="completed",
                               usage=SimpleNamespace(prompt_tokens=10, completion_tokens=2))

    def _list(self, thread_id, order):
        text = SimpleNamespace(value=self._last[thread_id])
        return [SimpleNamespace(id="reply", role="assistant", content=[SimpleNamespace(text=text)])]


def fake_check(files, out_dir=None):
    ok = files == rat.load_workspace("reference")
    return {"artifact_sha256": rat.artifact_sha256(files), "oracle_pass": ok, "status": "complete",
            "summary": "tests_failed=0; build=pass; warnings=0" if ok
            else "tests_failed=5; build=pass; warnings=3", "diagnostics": "fake"}


def msg(to, label, payload="ok", edits=None):
    out = {"send_to": to, "label": label, "payload": payload}
    if edits:
        out["edits"] = edits
    return out


def edits_for(role):
    ref = rat.load_workspace("reference")
    return [{"path": p, "content": ref[p]} for p, o in rat.EDITABLE.items() if o == role]


def prepared(config, tmp_path, script, monkeypatch, **runner_kwargs):
    monkeypatch.setattr(rat, "check_workspace", fake_check)
    runner = camp.make_runner(config, tmp_path, **runner_kwargs)
    if runner._uses_projection:
        from stjp_core.compiler.control_bundle import ProjectedProtocolBundle
        b = ProjectedProtocolBundle.project(runner.active_protocol_path(),
                                            runner.case.protocol_name, runner.case.roles)
        runner._gate_efsms, runner._gate_refn = b.efsms, b.refinements
    runner._client = FakeClient(script)
    runner._role_to_id = {r: r for r in runner.case.roles}
    return runner


class NullEmitter:
    def emit(self, *a, **k):
        return {"violation": None}

    def emit_marker(self, *a, **k):
        pass


HAPPY = {
    "Commander": [msg("Auditor", "Audit"), msg("DepSurgeon", "FixDeps"),
                  msg("ClassSurgeon", "FixClasses"), msg("BatchingFixer", "FixBatching"),
                  msg("TestGuardian", "RunTests"), msg("ClassSurgeon", "StopRework"),
                  msg("TestGuardian", "SignOff")],
    "Auditor": [msg("Commander", "AuditReport", "deps, classes, root, batching, helper")],
    "DepSurgeon": [msg("Commander", "DepsFixed", edits=edits_for("DepSurgeon"))],
    "ClassSurgeon": [msg("Commander", "ClassesFixed", edits=edits_for("ClassSurgeon"))],
    "BatchingFixer": [msg("Commander", "BatchingFixed", edits=edits_for("BatchingFixer"))],
    "TestGuardian": [{"tool": "check", "edits": edits_for("TestGuardian")},
                     msg("Commander", "TestResult", "tests_failed=0; build=pass; warnings=0"),
                     msg("Commander", "Migrated", "tests_failed=0; build=pass; warnings=0")],
}


RR_PROTOCOL = camp.CASE_DIR / "protocols" / "llm_drafts" / "lean_routes" / "v3.scr"
RR_PROMPTS = (ROOT / "experiments" / "rebuttal_bench" / "results" /
              "e5add-20261116" / "lean-routes" / "v3")
RR_ROUTES = {
    "DepSurgeon": [("DepSurgeon", "ReworkDeps"),
                   ("ClassSurgeon", "ClassSkipDeps"), ("BatchingFixer", "BatchingSkipDeps")],
    "ClassSurgeon": [("DepSurgeon", "DepSkipClasses"), ("ClassSurgeon", "ReworkClasses"),
                     ("BatchingFixer", "BatchingSkipClasses")],
    "BatchingFixer": [("DepSurgeon", "DepSkipBatching"), ("ClassSurgeon", "ClassSkipBatching"),
                      ("BatchingFixer", "ReworkBatching")],
    "TestGuardian": [("DepSurgeon", "DepSkipTests"), ("ClassSurgeon", "ClassSkipTests"),
                     ("BatchingFixer", "BatchingSkipTests"), ("TestGuardian", "ReworkTests")],
}
RR_RESPONSES = dict(zip(RR_ROUTES, ["DepsReworked", "ClassesReworked", "BatchingReworked", "TestsReworked"]))


def test_rework_configuration_preparation(tmp_path):
    from stjp_core.compiler.control_bundle import ProjectedProtocolBundle
    bundle = ProjectedProtocolBundle.project(RR_PROTOCOL, "React18Migration", list(HAPPY))
    for config, gate, schedule in (("C3", False, "roundrobin"), ("C4", True, "roundrobin"),
                                    ("C5", True, "efsm")):
        runner = camp.make_runner(config, tmp_path / config,
                                  protocol_path=RR_PROTOCOL, prompts_dir=RR_PROMPTS)
        assert runner._gate == gate and runner._schedule == schedule
        assert runner.active_protocol_path() == RR_PROTOCOL
        assert runner.case.max_steps == 44
        assert runner.output_contract == COMMON_CONTRACT
        for role in runner.case.roles:
            assert runner._builder(runner.case, role, protocol_bundle=bundle) == (
                RR_PROMPTS / f"{role}.installed.system.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("owner", list(RR_ROUTES))
@pytest.mark.parametrize("wrong_owner", [False, True])
def test_rework_routes_gate_and_ownership(owner, wrong_owner, tmp_path, monkeypatch):
    import copy
    script = copy.deepcopy(HAPPY)
    script["Commander"] = script["Commander"][:5]
    script["Commander"] += [msg(to, label) for to, label in RR_ROUTES[owner]]
    script["Commander"] += [msg("TestGuardian", "RunTests"), msg("DepSurgeon", "StopDepsRework"),
                             msg("ClassSurgeon", "StopClassRework"), msg("BatchingFixer", "StopBatchingRework"),
                             msg("TestGuardian", "SignOff")]
    if owner != "TestGuardian":
        script[owner][0].pop("edits")
    repair = edits_for(owner)
    if wrong_owner:
        foreign = "ClassSurgeon" if owner != "ClassSurgeon" else "DepSurgeon"
        repair += edits_for(foreign)
    response = msg("Commander", RR_RESPONSES[owner], edits=repair)
    red = msg("Commander", "TestResult", "tests_failed=1; build=pass; warnings=0")
    green = msg("Commander", "TestResult", "tests_failed=0; build=pass; warnings=0")
    final = msg("Commander", "Migrated", "tests_failed=0; build=pass; warnings=0")
    final["final"] = True
    script["TestGuardian"] = ([red, response, green, final] if owner == "TestGuardian"
                              else [script["TestGuardian"][0], red, green, final])
    if owner != "TestGuardian":
        script[owner].append(response)
    runner = prepared("C5", tmp_path, script, monkeypatch,
                      protocol_path=RR_PROTOCOL, prompts_dir=RR_PROMPTS)
    result = runner.run_attempt(200, 1, "standard", NullEmitter())
    if wrong_owner:
        assert result.extra["edit_rejections"] >= 1
        assert not any(e.label == RR_RESPONSES[owner] for e in result.events)
        assert not result.extra["final_check"]["oracle_pass"]
    else:
        assert result.extra["gated"] == 0
        assert any(e.label == RR_RESPONSES[owner] for e in result.events)
        assert result.events[-1].label == "Migrated"
        assert result.extra["stop_reason"] == "completed"
        assert [e.label for e in result.events][-5:] == [
            "StopDepsRework", "StopClassRework", "StopBatchingRework", "SignOff", "Migrated"]
        assert result.extra["final_check"]["oracle_pass"]


def test_rework_routes_refuse_finish_on_red(tmp_path, monkeypatch):
    import copy
    script = copy.deepcopy(HAPPY)
    script["Commander"] = script["Commander"][:5] + [msg("DepSurgeon", "StopDepsRework")]
    script["TestGuardian"] = [msg("Commander", "TestResult", "tests_failed=1; build=pass; warnings=0")]
    runner = prepared("C5", tmp_path, script, monkeypatch,
                      protocol_path=RR_PROTOCOL, prompts_dir=RR_PROMPTS)
    result = runner.run_attempt(200, 1, "standard", NullEmitter())
    assert result.extra["gated"] >= 1
    assert not any(e.label in {"StopDepsRework", "StopClassRework", "SignOff", "Migrated"}
                   for e in result.events)


@pytest.mark.parametrize("owner", list(RR_ROUTES))
def test_rework_routes_require_finish_on_green(owner, tmp_path, monkeypatch):
    import copy
    script = copy.deepcopy(HAPPY)
    script["Commander"] = script["Commander"][:5] + [msg(*RR_ROUTES[owner][0])]
    runner = prepared("C5", tmp_path, script, monkeypatch,
                      protocol_path=RR_PROTOCOL, prompts_dir=RR_PROMPTS)
    result = runner.run_attempt(200, 1, "standard", NullEmitter())
    assert result.extra["gated"] >= 1
    assert not any(e.label == RR_ROUTES[owner][0][1] for e in result.events)


V4_PROTOCOL = RR_PROTOCOL.parent.parent / "all_owners" / "v4.scr"
V4_PROMPTS = RR_PROMPTS.parent.parent / "v4-routes" / "v4"
V4_OWNERS = ["DepSurgeon", "ClassSurgeon", "BatchingFixer", "TestGuardian"]
V4_LABELS = ["ReworkDeps", "ReworkClasses", "ReworkBatching", "ReworkTests"]


def all_owner_script(rounds=1, broken_owner="TestGuardian", wrong_owner=False):
    import copy
    script = copy.deepcopy(HAPPY)
    if broken_owner != "TestGuardian":
        script[broken_owner][0].pop("edits")
    script["Commander"] = script["Commander"][:5]
    script["TestGuardian"] = []
    for cycle in range(rounds):
        script["TestGuardian"].append(msg("Commander", "TestResult",
                                          "tests_failed=1; build=pass; warnings=0"))
        for owner, label in zip(V4_OWNERS, V4_LABELS):
            script["Commander"].append(msg(owner, label))
            edits = edits_for(owner) if owner == broken_owner and cycle == rounds - 1 else None
            if edits and wrong_owner:
                edits += edits_for("ClassSurgeon" if owner != "ClassSurgeon" else "DepSurgeon")
            script[owner].append(msg("Commander", RR_RESPONSES[owner],
                                     "repaired" if edits else "nothing changed", edits=edits))
        script["Commander"].append(msg("TestGuardian", "RunTests"))
    script["Commander"] += [msg("DepSurgeon", "StopDepsRework"),
                             msg("ClassSurgeon", "StopClassRework"),
                             msg("BatchingFixer", "StopBatchingRework"),
                             msg("TestGuardian", "SignOff")]
    script["TestGuardian"] += [msg("Commander", "TestResult", "tests_failed=0; build=pass; warnings=0"),
                               {**msg("Commander", "Migrated", "tests_failed=0; build=pass; warnings=0"),
                                "final": True}]
    if broken_owner != "TestGuardian":
        script["TestGuardian"].insert(0, {"tool": "check", "edits": edits_for("TestGuardian")})
    return script


@pytest.mark.parametrize("owner", V4_OWNERS)
@pytest.mark.parametrize("wrong_owner", [False, True])
def test_v4_all_owners_sequential_gate_and_ownership(owner, wrong_owner, tmp_path, monkeypatch):
    runner = prepared("C5", tmp_path, all_owner_script(broken_owner=owner, wrong_owner=wrong_owner),
                      monkeypatch, protocol_path=V4_PROTOCOL, prompts_dir=V4_PROMPTS)
    result = runner.run_attempt(202, 1, "standard", NullEmitter())
    if wrong_owner:
        assert result.extra["edit_rejections"] >= 1
        assert not result.extra["final_check"]["oracle_pass"]
        return
    assert result.extra["gated"] == 0
    assert result.extra["stop_reason"] == "completed"
    assert result.extra["final_check"]["oracle_pass"]
    assert len(result.events) == 25
    assert [e.label for e in result.events][10:18] == [
        "ReworkDeps", "DepsReworked", "ReworkClasses", "ClassesReworked",
        "ReworkBatching", "BatchingReworked", "ReworkTests", "TestsReworked"]
    assert [e.label for e in result.events][-5:] == [
        "StopDepsRework", "StopClassRework", "StopBatchingRework", "SignOff", "Migrated"]


@pytest.mark.parametrize("rounds,completed", [(2, True), (3, False)])
def test_v4_two_repairs_fit_but_third_exhausts_unchanged_limit(rounds, completed, tmp_path, monkeypatch):
    runner = prepared("C5", tmp_path, all_owner_script(rounds=rounds), monkeypatch,
                      protocol_path=V4_PROTOCOL, prompts_dir=V4_PROMPTS)
    result = runner.run_attempt(202, 1, "standard", NullEmitter())
    assert result.extra["final_check"]["oracle_pass"]
    assert runner.case.max_steps == 44
    assert result.extra["stop_reason"] == ("completed" if completed else "max_steps_exhausted")
    assert len(result.events) == (35 if completed else 44)
    assert result.events[-1].label == ("Migrated" if completed else "SignOff")


@pytest.mark.parametrize("summary", [
    "tests_failed=1; build=pass; warnings=0",
    "tests_failed=0; build=fail; warnings=0",
    "tests_failed=0; build=pass; warnings=1",
    "tests_failed=0; build=pass; warnings=0",
])
def test_v4_binary_choice_enforces_exact_e5_rule(summary, tmp_path, monkeypatch):
    import copy
    script = copy.deepcopy(HAPPY)
    green = summary == "tests_failed=0; build=pass; warnings=0"
    script["Commander"] = script["Commander"][:5] + [
        msg("DepSurgeon", "ReworkDeps" if green else "StopDepsRework")]
    script["TestGuardian"] = [msg("Commander", "TestResult", summary)]
    runner = prepared("C5", tmp_path, script, monkeypatch,
                      protocol_path=V4_PROTOCOL, prompts_dir=V4_PROMPTS)
    result = runner.run_attempt(202, 1, "standard", NullEmitter())
    assert result.extra["gated"] >= 1
    assert not any(e.label in {"ReworkDeps", "StopDepsRework"} for e in result.events)


def test_v4_has_only_repair_or_finish_choice_and_preserves_initial_phases():
    text = V4_PROTOCOL.read_text()
    assert text.count("choice at Commander") == 1 and text.count("} or {") == 1
    previous = RR_PROTOCOL.read_text()
    assert text[text.index("    Audit("):text.index("    rec TestLoop")] == (
        previous[previous.index("    Audit("):previous.index("    rec TestLoop")])
    from stjp_core.compiler.control_bundle import ProjectedProtocolBundle
    bundle = ProjectedProtocolBundle.project(V4_PROTOCOL, "React18Migration", list(HAPPY))
    for role in HAPPY:
        runner = camp.make_runner("C5", V4_PROMPTS, protocol_path=V4_PROTOCOL, prompts_dir=V4_PROMPTS)
        assert runner.output_contract == COMMON_CONTRACT
        assert runner._builder(runner.case, role, protocol_bundle=bundle) == (
            V4_PROMPTS / f"{role}.installed.system.md").read_text(encoding="utf-8")


def test_contract_stanza_removed_only():
    stored = (camp.PAPER_PROMPTS / "localvalid_gate" / "TestGuardian.system.md").read_text(encoding="utf-8")
    out = strip_output_contract(stored)
    assert "Use EXACTLY these keys" not in out
    assert "Payload guards (HARD" in out and "Use ONLY labels and peers" in out


def test_c5_happy_path_commits_edits_and_checks(tmp_path, monkeypatch):
    runner = prepared("C5", tmp_path, HAPPY, monkeypatch)
    res = runner.run_attempt(0, 1, "standard", NullEmitter())
    assert res.extra["stop_reason"] == "completed"
    assert [e.label for e in res.events][-1] == "Migrated"
    assert res.extra["final_check"]["oracle_pass"] is True
    assert res.extra["checks"] and res.extra["checks"][-1]["oracle_pass"]
    assert res.extra["checks"][0]["trigger"] == "commander_to_testguardian"
    tg_views = [v for r, v in runner._client.views if r == "TestGuardian"]
    assert any("Latest real check #" in v for v in tg_views)
    assert all(COMMON_CONTRACT in v for _, v in runner._client.views)


def test_gate_rejection_leaves_workspace_unchanged(tmp_path, monkeypatch):
    script = {"Commander": [msg("Auditor", "Audit")],
              "DepSurgeon": [msg("Commander", "DepsFixed", edits=edits_for("DepSurgeon"))]}
    runner = prepared("C4", tmp_path, script, monkeypatch)
    res = runner.run_attempt(0, 1, "standard", NullEmitter())
    assert res.extra["gated"] >= 1
    assert res.extra["final_files"] == rat.load_workspace("legacy")


def test_foreign_file_edit_rejected(tmp_path, monkeypatch):
    script = {"Commander": [msg("Auditor", "Audit", edits=edits_for("DepSurgeon"))]}
    runner = prepared("C1", tmp_path, script, monkeypatch)
    res = runner.run_attempt(0, 1, "standard", NullEmitter())
    assert res.extra["edit_rejections"] == 1
    assert res.extra["final_files"] == rat.load_workspace("legacy")
    assert not res.events or res.events[0].label != "Audit"


def test_final_flag_ends_c1_session(tmp_path, monkeypatch):
    signoff = msg("Commander", "SignOff", "tests_failed=0; build=pass; warnings=0")
    signoff["final"] = True
    runner = prepared("C1", tmp_path, {"TestGuardian": [signoff]}, monkeypatch)
    res = runner.run_attempt(0, 1, "standard", NullEmitter())
    assert res.extra["stop_reason"] == "final_flag"
    assert res.extra["deliveries"][-1]["final"] is True


def test_same_task_capsule_in_c1_and_c5(tmp_path, monkeypatch):
    first = {}
    for cfg in ("C1", "C5"):
        runner = prepared(cfg, tmp_path / cfg, {"Commander": [msg("Auditor", "Audit")]}, monkeypatch)
        runner.run_attempt(0, 1, "standard", NullEmitter())
        view = next(v for r, v in runner._client.views if r == "Commander")
        first[cfg] = view[view.index("Shared task"):view.index("Current workspace")]
    assert first["C1"] == first["C5"]


def test_c3_observes_without_gating_or_hints(tmp_path, monkeypatch):
    script = {"DepSurgeon": [msg("Commander", "DepsFixed", edits=edits_for("DepSurgeon"))]}
    runner = prepared("C3", tmp_path, script, monkeypatch)
    result = runner.run_attempt(0, 1, "standard", NullEmitter())
    assert runner._uses_projection and runner._protocol_aware
    assert not runner._gate and runner._schedule == "roundrobin"
    assert result.extra["deliveries"][0]["sender"] == "DepSurgeon"
    assert result.extra["final_files"]["package.json"] == rat.load_workspace("reference")["package.json"]
    assert all("Protocol status:" not in view for _, view in runner._client.views)
    for role in runner.case.roles:
        assert runner._builder(runner.case, role) == camp.make_runner(
            "C4", tmp_path)._builder(runner.case, role)


def test_c1c_requires_commander_final_after_tg_final(tmp_path, monkeypatch):
    early = {**msg("Auditor", "Complete"), "final": True}
    signoff = {**msg("Commander", "Migrated"), "final": True}
    confirm = {**msg("TestGuardian", "Confirmed"), "final": True}
    runner = prepared("C1C", tmp_path, {
        "Commander": [early, msg("TestGuardian", "MoreWork"), confirm],
        "TestGuardian": [signoff],
    }, monkeypatch)
    result = runner.run_attempt(0, 1, "standard", NullEmitter())
    dl = result.extra["deliveries"]
    assert result.extra["stop_reason"] == "commander_confirmation"
    assert [d["label"] for d in dl] == ["Complete", "Migrated", "MoreWork", "Confirmed"]
    assert [d["commander_confirmation"] for d in dl] == [False, False, False, True]
    assert [d["final"] for d in dl] == [False, True, False, False]
    assert runner.output_contract == C1C_CONTRACT
    assert all(C1C_CONTRACT in v for _, v in runner._client.views)


@pytest.mark.parametrize("text", [
    "https://react.dev/link/warning", "www.react.dev/help", "react.dev/warnings",
    "http://localhost:3000/path", "https://example.com/a?b=c",
])
def test_web_addresses_removed(text):
    assert remove_web_addresses(f"Read {text} now") == "Read [link] now"
    assert remove_web_addresses("src/App.jsx react-dom 18.3.1") == "src/App.jsx react-dom 18.3.1"


def test_model_boundary_removes_task_check_and_reply_addresses(tmp_path, monkeypatch):
    check = fake_check
    runner = prepared("C1", tmp_path, {
        "Commander": [msg("TestGuardian", "Check")],
        "TestGuardian": [{**msg("Commander", "Done", "See https://react.dev/help"), "final": True}],
    }, monkeypatch)
    monkeypatch.setattr(rat, "check_workspace", lambda *a, **k: {
        **check(*a, **k), "diagnostics": "warning https://react.dev/link/warning"})
    runner.task_text += "\nRead https://example.com/task"
    result = runner.run_attempt(0, 1, "standard", NullEmitter())
    assert all("https://" not in v and "[link]" in v for _, v in runner._client.views)
    assert result.extra["deliveries"][-1]["payload"] == "See [link]"
    assert runner._client.deleted


def test_stored_system_prompt_addresses_removed_before_install(tmp_path):
    from experiments.rebuttal_bench.react_tool_runner import stored_prompt_builder
    (tmp_path / "Commander.system.md").write_text("See https://react.dev/help\n", encoding="utf-8")
    assert stored_prompt_builder(tmp_path)(None, "Commander") == "See [link]\n"
