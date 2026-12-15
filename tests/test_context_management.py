"""Offline context contracts. No database, tokenizer, Provider or network."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from repo_agent.backend.schemas.task_contract import TaskError
from repo_agent.backend.services.chat_execution import ChatExecution, READ_TOOLS
from repo_agent.core.agent import Agent
from repo_agent.core.chat_context import build_chat_context
from repo_agent.core.context import RunContext
from repo_agent.core.decisions import Decision
from repo_agent.core.provider import ContextLimitError
from repo_agent.core.tools import RepoTools
from tests.scripted_model import ScriptedModel


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def save(folder, **facts):
    (folder / "context.json").write_text(json.dumps(facts, indent=2, ensure_ascii=False), encoding="utf8")


def test_CM09_run_isolation(tmp_path):
    definitions = deepcopy(READ_TOOLS)
    expected_tools = digest(definitions)
    ctx = RunContext("系统", "检查🧪", definitions)
    definitions[0]["function"]["name"] = "mutated"
    decision = Decision("read_file", {"path": "中文.py"}, "id-1")
    message = deepcopy(decision.assistant_message)
    result = {"ok": True, "data": {"lines": ["内容"]}}
    ctx.observe(decision, result)
    decision.assistant_message["tool_calls"][0]["function"]["name"] = "mutated"
    result["data"]["lines"].clear()
    state = {"nested": {"items": ["一"]}}
    first, meta = ctx.assemble(state)
    state["nested"]["items"].append("二")
    assert first[2] == message and first[3]["tool_call_id"] == "id-1"
    assert json.loads(first[3]["content"]) == {"ok": True, "data": {"lines": ["内容"]}}
    assert json.loads(first[-1]["content"]) == {"runtime_state": {"nested": {"items": ["一"]}}}
    serialized = json.dumps(first, ensure_ascii=False)
    assert len(serialized) < len(serialized.encode())
    assert meta == {"input_chars": len(serialized), "state_chars": len(first[-1]["content"]),
                    "prefix_sha256": digest(first[:2]), "tools_sha256": expected_tools,
                    "history_messages": 2, "input_sha256": digest(first)}
    saved = deepcopy(first)
    first[0]["content"] = "mutated"
    first[2]["tool_calls"][0]["function"]["arguments"] = "{}"
    first[3]["content"] = "{}"
    second, updated = ctx.assemble(state)
    assert second[:-1] == saved[:-1] and len(second) == 5
    assert json.loads(second[-1]["content"]) == {"runtime_state": state}
    assert updated["input_sha256"] == digest(second) != meta["input_sha256"]
    assert updated["tools_sha256"] == expected_tools
    save(tmp_path, first=saved, second=second, metadata=[meta, updated], definitions=READ_TOOLS)


def test_CM10_same_agent_new_task(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_bytes(b"private_marker = 123\n")
    model = ScriptedModel([Decision("read_file", {"path": "a.py"}, "prior-id"),
                           Decision("finish", {"answer": "first"}),
                           Decision("finish", {"answer": "second"})])
    agent = Agent(model, RepoTools(root), trace_dir=tmp_path, max_steps=2)
    first = agent.run("previous-task")
    second = agent.run("next-task")
    model.assert_complete()
    assert (first["answer"], second["answer"]) == ("first", "second")
    initial, prior, current = model.requests
    assert "private_marker" in json.dumps(prior)
    assert [m["role"] for m in current] == ["system", "user", "user"]
    assert "next-task" in current[1]["content"]
    assert all(word not in json.dumps(current) for word in ("previous-task", "prior-id", "private_marker"))
    assert json.loads(initial[-1]["content"]) == json.loads(current[-1]["content"])
    assert second["steps"] == 1 and second["tool_actions"] == 0
    save(tmp_path, requests=model.requests)


def conversation(count, question="current"):
    history = []
    for number in range(1, count + 1):
        current = number == count
        for role in (["user"] if current else ["user", "assistant"]):
            message = {"conversationId": "c", "turnId": f"t{number}", "role": role,
                       "seq": number if role == "user" else count + number,
                       "messageId": f"{role}-{number}",
                       "content": question if current else f"{role} {number}"}
            history.append({"message": message, "turnInputSeq": number,
                            "turnStatus": "running" if current else "completed", "stopReason": None,
                            "policySnapshot": {"workspaceRef": "new" if current else "old",
                                               "allowedTools": [t["function"]["name"] for t in READ_TOOLS],
                                               "allowWrites": not current}})
    return {"conversationId": "c", "turnId": f"t{count}", "contextCutoffSeq": count,
            "inputMessageId": f"user-{count}", "policySnapshot": history[-1]["policySnapshot"]}, history


def test_CM11_queued_origins(tmp_path):
    turn, history = conversation(2, "新的需求")
    turn["policySnapshot"].update(requirement="仅查看", allowedTools=[])
    history[1]["executionEvidence"] = {"taskId": "job", "status": "completed"}
    original = deepcopy(history)
    messages, manifest = build_chat_context(turn, history)
    assert history == original
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user", "user", "user"]
    assert [messages[i]["content"] for i in (1, 2, 5)] == ["user 1", "assistant 1", "新的需求"]
    assert json.loads(messages[3]["content"])["program_execution_record"] == history[1]["executionEvidence"]
    assert json.loads(messages[4]["content"]) == {
        "program_current_turn": {"workspaceRef": "new", "allowedTools": [], "allowWrites": False,
                                 "allowTests": False}, "requirementBrief": "仅查看", "omittedTurnCount": 0}
    assert manifest["origins"] == [
        {"kind": "system", "version": 2},
        {"kind": "message", "messageId": "user-1", "turnId": "t1", "seq": 1, "turnInputSeq": 1},
        {"kind": "message", "messageId": "assistant-1", "turnId": "t1", "seq": 3, "turnInputSeq": 1},
        {"kind": "program_execution", "turnId": "t1"},
        {"kind": "current_turn", "turnId": "t2"},
        {"kind": "message", "messageId": "user-2", "turnId": "t2", "seq": 2, "turnInputSeq": 2}]
    assert manifest["stablePrefixMessages"] == 4
    assert manifest["stablePrefixSha256"] == digest(messages[:4])
    assert manifest["messagesSha256"] == digest(messages) and manifest["toolsSha256"] == digest([])
    save(tmp_path, messages=messages, manifest=manifest)


@pytest.mark.parametrize("invalid", ["conversation", "cutoff", "order", "role", "missing"])
def test_CM12_invalid_history(invalid):
    turn, history = conversation(2)
    if invalid == "conversation":
        history[0]["message"]["conversationId"] = "elsewhere"
    elif invalid == "cutoff":
        turn["contextCutoffSeq"] = 1
    elif invalid == "order":
        history[0], history[1] = history[1], history[0]
    elif invalid == "role":
        history[1]["message"]["role"] = "tool"
    else:
        history.pop()
    with pytest.raises(ValueError, match="Current user" if invalid == "missing" else "Invalid conversation"):
        build_chat_context(turn, history)


def test_CM13_retry_provenance(tmp_path):
    turn, history = conversation(3, "same")
    history = [history[0], history[2], history[-1]]
    reasons = ["TIMEOUT", "PROVIDER_ERROR"]
    for entry, reason in zip(history, reasons):
        entry.update(turnStatus="failed", stopReason=reason, policySnapshot=turn["policySnapshot"])
        entry["message"]["content"] = " same "
    messages, manifest = build_chat_context(turn, history)
    assert manifest["collapsedRetries"] == [
        {"turnId": f"t{i}", "messageId": f"user-{i}", "stopReason": reason}
        for i, reason in enumerate(reasons, 1)]
    assert manifest["origins"][1] == {"kind": "program_retry_summary", "turnIds": ["t1", "t2"]}
    assert json.loads(messages[1]["content"])["program_retry_summary"] == {
        "failedAttempts": 2, "stopReasons": sorted(reasons)}
    assert len(messages) == 4 and messages[-1] == {"role": "user", "content": "same"}
    save(tmp_path, messages=messages, manifest=manifest)


@pytest.fixture
def chat(tmp_path):
    return ChatExecution(SimpleNamespace(store=SimpleNamespace(runs_root=tmp_path)))


def add_trace(folder, history, i, mismatch=False):
    path = folder / "chat" / "c" / f"t{i}" / "claim" / "trace.json"
    path.parent.mkdir(parents=True)
    file = f"file{i}.py"
    trace = [{"type": "tool_decision", "decisionIndex": 1, "action": "read_file", "args": {"path": file}},
             {"type": "tool_observation", "decisionIndex": 1,
              "action": "list_files" if mismatch else "read_file",
              "result": {"ok": True, "data": {"file": file, "content": f"marker-{i}"}}}]
    raw = json.dumps(trace).encode()
    path.write_bytes(raw)
    ref = {"path": path.relative_to(folder).as_posix(), "sha256": sha256(raw).hexdigest()}
    history[2*i-2]["artifacts"] = {"trace": ref}
    return path


@pytest.mark.parametrize("fault", ["hash", "mismatch"])
def test_CM14_bad_trace(chat, tmp_path, fault):
    turn, history = conversation(2)
    path = add_trace(tmp_path, history, 1, mismatch=fault == "mismatch")
    if fault == "hash":
        path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(TaskError) as error:
        chat._history_observations(turn, history)
    assert error.value.code == ("CHAT_EVIDENCE_INVALID" if fault == "mismatch" else "CHAT_EVIDENCE_UNAVAILABLE")
    assert all("programObservations" not in entry for entry in history)


class MessageBudget:
    """One unit per actual message and per tool definition, not model tokens."""
    def __init__(self, limit):
        self.input_tokens = limit
        self.inputs = []

    def count(self, messages, tools):
        assert tools == READ_TOOLS
        self.inputs.append(deepcopy(messages))
        return len(messages) + len(tools)


def test_CM15_trace_selection_and_whole_turns(chat, tmp_path):
    turn, history = conversation(9, "测试 FILE1.PY")
    for i in range(1, 7):
        add_trace(tmp_path, history, i)
    history[13]["executionEvidence"] = {"taskId": "job-7"}
    summary = chat._history_observations(turn, history)
    assert summary == {"totalObservations": 6, "fullResultsSelected": 4, "metadataOnly": 2}
    for i in range(1, 7):
        record, = history[2*i-1]["programObservations"]
        assert record["observationId"] == f"chat_obs_t{i}_1"
        assert record["traceSha256"] == history[2*i-2]["artifacts"]["trace"]["sha256"]
        if i in (2, 3):
            assert "result" not in record and record["resultOmitted"]
        else:
            assert record["result"]["data"]["content"] == f"marker-{i}"
    # system + six retained pairs + four observations + one execution + dynamic tail + question
    budget = MessageBudget(20 + len(READ_TOOLS))
    original = deepcopy(history)
    messages, manifest, used = chat._bounded_context(turn, history, READ_TOOLS, budget)
    save(tmp_path, messages=messages, manifest=manifest, candidateInputs=budget.inputs)
    assert history == original and budget.inputs[-1] == messages
    assert len(messages) == 20 and used == budget.input_tokens
    assert manifest["selection"] == {
        "initialEstimatedTokens": 26 + len(READ_TOOLS), "finalEstimatedTokens": used,
        "omittedTurnIds": ["t2", "t3"],
        "omittedMessageIds": ["user-2", "assistant-2", "user-3", "assistant-3"],
        "omittedObservationIds": ["chat_obs_t2_1", "chat_obs_t3_1"]}
    assert manifest["messagesSha256"] == digest(messages) and manifest["toolsSha256"] == digest(READ_TOOLS)
    actual = []
    for msg, origin in zip(messages, manifest["origins"], strict=True):
        if origin["kind"] == "message":
            actual.append((msg["role"], msg["content"]))
        elif origin["kind"] == "program_observation":
            obs, = json.loads(msg["content"])["program_observations"]
            assert origin["observationIds"] == [obs["observationId"]]
            i = int(origin["turnId"][1:])
            assert obs == history[2*i-1]["programObservations"][0]
        elif origin["kind"] == "program_execution":
            assert json.loads(msg["content"])["program_execution_record"] == {"taskId": "job-7"}
    assert actual == [(role, f"{role} {i}") for i in (1, 4, 5, 6, 7, 8)
                      for role in ("user", "assistant")] + [("user", "测试 FILE1.PY")]
    assert json.loads(messages[-2]["content"])["omittedTurnCount"] == 2
    assert [o["turnId"] for o in manifest["origins"] if o["kind"] == "program_observation"] == [
        "t1", "t4", "t5", "t6"]
    assert [o["turnId"] for o in manifest["origins"] if o["kind"] == "program_execution"] == ["t7"]
    assert len(budget.inputs[0]) == 26


@pytest.mark.parametrize("protected", ["current", "recent", "observation", "execution", "unrelated"])
def test_CM16_protected_floor(chat, tmp_path, protected):
    count = {"current": 1, "recent": 2}.get(protected, 3)
    turn, history = conversation(count, "检查结果" if protected == "execution" else "topic")
    if protected == "observation":
        add_trace(tmp_path, history, 1)
        chat._history_observations(turn, history)
    if protected in ("execution", "unrelated"):
        history[1]["executionEvidence"] = {"taskId": "job"}
    # One unit below the untrimmed input. Only the unrelated execution can be dropped.
    size = 3 + 2*(count-1) + int(protected in ("execution", "observation", "unrelated"))
    budget = MessageBudget(size + len(READ_TOOLS) - 1)
    if protected == "unrelated":
        messages, manifest, used = chat._bounded_context(turn, history, READ_TOOLS, budget)
        assert manifest["selection"]["omittedTurnIds"] == ["t1"]
        assert len(messages) == size-3 and used <= budget.input_tokens
        assert "job" not in json.dumps(messages)
    else:
        with pytest.raises(ContextLimitError):
            chat._bounded_context(turn, history, READ_TOOLS, budget)
        assert all(candidate == budget.inputs[0] for candidate in budget.inputs)
    assert len(budget.inputs[0]) == size
    save(tmp_path, limit=budget.input_tokens, candidateInputs=budget.inputs)
