"""Local tool runtime contracts. Only explicit failure boundaries are injected."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from xml.etree import ElementTree

import pytest

from repo_agent.core import tools as tool_module
from repo_agent.core.tools import RepoTools
from tests.test_execution_receipt import interpret, report


TARGET = "tests/test_ok.py::test_ok"


@pytest.fixture
def runtime(case):
    # Only runtime logs and pytest caches may differ from the original tree.
    case.ignored.update({"logs", "repo/.pytest_cache"})
    return case


@pytest.fixture
def launches(monkeypatch):
    """Observe the real test launcher; Git metadata queries use a different path."""
    run = tool_module.run_check_command
    calls = []

    def observe(argv, **kwargs):
        calls.append((list(argv), Path(kwargs["cwd"])))
        return run(argv, **kwargs)

    monkeypatch.setattr(tool_module, "run_check_command", observe)
    return calls


def run_target(tools, target=TARGET):
    return tools.execute("run_tests", {"target": target})


@pytest.mark.parametrize("enabled,target,error", [
    (False, TARGET, "Tests are not authorized"),
    (True, "tests/test_ok.py", "Only frozen checkTargets may be run"),
])
def test_TE18_only_authorized_targets(runtime, launches, enabled, target, error):
    tools = runtime.make_tools(allowTests=enabled)
    result = run_target(tools, target)
    assert result["ok"] is False and error in result["error"] and "data" not in result
    assert not launches and not tools.test_log_records
    assert not list(runtime.logs.iterdir())


def check_execution(runtime, launches, status, code):
    result = run_target(runtime.tools)
    assert result["ok"] is True, result
    data = result["data"]
    receipt = data["execution"]
    assert receipt["status"] == "exited" and receipt["stage"] == "tests"
    assert receipt["exit_code"] == data["exit_code"] == code
    assert data["check_status"] == status and data["passed"] is (status == "passed")
    assert data["test_evidence"] == {"source": "junit", "report_status": "valid", "granularity": "case"}
    argv, cwd = launches[-1]
    assert argv == receipt["argv"] and Path(receipt["cwd"]) == cwd == runtime.root
    assert Path(argv[0]).samefile(sys.executable) and argv[argv.index("-m") + 1] == "pytest"
    assert argv[-2:] == ["--", TARGET]
    log = data["test_log"]
    directory = runtime.logs / log["id"]
    assert directory == Path(log["directory"]) and not directory.is_relative_to(cwd)
    xml = directory / "report.xml"
    assert "--junitxml=" + str(xml) in argv
    case, = ElementTree.parse(xml).iter("testcase")
    assert case.get("name") == "test_ok" and case.get("classname") == "tests.test_ok"
    outcomes = [child.tag for child in case if child.tag in {"failure", "error", "skipped"}]
    assert outcomes == {"passed": [], "failed": ["failure"], "skipped": ["skipped"]}[status]
    assert receipt["logs"]["status"] == "complete"
    for stream in ("stdout", "stderr"):
        raw = (directory / (stream + ".txt")).read_bytes()
        assert receipt["logs"][stream] == log[stream]
        assert log[stream]["bytes"] == len(raw)
        assert log[stream]["sha256"] == sha256(raw).hexdigest()
    return data


def test_TE19_named_case_repeated(runtime, launches):
    results = [check_execution(runtime, launches, "passed", 0) for _ in range(2)]
    assert len(launches) == 2
    assert len({d["test_log"]["id"] for d in results}) == 2
    assert len(list(runtime.logs.glob("*/report.xml"))) == 2
    for data in results:
        assert data["selected_case"] == {"name": "test_ok", "status": "passed"}


@pytest.mark.parametrize("workspace,status,code", [
    ("assert False", "failed", 1),
    ("import pytest; pytest.skip('synthetic skip')", "skipped", 0),
], indirect=["workspace"], ids=["failure", "skip"])
def test_TE20_failed_or_skipped(runtime, launches, status, code):
    data = check_execution(runtime, launches, status, code)
    assert len(launches) == 1
    assert data["check_reason"] == ("TEST_FAILURE" if code else "ALL_TESTS_SKIPPED")


@pytest.mark.parametrize("text,xml,reason,report_status", [
    ("73 passed, 1 xfailed in 17.94 seconds", None, "TEST_EVIDENCE_UNAVAILABLE", "missing"),
    ("", report(failure="<failure/>"), "TEST_REPORT_CONFLICT", "conflict"),
])
def test_TE21_zero_exit_needs_consistent_evidence(text, xml, reason, report_status):
    result = interpret(text, code=0, xml=xml)
    assert result["execution"]["status"] == "exited" and result["execution"]["exit_code"] == 0
    assert result["passed"] is False and result["check_status"] == "unknown"
    assert result["check_reason"] == reason and result["test_evidence"]["report_status"] == report_status


# Both processes self-limit even if the observer disappears. The child owns no
# captured streams, so a surviving child cannot keep the parent's pipes open.
SLOW = """\
import json, os, subprocess, sys, time
from pathlib import Path

probe = Path(os.environ["TE_PROBE"])
role = "child" if len(sys.argv) > 1 else "parent"
started = time.monotonic()
if role == "parent":
    print("parent ready", flush=True)
    subprocess.Popen([sys.executable, __file__, "child"], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
tmp = probe / (role + ".tmp")
tmp.write_text(json.dumps(dict(pid=os.getpid(), ppid=os.getppid(), ready=time.monotonic())))
tmp.replace(probe / role)
while time.monotonic() - started < 12 and not (probe / "stop").exists():
    time.sleep(0.02)
"""


def exit_probe(pid, stack):
    """Hold a process handle while the PID is known live, never signal a PID."""
    if os.name == "nt":
        import _winapi
        handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
        stack.callback(_winapi.CloseHandle, handle)
        return lambda: _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_OBJECT_0
    if hasattr(os, "pidfd_open"):
        import select
        fd = os.pidfd_open(pid)
        stack.callback(os.close, fd)
        return lambda: bool(select.select([fd], [], [], 0)[0])
    pytest.skip("TE22 requires Windows process handles or Linux pidfds")


def test_TE22_timeout_reaps_descendants(runtime, tmp_path):
    probe = tmp_path / "process-evidence"
    probe.mkdir()
    runtime.ignored.add("process-evidence")
    script = runtime.root / "slow.py"
    script.write_bytes(SLOW.encode())
    runtime.expected["repo/slow.py"] = SLOW.encode()
    tools = RepoTools(runtime.root, allow_tests=True, allow_writes=True, test_timeout=3,
                      test_argv=[sys.executable, "{target}"], test_env={"TE_PROBE": str(probe)},
                      test_log_dir=runtime.logs)
    observed = {}
    evidence = {"started": time.monotonic(), "processes": {}, "exit_observed": {}}

    def execute():
        response = run_target(tools, script.name)
        return time.monotonic(), response

    def alive():
        for name, exited in observed.items():
            if exited():
                evidence["exit_observed"].setdefault(name, time.monotonic())
        return sorted(set(observed) - evidence["exit_observed"].keys())

    with ExitStack() as handles, ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(execute)
        try:
            for name in ("parent", "child"):
                marker = probe / name
                while not marker.exists() and not job.done() and time.monotonic() - evidence["started"] < 3:
                    time.sleep(0.01)
                if not marker.exists():
                    pytest.fail(f"INFRA: {name} readiness not established")
                info = json.loads(marker.read_bytes())
                evidence["processes"][name] = info
                observed[name] = exit_probe(info["pid"], handles)
            assert evidence["processes"]["child"]["ppid"] == evidence["processes"]["parent"]["pid"]
            assert alive() == ["child", "parent"], "INFRA: could not observe both processes live"
            returned, result = job.result(timeout=5)
            evidence["elapsed"] = returned - evidence["started"]
            while alive() and time.monotonic() < returned + 2:
                time.sleep(0.01)
            evidence["survivors"] = alive()
            evidence["observed"] = time.monotonic()
            assert result["ok"] is True
            data = result["data"]
            assert data["execution"]["argv"] == [sys.executable, "slow.py"]
            assert data["execution"]["source"]["test_sha256"] == sha256(SLOW.encode()).hexdigest()
            assert data["timed_out"] and data["passed"] is False and data["failure_kind"] == "timeout"
            assert data["execution"]["status"] == "timed_out" and len(tools.test_log_records) == 1
            assert data["execution"]["logs"]["status"] == "partial"
            assert b"parent ready" in Path(data["test_log"]["stdout"]["path"]).read_bytes()
            assert 2.9 <= evidence["elapsed"] <= 5, evidence
            assert not evidence["survivors"], evidence
        finally:
            # Cleanup is deliberately later than the grade and has its own record.
            evidence["cleanup_started"] = time.monotonic()
            (probe / "stop").touch()
            while alive() and time.monotonic() - evidence["cleanup_started"] < 2:
                time.sleep(0.01)
            evidence["after_cleanup"] = alive()
            (probe / "observations.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
            assert not evidence["after_cleanup"], "INFRA: probe cleanup incomplete"


def test_TE23_interrupt_is_recorded_then_propagated(runtime, monkeypatch):
    actual_run = tool_module.run_check_command
    attempts = []

    def interrupt(argv, **kwargs):
        if "-m" in argv and "pytest" in argv and argv[-1] == TARGET and kwargs["cwd"] == runtime.root:
            attempts.append(argv)
            raise KeyboardInterrupt
        return actual_run(argv, **kwargs)

    monkeypatch.setattr(tool_module, "run_check_command", interrupt)
    with pytest.raises(KeyboardInterrupt):
        run_target(runtime.tools)
    log, = runtime.tools.test_log_records
    meta = json.loads(Path(log["metadata"]).read_bytes())
    assert attempts == [meta["command"]]
    assert meta["interrupted"] is True and meta["exit_code"] is None
    assert meta["execution"]["status"] == "interrupted" and meta["execution"]["interrupted"] is True


def test_TE24_log_setup_failure_blocks_launch(runtime, launches, monkeypatch):
    attempts = []

    def unavailable(directory, data):
        attempts.append(data["status"])
        raise OSError("synthetic log failure")

    monkeypatch.setattr(runtime.tools, "_save_test_metadata", unavailable)
    result = run_target(runtime.tools)
    assert attempts == ["running"] and not launches
    assert result["ok"] is True
    data = result["data"]
    assert data["passed"] is False and data["test_log"]["status"] == "write_failed"
    assert data["execution"]["exit_code"] is None
    assert data["execution"]["stage"] == "setup" and data["execution"]["status"] == "not_started"
    assert not any(p.is_file() for p in runtime.logs.rglob("*"))
