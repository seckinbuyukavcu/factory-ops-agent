"""Tests for the agent loop with a scripted fake client (no API key, no network)."""
from types import SimpleNamespace as NS

import pytest

from factory_agent.agent import FactoryAgent
from factory_agent.tools import ToolBox


def text(t):
    return NS(type="text", text=t)


def tool_use(id_, name, input_):
    return NS(type="tool_use", id=id_, name=name, input=input_)


def response(content, stop_reason, tokens=(100, 20)):
    return NS(content=content, stop_reason=stop_reason,
              usage=NS(input_tokens=tokens[0], output_tokens=tokens[1]))


class FakeClient:
    """Returns scripted responses and records every request."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.messages = self

    def create(self, **kwargs):
        # Snapshot the messages: the agent keeps appending to the same list.
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        return item


def make_agent(con, responses, **kwargs):
    client = FakeClient(responses)
    return FactoryAgent(toolbox=ToolBox(con), client=client, **kwargs), client


def test_tool_call_then_answer(con):
    agent, client = make_agent(con, [
        response([text("Checking OEE."),
                  tool_use("tu_1", "calculate_oee", {"start_date": "2026-12-09", "end_date": "2026-12-15"})],
                 "tool_use"),
        response([text("L3 has the lowest OEE.")], "end_turn"),
    ])
    answer = agent.ask("Which line was worst last week?")

    assert answer == "L3 has the lowest OEE."
    second_request = client.requests[1]["messages"]
    tool_result = second_request[-1]["content"][0]
    assert tool_result["type"] == "tool_result"
    assert tool_result["tool_use_id"] == "tu_1"
    assert tool_result["is_error"] is False
    assert agent.usage.api_calls == 2 and agent.usage.input_tokens == 200


def test_parallel_tool_calls_return_in_one_message(con):
    agent, client = make_agent(con, [
        response([tool_use("a", "get_schema", {}),
                  tool_use("b", "run_sql", {"query": "SELECT COUNT(*) FROM lines"})], "tool_use"),
        response([text("done")], "end_turn"),
    ])
    agent.ask("hi")
    results = client.requests[1]["messages"][-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["a", "b"]


def test_tool_error_is_sent_back_not_raised(con):
    agent, client = make_agent(con, [
        response([tool_use("x", "run_sql", {"query": "DELETE FROM lines"})], "tool_use"),
        response([text("I can only read data.")], "end_turn"),
    ])
    assert agent.ask("delete everything") == "I can only read data."
    assert client.requests[1]["messages"][-1]["content"][0]["is_error"] is True


def test_step_limit_forces_final_answer_without_tools(con):
    looping = response([tool_use("t", "get_schema", {})], "tool_use")
    agent, client = make_agent(con, [looping, looping, response([text("Best effort answer.")], "end_turn")],
                               max_steps=2)
    assert agent.ask("loop forever") == "Best effort answer."
    assert client.requests[-1]["tool_choice"] == {"type": "none"}


def test_system_prompt_contains_data_range(con):
    agent, _ = make_agent(con, [response([text("ok")], "end_turn")])
    assert "2026-11-16" in agent.system and "2026-12-15" in agent.system


def test_failed_turn_is_rolled_back(con):
    agent, _ = make_agent(con, [RuntimeError("network down")])
    with pytest.raises(RuntimeError):
        agent.ask("hello")
    assert agent.messages == []


def test_cost_estimate(con):
    agent, _ = make_agent(con, [response([text("ok")], "end_turn", tokens=(1_000_000, 1_000_000))],
                          model="claude-haiku-5-5")
    agent.ask("q")
    assert agent.usage.cost_usd("claude-haiku-5-5") == pytest.approx(0.60)
