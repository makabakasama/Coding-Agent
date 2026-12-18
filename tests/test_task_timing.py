"""M2: real coding loop, fixed transport, local HTTP and deterministic timing."""
import json
from unittest.mock import patch

import pytest

from repo_agent.backend.services import task_execution as execution
from repo_agent.backend.services.task_monitor import Summary
from repo_agent.core.decisions import Decision
from repo_agent.core.tools import RepoTools
from repo_agent.infrastructure.redaction import Redactor
from tests.test_coding_budget import FixedTokenCounter, adapter, response
from tests import test_task_execution as fixtures
from tests.test_task_execution import ScriptedModel
from tests.test_tasks import http, serving


@pytest.mark.parametrize("damage", [False, True])
def test_retry_http(tmp_path, monkeypatch, damage):
    case = fixtures.ExecutionTest()
    try:
        case.setUp()
        case.service = case.service_for(lambda: adapter(max_retries=1))
        service = case.service.execution
        service.token_counter_factory = lambda *a, **kw: FixedTokenCounter()
        task = case.task(maxSteps=1)
        path = f"/api/tasks/{task}/execution"
        clock = [0]
        monkeypatch.setattr(execution, "monotonic_ns", lambda: clock[0] * 1_000_000)
        original = execution.write_json

        def write(file, value):
            if value.get("type") == "model_attempt":
                clock[0] += 50
            if damage and value.get("type") == "timing":
                raise OSError("PRIVATE")
            original(file, value)

        monkeypatch.setattr(execution, "write_json", write)
        from types import SimpleNamespace
        from repo_agent.core import provider

        def sleep(delay):
            assert delay == 0.013
            clock[0] += 13

        real_execute = execution.TaskRepoTools.execute
        def execute(self, action, args):
            clock[0] += 23
            return real_execute(self, action, args)

        monkeypatch.setattr(provider, "time", SimpleNamespace(sleep=sleep))
        monkeypatch.setattr(execution.TaskRepoTools, "execute", execute)
        sent = []

        def send(request, **kwargs):
            sent.append(request.data)
            if len(sent) == 1:
                clock[0] += 7
                raise TimeoutError("PRIVATE")
            clock[0] += 11
            return response({"prompt_tokens": 4, "completion_tokens": 3})

        with patch("urllib.request.urlopen", send), patch("repo_agent.core.provider.RETRY_DELAYS", [0.013]), serving(case.service) as port:
            assert http(port, "POST", path, {})[0] == 202
            result = case.finish(task)
            status, _, data = http(port, "GET", path + "/monitor")
            assert status == 200
            (tmp_path / "monitor.json").write_text(json.dumps(data, indent=2))
            assert http(port, "GET", path + "/monitor")[2] == data
            assert http(port, "GET", path + "/events")[0] == 200
        assert len(sent) == 2 and sent[0] == sent[1] and b"durationMs" not in sent[0]
        assert result["tokenAccounting"]["inFlightReservedTokens"] == 0
        assert data["reported"] == {"input_tokens": 4, "output_tokens": 3}
        assert data["httpEnded"] == 2 and data["counts"]["retries"] == 1
        assert data["counts"]["tools"] == 1
        assert not any(s in json.dumps(data) for s in ("PRIVATE", "call_fixture", "app.py", "Authorization"))
        assert data["incomplete"] is damage
        if not damage:
            assert (data["rounds"], data["modelCalls"], data["toolCalls"]) == (1, 1, 1)
            spans = {s["id"]: s for s in data["spans"]}
            assert spans["t1"]["tool"] == "read_file"
            assert {k: (s["parentId"], s["durationMs"]) for k, s in spans.items()} == {
                "s1": (None, 254), "m1": ("s1", 231), "m1.a1": ("m1", 7),
                "m1.a2": ("m1", 11), "t1": ("s1", 23)}
    finally:
        case.doCleanups()


def test_no_transport_and_legacy():
    summary = Summary()
    summary.add(dict(type="context", step=1, context={}))
    summary.add(dict(type="model_attempt", step=1, attempt=1, outcome="response_received"))
    assert summary.counts["response_received"] == 1
    assert summary.spans["m1.a1"]["durationMs"] is None
    summary.add(dict(type="timing", component="model", step=1, outcome="started"))
    summary.add(dict(type="timing", component="model", step=1, outcome="raised", durationMs=3))
    summary.add(dict(type="timing", component="model", step=1, outcome="returned", durationMs=5))
    assert summary.incomplete and summary.spans["m1"]["durationMs"] == 3


@pytest.mark.parametrize("scenario", ["plan", "tool_error", "not_sent", "budget"])
def test_boundaries(tmp_path, scenario):
    from repo_agent.core.coding_budget import BudgetedCodingModel

    summary = Summary()
    def timing(component, step, outcome, start):
        summary.add(dict(type="timing", component=component, step=step, outcome=outcome,
                         durationMs=1 if start is not None else None))

    step = dict(id="inspect", goal="Inspect source", status="pending", evidence_refs=[], blocked_reason="")
    model = ScriptedModel([Decision("update_plan", {"steps": [step], "reason": "fixture"}, "plan"),
                           Decision("finish", {"answer": "done", "outcome": "incomplete"}, "end")])
    budget = None
    tools = RepoTools(tmp_path)
    if scenario == "tool_error":
        model = ScriptedModel([Decision("read_file", {"path": "app.py"}, "secret")])
    if scenario in ("not_sent", "budget"):
        budget = FixedTokenCounter()
        budget.counter_name = "fixed"
        model = adapter() if scenario == "not_sent" else BudgetedCodingModel(adapter(), budget, 1, 30)
    agent = execution.RecordedAgent(model, tools, trace_dir=tmp_path, max_steps=2, recorder=summary.add,
                                    redactor=Redactor(), timing=timing, token_budget=budget)
    with patch("urllib.request.urlopen") as send:
        if scenario == "tool_error":
            with patch.object(tools, "execute", side_effect=KeyboardInterrupt), pytest.raises(KeyboardInterrupt):
                agent.run("fixture")
            assert summary.spans["t1"]["outcome"] == "raised"
            assert summary.spans["s1"]["outcome"] == "interrupted"
        else:
            agent.run("x" * 2_000_001 if scenario == "not_sent" else "fixture")
            assert not any(s["component"] == "tool" for s in summary.spans.values())
            if scenario == "plan":
                assert summary.counts["plans"] == summary.counts["finish"] == 1
            else:
                assert summary.spans["m1"]["outcome"] == "raised"
                assert summary.counts["model_request_not_sent"] == int(scenario == "not_sent")
        send.assert_not_called()
        assert not summary.attempts


@pytest.mark.parametrize("kind", ["tool", "model"])
def test_missing_start_and_untrusted_action(kind):
    summary = Summary()
    summary.add(dict(type="context", step=1, context={}))
    summary.add(dict(type="decision", step=1, action="PRIVATE"))
    summary.add(dict(type="timing", step=1, component=kind, outcome="raised", durationMs=18))
    data = summary.snapshot(dict(taskId="t", executionId="r", status="running"), {}, False)
    assert data["incomplete"] and data[kind + "Calls"] is None
    assert data["spans"][-1]["durationMs"] is None and "PRIVATE" not in json.dumps(data)
    summary.add(dict(type="decision", step=2, action="PRIVATE"))
    summary.add(dict(type="timing", step=2, component="tool", outcome="started"))
    assert "PRIVATE" not in json.dumps(summary.snapshot(dict(taskId="t", executionId="r", status="running"), {}, False))
