"""Offline Provider boundary checks. Only the HTTP transport supplies responses."""
from hashlib import sha256
from io import BytesIO
import json
from types import SimpleNamespace
import urllib.request

import pytest

from repo_agent.core.agent import Agent
from repo_agent.core.decisions import DecisionError
from repo_agent.core.provider import ContextLimitError, OpenAICompatibleProvider, ProviderError
from repo_agent.core.tools import RepoTools
from tests.test_provider import response
from tests.test_provider_stream import frame


DONE = b"data: [DONE]\n\n"
MESSAGES = [{"role": "user", "content": "inspect \u4e2d\u6587"}]


def call(name, key, **args):
    return {"id": key, "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}


def assistant(*calls):
    return {"role": "assistant", "content": None, "tool_calls": list(calls),
            "reasoning_content": "opaque"}


FINISH = assistant(call("finish", "end", answer="recorded"))


@pytest.fixture
def wire(monkeypatch, tmp_path):
    for key in ("LLM_PROFILE", "LLM_PROVIDER"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("repo_agent.core.provider.read_dotenv", lambda: {})
    requests, replies, events = [], [], []

    def send(request, *, timeout):
        assert request.full_url == "https://fixture.invalid/v1/chat/completions"
        assert request.get_method() == "POST" and timeout == 7
        requests.append(request.data)
        if not replies:
            pytest.fail("Unscripted HTTP attempt")
        item = replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(urllib.request, "urlopen", send)
    model = OpenAICompatibleProvider(model="fixture", base_url="https://fixture.invalid/v1",
                                     api_key="fixture-only", timeout=7)
    model.set_event_sink(events.append)
    yield SimpleNamespace(model=model, requests=requests, replies=replies, events=events)
    evidence = {"requests": [json.loads(raw) for raw in requests],
                "sha256": [sha256(raw).hexdigest() for raw in requests], "events": events}
    (tmp_path / "wire.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")


@pytest.mark.parametrize("ending", [DONE, frame(finish="stop")], ids=["no-finish", "no-done"])
def test_PP08_incomplete_stream(wire, ending):
    wire.replies.append(BytesIO(frame({"content": "partial"}) + ending))
    with pytest.raises(ProviderError, match="not completed"):
        wire.model.respond_stream(MESSAGES)
    assert len(wire.requests) == 1
    assert wire.events[-1]["outcome"] == "failed" and not wire.events[-1]["will_retry"]
    assert not any(e.get("complete") or e["type"] == "model_response" for e in wire.events)


def test_PP09_serialized_budget(wire):
    limits = {"max_tokens": 17}
    wire.replies.extend([response(FINISH), response(FINISH)])
    assert wire.model.decide_with_limits(MESSAGES, limits).action == "finish"
    raw, = wire.requests
    body = json.loads(raw)
    assert body["max_tokens"] == 17 and "max_input_bytes" not in body
    assert body["messages"] == MESSAGES and body["model"] == "fixture"
    assert [t["function"]["name"] for t in body["tools"]] == [
        "list_files", "search_code", "read_file", "create_file", "replace_lines",
        "run_tests", "update_plan", "finish"]
    wire.model.decide_with_limits(MESSAGES, dict(limits, max_input_bytes=len(raw)))
    assert wire.requests == [raw, raw]
    wire.events.clear()
    with pytest.raises(ContextLimitError, match="CONTEXT_LIMIT"):
        wire.model.decide_with_limits(MESSAGES, dict(limits, max_input_bytes=len(raw)-1))
    assert wire.events == [{"type": "model_request_not_sent", "reason": "payload_size_limit"}]
    for invalid in ({"max_tokens": True}, {"max_input_bytes": 0}, {"unknown": 1}):
        with pytest.raises(ValueError):
            wire.model.decide_with_limits(MESSAGES, invalid)
    assert len(wire.requests) == 2


def test_PP10_tool_subset_request(wire):
    wire.replies.append(response(FINISH))
    result = wire.model.decide_with_tools(MESSAGES, {"max_tokens": 9}, ["finish"])
    assert result.action == "finish" and result.tool_call_id == "end"
    body = json.loads(wire.requests[0])
    assert [t["function"]["name"] for t in body["tools"]] == ["finish"]
    assert body["max_tokens"] == 9 and body["parallel_tool_calls"] is False
    with pytest.raises(ValueError, match="not available"):
        wire.model.decide_with_tools(MESSAGES, {}, ["apply_patch"])
    assert len(wire.requests) == 1


class ResetAfterEvent(BytesIO):
    def __next__(self):
        if self.tell() == len(self.getvalue()):
            raise ConnectionResetError("synthetic reset")
        return super().__next__()


@pytest.mark.parametrize("partial", [False, True], ids=["before", "after"])
def test_PP11_stream_retry_boundary(wire, partial):
    if partial:
        wire.replies.append(ResetAfterEvent(frame({"content": "partial"})))
        with pytest.raises(ProviderError):
            wire.model.respond_stream(MESSAGES)
        assert len(wire.requests) == 1
        assert not any(e.get("complete") for e in wire.events)
    else:
        wire.replies.extend([ConnectionResetError(), BytesIO(frame({"content": "ok"}, finish="stop") + DONE)])
        assert wire.model.respond_stream(MESSAGES).text == "ok"
        assert len(wire.requests) == 2 and wire.requests[0] == wire.requests[1]
    failure, = [e for e in wire.events if e.get("outcome") == "failed"]
    assert failure["retryable"] and failure["will_retry"] is (not partial)


def paired_feedback(history, message):
    # Ignore unrelated state messages, but require one unchanged call and its ordered results.
    exchange = [m for m in history if m["role"] in ("assistant", "tool")]
    assert exchange[0] == message
    results = exchange[1:]
    assert all(m["role"] == "tool" for m in results)
    assert [m["tool_call_id"] for m in results] == [c["id"] for c in message["tool_calls"]]
    return results


def test_PP12_real_write_retry(wire, tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    raw = b"value = 7\n"
    message = assistant(call("create_file", "write-7", path="a.py", content=raw.decode()))
    wire.replies.extend([response(message), TimeoutError(), response(FINISH)])
    agent = Agent(wire.model, RepoTools(root, allow_writes=True), trace_dir=tmp_path, max_steps=2)
    result = agent.run("Create one file")
    assert result["status"] == "agent_reported_finished" and result["steps"] == 2
    assert result["tool_actions"] == 1 and result["last_test_passed"] is None
    assert len(wire.requests) == 3 and wire.requests[1] == wire.requests[2]
    history = json.loads(wire.requests[1])["messages"]
    feedback, = paired_feedback(history, message)
    assert feedback["tool_call_id"] == "write-7"
    observation = json.loads(feedback["content"])
    assert observation["ok"] and observation["data"]["created"] and observation["data"]["consistent"]
    assert observation["data"]["after_sha256"] == sha256(raw).hexdigest()
    assert list(root.iterdir()) == [root / "a.py"] and (root / "a.py").read_bytes() == raw
    trace = agent.trace_path.read_text(encoding="utf-8")
    assert "fixture-only" not in trace
    events = [json.loads(line) for line in trace.splitlines()]
    recorded, = [e for e in events if e["type"] == "observation"]
    assert recorded["action"] == "create_file" and recorded["result"] == observation
    assert [(e["step"], e["attempt"], e["outcome"]) for e in events
            if e["type"] == "model_request_attempt"] == [
                (1, 1, "response_received"), (2, 1, "failed"), (2, 2, "response_received")]


@pytest.mark.parametrize("duplicate", [False, True], ids=["distinct", "duplicate"])
def test_PP13_rejected_batch(wire, tmp_path, duplicate):
    root = tmp_path / "repo"
    root.mkdir()
    message = assistant(call("create_file", "a", path="a.py", content="x"),
                        call("create_file", "a" if duplicate else "b", path="b.py", content="y"))
    wire.replies.extend([response(message), response(FINISH)])
    agent = Agent(wire.model, RepoTools(root, allow_writes=True), trace_dir=tmp_path, max_steps=2)
    result = agent.run("Reject batch")
    assert result["status"] == "agent_reported_finished" and result["tool_actions"] == 0
    assert not list(root.iterdir()) and len(wire.requests) == 2
    history = json.loads(wire.requests[1])["messages"]
    if duplicate:
        assert not any(m["role"] in ("assistant", "tool") for m in history)
        prior = json.loads(wire.requests[0])["messages"]
        errors = []
        for m in history:
            if m["role"] != "user" or m in prior:
                continue
            try:
                data = json.loads(m["content"])
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict) and data.get("ok") is False:
                errors.append(data)
        error, = errors
        assert "exactly one" in error["error"] and error["hint"]
    else:
        results = paired_feedback(history, message)
        assert [m["tool_call_id"] for m in results] == ["a", "b"]
        for result in results:
            error = json.loads(result["content"])
            assert error["ok"] is False and "exactly one" in error["error"]


def assert_stream_rejected(wire):
    assert len(wire.requests) == 1
    attempts = [event for event in wire.events if event["type"] == "model_request_attempt"]
    assert [(event["attempt"], event["outcome"]) for event in attempts] == [(1, "started"), (1, "failed")]
    assert attempts[1]["error_type"] == "ProviderError" and attempts[1]["will_retry"] is False
    assert not any(e.get("complete") or e["type"] == "model_response" for e in wire.events)


@pytest.mark.parametrize("variant", ["unoffered", "invalid-args", "missing-index"])
def test_PP14_stream_tool_rejection(wire, variant):
    item = call("read_file", "bad", path="a.py")
    if variant != "missing-index":
        item["index"] = 0
    if variant == "invalid-args":
        item["function"]["arguments"] = '{"path":'
    wire.replies.append(BytesIO(frame({"tool_calls": [item]}, finish="tool_calls") + DONE))
    offered = [] if variant == "unoffered" else wire.model.get_tool_definitions()
    with pytest.raises(DecisionError if variant == "invalid-args" else ProviderError):
        wire.model.respond_stream(MESSAGES, tools=offered)
    assert len(wire.requests) == 1
    if variant == "missing-index":
        assert_stream_rejected(wire)


@pytest.mark.parametrize("variant", ["non-object", "negative", "bool", "string", "float", "null", "array"])
def test_PP14_invalid_fragment(wire, variant):
    indices = {"negative": -1, "bool": False, "string": "0", "float": 0.0, "null": None, "array": []}
    item = None if variant == "non-object" else dict(call("read_file", "bad", path="a.py"), index=indices[variant])
    wire.replies.append(BytesIO(frame({"tool_calls": [item]}, finish="tool_calls") + DONE))
    with pytest.raises(ProviderError):
        wire.model.respond_stream(MESSAGES, tools=wire.model.get_tool_definitions())
    assert_stream_rejected(wire)


@pytest.mark.parametrize("mode", ["json", "sse", "continuation"])
def test_PP15_explicit_tool_type(wire, mode):
    item = call("read_file", "same", path="a.py")
    tools = [t for t in wire.model.get_tool_definitions() if t["function"]["name"] == "read_file"]
    assert len(tools) == 1
    if mode == "continuation":
        item["function"]["arguments"] = '{"path":'
        tail = {"index": 0, "function": {"arguments": '"a.py"}'}}
        raw = frame({"tool_calls": [dict(item, index=0)]}) + frame({"tool_calls": [tail]}, finish="tool_calls")
        wire.replies.append(BytesIO(raw + DONE))
        result = wire.model.respond_stream(MESSAGES, tools=tools)
        assert result.decision.action == "read_file" and result.decision.tool_call_id == "same"
        assert result.decision.args == {"path": "a.py"}
    else:
        item["type"] = "other"
        if mode == "json":
            wire.replies.append(response(assistant(item)))
            respond = wire.model.respond
        else:
            wire.replies.append(BytesIO(frame({"tool_calls": [dict(item, index=0)]}, finish="tool_calls") + DONE))
            respond = wire.model.respond_stream
        with pytest.raises(DecisionError if mode == "json" else ProviderError):
            respond(MESSAGES, tools=tools)
        if mode == "sse":
            assert_stream_rejected(wire)
    assert len(wire.requests) == 1

@pytest.mark.parametrize("bad_type", ["other", None, ""])
def test_PP15_conflicting_continuation(wire, bad_type):
    first = dict(call("read_file", "same", path="a.py"), index=0)
    first["function"]["arguments"] = '{"path":'
    tail = {"index": 0, "type": bad_type, "function": {"arguments": '"a.py"}'}}
    raw = frame({"tool_calls": [first]}) + frame({"tool_calls": [tail]}, finish="tool_calls")
    wire.replies.append(BytesIO(raw + DONE))
    with pytest.raises(ProviderError):
        wire.model.respond_stream(MESSAGES, tools=wire.model.get_tool_definitions())
    assert_stream_rejected(wire)
