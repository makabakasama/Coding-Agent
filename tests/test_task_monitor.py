"""Offline M1 checks using real task files, project guards and the task detail renderer."""
from contextlib import nullcontext
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from repo_agent.backend.routers.task_http import TaskHandler
from repo_agent.backend.schemas.task_contract import TaskError
from repo_agent.backend.services.project_access import ProjectAccess
from repo_agent.backend.services.task_execution import TaskExecution
from repo_agent.infrastructure.file_io import write_json


TASK = "a" * 32
RUN = "b" * 32


@pytest.fixture
def execution(tmp_path):
    store = SimpleNamespace(get=lambda task: {}, directory=lambda task: tmp_path / task)
    service = TaskExecution(store, None, None)
    directory = service._directory(TASK)
    (directory / "events").mkdir(parents=True)
    state = service._initial_state({"taskId": TASK, "contract": {"maxSteps": 8}}, RUN)
    write_json(directory / "state.json", state)

    def emit(seq, kind, **data):
        write_json(directory / "events" / f"{seq:08d}.json", dict(seq=seq, type=kind, **data))

    return service, directory, state, emit


def test_summary(execution):
    service, directory, state, emit = execution
    emit(1, "context", step=1, context={"input_chars": 90})
    for seq, (attempt, outcome) in enumerate([(1, "started"), (1, "failed"), (2, "started"),
                                              (2, "response_received"), (2, "response_received")], 2):
        emit(seq, "model_attempt", step=1, attempt=attempt, outcome=outcome)
    emit(7, "model_usage", available=True, usage={"prompt_tokens": 7, "completion_tokens": 2})
    emit(8, "observation", action="run_tests", ok=True,
         feedback=dict(status="failed", passed=False, message="PRIVATE"))
    emit(9, "observation", action="update_plan", ok=True)
    emit(10, "finish_rejected")
    data = service.monitor(TASK)
    assert service.monitor(TASK) == data
    assert data["counts"] == dict(started=2, failed=1, retries=1, response_received=1,
                                  missingUsage=0, tools=1, ok=1, testsFailed=1, plans=1, finish_rejected=1)
    assert data["httpEnded"] == 2
    assert data["rounds"] == 1 and data["inputChars"] == 90
    assert data["reported"] == dict(input_tokens=7, output_tokens=2)
    assert data["accounted"] is None and "PRIVATE" not in json.dumps(data)
    emit(11, "terminated")
    state.update(status="terminated", resultAvailable=True)
    write_json(directory / "state.json", state)
    result = dict(schemaVersion=1, taskId=TASK, executionId=RUN, independentlyVerified=False,
                  finalChecks={"status": "passed"}, tokenAccounting={"accountedTokens": 40},
                  budget={"remaining_decisions": 5})
    write_json(directory / "result.json", result)
    final = service.monitor(TASK)
    assert (final["accounted"], final["remaining"], final["finalChecks"]) == (40, 5, "passed")
    assert final["through"] == 11 and not final["incomplete"]
    write_json(directory / "result.json", dict(result, executionId="d" * 32))
    with pytest.raises(TaskError, match="执行已变化"):
        service.monitor(TASK)


def test_pages_and_legacy(execution, monkeypatch):
    service, directory, state, emit = execution
    assert service.monitor(TASK)["incomplete"]
    for i in range(1, 102):
        emit(i, "phase")
    first = service.monitor(TASK)
    assert first["through"] == 100 and first["hasMore"]
    from repo_agent.backend.services import task_monitor
    seen = []
    read = task_monitor.read_json
    monkeypatch.setattr(task_monitor, "read_json", lambda p: seen.append(p.name) or read(p))
    second = service.monitor(TASK)
    assert second["through"] == 101 and not second["hasMore"]
    assert second == service.monitor(TASK)
    assert seen == ["00000101.json"]
    assert second["inputChars"] is None and second["reported"] == {}
    write_json(directory / "state.json", dict(state, status="terminated"))
    assert service.monitor(TASK)["incomplete"]


def test_attempt_without_start_and_unknown_test(execution):
    service, _, _, emit = execution
    emit(1, "model_attempt", step=1, attempt=1, outcome="response_received")
    emit(2, "model_request_not_sent")
    emit(3, "observation", action="run_tests", ok=True, feedback=dict(status="unknown", passed=False))
    emit(4, "observation", action="run_tests", ok=True, feedback=dict(timedOut=True, passed=False))
    emit(5, "model_usage", available=False)
    assert service.monitor(TASK)["counts"] == dict(response_received=1, retries=0, model_request_not_sent=1,
                                                  tools=2, ok=2, testsUnknown=1, timeouts=1, missingUsage=1)


def test_execution_change_during_read(execution, monkeypatch):
    service, directory, state, emit = execution
    emit(1, "decision")
    original = service._read_state
    def change(task):
        value = original(task)
        write_json(directory / "state.json", dict(state, executionId="d" * 32))
        return value
    monkeypatch.setattr(service, "_read_state", change)
    with pytest.raises(TaskError, match="执行已变化"):
        service.monitor(TASK)
    emit(1, "decision_error")
    assert service.monitor(TASK)["counts"] == {"decision_error": 1}


def test_project_guard_and_dispatch(execution, monkeypatch):
    service, _, _, emit = execution
    emit(1, "decision")
    handler = object.__new__(TaskHandler)
    handler.path, handler.command = f"/api/tasks/{TASK}/execution/monitor", "GET"
    handler._local_request = lambda: None
    handler.service = SimpleNamespace(execution=service, audit=None)
    store = SimpleNamespace(project_for_task=lambda t: "sample", _connection=nullcontext)
    repository = SimpleNamespace(store=store, role=lambda *args: None)
    handler.access = ProjectAccess(handler.service, repository)
    monkeypatch.setattr("repo_agent.backend.routers.task_http.authenticate_request",
                        lambda h: SimpleNamespace(admin=False, account_id="reader"))
    replies = []
    handler._json = lambda code, body: replies.append((code, body))
    with pytest.raises(TaskError) as denied:
        handler._dispatch()
    assert denied.value.status == 404 and not service._monitor.cache
    repository.role = lambda *args: "observer"
    handler._dispatch()
    assert replies == [(200, service.monitor(TASK))]


def test_task_detail():
    js = (Path(__file__).resolve().parents[1] / "frontend/app.js").read_text(encoding="utf8")
    renderer = js[js.index(" async function renderMonitor("):js.index(" function draw(r,message=''){")]
    program = renderer + """
import assert from 'node:assert/strict';
const element=()=>({dataset:{},append(...items){this.textContent=(this.textContent||'')+items.map(x=>x.textContent).join(' ')},
 replaceChildren(list){this.textContent=list.textContent}});
const document={createElement:element},panel=element(), $=()=>panel, active=()=>true, id='task', base='local';
const state={executionId:'run'}, data={schemaVersion:1,taskId:id,executionId:'run',
 through:3,counts:{ok:1,testsFailed:1},reported:{}};
let pages=[{...data,through:2,hasMore:true},data];
const fetch=async path=>{assert.equal(path,'local/monitor');return {ok:true,json:async()=>pages.shift()}};
await renderMonitor(state);
assert.equal(pages.length,0);
assert.match(panel.textContent,/成功 1/);
assert.match(panel.textContent,/轮内测试 通过 0 . 失败 1/);
assert.match(panel.textContent,/未知/);
pages=[{...data,hasMore:true},{...data,hasMore:true},data];
await renderMonitor(state);
assert.equal(pages.length,1);
assert.match(panel.textContent,/不完整/);
pages=[{...data,executionId:'other'}];
await renderMonitor(state);
assert.equal(panel.textContent,'运行指标暂不可用');
pages=Array.from({length:18},(_,i)=>({...data,through:i+1,hasMore:true}));
await renderMonitor(state);
assert.equal(pages.length,2);
assert.match(panel.textContent,/不完整/);
await renderMonitor(null);
assert.equal(panel.textContent,'暂无运行指标');
"""
    subprocess.run(["node", "--input-type=module"], input=program.encode(), check=True)


def test_partial_and_damaged(execution):
    service, directory, state, emit = execution
    emit(1, "context", step=1, context=42)
    emit(2, "model_usage", available=True, usage="PRIVATE")
    emit(3, "observation", action="run_tests", ok=True, feedback=[1])
    data = service.monitor(TASK)
    assert data["incomplete"] and data["reported"] == {} and data["counts"]["testsUnknown"] == 1
    for invalid in ("", 1):
        write_json(directory / "state.json", dict(state, executionId=invalid))
        with pytest.raises(TaskError):
            service.monitor(TASK)


def test_gap(execution):
    service, _, _, emit = execution
    emit(1, "phase")
    emit(3, "decision")
    assert service.monitor(TASK)["incomplete"]


def test_unclosed_attempt(execution):
    service, directory, state, emit = execution
    emit(1, "model_attempt", step=1, attempt=1, outcome="started")
    emit(2, "terminated")
    write_json(directory / "state.json", dict(state, status="terminated"))
    assert service.monitor(TASK)["incomplete"]


def test_scripted_http():
    from tests.test_task_execution import ExecutionTest
    from tests.test_tasks import serving, http

    case = ExecutionTest()
    try:
        case.setUp()
        task = case.task(maxSteps=1)
        path = f"/api/tasks/{task}/execution"
        with serving(case.service) as port:
            assert http(port, "POST", path, {})[0] == 202
            result = case.finish(task)
            status, _, data = http(port, "GET", path + "/monitor")
            assert status == 200 and data["executionId"] == result["executionId"]
            assert data["rounds"] == 1 and data["counts"]["decision"] == 1
            assert data["finalChecks"] == result["finalChecks"]["status"]
            assert http(port, "GET", path + "/monitor")[2] == data
            assert http(port, "POST", path + "/monitor", {})[0] == 405
    finally:
        case.doCleanups()
