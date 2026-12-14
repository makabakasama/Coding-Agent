import pytest

from repo_agent.core.decisions import Decision
from tests.scripted_model import ScriptedModel, UnexpectedModelCall


def test_fifo_and_isolated_inputs():
    messages = [{"tool_calls": [{"id": "original"}]}]

    def respond(snapshot):
        observed = snapshot[0]["tool_calls"][0].pop("id")
        return Decision("finish", {"answer": observed})

    fields = {"action": "read_file", "args": {"path": "a.py"}}
    model = ScriptedModel([fields, respond])
    fields["args"].clear()
    assert model.decide(messages).args == {"path": "a.py"}
    assert model.decide(messages).args == {"answer": "original"}
    assert messages[0]["tool_calls"][0].pop("id") == "original"
    assert [r[0]["tool_calls"][0]["id"] for r in model.requests] == ["original"] * 2
    model.assert_complete()


def test_extra_call_remains_detectable_after_exception_handling():
    model = ScriptedModel([])
    with pytest.raises(UnexpectedModelCall, match="#1"):
        model.decide([])
    assert model.requests == [[]]
    with pytest.raises(UnexpectedModelCall):
        model.assert_complete()


def test_early_exit_and_exception_consumption():
    model = ScriptedModel([RuntimeError("offline"), Decision("finish", {"answer": "done"})])
    with pytest.raises(RuntimeError, match="offline"):
        model.decide([{"role": "user"}])
    assert model.requests == [[{"role": "user"}]]
    with pytest.raises(AssertionError, match="1 unconsumed"):
        model.assert_complete()
    assert model.decide([]).action == "finish"
    model.assert_complete()
