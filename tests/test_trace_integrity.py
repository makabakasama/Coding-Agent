"""Offline trace ownership, recording boundaries and export evidence."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree
from types import SimpleNamespace

import pytest

from repo_agent.backend.services.task_execution import RecordedAgent
from repo_agent.core.agent import Agent
from repo_agent.core.tools import RepoTools
from repo_agent.experimentation.experiment_artifacts import export_run_artifacts
from repo_agent.experimentation.experiments import _files
from repo_agent.infrastructure import redaction
from tests.scripted_model import ScriptedModel
from tests.test_scripted_agent_loop import BUG, FIX, TEST, check, finish, read, repair, reply


def digest(data):
    return sha256(data).hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, indent=2), encoding="utf8")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "calc.py").write_bytes(BUG)
    return root


@pytest.mark.parametrize("reuse", [False, True], ids=["distinct", "same"])
@pytest.mark.parametrize("first", ["finish", "limit", "error"])
def test_TI01_ownership(tmp_path, repo, first, reuse):
    end = {"finish": finish("end-A", answer="answer-A"), "limit": read("again-A"),
           "error": RuntimeError("failure-A")}[first]
    model = ScriptedModel([read("read-A"), end, read("read-B"), finish("end-B", answer="answer-B")])
    tools = RepoTools(repo)
    directory = tmp_path / "agent"
    agent = Agent(model, tools, trace_dir=directory, max_steps=2)
    reserved = agent.trace_path  # ExperimentRunner records this before run.
    a = agent.run("task-A")
    path = Path(a["trace"])
    frozen = path.read_bytes()
    (tmp_path / "frozen.jsonl").write_bytes(frozen)
    current = agent.trace_path
    if not reuse:
        agent = Agent(model, tools, trace_dir=directory, max_steps=2)
    b = agent.run("task-B")
    other = Path(b["trace"])
    after, latest = path.read_bytes(), other.read_bytes()
    checks = {
        "reserved": reserved == path == current,
        "new_path": path != other and other.parent == directory and other == agent.trace_path,
        "unchanged": after == frozen,
        "first_only": b"task-A" in after and b"task-B" not in after,
        "second_only": b"task-B" in latest and b"task-A" not in latest,
    }
    save(tmp_path / "trial.json", dict(reserved=str(reserved), results=[a, b], checks=checks,
                                      hashes=list(map(digest, (frozen, after, latest))),
                                      requests=model.requests))
    model.assert_complete()
    for marker, raw, result, terminal, requests in (
            ("A", frozen, a, first, model.requests[:2]), ("B", latest, b, "finish", model.requests[2:])):
        events = [json.loads(line) for line in raw.splitlines()]
        assert result["status"] == {"finish": "agent_reported_finished", "limit": "step_limit",
                                    "error": "error"}[terminal]
        assert result["steps"] == 2 and result["remaining_decisions"] == 0
        assert result["tool_actions"] == (2 if terminal == "limit" else 1)
        tail = events[-1]
        assert tail["type"] == terminal and tail["progress"] == result["progress"]
        assert tail["budget"] == dict(used_decisions=2, remaining_decisions=0, max_decisions=2)
        if terminal == "finish":
            assert tail["answer"] == result["answer"] == "answer-" + marker
            assert tail["verified_local_change"] is result["verified_local_change"] is False
        if terminal == "error":
            assert tail["error"] == result["reason"] and "failure-A" in tail["error"]
        if marker == "B":
            assert all(checks.values()), checks
        expected = ["start", "context", "decision", "observation", "context"]
        expected += {"finish": ["decision"], "limit": ["decision", "observation"], "error": []}[terminal]
        assert [e["type"] for e in events] == expected + [terminal]
        assert events[0]["task"] == "task-" + marker
        assert events[2]["tool_call_id"] == "read-" + marker
        assert events[3]["result"] == reply(requests[1], "read-" + marker)
        assert events[3]["result"]["data"]["sha256"] == digest(BUG)
        for event, messages in zip((events[1], events[4]), requests, strict=True):
            assert event["context"]["input_sha256"] == digest(
                json.dumps(messages, ensure_ascii=False, sort_keys=True).encode())


def test_TI02_recording_boundary(tmp_path, repo, monkeypatch):
    secret = "synthetic-marker-7123"
    monkeypatch.setattr(redaction, "read_dotenv", lambda: {})
    monkeypatch.setattr(redaction, "os", SimpleNamespace(environ={"TI_KEY": secret}))
    (repo / "calc.py").write_text(secret, encoding="utf8")
    callbacks = []
    for cls in (Agent, RecordedAgent):
        model = ScriptedModel([read(), finish(answer=secret)])
        kwargs = {} if cls is Agent else dict(redactor=redaction.Redactor(), recorder=callbacks.append)
        agent = cls(model, RepoTools(repo), trace_dir=tmp_path, **kwargs)
        result = agent.run(secret)
        model.assert_complete()
        raw = agent.trace_path.read_text(encoding="utf8")
        events = [json.loads(line) for line in raw.splitlines()]
        save(tmp_path / (cls.__name__ + ".json"), dict(result=result, requests=model.requests, events=callbacks))
        assert result["answer"] == secret and secret in json.dumps(reply(model.requests[1], "read"))
        marker = secret if cls is Agent else "[REDACTED]"
        assert events[0]["task"] == events[-1]["answer"] == marker
        assert marker in json.dumps(events[3]["result"])
        assert events[0]["repo"] == str(repo)
    assert secret not in raw and secret not in json.dumps(callbacks)
    assert [e["type"] for e in callbacks] == [e["type"] for e in events]
    assert callbacks[3]["feedback"]["observationId"] == events[3]["result"]["observation_id"]
    assert "result" not in callbacks[3] and "answer" not in callbacks[-1]


@pytest.mark.parametrize("variant", ["valid", "broken", "missing_edit", "missing_finish"])
def test_TI03_export(tmp_path, repo, variant):
    def git(*args):
        return subprocess.check_output(["git", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false",
                                        "-c", "user.name=Fixture", "-c", "user.email=ti@example.invalid",
                                        "-c", f"core.hooksPath={tmp_path / 'no-hooks'}", *args], cwd=repo)

    (repo / "test_calc.py").write_bytes(TEST)
    git("add", ".")
    git("commit", "-qm", "fixture")
    inventory = tmp_path / "baseline-files.json"
    save(inventory, _files(repo))
    manifest = tmp_path / "manifest.json"
    baseline = dict(manifest=str(manifest), workspace=str(repo), base_commit=git("rev-parse", "HEAD").decode().strip(),
                    baseline_files_sha256=digest(inventory.read_bytes()))
    save(manifest, baseline)
    tools = RepoTools(repo, allow_writes=True, allow_tests=True, test_python=Path(sys.executable),
                      test_env={"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}, test_junit=True,
                      test_log_dir=tmp_path / "checks")
    model = ScriptedModel([read(), repair, check("check"), finish()])
    agent = Agent(model, tools, trace_dir=tmp_path / "agent", max_steps=4)
    result = agent.run("fix addition")
    save(tmp_path / "trial.json", dict(result=result, requests=model.requests, logs=tools.test_log_records))
    model.assert_complete()
    original = agent.trace_path.read_bytes()
    lines = original.splitlines(keepends=True)
    events = list(map(json.loads, lines))
    edit, test = [e["result"] for e in events if e["type"] == "observation"][1:]
    assert edit == reply(model.requests[2], "edit") and test == reply(model.requests[3], "check")
    assert edit["data"]["before_sha256"] == digest(BUG)
    assert (repo / "calc.py").read_bytes() == FIX and (repo / "test_calc.py").read_bytes() == TEST
    assert edit["data"]["after_sha256"] == digest(FIX)
    assert result["status"] == "agent_reported_finished" and events[-1]["type"] == "finish"
    assert result["verified_local_change"] is events[-1]["verified_local_change"] is True
    assert test["data"]["passed"] is result["last_test_passed"] is True
    log, = tools.test_log_records
    assert test["data"]["test_log"]["id"] == log["id"]
    metadata = Path(log["metadata"]).read_bytes()
    assert digest(metadata) == log["metadata_sha256"] and json.loads(metadata)["exit_code"] == 0
    assert json.loads(metadata)["execution"] == test["data"]["execution"]
    assert test["data"]["execution"]["status"] == "exited"
    case, = ElementTree.parse(Path(log["directory"]) / "report.xml").iter("testcase")
    assert case.get("name") == "test_add" and not list(case)
    for stream in ("stdout", "stderr"):
        receipt = log[stream]
        raw = Path(receipt["path"]).read_bytes()
        assert len(raw) == receipt["bytes"] and digest(raw) == receipt["sha256"]
    copy = agent.trace_path.with_name("copy.jsonl")
    if variant == "broken":
        lines[-1] = b"{"
    elif variant == "missing_edit":
        lines = [line for line, e in zip(lines, events, strict=True)
                 if not (e["type"] == "observation" and e["action"] == "replace_lines")]
    elif variant == "missing_finish":
        lines.pop()
    copy.write_bytes(b"".join(lines))
    receipt = dict(status=result["status"], editable_paths=["calc.py"], trace=str(copy),
                   manifest_sha256=digest(manifest.read_bytes()))
    save(tmp_path / "receipt.json", receipt)
    report = export_run_artifacts(baseline, receipt)
    assert agent.trace_path.read_bytes() == original
    assert report["trace_sha256"] == digest(copy.read_bytes())
    assert report["independently_verified"] is False
    if variant in ("valid", "missing_finish"):
        # Independent judge, separate from export eligibility.
        terminal = [json.loads(line) for line in copy.read_bytes().splitlines()
                    if json.loads(line)["type"] in ("finish", "limit", "error")]
        assert terminal == ([events[-1]] if variant == "valid" else [])
    if variant == "missing_finish":
        assert digest(copy.read_bytes()) != digest(original)
    else:
        assert report["status"] == {"valid": "candidate_exported", "broken": "export_failed",
                                    "missing_edit": "integrity_violation"}[variant]
        assert report["eligible_for_verification"] is (variant == "valid")
        if variant == "missing_edit":
            assert report["integrity"]["trace_hashes_match_final_files"] is False


def test_TI04_recorded_retry_after_startup_exception(tmp_path, repo, monkeypatch):
    monkeypatch.setattr(redaction, "read_dotenv", lambda: {})
    monkeypatch.setattr(redaction, "os", SimpleNamespace(environ={}))
    events = []
    model = ScriptedModel([finish("second"), finish("third")])

    def fail_before_start():
        raise RuntimeError("fixture setup failure")

    agent = RecordedAgent(model, RepoTools(repo), trace_dir=tmp_path, max_steps=1,
                          recorder=events.append, redactor=redaction.Redactor())
    reserved = agent.trace_path
    with monkeypatch.context() as patch:
        patch.setattr(model, "get_tool_definitions", fail_before_start, raising=False)
        with pytest.raises(RuntimeError, match="fixture setup failure"):
            agent.run("first")
    assert not reserved.exists() and not events
    second = agent.run("second")
    path = agent.trace_path
    frozen = path.read_bytes()
    third = agent.run("third")
    model.assert_complete()
    save(tmp_path / "trial.json", dict(reserved=str(reserved), results=[second, third],
                                      events=events, requests=model.requests))
    assert len({reserved, path, agent.trace_path}) == 3
    assert path.read_bytes() == frozen
    assert [e["type"] for e in events] == ["start", "context", "decision", "finish"] * 2
    for task, file, result in (("second", path, second), ("third", agent.trace_path, third)):
        assert Path(result["trace"]) == file and result["status"] == "agent_reported_finished"
        start, context, decision, end = map(json.loads, file.read_bytes().splitlines())
        assert start["task"] == decision["tool_call_id"] == task
        assert context["step"] == 1 and end["type"] == "finish"
