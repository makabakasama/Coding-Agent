"""Offline plan, evidence freshness, and delivery contracts."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree

import pytest

from repo_agent.backend.services.task_execution_tools import TaskRepoTools
from repo_agent.core.agent import Agent
from repo_agent.core.check_quality import delivery_verdict, verification_feedback, verification_summary
from repo_agent.core.decisions import Decision
from repo_agent.core.progress import RunProgress
from tests.scripted_model import ScriptedModel
from tests.test_scripted_agent_loop import FIX, TARGET, TEST, check, finish, read, reply, state
from tests.test_task_progress_acceptance import plan_step


def save(folder, **facts):
    (folder / "trial.json").write_text(json.dumps(facts, indent=2), encoding="utf8")


@pytest.mark.parametrize("field,value", [
    ("id", "1invalid"), ("status", "done"), ("evidence_refs", ["ref"] * 9),
    ("extra", 1), ("step_count", 0), ("step_count", 9), ("outcome", "verified")])
def test_PC12_decision_schema(field, value):
    step = plan_step("verify", "Verify")
    if field == "step_count":
        steps = [dict(step, id=f"s{i}") for i in range(value)]
    else:
        steps = [{**step, field: value}]
    with pytest.raises(ValueError):
        if field == "outcome":
            Decision("finish", {"answer": "done", field: value})
        else:
            Decision("update_plan", {"steps": steps, "reason": "initial"})


def observed(p):
    return p.observe("read_file", {"ok": True, "data": {"file": "calc.py"}})


@pytest.mark.parametrize("fault,reason", [
    ("removed", "Keep existing"), ("goal", "Keep existing"), ("duplicate-id", "IDs must be unique"),
    ("active", "At most one"), ("blank-goal", "goals must be nonempty"), ("blank-reason", "nonempty reason"),
    ("foreign", "unique observations"), ("duplicate-ref", "unique observations"),
    ("no-ref", "actual observation"), ("no-blocker", "concrete blocked_reason"),
    ("not-blocked", "Clear blocked_reason")])
def test_PC13_atomic_rejection(tmp_path, fault, reason):
    p = RunProgress()
    local = observed(p)
    a = plan_step("inspect", "Inspect", "completed", [local])
    b = plan_step("verify", "Verify")
    p.update([a, b], "original")
    before = p.snapshot()
    bad = {
        "removed": [a], "goal": [a, dict(b, goal="Replace")], "duplicate-id": [a, b, b],
        "active": [dict(a, status="in_progress"), dict(b, status="in_progress")],
        "blank-goal": [a, b, plan_step("extra", " ")],
        "foreign": [a, dict(b, evidence_refs=[observed(RunProgress())])],
        "duplicate-ref": [a, dict(b, evidence_refs=[local, local])],
        "no-ref": [a, dict(b, status="completed")], "no-blocker": [a, dict(b, status="blocked")],
        "not-blocked": [a, dict(b, blocked_reason="left over")],
    }.get(fault, [a, b])
    proposal = Decision("update_plan", {"steps": bad, "reason": " " if fault == "blank-reason" else "revise"})
    with pytest.raises(ValueError, match=reason) as error:
        p.update(**proposal.args)
    save(tmp_path, before=before, input=proposal.args, error=str(error.value), after=p.snapshot())
    assert p.snapshot() == before and list(p.observations) == [local]


def test_PC14_reopen_and_append(tmp_path):
    p = RunProgress()
    failure = p.observe("read_file", {"ok": False, "error": "File missing"})
    step = plan_step("inspect", "Inspect", "blocked", [failure], "File missing")
    p.update([step], "missing")
    blocked = p.snapshot()
    assert blocked["remaining_step_ids"] == ["inspect"] and blocked["evidence"][0]["ok"] is False
    assert p.completion_issues("completed") and not p.completion_issues("blocked")
    reopened = dict(step, status="in_progress", blocked_reason="")
    p.update([reopened], "retry")
    assert p.snapshot()["current_step_id"] == "inspect"
    success = observed(p)
    done = dict(reopened, status="completed", evidence_refs=[success])
    p.update([done, plan_step("review", "Review")], "append")
    done["evidence_refs"].clear()
    final = p.snapshot()
    assert final["revision"] == 3 and final["remaining_step_ids"] == ["review"]
    assert final["steps"][0] == plan_step("inspect", "Inspect", "completed", [success])
    assert final["evidence"] == [{"id": success, "action": "read_file", "file": "calc.py",
                                  "ok": True, "edit_revision": 0, "check_revision": 0}]
    assert final["steps_model_reported"] and not final["edit_revision"]
    save(tmp_path, blocked=blocked, final=final)


@pytest.mark.parametrize("change", ["scratch", "patchSha256", "environmentSha256"])
def test_PC15_stale_after_recheck(tmp_path, change):
    p = RunProgress()
    versions = {"patchSha256": "patch1", "environmentSha256": "env1"}

    def passed():
        return p.observe("run_tests", {"ok": True, "data": {
            "passed": True, "check_kind": "model_authored_python", **versions,
            "verification": {"level": "needs_review", **versions}}})

    old = passed()
    p.update([plan_step("verify", "Verify", "completed", [old])], "first")
    assert not p.completion_issues("completed", require_check=True)
    if change == "scratch":
        p.observe("replace_lines", {"ok": True, "data": {"applied": True, "artifact_role": "agent_check"}})
        assert (p.check_revision, p.edit_revision, p.last_test_passed) == (1, 0, None)
    else:
        versions[change] = "changed"
    new = passed()
    stale = p.snapshot()
    assert stale["last_test_passed"] is True and stale["stale_evidence_refs"] == [old]
    for outcome in ("completed", "already_satisfied"):
        assert any("earlier" in s for s in p.completion_issues(outcome, require_check=True))
    p.update([plan_step("verify", "Verify", "completed", [new])], "refresh")
    assert not p.completion_issues("completed", require_check=True)
    save(tmp_path, stale=stale, final=p.snapshot())


@pytest.mark.parametrize("status,level", [("failed", "developer_check_failed"),
                                          ("unknown", "verification_incomplete")])
def test_PC16_cross_target_summary(tmp_path, status, level):
    """Synthetic records only. Calculate both real summary and compact feedback."""
    progress = RunProgress()
    records, stages = [], []

    def record(target, outcome):
        item = {"target": target, "checkId": str(len(records)), "patchSha256": "same",
                "environmentSha256": "env", "check_kind": "existing_repository_tests",
                "check_status": outcome, "passed": outcome == "passed"}
        records.append(item)
        summary = verification_summary(records, "same", "inventory", environment_sha256="env")
        feedback = verification_feedback(summary, target)
        progress.observe("run_tests", {"ok": True, "data": {**item, "verification": feedback}}, target=target)
        stages.append({"summary": summary, "feedback": feedback, "progress": progress.snapshot()})
        return summary

    record("A", status)
    pending = record("B", "passed")
    assert pending["level"] == level and progress.last_test_passed is True
    assert {c["target"]: c["status"] for c in pending["checks"]} == {"A": status, "B": "passed"}
    for outcome in ("completed", "already_satisfied"):
        assert any("failure or incomplete" in s for s in progress.completion_issues(outcome, require_check=True))
    for outcome in ("incomplete", "blocked"):
        assert not progress.completion_issues(outcome, require_check=True)
    refreshed = record("A", "passed")
    assert refreshed["level"] == "needs_review" and refreshed["officialGrade"] == "not_run"
    assert not refreshed["semanticCoverageVerified"]
    assert {c["checkId"] for c in refreshed["checks"]} == {"1", "2"}
    for outcome in ("completed", "already_satisfied"):
        assert not progress.completion_issues(outcome, require_check=True)
    assert delivery_verdict("agent_reported_finished", "completed", refreshed)["acceptance_status"] == "needs_review"
    save(tmp_path, records=records, stages=stages)


@pytest.fixture
def run_task(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "calc.py").write_bytes(FIX)
    (root / "test_calc.py").write_bytes(TEST)

    def git(*args):
        return subprocess.check_output(["git", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false",
                                        "-c", "user.name=Fixture", "-c", "user.email=pc@example.invalid",
                                        "-c", f"core.hooksPath={tmp_path / 'no-hooks'}", *args], cwd=root)

    git("init", "-q")
    git("add", ".")
    git("commit", "-qm", "fixture")
    index = git("ls-files", "--stage", "-z")
    contract = {"kind": "fix_bug", "allowedPaths": ["calc.py"], "allowTests": True, "checkTargets": [TARGET]}
    tools = TaskRepoTools(root, contract=contract, test_python=Path(sys.executable), test_junit=True,
                          test_log_dir=tmp_path / "checks", test_env={"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
    tools.require_check_before_completion = True

    def run(script, expected):
        model = ScriptedModel(script)
        agent = Agent(model, tools, trace_dir=tmp_path, max_steps=len(script))
        result = agent.run("Keep add correct for the fixed example")
        events = [json.loads(line) for line in agent.trace_path.read_bytes().splitlines()]
        files = {p.relative_to(root).as_posix(): p.read_bytes().decode() for p in root.rglob("*")
                 if p.is_file() and not {".git", ".pytest_cache"}.intersection(p.relative_to(root).parts)}
        save(tmp_path, requests=model.requests, result=result, files=files, logs=tools.test_log_records)
        model.assert_complete()
        assert files == {"calc.py": expected.decode(), "test_calc.py": TEST.decode()}
        assert git("ls-files", "--stage", "-z") == index
        assert result["status"] == result["execution_status"] == "agent_reported_finished"
        assert result["steps"] == len(script) and result["remaining_decisions"] == 0
        assert result["acceptance_status"] == "needs_review"
        assert events[-1]["type"] == "finish" and events[-1]["progress"] == result["progress"]
        for i, request in enumerate(model.requests):
            assert state(request)["remaining_decisions"] == len(script) - i
        checks = [e for e in events if e.get("action") == "run_tests" and e["type"] == "observation"]
        assert len(checks) == len(tools.test_log_records)
        for event, log in zip(checks, tools.test_log_records, strict=True):
            observation = event["result"]
            data = observation["data"]
            assert observation["ok"] and data["passed"] is True
            assert data["test_log"]["id"] == log["id"]
            meta = json.loads(Path(log["metadata"]).read_bytes())
            assert meta["execution"] == data["execution"]
            assert meta["command"][-1] == TARGET and meta["exit_code"] == 0
            assert data["execution"]["status"] == "exited"
            case, = ElementTree.parse(Path(log["directory"]) / "report.xml").iter("testcase")
            assert case.get("name") == "test_add"
            assert not any(c.tag in ("failure", "error", "skipped") for c in case)
        return model.requests, result, events

    return run


def test_PC17_rechecked_plan_needs_new_reference(run_task):
    def plan(call, key):
        def update(messages):
            ref = reply(messages, call)["observation_id"]
            step = plan_step("verify", "Check add", "completed", [ref])
            return Decision("update_plan", {"steps": [step], "reason": "checked add"}, key)
        return update

    def edit(messages):
        snapshot = reply(messages, "read")["data"]["snapshot_id"]
        return Decision("replace_lines", {"snapshot_id": snapshot, "start": 2, "end": 2,
                                          "new_text": "    return b + a\n"}, "edit")

    raw = FIX.replace(b"a + b", b"b + a")
    requests, result, events = run_task([
        check("old"), plan("old", "initial"), read(), edit, finish("unchecked"),
        check("fresh"), finish("stale"), plan("fresh", "revised"), finish("final")], raw)
    old, fresh = [reply(requests[-1], call) for call in ("old", "fresh")]
    assert old["data"]["test_log"]["id"] != fresh["data"]["test_log"]["id"]
    assert old["observation_id"] != fresh["observation_id"]
    assert reply(requests[4], "edit")["data"]["after_sha256"] == sha256(raw).hexdigest()
    assert state(requests[4])["progress"]["last_test_passed"] is None
    assert "No passing developer check" in reply(requests[5], "unchecked")["error"]
    stale = state(requests[6])["progress"]
    assert stale["last_test_passed"] is True and stale["stale_evidence_refs"] == [old["observation_id"]]
    assert "earlier edit revision" in reply(requests[7], "stale")["error"]
    assert [(e["step"], e["reason"]) for e in events if e["type"] == "finish_rejected"] == [
        (5, "CHECK_REQUIRED"), (7, "PLAN_INCONSISTENT")]
    assert [e["step"] for e in events if e["type"] == "progress_updated"] == [2, 8]
    final = result["progress"]
    assert final["revision"] == 2 and final["edit_revision"] == 1
    assert not final["remaining_step_ids"] and not final["stale_evidence_refs"]
    assert final["steps"][0]["evidence_refs"] == [fresh["observation_id"]]
    fact, = final["evidence"]
    assert fact["id"] == fresh["observation_id"] and fact["test_log_id"] == fresh["data"]["test_log"]["id"]
    assert result["model_reported_outcome"] == "completed" and result["tool_actions"] == 6
    assert result["verified_local_change"] is True and result["last_test_passed"] is True


@pytest.mark.parametrize("outcome", ["already_satisfied", "blocked", "incomplete"])
def test_PC18_no_edit_disclosure(run_task, outcome):
    evidence = "calc.py inspected; no edit requested in this trial"
    script = [finish("empty", outcome=outcome), read()]
    if outcome == "already_satisfied":
        script += [finish("unchecked", outcome=outcome, evidence=evidence), check("current")]
    script.append(finish("final", outcome=outcome, evidence=evidence))
    requests, result, events = run_task(script, FIX)
    reasons = [e["reason"] for e in events if e["type"] == "finish_rejected"]
    assert reasons == ["NO_IMPLEMENTATION_EVIDENCE"] + (["CHECK_REQUIRED"] if outcome == "already_satisfied" else [])
    assert reply(requests[1], "empty")["ok"] is False
    assert result["outcome"] == result["model_reported_outcome"] == outcome
    assert result["evidence"] == evidence and result["progress"]["edit_revision"] == 0
    assert result["last_test_passed"] is (True if outcome == "already_satisfied" else None)
    assert result["verified_local_change"] is False


def test_PC19_unassessed_read(tmp_path):
    tools = TaskRepoTools(tmp_path, contract={"kind": "read_code", "allowedPaths": [],
                                             "allowTests": False, "checkTargets": []})
    model = ScriptedModel([finish()])
    result = Agent(model, tools, trace_dir=tmp_path, max_steps=1).run("Report without editing")
    model.assert_complete()
    save(tmp_path, requests=model.requests, result=result)
    assert result["model_reported_outcome"] == "completed"
    assert result["acceptance_status"] == "not_assessed"
    assert result["last_test_passed"] is None and result["verified_local_change"] is False
