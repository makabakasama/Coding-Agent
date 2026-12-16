"""Synthetic gate controls, excluded from the component denominator."""
import importlib.util
import json
from hashlib import sha256
from pathlib import Path

import pytest


spec = importlib.util.spec_from_file_location("gate", Path(__file__).resolve().parents[1] /
                                             "scripts/run-component-evaluation.py")
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


def test_catalog():
    expected = dict(all=254, mandatory=35, TE=40, AL=15, PP=44, CM=25, PC=40, TI=16, FA=39, RR=26)
    for scope, count in expected.items():
        rows = gate.select(scope)
        assert len(rows) == len({r["nodeid"] for r in rows}) == len({tuple(r["junit"]) for r in rows}) == count
    assert sum(bool(r["components"]) for r in gate.select("all")) == 221
    assert sum(r.get("subtests", 0) for r in gate.select("all")) == 66
    assert len({r["junit"][1][5:9] for r in gate.select("mandatory")}) == 19
    assert not any("cross_file_delivery_through_saved_task_and_http" in r["nodeid"] for r in gate.select("all"))


@pytest.mark.parametrize("fault", [
    "none", "empty", "duplicate", "replacement", "skip", "fail", "setup", "sub_missing",
    "sub_fail", "sub_duplicate", "xfail", "no_teardown", "bad_xml", "no_xml", "wrong_case",
    "nonzero", "xml_skip", "missing_call", "empty_selection",
])
def test_gate(tmp_path, fault):
    rows = [dict(nodeid="test_a.py::test_b", junit=["test_a", "test_b"], subtests=1, mandatory=True)]
    node = rows[0]["nodeid"]
    collection = dict(kind="collection", nodes=[node])
    reports = {k: dict(kind=k, node=node, outcome="passed") for k in ("setup", "subtest", "call", "teardown")}
    events = [collection, *reports.values()]
    xml = tmp_path / "results.xml"
    case = '<testcase classname="test_a" name="test_b"/>'
    if fault == "empty":
        collection["nodes"] = []
    elif fault == "empty_selection":
        rows.clear()
    elif fault == "duplicate":
        collection["nodes"].append(node)
    elif fault == "replacement":
        collection["nodes"] = ["test_a.py::other"]
    elif fault in ("skip", "fail"):
        reports["call"]["outcome"] = "skipped" if fault == "skip" else "failed"
    elif fault in ("sub_fail", "setup"):
        reports["subtest" if fault == "sub_fail" else "setup"]["outcome"] = "failed"
    elif fault == "xfail":
        reports["call"]["xfail"] = True
    elif fault == "sub_duplicate":
        events.append(reports["subtest"])
    elif fault in ("no_teardown", "sub_missing", "missing_call"):
        events.remove(reports[{"no_teardown": "teardown", "sub_missing": "subtest", "missing_call": "call"}[fault]])
    elif fault == "wrong_case":
        case = case.replace("test_b", "test_c")
    elif fault == "xml_skip":
        case = case.replace("/>", "><skipped/></testcase>")
    if fault != "no_xml":
        xml.write_text("<" if fault == "bad_xml" else
                       '<testsuites><testsuite tests="2" failures="0" errors="0" skipped="0">'
                       + case + "</testsuite></testsuites>", encoding="utf8")
    result = gate.judge(rows, events, xml, int(fault == "nonzero"))
    assert result["ok"] is (fault == "none")
    if fault in ("sub_fail", "fail"):
        assert result["mandatory"][node] == "FAIL"
    if fault in ("sub_missing", "skip", "empty"):
        assert result["mandatory"][node] == "UNCOVERED"


def test_rr_migration():
    rows = gate.select("all")
    rr = gate.select("RR")
    shared = {r["nodeid"] for r in rr} & {r["nodeid"] for r in gate.select("TE")}
    assert shared == {
        "tests/tool_execution/test_runtime.py::test_TE22_timeout_reaps_descendants",
        "tests/tool_execution/test_runtime.py::test_TE23_interrupt_is_recorded_then_propagated",
    }
    assert {r["nodeid"] for r in rr if r.get("mandatory")} == shared
    # Frozen JUnit identities from both RR rounds, independent of the live catalog PIN.
    identities = json.dumps(sorted(r["junit"] for r in rr), separators=(",", ":"))
    assert sha256(identities.encode()).hexdigest() == "137b251bb207c9f43350d81353a592dc19cd05cffdd3a54ee5355f42a73b918f"

    # Project out only the intended migration and verify every previous field.
    previous = []
    added = []
    for row in rows:
        if row["nodeid"].startswith("tests/test_runtime_reliability.py::"):
            assert row["components"] == ["RR"] and not row.get("subtests")
            added.append(row["nodeid"])
        else:
            previous.append({**row, "components": [c for c in row["components"] if c != "RR"]})
    assert len(previous) == 230 and len(added) == 24
    raw = "[\n" + ",\n".join("  " + json.dumps(r) for r in previous) + "\n]\n"
    assert sha256(raw.encode()).hexdigest() == "5e456c94c35e8e34c45875a921714daf6924d6ac1a19a4c5a6f9ef003b024025"

    def passing(selection):
        return dict(scope="all", nodes={r["nodeid"]: "PASS" for r in selection},
                    subtests={r["nodeid"]: r["subtests"] for r in selection if r.get("subtests")})

    assert gate.difference(passing(previous), passing(rows)) == dict(
        added=sorted(added), removed=[], changed={}, subtests_changed=False)


def test_compare():
    old = dict(scope="AL", nodes={"a": "PASS", "b": "FAIL"}, subtests={})
    new = dict(scope="AL", nodes={"b": "PASS", "c": "PASS"}, subtests={})
    assert gate.difference(old, new) == dict(added=["c"], removed=["a"], changed={"b": ["FAIL", "PASS"]},
                                             subtests_changed=False)
    with pytest.raises(ValueError):
        gate.difference(old, dict(new, scope="all"))


def test_bad_collection_never_executes_first_item(tmp_path):
    import subprocess
    import sys

    sample = tmp_path / "test_probe.py"
    sample.write_text("def test_probe():\n    from pathlib import Path\n    Path('ran').touch()\n", encoding="utf8")
    code = """
import runpy, sys
from pathlib import Path
gate = runpy.run_path(sys.argv[1])
sys.addaudithook(gate['offline'])
import pytest
with Path('events').open('x') as stream:
    sys.exit(pytest.main(['-p', 'no:cacheprovider', 'test_probe.py'],
                         plugins=[gate['Recorder'](stream, ['different'])]))
"""
    proc = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(gate.__file__)],
                          cwd=tmp_path, capture_output=True, timeout=30)
    (tmp_path / "probe.log").write_bytes(proc.stdout + proc.stderr)
    assert proc.returncode == 4
    assert json.loads((tmp_path / "events").read_bytes()) == {
        "kind": "collection", "nodes": ["test_probe.py::test_probe"]}
    assert not (tmp_path / "ran").exists()


def test_worker_requires_fresh_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    for directory in (tmp_path / "gate-1234567890", tmp_path / "runs/gate-1234567890"):
        directory.mkdir(parents=True)
        for name in ("manifest.json", "selection.json", "console.log"):
            (directory / name).touch()
        if directory.parent == tmp_path:
            with pytest.raises(ValueError):
                gate.claim(directory)
            continue
        (directory / "tmp").mkdir()
        sentinel = directory / "tmp/keep"
        sentinel.touch()
        with pytest.raises(ValueError):
            gate.claim(directory)
        assert sentinel.exists()
    fresh = tmp_path / "runs/gate-0123456789"
    fresh.mkdir()
    for name in ("manifest.json", "selection.json", "console.log"):
        (fresh / name).touch()
    gate.claim(fresh)
    with pytest.raises(ValueError):
        gate.claim(fresh)
