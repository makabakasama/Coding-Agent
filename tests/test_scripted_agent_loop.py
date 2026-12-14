"""Real Agent.run + TaskRepoTools. Only the model is scripted."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree

import pytest

from repo_agent.backend.services.task_execution_tools import TaskRepoTools
from repo_agent.core.agent import Agent
from repo_agent.core.decisions import Decision, parse_tool_decision
from tests.scripted_model import ScriptedModel


BUG = b"def add(a, b):\n    return a - b\n"
FIX = BUG.replace(b"a - b", b"a + b")
TEST = b"from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"
TARGET = "test_calc.py::test_add"
DONE = "agent_reported_finished"


def read(call="read", path="calc.py"):
    return Decision("read_file", {"path": path}, call)


def finish(call="finish", **fields):
    return Decision("finish", {"answer": "done", **fields}, call)


def check(call):
    return Decision("run_tests", {"target": TARGET}, call)


def reply(messages, call):
    message, = [m for m in messages if m["role"] == "tool" and m["tool_call_id"] == call]
    return json.loads(message["content"])


def state(messages):
    tail, = [json.loads(m["content"]) for m in messages
             if m["role"] == "user" and m["content"].startswith("{")]
    return tail["runtime_state"]


def repair(messages):
    snapshot = reply(messages, "read")["data"]["snapshot_id"]
    return Decision("replace_lines", {"snapshot_id": snapshot, "start": 2, "end": 2,
                                      "new_text": "    return a + b\n"}, "edit")


class RecordingTools(TaskRepoTools):
    """Observe actual dispatch separately from Agent's trace."""
    def execute(self, action, args):
        entry = {"action": action, "args": deepcopy(args)}
        self.calls.append(entry)
        result = super().execute(action, args)
        entry["result"] = deepcopy(result)
        return result


def files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and not {".git", ".pytest_cache"}.intersection(p.relative_to(root).parts)}


@pytest.fixture
def run_loop(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "calc.py").write_bytes(BUG)
    (root / "test_calc.py").write_bytes(TEST)

    def run(script, actions, *, fix=False, budget=16, status=DONE, changes=None, extra=None,
            outcome="completed"):
        for name, data in (extra or {}).items():
            (root / name).write_bytes(data)
        initial = files(root)
        contract = {"kind": "fix_bug" if fix else "read_code", "allowedPaths": ["calc.py"] if fix else [],
                    "allowTests": fix, "checkTargets": [TARGET] if fix else []}
        tools = RecordingTools(root, contract=contract, test_python=Path(sys.executable),
                               test_env={"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}, test_junit=True,
                               test_log_dir=tmp_path / "logs")
        tools.require_check_before_completion = fix
        tools.calls = []
        model = ScriptedModel(script)
        task = "Fix add" if fix else "Inspect add"
        result = Agent(model, tools, trace_dir=tmp_path, max_steps=budget).run(task)
        final = files(root)
        evidence = {"requests": model.requests, "dispatch": tools.calls, "result": result,
                    "initial": {k: v.decode() for k, v in initial.items()},
                    "final": {k: v.decode() for k, v in final.items()}}
        (tmp_path / "trial.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
        model.assert_complete()
        assert result["status"] == status, result
        if status == DONE:
            assert result["outcome"] == outcome
        assert result["steps"] == len(model.requests) == len(script)
        assert result["remaining_decisions"] == budget - len(script)
        assert [c["action"] for c in tools.calls] == actions
        assert final == {**initial, **(changes or {})}
        for i, request in enumerate(model.requests, 1):
            assert request[0]["role"] == "system"
            assert request[1]["role"] == "user" and task in request[1]["content"]
            assert state(request)["current_decision"] == i
        trace = [json.loads(line) for line in Path(result["trace"]).read_text(encoding="utf-8").splitlines()]
        return model.requests, result, trace, tools.calls

    return run


def test_AL01_repair(run_loop):
    requests, result, _, calls = run_loop(
        [check("red"), read(), repair, check("green"), finish()],
        ["run_tests", "read_file", "replace_lines", "run_tests"], fix=True, changes={"calc.py": FIX})
    assert reply(requests[2], "read")["data"]["content"].endswith("2:     return a - b")
    edit = reply(requests[3], "edit")["data"]
    assert edit["applied"] and edit["consistent"]
    assert edit["after_sha256"] == hashlib.sha256(FIX).hexdigest()
    for index, name, code in [(0, "red", 1), (3, "green", 0)]:
        data = reply(requests[index + 1], name)["data"]
        assert data == calls[index]["result"]["data"]
        assert data["passed"] is (code == 0)
        assert data["execution"]["exit_code"] == code
        case, = ElementTree.parse(Path(data["test_log"]["directory"]) / "report.xml").iter("testcase")
        assert case.get("name") == "test_add"
        assert (case.find("failure") is not None) == (code == 1)
        assert case.find("error") is None and case.find("skipped") is None
    assert result["verified_local_change"] is True


def test_AL02_history(run_loop):
    search = Decision("search_code", {"query": "return a - b"}, "early")
    requests, *_ = run_loop([search, *(read(str(i)) for i in range(7)), finish()],
                            ["search_code"] + ["read_file"] * 7)
    first = reply(requests[1], "early")
    hit, = first["data"]["matches"]
    assert (hit["file"], hit["line"], hit["text"].strip()) == ("calc.py", 2, "return a - b")
    for messages in requests[2:]:
        assert reply(messages, "early") == first
    assert first["observation_id"] not in [f["id"] for f in state(requests[-1])["recent_observations"]]


def test_AL03_full_display(run_loop):
    lines = ["# " + "x" * 80] * 200 + ["# END_OF_OBSERVATION", "# outside"]
    raw = ("\n".join(lines) + "\n").encode()
    decision = Decision("read_file", {"path": "long.py", "start": 1, "end": 201}, "large")
    requests, _, _, calls = run_loop([decision, finish()], ["read_file"], extra={"long.py": raw})
    data = reply(requests[1], "large")["data"]
    assert data == calls[0]["result"]["data"]
    assert data["content"] == "\n".join(f"{i}: {line}" for i, line in enumerate(lines[:201], 1))
    assert data["sha256"] == hashlib.sha256(raw).hexdigest()
    assert (data["start"], data["end"], data["total_lines"]) == (1, 201, 202)


def test_AL04_pairing(run_loop):
    requests, _, _, calls = run_loop([read("z"), read("a", "test_calc.py"), finish()], ["read_file"] * 2)
    history = [m for m in requests[-1] if m["role"] in ("assistant", "tool")]
    assert [m["role"] for m in history] == ["assistant", "tool"] * 2
    ids = []
    for i, key in enumerate(("z", "a")):
        call, = history[2*i]["tool_calls"]
        assert call["id"] == history[2*i+1]["tool_call_id"] == key
        assert json.loads(call["function"]["arguments"]) == calls[i]["args"]
        value = reply(history, key)
        ids.append(value.pop("observation_id"))
        assert value == calls[i]["result"]
    assert all(ids) and len(set(ids)) == 2


def test_AL05_recovery(run_loop):
    requests, _, _, _ = run_loop([read("missing", "missing.py"), read(), finish()], ["read_file"] * 2)
    failed = reply(requests[1], "missing")
    assert failed["ok"] is False and failed["error"] == "ValueError: File missing"
    assert reply(requests[2], "read")["data"]["file"] == "calc.py"


def test_AL06_native_rejection(run_loop):
    invalid = {"role": "assistant", "tool_calls": [{"id": "bad", "type": "function",
               "function": {"name": "read_file", "arguments": '{"path":"calc.py","start":0}'}}]}
    requests, result, trace, _ = run_loop([lambda _: parse_tool_decision(invalid), read(), finish()],
                                          ["read_file"])
    rejected = reply(requests[1], "bad")
    assert invalid in requests[1] and not rejected["ok"] and "start" in rejected["error"]
    assert rejected["hint"] and reply(requests[2], "read")["ok"]
    event, = [e for e in trace if e["type"] == "decision_error"]
    assert event["recoverable"] and event["step"] == 1 and result["tool_actions"] == 1


def test_AL07_missing_evidence(run_loop):
    script = [finish("early"), read(), repair, finish("unchecked"),
              finish(outcome="incomplete", evidence="No check yet")]
    requests, result, trace, _ = run_loop(script, ["read_file", "replace_lines"], fix=True,
                                          changes={"calc.py": FIX}, outcome="incomplete")
    assert "No successful code edit" in reply(requests[1], "early")["error"]
    assert "No passing developer check" in reply(requests[4], "unchecked")["error"]
    assert [e["reason"] for e in trace if e["type"] == "finish_rejected"] == [
        "NO_IMPLEMENTATION_EVIDENCE", "CHECK_REQUIRED"]
    assert result["verified_local_change"] is False


def test_AL08_limit(run_loop):
    requests, result, trace, _ = run_loop([read(), read("again")], ["read_file"] * 2,
                                          budget=2, status="step_limit")
    assert [state(m)["remaining_decisions"] for m in requests] == [2, 1]
    assert reply(requests[1], "read")["ok"]
    assert trace[-1]["type"] == "limit" and result["remaining_decisions"] == 0


def test_AL09_stop(run_loop):
    requests, result, trace, _ = run_loop([finish()], [])
    assert len(requests) == 1 and result["tool_actions"] == 0
    assert not any(m["role"] == "tool" for m in requests[0])
    assert [e["type"] for e in trace] == ["start", "context", "decision", "finish"]


def test_AL10_progress(run_loop):
    def plan(messages):
        ref = reply(messages, "read")["observation_id"]
        step = {"id": "inspect", "goal": "Read calc.py", "status": "completed",
                "evidence_refs": [ref], "blocked_reason": ""}
        return Decision("update_plan", {"steps": [step], "reason": "Read source"}, "plan")

    requests, result, trace, _ = run_loop([read(), plan, finish()], ["read_file"])
    progress = result["progress"]
    fact, = progress["evidence"]
    assert fact["id"] == reply(requests[1], "read")["observation_id"]
    assert fact["file"] == "calc.py" and progress["revision"] == 1
    assert progress["steps"][0]["evidence_refs"] == [fact["id"]]
    assert progress["remaining_step_ids"] == [] and result["tool_actions"] == 2
    assert reply(requests[2], "plan")["data"]["progress"] == progress
    assert state(requests[2])["progress"]["steps"] == progress["steps"]
    assert [e["step"] for e in trace if e["type"] == "progress_updated"] == [2]


def test_AL11_runtime(run_loop):
    def revise(messages):
        snapshot = reply(messages, "new")["data"]["snapshot_id"]
        return Decision("replace_lines", {"snapshot_id": snapshot, "start": 2, "end": 2,
                                          "new_text": "    return b + a\n"}, "revise")

    create = Decision("create_file", {"path": "calc.py", "content": ""}, "existing")
    script = [read(), repair, check("green"), read("new"), create, revise,
              finish(outcome="incomplete", evidence="Latest edit not checked")]
    requests, result, _, _ = run_loop(
        script, ["read_file", "replace_lines", "run_tests", "read_file", "create_file", "replace_lines"],
        fix=True, changes={"calc.py": FIX.replace(b"a + b", b"b + a")}, outcome="incomplete")
    assert not reply(requests[5], "existing")["ok"]
    assert reply(requests[6], "revise")["data"]["consistent"]
    assert result["last_test_passed"] is None and not result["verified_local_change"]
    for index, messages in enumerate(requests):
        runtime = state(messages)
        assert runtime["used_decisions"] == index and runtime["remaining_decisions"] == 16 - index
        assert runtime["remaining_includes_current"] is True
        assert runtime["progress"]["edit_revision"] == int(index >= 2) + int(index >= 6)
        current = 3 <= index < 6
        assert runtime["progress"]["last_test_passed"] is (True if current else None)
        assert runtime["verification_policy"]["current_check"] == ("passed" if current else "not_verified")
        ids = [json.loads(m["content"])["observation_id"] for m in messages if m["role"] == "tool"]
        assert [f["id"] for f in runtime["recent_observations"]] == ids[-3:]


def test_AL12_trace(run_loop):
    script = [read("miss", "missing.py"), read(), finish()]
    requests, result, trace, calls = run_loop(script, ["read_file"] * 2)
    assert [e["type"] for e in trace] == ["start", "context", "decision", "observation",
                                          "context", "decision", "observation", "context", "decision", "finish"]
    for i, decision in enumerate(script):
        context, recorded = trace[1+3*i:3+3*i]
        assert context["step"] == recorded["step"] == i + 1
        assert context["runtime_state"] == state(requests[i])
        raw = json.dumps(requests[i], ensure_ascii=False, sort_keys=True).encode()
        assert context["context"]["input_sha256"] == hashlib.sha256(raw).hexdigest()
        assert recorded["tool_call_id"] == decision.tool_call_id
        assert recorded["action"] == decision.action and recorded["args"] == decision.args
        if i < len(calls):
            event = trace[3+3*i]
            assert event["action"] == calls[i]["action"] and event["step"] == i + 1
            assert event["result"] == reply(requests[i+1], decision.tool_call_id)
            observed = event["result"].copy()
            assert observed.pop("observation_id")
            assert observed == calls[i]["result"] and recorded["args"] == calls[i]["args"]
    assert trace[-1]["progress"] == result["progress"] and trace[-1]["answer"] == result["answer"]
