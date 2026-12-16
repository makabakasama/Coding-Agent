"""Runtime fault boundaries. All workspaces, transport responses and faults are local."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
import io
import json
import os
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from urllib import request
from xml.etree import ElementTree

import pytest

from repo_agent.core.agent import Agent
from repo_agent.core.coding_budget import BudgetedCodingModel
from repo_agent.core.decisions import Decision
from repo_agent.core.provider import ContextLimitError, ProviderError
from repo_agent.core.tools import RepoTools
from tests.scripted_model import ScriptedModel
from tests.test_coding_budget import FixedTokenCounter, adapter, response
from tests.test_scripted_agent_loop import BUG, finish, read, reply


def save(directory, **data):
    (directory / "trial.json").write_text(json.dumps(data, indent=2), encoding="utf8")


@pytest.fixture
def root(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "calc.py").write_bytes(BUG)
    yield repo
    assert (repo / "calc.py").read_bytes() == BUG


@pytest.mark.parametrize("fault", ["model", "tool", "observation", "finish"])
def test_RR01_aborted_run_reuse(tmp_path, root, monkeypatch, fault):
    def stop(_):
        raise KeyboardInterrupt("model")

    first = {"model": stop, "tool": read(),
             "observation": Decision("create_file", {"path": "made.py", "content": "x = 1\n"}, "make"),
             "finish": finish("lost", answer="not delivered")}[fault]
    model = ScriptedModel([first, finish("retry", answer="second")])
    agent = Agent(model, RepoTools(root, allow_writes=True), trace_dir=tmp_path, max_steps=1)
    path = agent.trace_path
    actual_open = Path.open

    @contextmanager
    def trace(*args, **kwargs):
        with actual_open(*args, **kwargs) as stream:
            def write(line):
                if json.loads(line)["type"] == fault:
                    stream.write(line[:9])
                    stream.flush()
                    raise OSError("trace " + fault)
                return stream.write(line)
            yield SimpleNamespace(write=write)

    def inject(file, mode="r", *args, **kwargs):
        if fault == "tool" and file == root / "calc.py" and mode == "rb":
            raise KeyboardInterrupt("tool")
        if file == path and mode == "a" and fault in ("observation", "finish"):
            return trace(file, mode, *args, **kwargs)
        return actual_open(file, mode, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", inject)
        with pytest.raises(KeyboardInterrupt if fault in ("model", "tool") else OSError, match=fault) as exc:
            agent.run("first-task")
    frozen = path.read_bytes()
    (tmp_path / "frozen.jsonl").write_bytes(frozen)
    result = agent.run("second-task")
    save(tmp_path, exception=repr(exc.value), path=str(path), result=result, requests=model.requests)
    model.assert_complete()
    lines = frozen.splitlines()
    if fault in ("observation", "finish"):
        with pytest.raises(json.JSONDecodeError):
            json.loads(lines.pop())
    prefix = ["start", "context"] + ([] if fault == "model" else ["decision"])
    assert [json.loads(line)["type"] for line in lines] == prefix
    assert path.read_bytes() == frozen and agent.trace_path != path
    assert result["trace"] == str(agent.trace_path) and result["status"] == "agent_reported_finished"
    assert result["answer"] == "second" and result["tool_actions"] == 0
    events = list(map(json.loads, agent.trace_path.read_bytes().splitlines()))
    assert [e["type"] for e in events] == ["start", "context", "decision", "finish"]
    assert events[0]["task"] == "second-task" and events[-1]["answer"] == "second"
    assert "first-task" not in json.dumps(model.requests[1])
    made = root / "made.py"
    if fault == "observation":
        assert made.read_bytes() == b"x = 1\n"  # Effect predates the failed log append.
    else:
        assert not made.exists()


def test_RR02_concurrent_agents(tmp_path):
    barrier = Barrier(2, timeout=10)

    def run(label):
        repo = tmp_path / label
        repo.mkdir()
        (repo / "calc.py").write_text(label, encoding="utf8")

        def begin(_):
            barrier.wait()
            return read(label)

        model = ScriptedModel([begin, finish("end-" + label, answer=label)])
        result = Agent(model, RepoTools(repo), trace_dir=tmp_path, max_steps=2).run(label)
        model.assert_complete()
        return result, model.requests

    with ThreadPoolExecutor(max_workers=2) as pool:
        runs = dict(zip(("task-A", "task-B"), pool.map(run, ("task-A", "task-B")), strict=True))
    save(tmp_path, runs=runs)
    assert len({r["trace"] for r, _ in runs.values()}) == 2
    for label, (result, messages) in runs.items():
        events = list(map(json.loads, Path(result["trace"]).read_bytes().splitlines()))
        assert [e["type"] for e in events] == ["start", "context", "decision", "observation",
                                              "context", "decision", "finish"]
        assert events[0]["task"] == events[-1]["answer"] == result["answer"] == label
        assert events[3]["result"] == reply(messages[1], label)
        assert events[3]["result"]["data"]["content"] == "1: " + label
        other, = set(runs) - {label}
        assert other not in json.dumps([events, messages])


@pytest.mark.parametrize("error", [OSError, KeyboardInterrupt])
def test_RR03_partial_create(tmp_path, root, monkeypatch, error):
    """New gate: a handled interruption must not strand our exclusive partial file."""
    tools = RepoTools(root, allow_writes=True)
    path = root / "new.py"
    content = "value = 123\n"
    actual_open = Path.open
    partial = []

    @contextmanager
    def exclusive(*args, **kwargs):
        with actual_open(*args, **kwargs) as stream:
            def write(data):
                stream.write(data[:5])
                stream.flush()
                partial.append((os.fstat(stream.fileno()).st_size, path.read_bytes().hex()))
                raise error("partial write")
            yield SimpleNamespace(write=write, fileno=stream.fileno, flush=stream.flush, close=stream.close)

    def inject(file, mode="r", *args, **kwargs):
        opener = exclusive if file == path and mode == "xb" else actual_open
        return opener(file, mode, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", inject)
        with pytest.raises(error, match="partial write"):
            tools.create_file(path.name, content)
    residue = path.read_bytes().hex() if path.exists() else None
    retry = tools.execute("create_file", {"path": path.name, "content": content})
    save(tmp_path, error=error.__name__, partial=partial, residue=residue, retry=retry,
         final=path.read_bytes().hex() if path.exists() else None)
    assert partial == [(5, b"value".hex())]
    assert residue is None, (residue, retry)
    assert retry["ok"] and retry["data"]["consistent"] and path.read_bytes() == content.encode()


def test_RR04_exclusive_collision(tmp_path, root, monkeypatch):
    path = root / "shared.py"
    barrier = Barrier(2, timeout=10)
    actual_open = Path.open

    def synchronized(file, mode="r", *args, **kwargs):
        if file == path and mode == "xb":
            barrier.wait()
        return actual_open(file, mode, *args, **kwargs)

    def attempt(text):
        tools = RepoTools(root, allow_writes=True)
        return tools.execute("create_file", dict(path=path.name, content=text))

    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=2) as pool:
        patch.setattr(Path, "open", synchronized)
        inputs = ("a = 1\n", "b = 2\n")
        results = dict(zip(inputs, pool.map(attempt, inputs), strict=True))
    before = path.read_bytes()
    conflict = attempt("third = 3\n")
    save(tmp_path, results=results, conflict=conflict, before=before.hex(), final=path.read_bytes().hex())
    winner, = [text for text, item in results.items() if item["ok"]]
    loser, = [item for item in results.values() if not item["ok"]]
    assert results[winner]["data"]["consistent"] and before == winner.encode() == path.read_bytes()
    assert all(not item["ok"] and "FileExistsError" in item["error"] for item in (loser, conflict))


@pytest.mark.parametrize("error", [OSError, KeyboardInterrupt])
def test_RR05_large_replace(tmp_path, root, monkeypatch, error):
    tools = RepoTools(root, allow_writes=True)
    path = root / "large.txt"
    tail = (b"z" * 999 + b"\n") * 801
    original, expected = b"old\n" + tail, b"new\n" + tail
    path.write_bytes(original)
    snapshot = tools.read_file(path.name, 1, 1)
    actual = os.replace
    attempts = []

    def fail(source, target):
        if target == path:
            attempts.append((str(source), sha256(Path(source).read_bytes()).hexdigest()))
            raise error("replace failure")
        return actual(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail)
        with pytest.raises(error, match="replace failure"):
            tools.replace_lines(snapshot["snapshot_id"], 1, 1, "new\n")
    before_retry = path.read_bytes()
    leftovers = list(root.glob(".agent-edit-*"))
    fresh = tools.read_file(path.name, 1, 1)
    result = tools.replace_lines(fresh["snapshot_id"], 1, 1, "new\n")
    save(tmp_path, original=snapshot, attempts=attempts, before_retry=sha256(before_retry).hexdigest(),
         leftovers=list(map(str, leftovers)), result=result)
    assert len(attempts) == 1 and attempts[0][1] == sha256(expected).hexdigest()
    assert not leftovers and before_retry == original and result["consistent"]
    assert path.read_bytes() == expected and not list(root.glob(".agent-edit-*"))


@pytest.mark.parametrize("fault", ["launch", "stdout", "metadata"])
def test_RR06_check_evidence(tmp_path, root, monkeypatch, fault):
    test = root / "test_ok.py"
    source = b"def test_ok():\n    assert 2 + 2 == 4\n"
    test.write_bytes(source)
    logs = tmp_path / "logs"
    argv = [str(root / "nonexistent.exe"), "{target}"] if fault == "launch" else None
    tools = RepoTools(root, allow_tests=True, test_log_dir=logs, test_junit=True, test_argv=argv,
                      test_env={"PYTEST_ADDOPTS": "-p no:cacheprovider", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
    actual_write, actual_replace = Path.write_bytes, Path.replace
    faults = []

    def write(file, data):
        if file.is_relative_to(logs) and file.name == "stdout.txt":
            faults.append(str(file))
            raise OSError("stdout unavailable")
        return actual_write(file, data)

    def replace(file, target):
        if file.is_relative_to(logs) and file.name == "metadata.json.tmp":
            if json.loads(file.read_bytes())["status"] == "recorded":
                faults.append(str(file))
                raise OSError("metadata unavailable")
        return actual_replace(file, target)

    with monkeypatch.context() as patch:
        if fault == "stdout":
            patch.setattr(Path, "write_bytes", write)
        if fault == "metadata":
            patch.setattr(Path, "replace", replace)
        result = tools.run_tests("test_ok.py::test_ok")
    log, = tools.test_log_records
    directory = Path(log["directory"])
    meta = json.loads((directory / "metadata.json").read_bytes())
    save(tmp_path, result=result, faults=faults, log=log, metadata=meta)
    assert not result["passed"] and result["check_status"] == "unknown"
    assert meta["id"] == result["test_log"]["id"] == log["id"]
    assert result["execution"]["source"]["test_sha256"] == sha256(source).hexdigest()
    assert test.read_bytes() == source and set(root.iterdir()) == {test, root / "calc.py"}
    if fault == "launch":
        assert meta["execution"] == result["execution"]
        assert meta["execution"]["status"] == "not_started" and meta["execution"]["stage"] == "launch"
        assert not meta["test_started"] and meta["exit_code"] is None
        assert result["failure_stage"] == "startup" and not (directory / "report.xml").exists()
        assert all((directory / name).read_bytes() == b"" for name in ("stdout.txt", "stderr.txt"))
    else:
        assert len(faults) == 1 and result["logging_failed"] and result["failure_stage"] == "infrastructure"
        assert result["execution"]["logs"]["status"] == log["status"] == "write_failed"
        assert result["test_started"] and result["exit_code"] == 0 and meta["status"] == "running"
        case, = ElementTree.parse(directory / "report.xml").iter("testcase")
        assert case.get("name") == "test_ok" and not list(case)
        assert (directory / "stdout.txt").exists() is (fault == "metadata")
        if fault == "metadata":
            pending = json.loads((directory / "metadata.json.tmp").read_bytes())
            assert pending["id"] == log["id"] and pending["exit_code"] == 0

    frozen = {p.name: p.read_bytes() for p in directory.iterdir()}
    if fault == "launch":
        tools.test_argv = None  # Restore the default runner after the missing-executable control.
    retry = tools.run_tests("test_ok.py::test_ok")
    (tmp_path / "retry.json").write_text(json.dumps(retry, indent=2), encoding="utf8")
    assert retry["passed"] and retry["test_log"]["id"] != log["id"]
    assert retry["test_log"]["status"] == "recorded"
    assert {p.name: p.read_bytes() for p in directory.iterdir()} == frozen
    case, = ElementTree.parse(Path(retry["test_log"]["directory"]) / "report.xml").iter("testcase")
    assert case.get("name") == "test_ok" and not list(case)
    assert test.read_bytes() == source and set(root.iterdir()) == {test, root / "calc.py"}


@pytest.mark.parametrize("fault,attempts,unknown,charged", [
    ("interrupt", 1, 1, 60), ("retry_interrupt", 2, 2, 120), ("retry_success", 2, 1, 106),
    ("bad_json", 1, 1, 60), ("not_sent", 0, 0, 0), ("exhaust", 2, 2, 120),
])
def test_RR07_budget_reuse(tmp_path, monkeypatch, fault, attempts, unknown, charged):
    provider = adapter(max_retries=1)
    outside = []
    previous = outside.append
    provider.set_event_sink(previous)
    model = BudgetedCodingModel(provider, FixedTokenCounter(), 500_000, 30)
    events, requests = [], []
    model.set_event_sink(events.append)
    usage = {"prompt_tokens": 37, "completion_tokens": 9, "total_tokens": 46}

    def send(req, **kwargs):
        requests.append(dict(body=json.loads(req.data), held=model.accounting()["inFlightReservedTokens"]))
        if len(requests) <= attempts:
            if fault == "exhaust" or (fault.startswith("retry_") and len(requests) == 1):
                raise TimeoutError("fixture timeout")
            if fault in ("interrupt", "retry_interrupt"):
                raise KeyboardInterrupt("transport")
            if fault == "bad_json":
                return io.BytesIO(b"{")
        return response(usage)

    monkeypatch.setattr(request, "urlopen", send)
    if fault == "not_sent":
        with pytest.raises(ContextLimitError):
            model.decide_with_limits([], {"max_input_bytes": 1})
    elif fault == "retry_success":
        assert model.decide([]).action == "read_file"
    else:
        with pytest.raises(KeyboardInterrupt if "interrupt" in fault else ProviderError):
            model.decide([])
    first = model.accounting()
    restored = provider.set_event_sink(previous) is previous
    second = model.decide([{"role": "user", "content": "continue"}])
    final = model.accounting()
    restored_again = provider.set_event_sink(previous) is previous
    save(tmp_path, requests=requests, events=events, first=first, final=final, second=second.as_dict(),
         restored=[restored, restored_again], outside=outside)
    assert restored and restored_again and not outside
    assert second.action == "read_file" and len(requests) == attempts + 1
    assert all(item["held"] == 120 for item in requests)
    if attempts == 2:
        assert requests[0]["body"] == requests[1]["body"]
    assert first["inFlightReservedTokens"] == final["inFlightReservedTokens"] == 0
    assert first["unknownUsageAttempts"] == final["unknownUsageAttempts"] == unknown
    assert first["accountedTokens"] == charged and final["accountedTokens"] == charged + 46
    admissions = [e for e in events if e["type"] == "evaluation_model_input"]
    settlements = [e for e in events if e["type"] == "evaluation_budget_settlement"]
    assert len(admissions) == len(settlements) == 2
    assert [e["attemptsAccounted"] for e in settlements] == [attempts, 1]
    assert [e["accountedTokens"] for e in settlements] == [charged, 46]
    for index, (start, end) in enumerate(zip(admissions, settlements, strict=True), 1):
        assert start["budgetRequestId"] == end["budgetRequestId"] == index
        assert start["inFlightReservedTokens"] == 120 and end["inFlightReservedTokens"] == 0


@pytest.mark.parametrize("change", ["replaced", "removed", "unverifiable", "unlink_error", "close_error"])
def test_RR08_cleanup_ownership(tmp_path, root, monkeypatch, change):
    tools = RepoTools(root, allow_writes=True)
    path, moved = root / "new.py", tmp_path / "moved.py"
    other = tmp_path / "other.py"
    other.write_bytes(b"other = 42\n")
    identity = other.stat()
    actual_open, actual_lstat, actual_unlink = Path.open, Path.lstat, Path.unlink
    original = KeyboardInterrupt("initial interrupt")
    events = []

    @contextmanager
    def exclusive(*args, **kwargs):
        with actual_open(*args, **kwargs) as stream:
            def write(data):
                stream.write(data[:5])
                stream.flush()
                events.append("partial")
                raise original

            def close():
                stream.close()
                events.append("closed")
                if change == "replaced":
                    path.replace(moved)
                    os.link(other, path)
                elif change == "removed":
                    actual_unlink(path)
                elif change == "close_error":
                    raise OSError("close failed")

            yield SimpleNamespace(write=write, fileno=stream.fileno, close=close, flush=stream.flush)

    def inject(file, mode="r", *args, **kwargs):
        opener = exclusive if file == path and mode == "xb" else actual_open
        return opener(file, mode, *args, **kwargs)

    def lstat(file):
        if file == path and change == "unverifiable" and "closed" in events:
            events.append("lstat failed")
            raise OSError("identity unavailable")
        return actual_lstat(file)

    def unlink(file, *args, **kwargs):
        if file == path and change == "unlink_error":
            events.append("unlink failed")
            raise PermissionError("unlink denied")
        return actual_unlink(file, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", inject)
        patch.setattr(Path, "lstat", lstat)
        patch.setattr(Path, "unlink", unlink)
        with pytest.raises(KeyboardInterrupt) as caught:
            tools.create_file(path.name, "value = 123\n")
    before = path.read_bytes() if path.exists() else None
    retry = tools.execute("create_file", {"path": path.name, "content": "value = 123\n"})
    save(tmp_path, change=change, events=events, same_exception=caught.value is original,
         before=before.hex() if before else None, retry=retry, external=other.read_bytes().hex(),
         final=path.read_bytes().hex() if path.exists() else None)
    assert caught.value is original and events[:2] == ["partial", "closed"]
    assert other.read_bytes() == b"other = 42\n" and os.path.samestat(identity, other.stat())
    if change == "removed":
        assert before is None and retry["ok"] and path.read_bytes() == b"value = 123\n"
    else:
        assert not retry["ok"] and "FileExistsError" in retry["error"]
        assert path.read_bytes() == before
        if change == "replaced":
            assert moved.read_bytes() == b"value" and path.samefile(other) and before == other.read_bytes()
        else:
            assert before == b"value"
            if change != "close_error":
                assert events[-1] == ("lstat failed" if change == "unverifiable" else "unlink failed")
