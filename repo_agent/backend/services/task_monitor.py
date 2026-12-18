"""Incremental projection of append-only public task events. Never cache event bodies."""
from collections import Counter, OrderedDict
from threading import Lock

from repo_agent.backend.schemas.task_contract import TaskError
from repo_agent.infrastructure.file_io import read_json
from repo_agent.core.decisions import TOOL_DEFINITIONS


TOOLS = {item["function"]["name"] for item in TOOL_DEFINITIONS} - {"finish", "update_plan"}


def number(value):
    return value if type(value) is int and value >= 0 else None


class Summary:
    def __init__(self):
        self.seq = 0
        self.counts = Counter()
        self.steps = set()
        self.spans = {}
        self.measured = False
        self.actions = {}
        self.gap = False
        self.attempts = {}
        self.tokens = {}
        self.chars = None
        self.incomplete = False
        self.terminated = False

    def timing(self, step, component, outcome, duration=None, attempt=None):
        if not step or step > 50 or component not in ("step", "model", "tool", "http"):
            self.incomplete = True
            return
        step_id = f"s{step}"
        # Coding Agent.run dispatches at most one model and one real tool per step.
        local = {"step": step_id, "model": f"m{step}", "tool": f"t{step}", "http": f"m{step}.a{attempt}"}
        key = local[component]
        parent = None if component == "step" else local["model"] if component == "http" else step_id
        previous = self.spans.get(key)
        if outcome not in ("started", "returned", "raised", "observation", "finish", "finish_rejected",
                           "decision_error", "error", "interrupted", "failed", "response_received"):
            self.incomplete = True
            return
        if previous and (previous["outcome"] != "started" or outcome == "started"):
            self.incomplete |= previous["outcome"] != outcome or previous["durationMs"] != number(duration)
            return
        if outcome != "started" and component != "http" and (not previous or number(duration) is None):
            self.incomplete = True
        self.spans[key] = dict(started=previous is not None or outcome == "started",
                               id=key, parentId=parent, step=step, component=component, outcome=outcome,
                               durationMs=number(duration) if previous else None)

    def fields(self, record, name):
        value = record.get(name)
        if isinstance(value, dict):
            return value
        self.incomplete = True
        return {}

    def add(self, event):
        kind = event.get("type")
        step = number(event.get("step"))
        c = self.counts
        if event.get("timingGap") is True:
            self.gap = self.incomplete = True
        if kind == "decision" and step:
            action = event.get("action")
            if step in self.actions:
                self.incomplete = True
                self.actions[step] = None
            else:
                self.actions[step] = action if isinstance(action, str) and action in TOOLS else None
        if kind == "timing":
            self.measured = True
            self.timing(step, event.get("component"), event.get("outcome"), event.get("durationMs"))
        elif kind == "context":
            if not step or step in self.steps:
                self.incomplete = True
                return
            self.steps.add(step)
            self.timing(step, "step", "started")
            self.chars = number(self.fields(event, "context").get("input_chars"))
        elif kind == "model_attempt":
            attempt = number(event.get("attempt"))
            outcome = event.get("outcome")
            key = step, attempt
            if not step or not attempt or outcome not in ("started", "failed", "response_received"):
                self.incomplete = True
                return
            self.timing(step, "http", outcome, event.get("durationMs"), attempt)
            previous = self.attempts.get(key)
            if previous is None:
                c["retries"] += int(attempt > 1)
            elif previous != "started" or outcome == "started":
                self.incomplete |= previous != outcome
                return
            self.attempts[key] = outcome
            c[outcome] += 1
        elif kind == "model_usage":
            usage = self.fields(event, "usage")
            missing = False
            for key, alias in (("input_tokens", "prompt_tokens"), ("output_tokens", "completion_tokens")):
                value = number(usage.get(key, usage.get(alias))) if event.get("available") is True else None
                if value is not None:
                    self.tokens[key] = self.tokens.get(key, 0) + value
                else:
                    missing = True
            c["missingUsage"] += int(missing)
        elif kind == "observation":
            action = event.get("action")
            if action == "update_plan":
                c["plans"] += 1
                return
            if not action:
                self.incomplete = True
                return
            c["tools"] += 1
            ok = event.get("ok")
            c["ok" if ok is True else "errors" if ok is False else "unknownTools"] += 1
            if action == "run_tests":
                feedback = self.fields(event, "feedback")
                status = feedback.get("status")
                if feedback.get("timedOut") is True:
                    c["timeouts"] += 1
                elif ok is True and status in ("passed", "failed") and feedback.get("passed") is (status == "passed"):
                    c["testsPassed" if status == "passed" else "testsFailed"] += 1
                else:
                    c["testsUnknown"] += 1
        elif kind in ("decision", "decision_error", "finish_rejected", "finish", "model_request_not_sent"):
            c[kind] += 1
        elif kind == "terminated":
            self.terminated = True

    def snapshot(self, state, result, more):
        terminal = state["status"] == "terminated"
        budget = result.get("budget") or state.get("budget") or {}
        final = self.fields(result, "finalChecks").get("status") if result else None
        accounting = self.fields(result, "tokenAccounting") if "tokenAccounting" in result else {}
        if not isinstance(budget, dict):
            self.incomplete = True
            budget = {}
        stop = state.get("stopReason")
        reasons = ("agent_reported_finished", "agent_error", "step_limit", "execution_error",
                   "policy_violation", "REVIEW_BASE_CHANGED")
        open_attempt = "started" in self.attempts.values()
        spans = [dict(span) for span in self.spans.values()] if self.measured else []
        for span in spans:
            if span["parentId"] and span["parentId"] not in self.spans:
                self.incomplete = True
            if span["component"] == "http" and span["outcome"] != "started" and span["durationMs"] is None:
                self.incomplete = True
            if span["component"] == "tool" and span["started"]:
                span["tool"] = self.actions.get(span["step"])
                if not span["tool"]:
                    self.incomplete = True

        def calls(kind):
            matching = [s for s in spans if s["component"] == kind]
            if not spans or self.gap or any(not s["started"] for s in matching):
                return None
            if kind == "model" and any(s["parentId"] not in self.spans for s in spans if s["component"] == "http"):
                return None
            return len(matching)

        if terminal and not more and any(span["outcome"] == "started" for span in spans):
            self.incomplete = True
        return dict(spans=spans,
                    modelCalls=calls("model"),
                    toolCalls=calls("tool"),
                    schemaVersion=1, taskId=state["taskId"], executionId=state["executionId"],
                    stopReason=stop if stop in reasons else None,
                    httpEnded=self.counts["failed"] + self.counts["response_received"],
                    through=self.seq, hasMore=more, rounds=len(self.steps),
                    incomplete=self.incomplete or not self.seq or (terminal and not more and (not self.terminated or open_attempt)),
                    counts=dict(self.counts), reported=dict(self.tokens), inputChars=self.chars,
                    remaining=number(budget.get("remaining_decisions")),
                    accounted=number(accounting.get("accountedTokens")),
                    finalChecks=final if final in ("passed", "failed", "not_run", "unknown") else None)


class Monitor:
    def __init__(self):
        self.cache = OrderedDict()
        self.lock = Lock()

    def read(self, service, task_id):
        service.store.get(task_id)
        with service._io(), self.lock:
            state = service._read_state(task_id)
            if not state or not state.get("executionId"):
                raise TaskError(409, "MONITOR_UNAVAILABLE", "暂无执行记录")
            key = task_id, state["executionId"]
            summary = self.cache.pop(key, Summary())
            directory = service._path(service._directory(task_id) / "events")
            more = False
            for _ in range(100):
                seq = summary.seq + 1
                path = service._path(directory / f"{seq:08d}.json")
                if not path.is_file():
                    if service._path(directory / f"{seq+1:08d}.json").is_file():
                        summary.incomplete = True
                    break
                row = read_json(path)
                if type(row) is not dict or number(row.get("seq")) != seq:
                    summary.incomplete = True
                    break
                if row.get("executionId", key[1]) != key[1] or row.get("taskId", task_id) != task_id:
                    summary.incomplete = True
                    break
                summary.add(row)
                summary.seq = seq
            else:
                more = service._path(directory / f"{summary.seq + 1:08d}.json").is_file()
            result = service.result(task_id) if state.get("resultAvailable") else {}
            if ((result and result.get("executionId") != key[1])
                    or (service._read_state(task_id) or {}).get("executionId") != key[1]):
                raise TaskError(409, "EXECUTION_CHANGED", "执行已变化，请刷新")
            self.cache[key] = summary
            if len(self.cache) > 32:
                self.cache.popitem(last=False)
            return summary.snapshot(state, result, more)
