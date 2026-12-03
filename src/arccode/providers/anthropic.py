"""Anthropic provider adapter (lazy import of the SDK)."""
from __future__ import annotations

from .base import Completion, Message, ToolCall


class AnthropicProvider:
    def __init__(self, api_key: str | None = None):
        self.api_key = api_key
        self._client = None

    def _client_or_raise(self):
        if self._client is None:
            try:
                import anthropic
            except ImportError as e:
                raise RuntimeError(
                    "anthropic SDK not installed. Run: pip install 'arccode[anthropic]'"
                ) from e
            from ..credentials import resolve
            secret, _kind = (self.api_key, "api_key") if self.api_key else resolve("anthropic")
            if not secret:
                raise RuntimeError(
                    "No Anthropic credentials. Set ANTHROPIC_API_KEY, or use your Claude "
                    "subscription through the claude agent (arccode run -a claude ...).")
            self._client = anthropic.Anthropic(api_key=secret)
        return self._client

    def complete(self, *, model, system, messages, tools, effort="medium", max_out=4096,
                 on_text=None):
        client = self._client_or_raise()
        model_name = model.split(":", 1)[1] if ":" in model else model
        params = {
            "model": model_name,
            "system": system or "You are a helpful assistant.",
            "max_tokens": max_out,
            "tools": [_tool(t) for t in tools],
            "messages": [_msg(m) for m in messages],
        }
        if on_text is not None:
            return self._complete_stream(client, params, on_text)
        resp = client.messages.create(**params)
        text, calls = "", []
        for block in resp.content:
            if block.type == "text":
                text += block.text
            elif block.type == "tool_use":
                calls.append(ToolCall(block.id, block.name, dict(block.input)))
        return Completion(
            text, calls,
            {"in": resp.usage.input_tokens, "out": resp.usage.output_tokens},
            resp.stop_reason or "stop",
        )

    def _complete_stream(self, client, params, on_text):
        """Streaming variant: emit text deltas via on_text; assemble tool calls."""
        text, calls = "", []
        usage = {"in": 0, "out": 0}
        stop = "stop"
        with client.messages.stream(**params) as stream:
            for event in stream:
                etype = getattr(event, "type", "")
                if etype == "content_block_delta":
                    delta = getattr(event, "delta", None)
                    if delta is not None and getattr(delta, "type", "") == "text_delta":
                        text += delta.text
                        try:
                            on_text(delta.text)
                        except Exception:  # noqa: BLE001, S110
                            pass
            final = stream.get_final_message()
        for block in final.content:
            if block.type == "tool_use":
                calls.append(ToolCall(block.id, block.name, dict(block.input)))
        usage = {"in": final.usage.input_tokens, "out": final.usage.output_tokens}
        stop = final.stop_reason or "stop"
        # Prefer the fully-assembled text from the final message if present.
        joined = "".join(b.text for b in final.content if b.type == "text")
        return Completion(joined or text, calls, usage, stop)


def _tool(t: dict) -> dict:
    return {"name": t["name"], "description": t["description"], "input_schema": t["schema"]}


def _msg(m: Message) -> dict:
    if m.role == "tool":
        return {"role": "user", "content": [{
            "type": "tool_result", "tool_use_id": m.tool_call_id, "content": m.content}]}
    if m.role == "assistant" and m.tool_calls:
        content = []
        if m.content:
            content.append({"type": "text", "text": m.content})
        for c in m.tool_calls:
            content.append({"type": "tool_use", "id": c.id, "name": c.name, "input": c.args})
        return {"role": "assistant", "content": content}
    return {"role": m.role, "content": m.content}
