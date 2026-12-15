import asyncio

import httpx
import pytest

from app.kev import (
    KevController,
    KevError,
    ask_kev,
    build_payload,
    build_questions,
    guidance_text,
    level_for,
    parse_guidance,
)

KEV_RESPONSE = {
    "model": "kev-latest",
    "answers": {
        "importance": {"type": "noul", "noul": 0.5},
        "dialogue": {"type": "noul", "noul": 0.85},
        "scene": {"type": "noul", "noul": 0.4},
        "action": {"type": "noul", "noul": 0.3},
        "state": {"type": "noul", "noul": 0.1},
        "reveal": {"type": "noul", "noul": 0.75},
        "scene_repeat": {"type": "noul", "noul": 0.91},
        "state_repeat": {"type": "noul", "noul": 0.2},
    },
    "usage": {"input_tokens": 52, "output_tokens": 84},
    "latency_ms": 554.6,
}


def test_build_questions_all_noul():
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
    assert all(q["type"] == "noul" for q in questions.values())


def test_build_payload_shape():
    payload = build_payload("Alice est fatiguée.", "kev-test")
    assert payload["model"] == "kev-test"
    assert payload["state"] == "Alice est fatiguée."
    assert payload["questions"]["dialogue"]["type"] == "noul"


def test_build_payload_jev_has_no_model():
    payload = build_payload("Le client souhaite résilier.", "ignored", provider="jev")
    assert "model" not in payload
    assert payload["state"] == "Le client souhaite résilier."
    assert payload["questions"]["dialogue"]["type"] == "noul"


def test_controller_rejects_unknown_provider():
    with pytest.raises(ValueError):
        KevController(provider="gpt")


def test_level_for_thresholds():
    assert level_for(None) == "none"
    assert level_for(0.0) == "none"
    assert level_for(0.24) == "none"
    assert level_for(0.25) == "light"
    assert level_for(0.54) == "light"
    assert level_for(0.55) == "medium"
    assert level_for(0.79) == "medium"
    assert level_for(0.8) == "strong"
    assert level_for(1.0) == "strong"


def test_parse_guidance_normalizes_answers():
    guidance = parse_guidance(KEV_RESPONSE, max_reply_chars=300)
    assert guidance["importance"] == "light"
    assert guidance["importance_value"] == 0.5
    assert guidance["components"]["dialogue"] == {"level": "strong", "value": 0.85, "repeat": None}
    assert guidance["components"]["scene"] == {"level": "light", "value": 0.4, "repeat": 0.91}
    assert guidance["components"]["state"] == {"level": "none", "value": 0.1, "repeat": 0.2}
    assert guidance["reveal"] == 0.75
    assert guidance["target_chars"] == 150
    assert guidance["max_chars"] == 240
    assert guidance["latency_ms"] == 554.6


def test_parse_guidance_tolerates_missing_answers():
    guidance = parse_guidance({"answers": {}}, max_reply_chars=300)
    assert guidance["importance"] == "light"
    assert guidance["importance_value"] == 0.5
    assert all(c["level"] == "none" and c["value"] is None for c in guidance["components"].values())
    assert guidance["components"]["scene"]["repeat"] is None
    assert guidance["reveal"] is None
    assert guidance["target_chars"] == 150


def test_parse_guidance_clamps_out_of_range_noul():
    data = {"answers": {"importance": {"type": "noul", "noul": 1.7}, "dialogue": {"type": "noul", "noul": -2}}}
    guidance = parse_guidance(data, max_reply_chars=200)
    assert guidance["importance_value"] == 1.0
    assert guidance["components"]["dialogue"]["value"] == 0.0
    assert guidance["target_chars"] == 170


def test_guidance_text_rules():
    guidance = parse_guidance(KEV_RESPONSE, max_reply_chars=300)
    text = guidance_text(guidance)
    assert "Dialogue : Élément central" in text
    assert "Décor : Un élément secondaire suffit. Sans répéter" in text
    assert "État du personnage : N'utilise pas cette composante." in text
    assert "Information nouvelle : apporte-en une" in text
    assert "vise environ 150 caractères" in text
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
    assert b'"model"' in captured["payload"]
    assert data["answers"]["dialogue"]["noul"] == 0.85


def test_ask_kev_jev_omits_model():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = request.read()
        return httpx.Response(200, json=KEV_RESPONSE)

    asyncio.run(
        ask_kev(
            "http://127.0.0.1:8765",
            "ignored",
            "état",
            transport=httpx.MockTransport(handler),
            provider="jev",
        )
    )
    assert b'"model"' not in captured["payload"]


def test_ask_kev_raises_on_http_error():
    transport = httpx.MockTransport(lambda request: httpx.Response(500, text="boom"))
    with pytest.raises(KevError):
        asyncio.run(
            ask_kev("http://127.0.0.1:8008", "kev-latest", "état", transport=transport)
        )
