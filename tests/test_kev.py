import asyncio

import httpx
import pytest

from app.kev import (
    KevError,
    ask_kev,
    build_payload,
    build_questions,
    guidance_text,
    parse_guidance,
)

KEV_RESPONSE = {
    "model": "kev-latest",
    "answers": {
        "importance": {"type": "choice", "choice": "medium"},
        "dialogue": {"type": "choice", "choice": "strong"},
        "scene": {"type": "choice", "choice": "medium"},
        "action": {"type": "choice", "choice": "light"},
        "state": {"type": "choice", "choice": "none"},
        "reveal": {"type": "noul", "noul": 0.75},
        "scene_repeat": {"type": "noul", "noul": 0.91},
        "state_repeat": {"type": "noul", "noul": 0.2},
    },
    "usage": {"input_tokens": 52, "output_tokens": 84},
    "latency_ms": 554.6,
}


def test_build_questions_covers_components():
    questions = build_questions()
    assert set(questions) == {
        "importance",
        "dialogue",
        "scene",
        "action",
        "state",
        "reveal",
        "scene_repeat",
        "state_repeat",
    }
    assert questions["importance"]["type"] == "choice"
    assert questions["scene_repeat"]["type"] == "noul"
    assert set(questions["dialogue"]["criteria"]) == {"none", "light", "medium", "strong"}


def test_build_payload_shape():
    payload = build_payload("Alice est fatiguée.", "kev-test")
    assert payload["model"] == "kev-test"
    assert payload["state"] == "Alice est fatiguée."
    assert payload["questions"]["state_repeat"]["type"] == "noul"


def test_parse_guidance_normalizes_answers():
    guidance = parse_guidance(KEV_RESPONSE, max_reply_chars=300)
    assert guidance["importance"] == "medium"
    assert guidance["components"]["dialogue"]["level"] == "strong"
    assert guidance["components"]["scene"] == {"level": "medium", "repeat": 0.91}
    assert guidance["components"]["state"] == {"level": "none", "repeat": 0.2}
    assert guidance["reveal"] == 0.75
    assert guidance["target_chars"] == 180
    assert guidance["max_chars"] == 288
    assert guidance["latency_ms"] == 554.6


def test_parse_guidance_tolerates_missing_answers():
    guidance = parse_guidance({"answers": {}}, max_reply_chars=300)
    assert guidance["importance"] == "medium"
    assert all(c["level"] == "none" for c in guidance["components"].values())
    assert guidance["components"]["scene"]["repeat"] is None
    assert guidance["reveal"] is None
    assert guidance["target_chars"] == 180


def test_parse_guidance_rejects_unknown_choice():
    data = {"answers": {"importance": {"type": "choice", "choice": "huge"}}}
    guidance = parse_guidance(data, max_reply_chars=200)
    assert guidance["importance"] == "medium"


def test_guidance_text_rules():
    guidance = parse_guidance(KEV_RESPONSE, max_reply_chars=300)
    text = guidance_text(guidance)
    assert "Dialogue : Élément central" in text
    assert "Décor : Développe normalement. Sans répéter" in text
    assert "État du personnage : N'utilise pas cette composante." in text
    assert "Information nouvelle : apporte-en une" in text
    assert "vise environ 180 caractères" in text
    assert "Ne remplis pas le budget" in text


def test_guidance_text_all_none():
    guidance = parse_guidance({"answers": {}}, max_reply_chars=300)
    text = guidance_text(guidance)
    assert "une réplique minimale convient" in text


def test_ask_kev_posts_to_systemone():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["payload"] = request.read()
        return httpx.Response(200, json=KEV_RESPONSE)

    data = asyncio.run(
        ask_kev("http://127.0.0.1:8008", "kev-latest", "état de la scène", transport=httpx.MockTransport(handler))
    )
    assert captured["path"] == "/v1/systemone"
    assert b'"state"' in captured["payload"]
    assert data["answers"]["dialogue"]["choice"] == "strong"


def test_ask_kev_raises_on_http_error():
    transport = httpx.MockTransport(lambda request: httpx.Response(500, text="boom"))
    with pytest.raises(KevError):
        asyncio.run(
            ask_kev("http://127.0.0.1:8008", "kev-latest", "état", transport=transport)
        )
