"""Offline attribution by layer. Only FA02 launches actual repository checks."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree

import pytest

from repo_agent.backend.services.local_development_checks import LocalDevelopmentChecks, source_snapshot
from repo_agent.backend.services.task_execution_tools import TaskRepoTools
from repo_agent.core.agent import Agent
from repo_agent.core.check_execution import classify_result, comparison_result, execution_receipt, interpret_execution
from repo_agent.core.check_quality import verification_summary
from repo_agent.core.provider import ProviderError
from repo_agent.core.tools import RepoTools
from tests.scripted_model import ScriptedModel
from tests.test_scripted_agent_loop import BUG, finish, read, reply


TARGET = "test_calc.py::test_value"
FAIL = f"FAILED {TARGET} - assert 0 == 1\n1 failed in 0.01s\n"
PASS = "1 passed in 0.01s\n"


def save(tmp_path, **data):
    (tmp_path / "trial.json").write_text(json.dumps(data, indent=2), encoding="utf8")


@pytest.mark.parametrize("variant,code,stage,reason", [
    ("empty", "UNKNOWN", "unknown", "TEST_EVIDENCE_UNAVAILABLE"),
    ("truncated", "UNKNOWN", "unknown", "TEST_EVIDENCE_UNAVAILABLE"),
    ("conflict", "UNKNOWN", "unknown", "TEST_REPORT_CONFLICT"),
    ("timeout", "INFRA_ERROR", "infrastructure", None),
    ("launch", "INFRA_ERROR", "startup", None),
    ("base_timeout", "INFRA_ERROR", "assertion", None),
    ("different_detail", "UNKNOWN", "assertion", None),
    ("different_case", "REGRESSION", "assertion", None),
])
def test_FA01_receipts(tmp_path, variant, code, stage, reason):
    config = dict(temporary=False, repo="pytest", target="test_calc.py", report="report.xml")
    success = dict(exit_code=0)
    timeout = dict(timed_out=True, error="fixture timeout")
    base, old = success, PASS
    candidate, text = success, PASS
    report = None
    if variant == "empty":
        text = ""
    elif variant == "conflict":
        report = (b'<testsuite tests="1" failures="1" errors="0" skipped="0">'
                  b'<testcase name="test_value"><failure/></testcase></testsuite>')
    elif variant == "timeout":
        candidate = timeout
    elif variant == "launch":
        candidate = dict(stage="launch", error="fixture missing executable")
    elif variant == "base_timeout":
        base, old, candidate, text = timeout, "", dict(exit_code=1), FAIL
    elif variant.startswith("different"):
        base = candidate = dict(exit_code=1)
        old = FAIL.replace("0 ==", "2 ==") if variant == "different_detail" else FAIL.replace("test_value", "test_old")
        text = FAIL
    before = interpret_execution(config, execution_receipt(["pytest"], "base", **base), old)
    after = interpret_execution(config, execution_receipt(["pytest"], "candidate", **candidate), text,
                                truncated=variant == "truncated", report=report)
    classification = classify_result(before, after)
    comparison = comparison_result(before, after, "regression")
    summary = verification_summary([dict(after, target=TARGET, classification=classification,
                                         comparison=comparison, patchSha256="v")], "v", "inventory")
    save(tmp_path, config=config, old=old, text=text, report=report.decode() if report else None,
         baseline=before, candidate=after, classification=classification, comparison=comparison, summary=summary)
    assert after["failure_stage"] == stage and not after["passed"]
    if reason:
        assert after["check_reason"] == reason and after["counts"] is None
    if variant == "conflict":
        assert after["test_evidence"]["report_status"] == "conflict"
    if variant.startswith("different"):
        assert before["failure_evidence_complete"] and after["failure_evidence_complete"]
        assert comparison["status"] == "still_failing"
    else:
        assert comparison["status"] == "incomplete"
    assert classification["code"] == code
    if code == "INFRA_ERROR":
        assert classification["reason"].startswith("baseline " if variant == "base_timeout" else "candidate ")
    assert summary["level"] == ("developer_check_failed" if stage == "assertion" else "verification_incomplete")
    assert summary["officialGrade"] == "not_run" and any(f"[{code}]" in s for s in summary["reasons"])


def digest(data):
    return sha256(data).hexdigest()


def check_log(record, snapshot, expected, target):
    log = record["test_log"]
    directory = Path(log["directory"])
    raw = Path(log["metadata"]).read_bytes()
    meta = json.loads(raw)
    assert digest(raw) == log["metadata_sha256"] and meta["id"] == log["id"]
    execution = record["execution"]
    assert meta["execution"] == execution and execution["status"] == "exited"
    assert execution["source"]["snapshot_sha256"] == digest(json.dumps(snapshot, sort_keys=True).encode())
    assert meta["command"][-1] == target and execution["exit_code"] == (0 if expected == "pass" else 1)
    for stream in ("stdout", "stderr"):
        item = log[stream]
        data = Path(item["path"]).read_bytes()
        assert digest(data) == item["sha256"] and len(data) == item["bytes"]
    if expected == "syntax":
        assert execution["stage"] == "syntax" and not meta["test_started"]
        assert not (directory / "report.xml").exists() and "SyntaxError" in record["output"]
    else:
        assert execution["stage"] == "tests" and meta["test_started"]
        cases = list(ElementTree.parse(directory / "report.xml").iter("testcase"))
        if expected == "old":
            passed, failed = cases
            assert passed.get("name") == "test_value" and not list(passed)
            assert failed.get("name") == "test_old" and [child.tag for child in failed] == ["failure"]
            return
        case, = cases
        assert case.get("name") == "test_value"
        assert [child.tag for child in case] == ([] if expected == "pass" else ["failure"])


@pytest.mark.parametrize("variant,base,value,code,comparison,level", [
    ("fixed", "0", "1", "PASS", "assertion_failed_on_base_then_passed", "needs_review"),
    ("new", "1", "0", "REGRESSION", "base_already_passed", "developer_check_failed"),
    ("new_node", "1", "0", "REGRESSION", "still_failing", "developer_check_failed"),
    ("same", "0", "0", "BASELINE_FAILURE", "still_failing", "developer_check_failed"),
    ("different", "2", "0", "UNKNOWN", "still_failing", "developer_check_failed"),
    ("unavailable", "1", "0", "UNKNOWN", "incomplete", "developer_check_failed"),
    ("syntax", "1", "", "REGRESSION", "base_already_passed", "developer_check_failed"),
    ("drift", "0", "1", "UNKNOWN", "incomplete", "verification_incomplete"),
])
def test_FA02_local(tmp_path, variant, base, value, code, comparison, level):
    root, frozen, logs = (tmp_path / name for name in ("repo", "frozen", "logs"))
    root.mkdir()
    frozen.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    test = b"from calc import value\n\ndef test_value():\n    assert value == 1\n"
    target = TARGET
    if variant == "new_node":
        target = "test_calc.py"
        test += b"\ndef test_old():\n    assert value == 0\n"
    if variant == "drift":
        test += b"    from pathlib import Path\n    Path('calc.py').write_bytes(b'value = 9\\n')\n"
    original = {"test_calc.py": test, "calc.py": f"value = {base}\n".encode()}
    for name, raw in original.items():
        (root / name).write_bytes(raw)
        (frozen / name).write_bytes(raw)
    initial = source_snapshot(root)
    assert initial == {k: digest(v) for k, v in original.items()}
    candidate = f"value = {value}\n".encode()
    (tmp_path / "candidate.py").write_bytes(candidate)
    (root / "calc.py").write_bytes(candidate)
    current = {**initial, "calc.py": digest(candidate)}
    assert source_snapshot(root) == current
    task = dict(kind="fix_bug", allowedPaths=["calc.py"], allowTests=True, checkTargets=[target],
                current="wrong value", expected="value equals one")
    tools = TaskRepoTools(root, contract=task, test_python=Path(sys.executable), test_junit=True,
                          test_log_dir=logs, test_env={"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
                                                      "PYTEST_ADDOPTS": "-p no:cacheprovider"})

    def read_initial(name):
        if variant == "unavailable" and name == "calc.py":
            raise KeyError("missing fixture source")
        return (frozen / name).read_bytes()

    checks = LocalDevelopmentChecks(tools, task, logs, initial=initial, snapshot=lambda: source_snapshot(root),
                                    read_initial=read_initial)
    tools.checks = checks
    review = dict(purpose="regression", assumptions="", criteria=[dict(
        requirement="value equals one", scenario="read value", expected="one", expected_basis="assumption",
        start_line=4, end_line=4)])
    response = tools.execute("run_tests", dict(target=target, review=review))
    refreshed = checks.refresh_verification_summary()
    save(tmp_path, initial=initial, candidate=current, final=source_snapshot(root), response=response,
         refreshed=refreshed, review=review)
    assert response["ok"], response
    result = response["data"]
    record, = checks.records
    baseline = record["baseline"]
    saved = json.loads((Path(record["test_log"]["directory"]) / "verification.json").read_bytes())
    assert saved["result"] == record and result["classification"] == record["classification"]
    assert saved["verification"]["level"] == result["verification"]["level"] == level
    assert saved["verification"]["officialGrade"] == "not_run"
    assert record["reviewEvidence"]["testSha256"] == digest(test)
    assert record["checkId"] == record["test_log"]["id"] == tools.test_log_records[0]["id"]
    ids = record["classification"]["logs"]
    assert ids["candidate"] == record["checkId"] and ids["baseline"] != ids["candidate"]
    if variant == "unavailable":
        assert ids["baseline"] is None and "Frozen baseline unavailable" in baseline["failure_detail"]
    else:
        assert ids["baseline"] == baseline["test_log"]["id"]
        assert baseline["execution"]["cwd"] != record["execution"]["cwd"]
        expected = "old" if variant == "new_node" else "pass" if base == "1" else "fail"
        check_log(baseline, initial, expected, target)
    check_log(record, current, "syntax" if not value else "pass" if value == "1" else "fail", target)
    assert record["comparison"]["status"] == comparison
    assert record["passed"] is (variant == "fixed")
    if variant == "drift":
        assert record["check_reason"] == "SOURCE_CHANGED_DURING_CHECK"
        assert refreshed["checks"] == [] and refreshed["level"] == "verification_incomplete"
        current["calc.py"] = digest(b"value = 9\n")
    else:
        assert refreshed == saved["verification"]
    assert source_snapshot(root) == current and source_snapshot(frozen) == initial
    if variant in ("same", "different", "new_node"):
        assert baseline["failure_evidence_complete"] and record["failure_evidence_complete"]
        assert (baseline["failure_evidence"] == record["failure_evidence"]) is (variant == "same")
        assert "test_value" in record["failure_evidence"][0]
        assert ("test_old" if variant == "new_node" else "test_value") in baseline["failure_evidence"][0]
    assert record["classification"]["code"] == code


@pytest.mark.parametrize("ending,status", [
    ("finish", "agent_reported_finished"), ("provider", "error"),
    ("budget", "budget_exhausted"), ("blocked", "step_limit"),
])
def test_FA03_terminal(tmp_path, ending, status):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "calc.py").write_bytes(BUG)
    tools = RepoTools(root)
    tools.require_check_before_completion = True
    last = {"finish": finish(outcome="incomplete", evidence="No check run"),
            "provider": ProviderError("fixture provider failure"),
            "budget": ProviderError("EVALUATION_TOKEN_BUDGET: fixture limit"),
            "blocked": finish()}[ending]
    model = ScriptedModel([read("missing", "absent.py"), read(), last])
    result = Agent(model, tools, trace_dir=tmp_path, max_steps=3).run("inspect calc")
    events = list(map(json.loads, Path(result["trace"]).read_bytes().splitlines()))
    save(tmp_path, result=result, requests=model.requests)
    model.assert_complete()
    prefix = ["start", "context", "decision", "observation", "context", "decision", "observation", "context"]
    tails = {"finish": ["decision", "finish"], "blocked": ["decision", "finish_rejected", "limit"]}
    assert [e["type"] for e in events] == prefix + tails.get(ending, ["error"])
    assert events[3]["result"] == reply(model.requests[1], "missing")
    assert not events[3]["result"]["ok"] and events[3]["result"]["error"] == "ValueError: File missing"
    assert events[6]["result"] == reply(model.requests[2], "read")
    assert events[6]["result"]["ok"] and events[6]["result"]["data"]["sha256"] == digest(BUG)
    assert result["status"] == result["execution_status"] == status
    assert result["steps"] == 3 and result["remaining_decisions"] == 0 and result["tool_actions"] == 2
    assert result["acceptance_status"] == "needs_review" and result["last_test_passed"] is not True
    if ending == "blocked":
        assert events[-2]["reason"] == "CHECK_REQUIRED"
    elif ending == "finish":
        assert result["model_reported_outcome"] == "incomplete" and not result["verified_local_change"]
    else:
        assert result["reason"] == events[-1]["error"] == f"Model failure: ProviderError: {last}"
        assert events[-1]["status"] == status
        assert result["error_code"] == ("EVALUATION_TOKEN_BUDGET" if ending == "budget" else None)


@pytest.mark.parametrize("variant,base,expected", [
    ("same", (0, 1), "BASELINE_FAILURE"),
    ("detail", (2, 1), "UNKNOWN"),
    ("new_parameter", (1, 0), "REGRESSION"),
])
def test_FA04_parameter_identity(tmp_path, variant, base, expected):
    ids = ("a - b | x", "a - b | y")
    source = (
        "import pytest\nfrom calc import values\n"
        f"@pytest.mark.parametrize('i', [0, 1], ids={ids!r})\n"
        "def test_value(i):\n    assert values[i] == 1\n"
    )
    config = dict(temporary=False, repo="pytest", target="test_calc.py", report="report.xml")

    def run(phase, values):
        root = tmp_path / phase
        root.mkdir()
        (root / "test_calc.py").write_text(source, encoding="utf8")
        (root / "calc.py").write_text(f"values = {values!r}\n", encoding="utf8")
        cmd = [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-v",
               "--color=no", "--junitxml=report.xml", "test_calc.py"]
        proc = subprocess.run(cmd, cwd=root, capture_output=True, timeout=30)
        (root / "stdout.txt").write_bytes(proc.stdout)
        (root / "stderr.txt").write_bytes(proc.stderr)
        receipt = execution_receipt(cmd, root, exit_code=proc.returncode)
        xml = (root / "report.xml").read_bytes()
        output = proc.stdout.decode()
        result = interpret_execution(config, receipt, output, report=xml)
        save(root, values=values, result=result)
        assert proc.returncode == 1 and result["failure_evidence_complete"]
        cases = list(ElementTree.fromstring(xml).iter("testcase"))
        assert [case.get("name") for case in cases] == [f"test_value[{label}]" for label in ids]
        assert [[child.tag for child in case] for case in cases] == [
            [] if value == 1 else ["failure"] for value in values]
        index, = [i for i, value in enumerate(values) if value != 1]
        node = f"{TARGET}[{ids[index]}]"
        failure, = result["failure_records"]
        assert failure["test"] == node
        evidence = f"{node} - assert {values[index]} == 1"
        assert f"FAILED {evidence}" in output
        assert result["failure_evidence"] == [failure["evidence"]] == [evidence]
        return result

    before = run("base", base)
    after = run("candidate", (0, 1))
    classification = classify_result(before, after)
    save(tmp_path, classification=classification)
    assert classification["code"] == expected


@pytest.mark.parametrize("variant", ["detail", "unclosed", "truncated"])
def test_FA05_summary_separators(tmp_path, variant):
    config = dict(temporary=False, repo="pytest", target="test_calc.py")
    node = f"{TARGET}[red - green | blue]"
    old = f"FAILED {node} - AssertionError: left - right | old\n1 failed in 0.01s\n"
    text = old.replace(" | old", " | new")
    if variant == "unclosed":
        text = text.replace("blue]", "blue")
    receipt = execution_receipt(["pytest"], "fixture", exit_code=1)
    before = interpret_execution(config, receipt, old)
    after = interpret_execution(config, receipt, text, truncated=variant == "truncated")
    classification = classify_result(before, after)
    save(tmp_path, old=old, text=text, baseline=before, candidate=after, classification=classification)
    assert before["failure_evidence_complete"] and before["failure_records"][0]["test"] == node
    assert after["failure_evidence_complete"] is (variant == "detail")
    if variant == "detail":
        assert after["failure_records"][0]["test"] == node
        assert after["failure_evidence"] == [f"{node} - AssertionError: left - right | new"]
    assert classification["code"] == "UNKNOWN"
