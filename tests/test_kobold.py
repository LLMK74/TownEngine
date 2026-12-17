import json

import pytest

from app.kobold import LLMClient, ThinkingFilter


def make_client(**kwargs):
    defaults = {"base_url": "http://localhost:5001", "model": "local"}
    return LLMClient(**{**defaults, **kwargs})


class TestBuildPayload:
    def test_samplers_are_sent(self):
        client = make_client(
            samplers={"temperature": 0.9, "top_k": 64, "rep_pen": 1.08}
        )
        payload = client.build_payload([{"role": "user", "content": "salut"}], 256)
        assert payload["temperature"] == 0.9
        assert payload["top_k"] == 64
        assert payload["rep_pen"] == 1.08
        assert payload["max_tokens"] == 256

    def test_no_samplers_by_default(self):
        client = make_client()
        payload = client.build_payload([{"role": "user", "content": "salut"}], 256)
        assert "temperature" not in payload
        assert "top_k" not in payload

    def test_thinking_disabled_requests_no_thinking(self):
        client = make_client()
        messages = [
            {"role": "system", "content": "Tu incarnes Anna."},
            {"role": "user", "content": "bonjour"},
        ]
        payload = client.build_payload(messages, 170)
        assert payload["chat_template_kwargs"] == {"enable_thinking": False}
        assert payload["messages"][0]["content"] == "Tu incarnes Anna."
        assert payload["max_tokens"] == 170

    def test_thinking_enabled_requests_thinking_and_raises_budget(self):
        client = make_client(thinking=True, thinking_max_tokens=3072)
        messages = [
            {"role": "system", "content": "Tu incarnes Anna."},
            {"role": "user", "content": "bonjour"},
        ]
        payload = client.build_payload(messages, 170)
        assert payload["chat_template_kwargs"] == {"enable_thinking": True}
        assert payload["messages"][0]["content"] == "Tu incarnes Anna."
        assert payload["max_tokens"] == 3072

    def test_thinking_without_system_message(self):
        client = make_client(thinking=True)
        messages = [{"role": "user", "content": "bonjour"}]
        payload = client.build_payload(messages, 3072)
        assert payload["chat_template_kwargs"] == {"enable_thinking": True}
        assert payload["max_tokens"] == 3072

    def test_thinking_override_per_call(self):
        client = make_client(thinking=True, thinking_max_tokens=3072)
        messages = [{"role": "user", "content": "bonjour"}]
        payload = client.build_payload(messages, 170, thinking=False)
        assert payload["chat_template_kwargs"] == {"enable_thinking": False}
        assert payload["max_tokens"] == 170
        client = make_client()
        payload = client.build_payload(messages, 170, thinking=True)
        assert payload["chat_template_kwargs"] == {"enable_thinking": True}
        assert payload["max_tokens"] == 3072


class TestThinkingFilter:
    def test_passthrough(self):
        f = ThinkingFilter()
        assert f.feed("Bonjour ") + f.flush() == "Bonjour "

    def test_strip_block_in_one_delta(self):
        f = ThinkingFilter()
        text = "<|channel>thought\nraisonnement\n<channel|>Reponse."
        assert f.feed(text) + f.flush() == "Reponse."

    def test_strip_empty_thought_block(self):
        f = ThinkingFilter()
        text = "<|channel>thought\n<channel|>Reponse."
        assert f.feed(text) + f.flush() == "Reponse."

    def test_strip_across_deltas(self):
        f = ThinkingFilter()
        out = f.feed("<|channel>thou")
        out += f.feed("ght\nraisonnement")
        out += f.feed("<channe")
        out += f.feed("l|>Reponse.")
        assert out + f.flush() == "Reponse."

    def test_no_flush_of_dropped_thought(self):
        f = ThinkingFilter()
        out = f.feed("texte <|channel>thought jamais ferme")
        assert out + f.flush() == "texte "

    def test_multiple_blocks(self):
        f = ThinkingFilter()
        text = "A <|channel>thought x <channel|> B <|channel>thought y <channel|> C"
        assert f.feed(text) + f.flush() == "A  B  C"

    def test_partial_marker_at_end_is_held(self):
        f = ThinkingFilter()
        out = f.feed("Reponse <|cha")
        assert out == "Reponse "
        out += f.feed("nnel>thought x <channel|> !")
        assert out + f.flush() == "Reponse  !"


def test_stream_deltas_filters_reasoning_and_thought_blocks():
    client = make_client()

    class FakeResponse:
        async def aiter_lines(self):
            chunks = [
                {"delta": {"reasoning_content": "raisonnement interne"}},
                {"delta": {"reasoning": "autre canal"}},
                {"delta": {"content": "<|channel>thought\nbrouillon\n<channel|>"}},
                {"delta": {"content": "Replique finale."}},
            ]
            for chunk in chunks:
                yield "data: " + json.dumps({"choices": [chunk]})
            yield "data: [DONE]"

    async def collect():
        return [delta async for delta in client._iter_deltas(FakeResponse())]

    import asyncio

    assert asyncio.run(collect()) == ["Replique finale."]
