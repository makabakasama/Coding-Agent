"""CI and local offline acceptance. Keep raw pytest output under runs/."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "scripts/run-component-evaluation.py"
SELF = "tests/test_component_evaluation.py"
# Independent of the live collection: renames, skips and equal-size swaps must block CI.
CONTROLS = [
    "test_catalog", "test_rr_migration", "test_compare",
    "test_bad_collection_never_executes_first_item", "test_worker_requires_fresh_directory",
    *(f"test_gate[{fault}]" for fault in (
        "none", "empty", "duplicate", "replacement", "skip", "fail", "setup", "sub_missing",
        "sub_fail", "sub_duplicate", "xfail", "no_teardown", "bad_xml", "no_xml", "wrong_case",
        "nonzero", "xml_skip", "missing_call", "empty_selection",
    )),
]


def announce(line):
    print(line, flush=True)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf8") as stream:
            stream.write(line + "\n\n")


def check(label, result, expected, mandatory, children):
    nodes = result["nodes"]
    stars = result["mandatory"]
    sub = result["subtests"]
    counts = (sum(v == "PASS" for v in nodes.values()), sum(v == "PASS" for v in stars.values()),
              sum(r["passed"] for r in sub.values()))
    ok = (result["ok"] and result["status"] == "PASS" and counts == (expected, mandatory, children)
          and len(nodes) == expected and len(stars) == mandatory
          and sum(r["actual"] for r in sub.values()) == children)
    announce(f"**{label} / {'PASS' if ok else 'BLOCKED'}**  "
             f"Main {counts[0]}/{expected}, mandatory {counts[1]}/{mandatory}, subtests {counts[2]}/{children}")
    if not ok:
        # No trace, parameters, console output or local paths in the public job log.
        failures = {n.partition("[")[0] for n, state in nodes.items() if state != "PASS"}
        for name in sorted(failures)[:10]:
            if re.fullmatch(r"tests/[\w./:]+", name):
                announce(f"- `{name}`")
        raise SystemExit(f"{label} failed or evidence incomplete. Reproduce locally with scripts/check-components.py")


def main():
    gate = runpy.run_path(str(ENTRY))
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
                                     "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA") if k in os.environ}
    env.update(GIT_CONFIG_COUNT="0", GIT_TERMINAL_PROMPT="0", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
               PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    out = ROOT / "runs" / ("gate-self-" + uuid.uuid4().hex[:10])
    out.mkdir(parents=True)
    print(out.relative_to(ROOT))
    rows = [dict(nodeid=SELF + "::" + name, junit=["tests.test_component_evaluation", name])
            for name in CONTROLS]
    gate["save"](out / "selection.json", rows)
    worker = """import json, runpy, sys
from pathlib import Path
gate = runpy.run_path('scripts/run-component-evaluation.py')
sys.addaudithook(gate['offline'])
sys.path.insert(0, str(Path.cwd()))
import pytest
if pytest.__version__ != '9.1.1':
    raise SystemExit('Expected pytest 9.1.1')
out = Path(sys.argv[1])
nodes = [r['nodeid'] for r in json.loads((out/'selection.json').read_bytes())]
with (out/'events.jsonl').open('x', encoding='utf8') as stream:
    sys.exit(pytest.main(sys.argv[2:], plugins=[gate['Recorder'](stream, nodes)]))
"""
    python = [sys.executable, "-I", "-B", "-X", "utf8"]
    cmd = [*python, "-c", worker, str(out), "-q", "-p", "no:cacheprovider", "--tb=short",
           "--basetemp=" + str(out / "tmp"), "--junitxml=" + str(out / "results.xml"), SELF]
    sources = gate["sources"]()
    sources["scripts/check-components.py"] = sha256(Path(__file__).read_bytes()).hexdigest()
    with (out / "console.log").open("xb") as stream:
        rc = subprocess.call(cmd, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT)
    gate["save"](out / "manifest.json", dict(command=cmd, exit_code=rc, python=sys.version, sources=sources,
                 head=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, env=env, text=True).strip(),
                 hashes={f.name: sha256(f.read_bytes()).hexdigest() for f in out.iterdir() if f.is_file()}))
    if not (out / "events.jsonl").is_file():
        raise SystemExit("Self-check did not start. Check Python 3.12 and pytest 9.1.1.")
    events = list(map(json.loads, (out / "events.jsonl").read_bytes().splitlines()))
    result = gate["judge"](rows, events, out / "results.xml", rc)
    gate["save"](out / "result.json", result)
    check("Gate controls", result, 24, 0, 0)

    with (out / "full-console.log").open("xb") as stream:
        rc = subprocess.call([*python, str(ENTRY), "--scope", "all"], cwd=ROOT, env=env,
                             stdout=stream, stderr=subprocess.STDOUT)
    with (out / "full-console.log").open(encoding="utf8") as stream:
        full = Path(stream.readline().strip())
    if full.parent != ROOT / "runs" or not (full / "result.json").is_file():
        raise SystemExit("Full gate produced no result. Check the catalog PIN and Git checkout.")
    print(full.relative_to(ROOT))
    result = json.loads((full / "result.json").read_bytes())
    check("Offline components", result, 254, 35, 66)
    if rc:
        raise SystemExit(rc)


if __name__ == "__main__":
    main()
