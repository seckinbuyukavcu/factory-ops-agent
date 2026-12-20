"""Run the agent through the real Anthropic SDK against a mocked HTTP transport.

This checks what the fake-client tests cannot: that the requests the agent
builds (tools, tool_choice, assistant content, tool_result blocks) serialize
correctly through the SDK, and that real SDK response objects work in the loop.
No API key or network is needed.
"""
import json

import anthropic

try:  # newer SDK versions ship their HTTP layer as httpx2, older ones use httpx
    import httpx2 as httpx
except ImportError:
    import httpx

from factory_agent.agent import FactoryAgent
from factory_agent.tools import ToolBox


def _message(content, stop_reason):
    return {
        "id": "msg_test", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
        "content": content, "stop_reason": stop_reason, "stop_sequence": None,
        "usage": {"input_tokens": 50, "output_tokens": 10},
    }


def test_roundtrip_through_real_sdk(con):
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if len(bodies) == 1:
            return httpx.Response(200, json=_message([
                {"type": "text", "text": "Let me check."},
                {"type": "tool_use", "id": "toolu_1", "name": "calculate_oee",
                 "input": {"start_date": "2026-12-09", "end_date": "2026-12-15", "line_id": "L3"}},
            ], "tool_use"))
        return httpx.Response(200, json=_message([{"type": "text", "text": "L3 OEE is low."}], "end_turn"))

    client = anthropic.Anthropic(api_key="test-key", http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    agent = FactoryAgent(toolbox=ToolBox(con), client=client, model="claude-haiku-5-5")

    assert agent.ask("How is L3 doing?") == "L3 OEE is low."

    first, second = bodies
    assert {t["name"] for t in first["tools"]} >= {"calculate_oee", "run_sql"}
    assert first["tool_choice"] == {"type": "auto"}

    assistant_turn, tool_turn = second["messages"][1], second["messages"][2]
    assert assistant_turn["role"] == "assistant"
    assert assistant_turn["content"][1]["type"] == "tool_use"
    result = tool_turn["content"][0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "toolu_1"
    assert json.loads(result["content"])[0]["line_id"] == "L3"
