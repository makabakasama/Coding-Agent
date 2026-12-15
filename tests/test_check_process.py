"""Local process lifecycle regressions beyond the fixed TE22 scenario."""
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch

import pytest

from repo_agent.core.tools import RepoTools


def test_timeout_after_leader_exit_keeps_both_streams(tmp_path):
    # The launcher and its immediate child exit normally. The grandchild
    # inherits the streams, so killing only the launcher cannot end the check.
    root = tmp_path / "fixture with spaces"
    root.mkdir()
    script = root / "check with spaces.py"
    script.write_text("""\
from pathlib import Path
import subprocess, sys, time
depth = int(sys.argv[1]) if len(sys.argv) == 2 else 0
if depth < 2:
    subprocess.Popen([sys.executable, __file__, str(depth + 1)])
else:
    print("grandchild stdout", flush=True)
    print("grandchild stderr", file=sys.stderr, flush=True)
    limit = time.monotonic() + 10
    while time.monotonic() < limit:
        if Path("probe").exists():
            Path("survived").touch()
            break
        time.sleep(0.02)
""", encoding="utf-8")
    tools = RepoTools(root, allow_tests=True, test_timeout=2, test_log_dir=tmp_path / "logs",
                      test_argv=[sys.executable, "{target}"])
    try:
        result = tools.run_tests(script.name)
    finally:
        (root / "probe").touch()
    assert result["timed_out"] and not result["passed"]
    assert result["execution"]["status"] == "timed_out"
    assert result["execution"]["elapsed_seconds"] < 5
    for name in ("stdout", "stderr"):
        log = Path(result["test_log"][name]["path"])
        assert log.read_bytes().strip() == f"grandchild {name}".encode()
    time.sleep(0.25)
    assert not (root / "survived").exists()


def test_failed_launch_returns_no_success_receipt(tmp_path):
    tools = RepoTools(tmp_path, allow_tests=True, test_argv=[str(tmp_path / "missing"), "{target}"])
    result = tools.run_tests("check.py")
    assert not result["passed"] and not result["test_started"] and not result["timed_out"]
    assert result["exit_code"] is None
    assert result["execution"]["status"] == "not_started"


@pytest.mark.parametrize("elapsed", [2.0, 5.0])
def test_syntax_and_test_share_one_deadline(tmp_path, elapsed):
    tools = RepoTools(tmp_path, allow_tests=True, test_timeout=5)
    passed = subprocess.CompletedProcess([], 0, b"1 passed in 0.10s\n", b"")
    with (patch("repo_agent.core.tools.time") as clock,
          patch("repo_agent.core.tools.run_check_command", return_value=passed) as run):
        clock.monotonic.side_effect = [10.0, 10.0 + elapsed, 10.0 + elapsed]
        result = tools.run_tests("test_ok.py", changed_python=["a.py"])
    assert run.call_args_list[0].kwargs["timeout"] == 5
    if elapsed == 5:
        assert run.call_count == 1
        assert result["timed_out"] and not result["passed"] and not result["test_started"]
    else:
        assert run.call_count == 2 and run.call_args_list[1].kwargs["timeout"] == 5 - elapsed
        assert result["test_started"] and result["passed"]
