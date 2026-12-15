"""Small helper for getting structured output from Claude through a tool call.

Current models don't accept a forced tool_choice, so we offer the tool, tell the
model to use it, and ask once more if it answers in plain text instead.
"""
from __future__ import annotations


def call_tool(client, *, model: str, tool: dict, messages: list, system=None, max_tokens: int = 16000) -> dict:
    kwargs = dict(model=model, max_tokens=max_tokens, tools=[tool], tool_choice={"type": "auto"})
    if system is not None:
        kwargs["system"] = system
    msgs = list(messages)
    for attempt in range(2):
        resp = client.messages.create(messages=msgs, **kwargs)
        block = next((b for b in resp.content if b.type == "tool_use" and b.name == tool["name"]), None)
        if block is not None:
            return block.input
        msgs = msgs + [
            {"role": "assistant", "content": resp.content},
            {"role": "user", "content": f"Please submit your response by calling the {tool['name']} tool."},
        ]
    raise RuntimeError(f"The model did not call {tool['name']} after two attempts.")
