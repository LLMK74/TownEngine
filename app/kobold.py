import json
from typing import AsyncIterator

import httpx


THINK_TOKEN = "<|think|>"
THOUGHT_OPEN = "<|channel>thought"
THOUGHT_CLOSE = "<channel|>"


class LLMError(RuntimeError):
    pass


class ThinkingFilter:
    """Supprime les blocs `<|channel>thought ... <channel|>` d'un flux de deltas."""

    def __init__(self):
        self.in_thought = False
        self.pending = ""

    def feed(self, text: str) -> str:
        self.pending += text
        out = []
        while True:
            if self.in_thought:
                idx = self.pending.find(THOUGHT_CLOSE)
                if idx == -1:
                    self.pending = self._held(self.pending, THOUGHT_CLOSE)
                    break
                self.pending = self.pending[idx + len(THOUGHT_CLOSE):]
                self.in_thought = False
            else:
                idx = self.pending.find(THOUGHT_OPEN)
                if idx == -1:
                    held = self._held(self.pending, THOUGHT_OPEN)
                    if held:
                        out.append(self.pending[: -len(held)])
                        self.pending = held
                    else:
                        out.append(self.pending)
                        self.pending = ""
                    break
                out.append(self.pending[:idx])
                self.pending = self.pending[idx + len(THOUGHT_OPEN):]
                self.in_thought = True
        return "".join(out)

    def flush(self) -> str:
        rest = "" if self.in_thought else self.pending
        self.pending = ""
        return rest

    @staticmethod
    def _held(text: str, marker: str) -> str:
        limit = min(len(marker) - 1, len(text))
        for size in range(limit, 0, -1):
            if marker.startswith(text[-size:]):
                return text[-size:]
        return ""


def with_think_token(messages: list[dict]) -> list[dict]:
    out = [dict(m) for m in messages]
    for message in out:
        if message.get("role") == "system":
            content = message.get("content") or ""
            if THINK_TOKEN not in content:
                message["content"] = THINK_TOKEN + "\n" + content
            break
    return out


class LLMClient:
    def __init__(
        self,
        base_url: str,
        model: str,
        timeout: float = 600.0,
        samplers: dict | None = None,
        thinking: bool = False,
        thinking_max_tokens: int = 3072,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.samplers = dict(samplers or {})
        self.thinking = thinking
        self.thinking_max_tokens = thinking_max_tokens

    def build_payload(self, messages: list[dict], max_tokens: int) -> dict:
        if self.thinking:
            messages = with_think_token(messages)
            max_tokens = max(max_tokens, self.thinking_max_tokens)
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "max_tokens": max_tokens,
        }
        payload.update(self.samplers)
        return payload

    async def stream_chat(self, messages: list[dict], max_tokens: int = 1024) -> AsyncIterator[str]:
        payload = self.build_payload(messages, max_tokens)
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                async with client.stream(
                    "POST", f"{self.base_url}/v1/chat/completions", json=payload
                ) as response:
                    if response.status_code != 200:
                        body = (await response.aread()).decode(errors="replace")
                        raise LLMError(f"LLM HTTP {response.status_code}: {body[:500]}")
                    async for chunk in self._iter_deltas(response):
                        yield chunk
        except httpx.HTTPError as exc:
            raise LLMError(f"LLM injoignable ({self.base_url}): {exc}") from exc

    async def _iter_deltas(self, response: httpx.Response) -> AsyncIterator[str]:
        thinking_filter = ThinkingFilter()
        async for line in response.aiter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data or data == "[DONE]":
                if data == "[DONE]":
                    tail = thinking_filter.flush()
                    if tail:
                        yield tail
                    return
                continue
            try:
                parsed = json.loads(data)
            except json.JSONDecodeError:
                continue
            choices = parsed.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            if delta.get("reasoning_content") or delta.get("reasoning"):
                continue
            text = delta.get("content")
            if text:
                cleaned = thinking_filter.feed(text)
                if cleaned:
                    yield cleaned
