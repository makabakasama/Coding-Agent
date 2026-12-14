"""Offline Decision scripts for the synchronous repository loop."""
from collections import deque
from copy import deepcopy

from repo_agent.core.decisions import Decision


class UnexpectedModelCall(AssertionError):
    pass


class ScriptedModel:
    def __init__(self, decisions):
        self.pending = deque(deepcopy(step) if isinstance(step, (dict, Decision)) else step
                             for step in decisions)
        self.requests = []
        self.unexpected = None

    def decide(self, messages):
        self.requests.append(deepcopy(messages))
        if not self.pending:
            self.unexpected = UnexpectedModelCall(f"Unexpected model call #{len(self.requests)}")
            raise self.unexpected
        step = self.pending.popleft()
        if isinstance(step, Exception):
            raise step
        if callable(step):
            step = step(deepcopy(messages))
        if isinstance(step, dict):
            step = Decision(**step)
        if not isinstance(step, Decision):
            raise TypeError("Expected a Decision or decision fields")
        return step

    def assert_complete(self):
        # Agent.run can turn a model exception into a normal error result.
        if self.unexpected is not None:
            raise self.unexpected
        if self.pending:
            raise AssertionError(f"{len(self.pending)} unconsumed model steps")
