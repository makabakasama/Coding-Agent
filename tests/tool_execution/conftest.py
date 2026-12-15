"""Shared, per-variant local tool workspace."""
from copy import deepcopy
import json
from pathlib import Path
import stat
import subprocess
import sys
from types import SimpleNamespace

import pytest

from repo_agent.backend.services.task_execution_tools import TaskRepoTools


class RecordingTools(TaskRepoTools):
    def execute(self, action, args):
        call = {"action": action, "args": deepcopy(args)}
        self.calls.append(call)
        result = super().execute(action, args)
        call["result"] = deepcopy(result)
        return result


@pytest.fixture
def workspace(tmp_path, request):
    root = tmp_path / "repo"
    logs = tmp_path / "logs"
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"OUT")
    (root / "src").mkdir(parents=True)
    (root / "src/a.py").write_bytes(b"x = 1\ny = 2\n")
    (root / "src/b.py").write_bytes(b"")
    (root / "tests").mkdir()
    body = getattr(request, "param", "assert True")
    target = root / "tests/test_ok.py"
    protected = f"def test_ok():\n    {body}\n".encode()
    target.write_bytes(protected)

    def git(*args):
        return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True).stdout

    git("init", "-q")
    git("config", "core.autocrlf", "false")
    git("add", ".")
    git("-c", "user.name=Offline", "-c", "user.email=offline@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
    index = git("ls-files", "--stage", "-z")

    calls = []

    def make_tools(**overrides):
        contract = {"kind": "fix_bug", "allowedPaths": ["src"], "allowTests": True,
                    "checkTargets": ["tests/test_ok.py::test_ok"], **overrides}
        tools = RecordingTools(root, contract=contract, test_python=Path(sys.executable),
                               test_env={"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
                               test_junit=True, test_log_dir=logs)
        tools.policy_check = lambda: True
        tools.calls = calls
        return tools

    yield SimpleNamespace(root=root, logs=logs, outside=outside, tools=make_tools(),
                          make_tools=make_tools)
    (tmp_path / "dispatch.json").write_text(
        json.dumps({"node": request.node.nodeid, "calls": calls}, indent=2), encoding="utf-8")
    assert target.read_bytes() == protected
    assert outside.read_bytes() == b"OUT"
    assert git("ls-files", "--stage", "-z") == index


def tree(base, ignored):
    """Include empty directories and link destinations without walking reparse points."""
    result = {}

    def visit(folder):
        for path in folder.iterdir():
            key = path.relative_to(base).as_posix()
            if key in ignored:
                continue
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                result[key] = ("link", str(path.resolve()))
            elif path.is_dir():
                result[key] = None
                visit(path)
            else:
                result[key] = path.read_bytes()

    visit(base)
    return result


@pytest.fixture
def case(workspace):
    # Changes to the expected tree come only from fixture setup and fixed expectations.
    workspace.ignored = {"repo/.git"}
    workspace.expected = tree(workspace.root.parent, workspace.ignored)
    yield workspace
    expected = {k: v for k, v in workspace.expected.items() if k not in workspace.ignored}
    assert tree(workspace.root.parent, workspace.ignored) == expected
