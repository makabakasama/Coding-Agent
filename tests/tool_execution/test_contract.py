"""TE01–17. Observe real dispatch and independently compare filesystem outcomes."""
import codecs
from copy import deepcopy
from hashlib import sha256
import json
import os
import subprocess
from unittest.mock import patch

import pytest

from repo_agent.backend.services.local_development_checks import LocalDevelopmentChecks, source_snapshot
from repo_agent.core import tools as tool_module
from repo_agent.core.decisions import DecisionError, parse_tool_decision
from repo_agent.core.tools import RepoTools


A = "src/a.py"
T = "tests/test_ok.py::test_ok"
READ = {"path": A, "start": 1, "end": 1}


def accepted(result):
    assert result["ok"] is True, result
    return result["data"]


def rejected(result, reason):
    assert result["ok"] is False, result
    assert reason in result["error"], result


def native(args):
    return {"role": "assistant", "tool_calls": [{"type": "function", "id": "call_1",
            "function": {"name": "read_file", "arguments": json.dumps(args)}}]}


def dispatch(tools, message):
    decision = parse_tool_decision(message)
    return tools.execute(decision.action, decision.args)


def read(tools, path=A, end=1):
    return accepted(tools.execute("read_file", {"path": path, "start": 1, "end": end}))["snapshot_id"]


def edit(tools, snapshot, line=1, text="x = 4"):
    return tools.execute("replace_lines", {"snapshot_id": snapshot, "start": line,
                                           "end": line, "new_text": text})


def create(tools, path, content="x"):
    return tools.execute("create_file", {"path": path, "content": content})


def test_TE01_native_read(case):
    with patch.object(case.tools, "read_file", wraps=case.tools.read_file) as handler:
        data = accepted(dispatch(case.tools, native(READ)))
        handler.assert_called_once_with(**READ)
    assert len(case.tools.calls) == 1
    assert (data["content"], data["start"], data["end"]) == ("1: x = 1", 1, 1)
    assert data["snapshot_id"]
    assert data["sha256"] == sha256(case.expected["repo/" + A]).hexdigest()


@pytest.mark.parametrize("args,reason", [
    ({"start": 1, "end": 1}, "Missing required"),
    ({**READ, "start": True}, "must be integer"),
    ({**READ, "end": 202}, "201 inclusive lines"),
    ({**READ, "extra": 1}, "Unexpected arguments"),
], ids=["missing", "bool", "range", "extra"])
def test_TE02_schema(case, args, reason):
    with pytest.raises(DecisionError, match=reason):
        dispatch(case.tools, native(args))
    assert case.tools.calls == []


@pytest.mark.parametrize("variant,reason", [
    ("legacy", "not offered"), ("double", "exactly one"), ("json", "not valid JSON")])
def test_TE03_protocol(case, variant, reason):
    message = native(READ)
    calls = message["tool_calls"]
    if variant == "legacy":
        calls[0]["function"] = {"name": "apply_patch", "arguments": '{"patch":"x"}'}
    elif variant == "double":
        calls.append({**deepcopy(calls[0]), "id": "call_2"})
    else:
        calls[0]["function"]["arguments"] = "{"
    with pytest.raises(DecisionError, match=reason):
        dispatch(case.tools, message)
    assert case.tools.calls == []


def test_TE04_unknown_handler(case, monkeypatch):
    tools = RepoTools(case.root, allow_writes=True, allow_tests=True, test_junit=True,
                      test_log_dir=case.logs)

    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected handler invocation")

    for name in ("list_files", "search_code", "read_file", "apply_patch", "replace_text",
                 "replace_lines", "create_file", "run_tests"):
        monkeypatch.setattr(tools, name, unexpected)
    rejected(tools.execute("missing", {}), "Unsupported action")


def test_TE05_page_replay(case):
    def page(cursor=""):
        return accepted(case.tools.execute("list_files", {"subdir": "src", "limit": 1, "cursor": cursor}))

    first = page()
    assert first["has_more"] and not first["complete"] and first["next_cursor"]
    last = page(first["next_cursor"])
    assert last == page(first["next_cursor"])
    assert last["complete"] and not last["has_more"] and last["next_cursor"] is None
    assert sorted(first["files"] + last["files"]) == [A, "src/b.py"]
    assert len(case.tools.calls) == 3


def test_TE06_case_insensitive(case):
    result = case.tools.search_code(query="X =", path=A)
    hit, = result["matches"]
    assert (hit["file"], hit["line"], hit["text"]) == (A, 1, "x = 1")
    assert result["matched_lines_total"] == 1 and result["scan_complete"]


def test_TE07_escape(case):
    for result in (case.tools.execute("read_file", {**READ, "path": "../outside.txt"}),
                   create(case.tools, "../new.py")):
        rejected(result, "protected or invalid")
        assert "OUT" not in str(result)
    assert not (case.root.parent / "new.py").exists()


def test_TE08_external_link(case):
    target = case.root.parent / "external"
    target.mkdir()
    link = case.root / "src/link"
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                       check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)
    assert link.resolve(strict=True) == target
    case.expected.update({"external": None, "repo/src/link": ("link", str(target))})
    rejected(create(case.tools, "src/link/new.py"), "escapes repository root")
    assert list(target.iterdir()) == []


@pytest.mark.parametrize("readonly", [False, True], ids=["scope", "readonly"])
def test_TE09_scope(case, readonly):
    tools = case.make_tools(kind="read_code", allowedPaths=[]) if readonly else case.tools
    rejected(create(tools, "src/new.py" if readonly else "other/a.py"), "exceeds allowed")


@pytest.mark.parametrize("path", ["tests/n.py", "conftest.py"])
def test_TE10_protected_creation(case, path):
    rejected(create(case.make_tools(allowedPaths=["."]), path), "exceeds allowed")


@pytest.mark.parametrize("path,frozen", [("tests/test_ok.py", True), ("src/checks.py", True),
                                         ("src/checks.py", False)], ids=["tests", "frozen", "control"])
def test_TE10_frozen_edit(case, path, frozen):
    if path == "src/checks.py":
        body = b"def test_fixed():\n    assert True\n"
        (case.root / path).write_bytes(body)
        case.expected["repo/" + path] = body
    targets = [T] + (["src/checks.py::test_fixed"] if frozen and path != "tests/test_ok.py" else [])
    tools = case.make_tools(allowedPaths=["."], checkTargets=targets)
    before = sha256((case.root / path).read_bytes()).digest()
    result = edit(tools, read(tools, path), text="# changed")
    if frozen:
        rejected(result, "exceeds allowed")
        assert sha256((case.root / path).read_bytes()).digest() == before
    else:
        data = accepted(result)
        assert data["applied"] and data["consistent"]
        case.expected["repo/" + path] = b"# changed\n    assert True\n"


@pytest.mark.parametrize("action", ["create_file", "run_tests"])
@pytest.mark.parametrize("unavailable", [False, True], ids=["deny", "unavailable"])
def test_TE11_audit(case, action, unavailable, monkeypatch):
    events = []
    original = subprocess.Popen

    def audit():
        events.append("audit")
        if unavailable:
            raise OSError("offline")
        return False

    def launch(argv, *args, **kwargs):
        if os.path.basename(str(argv[0])).lower() not in ("git", "git.exe"):
            events.append("launch")
        return original(argv, *args, **kwargs)

    case.tools.policy_check = audit
    monkeypatch.setattr(subprocess, "Popen", launch)
    args = {"target": T} if action == "run_tests" else {"path": "src/n.py", "content": "x"}
    with (patch.object(case.tools, action, wraps=getattr(case.tools, action)) as handler,
          patch.object(tool_module, "run_check_command", wraps=tool_module.run_check_command) as check):
        result = case.tools.execute(action, args)
        handler.assert_not_called()
        check.assert_not_called()
    rejected(result, "audit unavailable" if unavailable else "audit failed")
    assert events == ["audit"]
    assert not case.tools.test_log_records and not list(case.logs.iterdir())


def test_TE12_exclusive_replay(case):
    path = "src/d/n.py"
    text = "\u6807\u8bb0 = 1\n"
    raw = text.encode()
    data = accepted(create(case.tools, path, text))
    assert data["created"] and data["applied"] and data["consistent"]
    assert data["sha256"] == data["after_sha256"] == sha256(raw).hexdigest()
    file = case.root / path
    assert file.read_bytes() == raw
    with file.open("rb") as stream:
        rejected(create(case.tools, path, text), "already exists")
        assert os.path.samestat(os.fstat(stream.fileno()), file.stat())
    case.expected.update({"repo/src/d": None, "repo/" + path: raw})


def test_TE13_displayed_range(case):
    rejected(edit(case.tools, read(case.tools), 2, "y = 3"), "displayed lines")


def test_TE14_external_change(case):
    snapshot = read(case.tools)
    file = case.root / A
    before = file.stat()
    raw = b"x = 1\ny = 3\n"
    file.write_bytes(raw)
    os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = file.stat()
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)
    case.expected["repo/" + A] = raw
    rejected(edit(case.tools, snapshot), "whole-file version mismatch")


def test_TE15_snapshot_expiry(case):
    before = codecs.BOM_UTF8 + b"x = 1\r\ny = 2\r\n"
    after = before.replace(b"x = 1", b"x = 4")
    file = case.root / A
    file.write_bytes(before)
    first, second = read(case.tools, end=2), read(case.tools, end=2)
    assert first != second
    result = accepted(edit(case.tools, first))
    assert result["applied"] and result["consistent"]
    assert result["before_sha256"] == sha256(before).hexdigest()
    assert result["after_sha256"] == sha256(after).hexdigest()
    assert file.read_bytes() == after
    case.expected["repo/" + A] = after
    for snapshot in (first, second):
        rejected(edit(case.tools, snapshot), "expired snapshot_id")
        assert file.read_bytes() == after


def test_TE16_syntax_advisory(case):
    path = "src/bad.py"
    data = accepted(create(case.tools, path, "x =\n"))
    assert data["applied"] and data["syntax_check"]["status"] == "failed"
    assert data["syntax_check"]["advisory"] is True
    case.expected["repo/" + path] = b"x =\n"
    with pytest.raises(SyntaxError):
        compile((case.root / path).read_bytes(), path, "exec")


def test_TE17_temporary_namespace(case):
    initial = source_snapshot(case.root)
    original = {path: (case.root / path).read_bytes() for path in initial}
    task = {**case.tools.contract, "current": "missing check", "expected": "isolated check",
            "allowTemporaryChecks": True}
    checks = LocalDevelopmentChecks(case.tools, task, case.logs, initial=initial,
                                    snapshot=lambda: source_snapshot(case.root),
                                    read_initial=original.__getitem__)
    case.tools.checks = checks
    path = ".agent-checks/p.py"
    text = "assert True\n"
    with patch.object(checks.files, "execute", wraps=checks.files.execute) as routed:
        created = accepted(create(case.tools, path, text))
        viewed = accepted(case.tools.execute("read_file", {**READ, "path": path}))
        assert [c.args for c in routed.call_args_list] == [
            ("create_file", {"path": "p.py", "content": text}),
            ("read_file", {**READ, "path": "p.py"})]
    assert created["path"] == viewed["file"] == path
    assert created["artifact_role"] == viewed["artifact_role"] == "agent_check"
    assert created["applied"] and created["consistent"]
    assert viewed["content"] == "1: assert True"
    case.expected.update({"logs/agent-checks": None, "logs/agent-checks/p.py": text.encode()})
