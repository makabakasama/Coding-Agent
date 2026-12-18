"""M3. No database, HTTP server, real model or external process required."""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from email.message import Message
import json
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from repo_agent.backend.routers.task_http import TaskHandler
from repo_agent.backend.routers.chat_http import dispatch_chat
from repo_agent.backend.schemas.task_contract import TaskError
from repo_agent.backend.services import worker_monitor as monitor
from repo_agent.backend.services.project_access import ProjectAccess
from repo_agent.backend.services.worker_pool import WorkerPool
from repo_agent.infrastructure.file_io import now, write_json


@pytest.fixture
def queue(tmp_path):
    conn = Mock()
    conn.execute.return_value.fetchall.return_value = [
        ("task", "queued", 2, 33), ("task", "running", 1, 40),
        ("discuss", "stale", 1, 19), ("execute_bridge", "unknown", 1, None)]
    return SimpleNamespace(namespace="isolated", store=SimpleNamespace(
        root=tmp_path, _connection=lambda: nullcontext(conn)), conn=conn)


@pytest.mark.parametrize("status,active", [("online", 0), ("online", 2), ("draining", 1)])
def test_pool_snapshot(queue, status, active, tmp_path):
    pool = WorkerPool(queue, None, workers=3)
    with monitor.publisher(pool) as publish:
        publish(status, active)
        for _ in range(100):
            state = monitor.pool_state(queue)
            if state["status"] != "unknown":
                break
            Event().wait(.01)
        assert state["status"] == status and state["active"] == active and state["capacity"] == 3
        data = monitor.worker_monitor(queue)
        (tmp_path / "summary.json").write_text(json.dumps(data, indent=2))
        assert pool.worker_id not in json.dumps(data) and str(tmp_path) not in json.dumps(data)
    assert monitor.pool_state(queue)["status"] == "stopped"
    assert monitor.pool_state(queue)["active"] is None


def test_old_foreign_and_broken(queue):
    path = queue.store.root / "worker-monitor.json"
    assert monitor.pool_state(queue)["status"] == "unknown"
    value = dict(namespace=queue.namespace, worker="private", status="online", capacity=4, active=1)
    write_json(path, dict(value, at=(datetime.now(timezone.utc)-timedelta(seconds=30)).isoformat()))
    stale = monitor.pool_state(queue)
    assert stale["status"] == "stale" and stale["capacity"] is stale["active"] is None
    for patch in (dict(namespace="other"), dict(active=True), dict(active=5), dict(status="private")):
        write_json(path, {**value, "at": now(), **patch})
        assert monitor.pool_state(queue)["status"] == "unknown"
    path.write_text("{")
    assert monitor.pool_state(queue)["status"] == "unknown"


def test_broken_publisher_does_not_stop_claims(queue, monkeypatch, caplog):
    stop = Event()
    queue.pool_session = nullcontext
    queue.abandon_claims = Mock()
    queue.heartbeat = Mock()
    queue.claim = Mock(side_effect=lambda worker: stop.set())
    execution = SimpleNamespace(_owner=lambda: None)
    broken = Mock(side_effect=OSError("PRIVATE"))
    monkeypatch.setattr(monitor, "write_json", broken)
    WorkerPool(queue, execution).run(stop)
    assert broken.called and "PRIVATE" not in caplog.text
    queue.heartbeat.assert_called_once()
    queue.claim.assert_called_once()


def handler():
    h = object.__new__(TaskHandler)
    h.path = "/api/monitor/workers"
    h.command = "GET"
    h.headers = Message()
    h.headers["Host"] = "127.0.0.1:8123"
    h.server = SimpleNamespace(server_address=("127.0.0.1", 8123))
    h.service = SimpleNamespace(execution=SimpleNamespace())
    h._json = Mock()
    h.auth = None
    return h


def test_admin_only(queue):
    h = handler()
    h.service.execution.queue = queue
    for auth in (None, Mock()):
        h.auth = auth
        if auth:
            auth.authenticate.return_value = SimpleNamespace(admin=False)
        with pytest.raises(TaskError) as exc:
            h._dispatch()
        assert exc.value.status == 403
    h.auth.authenticate.side_effect = TaskError(401, "SESSION_REQUIRED", "expired")
    with pytest.raises(TaskError) as exc:
        h._dispatch()
    assert exc.value.status == 401
    queue.conn.execute.assert_not_called()
    h.auth.authenticate.side_effect = None
    h.auth.authenticate.return_value = SimpleNamespace(admin=True)
    h.command = "HEAD"
    h._dispatch()
    assert h._json.call_args.args[0] == 405
    queue.conn.execute.assert_not_called()
    h.command = "GET"
    h._dispatch()
    status, data = h._json.call_args.args
    assert status == 200 and data["enabled"]
    sql, params = queue.conn.execute.call_args.args
    assert params == (queue.namespace, queue.namespace)
    assert sql.count("namespace=%s") == 2 and "15 seconds" in sql
    assert data["jobs"]["task"] == dict(queued=2, running=1, stale=0, unknown=0, oldestWaitSeconds=33)
    assert data["jobs"]["discuss"]["stale"] == data["jobs"]["execute_bridge"]["unknown"] == 1
    del h.service.execution.queue
    h._dispatch()
    h._json.assert_called_with(200, {"enabled": False})


@pytest.mark.parametrize("project", [None, "sample"])
def test_turn_access_before_metrics(project):
    h = handler()
    h.path = "/api/conversations/c/turns/t"
    h.identity = SimpleNamespace(account_id="reader", admin=False)
    h.service.audit = None
    repo = SimpleNamespace(store=SimpleNamespace(_connection=nullcontext), role=lambda *a: None)
    h.access = ProjectAccess(h.service, repo)
    chat = h.service.chat = Mock()
    chat.get.return_value = {"ownerAccountId": "owner", "workspaceRef": project}
    chat.turn.return_value = dict(metrics={"modelDecisions": 2})
    with pytest.raises(TaskError):
        dispatch_chat(h, h.path)
    chat.turn.assert_not_called()
    repo.role = lambda *a: "observer"
    h.identity.account_id = "owner"
    dispatch_chat(h, h.path)
    h._json.assert_called_once_with(200, chat.turn.return_value)


def test_writer_creation_failure(monkeypatch, queue):
    monkeypatch.setattr(monitor, "ThreadPoolExecutor", Mock(side_effect=RuntimeError("private")))
    with monitor.publisher(WorkerPool(queue, None)) as publish:
        publish("online", 1)
    assert monitor.pool_state(queue)["status"] == "unknown"
