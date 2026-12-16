"""Run the frozen offline component suite in an isolated pytest process."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import uuid
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "tests/component-evaluation.json"
# Change only with a reviewed update of the selection, never from live collection.
PIN = "2d7163088357cda1075a77c9ee24fc6fa0277b321fdaca21b9edc06483b9c278"
SCOPES = ("all", "mandatory", "TE", "AL", "PP", "CM", "PC", "TI", "FA", "RR")


def save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf8")


def select(scope):
    raw = CATALOG.read_bytes().replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("Review selection changes before updating PIN")
    rows = json.loads(raw)
    return [row for row in rows if scope == "all" or scope in row["components"]
            or (scope == "mandatory" and row.get("mandatory"))]


def offline(event, args):
    if event in {"urllib.Request", "socket.bind", "socket.connect", "socket.getaddrinfo"}:
        raise PermissionError("Offline checks only")
    if event == "open" and isinstance(args[0], (str, bytes)):
        if Path(os.fsdecode(args[0])).name.lower().startswith(".env"):
            raise PermissionError("No dotenv files")


class Recorder:
    def __init__(self, stream, expected):
        self.stream = stream
        self.expected = expected

    def emit(self, **event):
        print(json.dumps(event), file=self.stream, flush=True)

    def pytest_collection_finish(self, session):
        nodes = [item.nodeid for item in session.items]
        self.emit(kind="collection", nodes=nodes)
        if Counter(nodes) != Counter(self.expected):
            import pytest
            pytest.exit("Unexpected collection", returncode=4)

    def pytest_runtest_logreport(self, report):
        context = getattr(report, "context", None)
        self.emit(kind="subtest" if context is not None else report.when,
                  node=report.nodeid, outcome=report.outcome, duration=report.duration,
                  xfail=hasattr(report, "wasxfail"), context=str(context) if context else None)


def claim(directory):
    # pytest removes an existing basetemp. Refuse any reused or redirected run.
    if (directory.resolve() != directory or directory.parent != ROOT / "runs"
            or not re.fullmatch(r"gate-[0-9a-f]{10}", directory.name)
            or {p.name for p in directory.iterdir()} != {"manifest.json", "selection.json", "console.log"}
            or any(p.resolve() != p or not p.is_file() for p in directory.iterdir())):
        raise ValueError("Expected a new gate directory with only its manifest, selection and console log")
    (directory / "worker.lock").touch(exist_ok=False)


def worker(directory):
    claim(directory)
    sys.addaudithook(offline)
    sys.path.insert(0, str(ROOT))
    import pytest
    import repo_agent.core.config as config
    config.read_dotenv = lambda: {}
    import repo_agent.core.provider as provider
    provider.read_dotenv = lambda: {}
    scope = json.loads((directory / "manifest.json").read_bytes())["scope"]
    rows = select(scope)
    if not rows or rows != json.loads((directory / "selection.json").read_bytes()):
        raise ValueError("Selection mismatch")
    nodes = [r["nodeid"] for r in rows]
    # Request parent functions. Collection must then match every frozen parameter.
    targets = list(dict.fromkeys(n.partition("[")[0] for n in nodes))
    args = ["-q", "-p", "no:cacheprovider", "--tb=short", "--basetemp=" + str(directory / "tmp"),
            "--junitxml=" + str(directory / "results.xml"), *targets]
    save(directory / "pytest.json", dict(version=pytest.__version__, args=args, provider=provider.__file__))
    with (directory / "events.jsonl").open("x", encoding="utf8") as stream:
        return pytest.main(args, plugins=[Recorder(stream, nodes)])


def judge(rows, events, xml, rc):
    problems = []
    expected = {r["nodeid"]: r for r in rows}
    reports = defaultdict(list)
    collections = []
    for e in events:
        if e["kind"] == "collection":
            collections.append(e["nodes"])
        else:
            reports[e["node"]].append(e)
    if not rows or len(expected) != len(rows) or len(collections) != 1:
        problems.append("Empty or duplicate selection / invalid collection event count")
    collected = Counter(n for group in collections for n in group)
    if collected != Counter(expected.keys()) or reports.keys() - expected.keys():
        problems.append("Node mismatch: " + repr(dict(missing=list(expected.keys() - collected.keys()),
                        extra=list((collected.keys() | reports.keys()) - expected.keys()),
                        duplicates=[n for n, count in collected.items() if count > 1])))
    if rc:
        problems.append(f"pytest exit {rc}")
    cases = defaultdict(list)
    try:
        suite, = ET.parse(xml).getroot().findall("testsuite")
        for case in suite.findall("testcase"):
            cases[case.get("classname"), case.get("name")].append(case)
        if set(cases) != {tuple(r["junit"]) for r in rows} or len(cases) != len(rows):
            problems.append("JUnit identity mismatch")
        if int(suite.attrib["tests"]) != len(rows) + sum(r.get("subtests", 0) for r in rows):
            problems.append("JUnit aggregate mismatch (pytest 9.1.1)")
        if any(int(suite.attrib[k]) for k in ("errors", "failures", "skipped")):
            problems.append("JUnit non-pass totals")
    except (OSError, ValueError, KeyError, ET.ParseError) as exc:
        problems.append(f"Invalid JUnit: {exc}")
    status, subs = {}, {}
    for node, row in expected.items():
        records = reports[node]
        main = [r for r in records if r["kind"] != "subtest"]
        children = [r for r in records if r["kind"] == "subtest"]
        count = row.get("subtests", 0)
        if children or count:
            subs[node] = dict(expected=count, actual=len(children),
                              passed=sum(e["outcome"] == "passed" and not e.get("xfail") for e in children))
        matches = cases[tuple(row["junit"])]
        if any(e["outcome"] == "failed" and e["kind"] in ("call", "subtest") for e in records):
            verdict = "FAIL"
        elif any(e["outcome"] == "failed" for e in records) or collected[node] > 1:
            verdict = "INFRA"
        elif not collected[node] or not records or any(e["outcome"] == "skipped" for e in records):
            verdict = "UNCOVERED"
        elif ([e["kind"] for e in main] != ["setup", "call", "teardown"]
              or any(e["outcome"] != "passed" or e.get("xfail") for e in records)
              or len(children) > count or len(matches) != 1 or len(matches[0])):
            verdict = "INFRA"
        elif len(children) < count:
            verdict = "UNCOVERED"
        else:
            verdict = "PASS"
        status[node] = verdict
    totals = {k: list(status.values()).count(k) for k in ("PASS", "FAIL", "INFRA", "UNCOVERED")}
    status_code = ("FAIL" if totals["FAIL"] else "INFRA" if problems or totals["INFRA"]
                   else "UNCOVERED" if totals["UNCOVERED"] else "PASS")
    return dict(status=status_code, ok=not problems and totals["PASS"] == len(rows), issues=problems,
                totals=totals, nodes=status, subtests=subs,
                mandatory={r["nodeid"]: status[r["nodeid"]] for r in rows if r.get("mandatory")})


def difference(old, new):
    if old["scope"] != new["scope"]:
        raise ValueError("Comparison requires identical scope")
    a, b = old["nodes"], new["nodes"]
    return dict(added=sorted(b.keys() - a.keys()), removed=sorted(a.keys() - b.keys()),
                changed={k: [a[k], b[k]] for k in sorted(a.keys() & b.keys()) if a[k] != b[k]},
                subtests_changed=old["subtests"] != new["subtests"])


def markdown(result):
    sub = list(result["subtests"].values())
    mandatory = list(result["mandatory"].values())
    lines = [f"# Offline component checks · {result['scope']}", "",
             f"Selected scope {result['status']}", "",
             " | ".join(f"{key} {value}" for key, value in result["totals"].items()),
             f"- Mandatory {mandatory.count('PASS')}/{len(mandatory)}",
             f"- Subtests {sum(s['passed'] for s in sub)}/{sum(s['expected'] for s in sub)}",
             *["- " + issue for issue in result["issues"]]]
    lines += [f"- {v} {k}" for k, v in result["nodes"].items() if v != "PASS"]
    if "diff" in result:
        lines.extend(["", "## Comparison", "", "~~~json", json.dumps(result["diff"], indent=2), "~~~"])
    return "\n".join(lines) + "\n"


def sources():
    paths = [CATALOG, Path(__file__).resolve(), *ROOT.glob("tests/**/*.py"), *ROOT.glob("repo_agent/**/*.py"),
             ROOT / "examples/live_llm_smoke.py"]
    return {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in paths}


def run(scope, compare):
    rows = select(scope)
    out = ROOT / "runs" / ("gate-" + uuid.uuid4().hex[:10])
    out.mkdir(parents=True)
    print(out, flush=True)
    save(out / "selection.json", rows)
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP",
                                     "TMP", "USERPROFILE", "LOCALAPPDATA") if k in os.environ}
    env.update(GIT_CONFIG_COUNT="0", GIT_TERMINAL_PROMPT="0", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
               PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", CODING_AGENT_ACCEPTANCE_OUTPUT=str(out / "acceptance"))

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, env=env, text=True).strip()

    cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), "--worker", str(out)]
    meta = dict(scope=scope, head=git("rev-parse", "HEAD"), branch=git("branch", "--show-current"),
                status=git("status", "--porcelain", "-uall"), python=sys.version, platform=platform.platform(),
                command=cmd, invocation=sys.argv, environment_keys=sorted(env), sources=sources())
    save(out / "manifest.json", meta)
    with (out / "console.log").open("xb") as stream:
        rc = subprocess.call(cmd, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT)
    issues = []
    try:
        events = [json.loads(line) for line in (out / "events.jsonl").read_bytes().splitlines()]
        result = judge(rows, events, out / "results.xml", rc)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        issues.append(f"Invalid event log: {exc}")
        result = judge(rows, [], out / "results.xml", rc)
    result.update(scope=scope, exit_code=rc)
    if compare:
        try:
            previous = json.loads((compare / "result.json").read_bytes())
            result["diff"] = difference(previous, result)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            issues.append(f"Invalid comparison: {exc}")
    if sources() != meta["sources"] or git("rev-parse", "HEAD") != meta["head"]:
        issues.append("Sources changed during execution")
    result["issues"].extend(issues)
    result["ok"] = result["ok"] and not issues
    if issues:
        result["status"] = "INFRA"
    save(out / "result.json", result)
    summary = markdown(result)
    (out / "summary.md").write_text(summary, encoding="utf8")
    meta.update(exit_code=rc, artifacts={p.name: sha256(p.read_bytes()).hexdigest()
                                       for p in out.iterdir() if p.is_file() and p.name != "manifest.json"})
    save(out / "manifest.json", meta)
    print(summary[:1200].encode(sys.stdout.encoding, errors="replace").decode(sys.stdout.encoding))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", choices=SCOPES, default="all")
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    sys.exit(worker(args.worker) if args.worker else run(args.scope, args.compare))
