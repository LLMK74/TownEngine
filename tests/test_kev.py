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
    parse_guidance,
)

KEV_RESPONSE = {
    "model": "kev-latest",
    "answers": {
        "short": {"type": "noul", "noul": 0.9},
        "changed": {"type": "noul", "noul": 0.2},
        "act": {"type": "noul", "noul": 0.8},
    },
    "usage": {"input_tokens": 52, "output_tokens": 84},
    "latency_ms": 554.6,
}


def test_build_questions_all_noul_and_simple():
    questions = build_questions()
    assert set(questions) == {"short", "changed", "act"}
    assert all(q["type"] == "noul" for q in questions.values())
    assert all("0 =" in q["instructions"] and "1 =" in q["instructions"] for q in questions.values())


def test_build_payload_shape():
    payload = build_payload("Alice est fatiguée.", "kev-test")
    assert payload["model"] == "kev-test"
    assert payload["state"] == "Alice est fatiguée."
    assert payload["questions"]["short"]["type"] == "noul"


def test_build_payload_jev_has_no_model():
    payload = build_payload("Le client souhaite résilier.", "ignored", provider="jev")
    assert "model" not in payload
    assert payload["state"] == "Le client souhaite résilier."
    assert set(payload["questions"]) == {"short", "changed", "act"}


def test_controller_rejects_unknown_provider():
    with pytest.raises(ValueError):
        KevController(provider="gpt")


def test_parse_guidance_normalizes_answers():
    guidance = parse_guidance(KEV_RESPONSE)
    assert guidance["short"] == 0.9
    assert guidance["changed"] == 0.2
    assert guidance["act"] == 0.8
    assert guidance["latency_ms"] == 554.6


def test_parse_guidance_tolerates_missing_answers():
    guidance = parse_guidance({"answers": {}})
    assert guidance["short"] is None
    assert guidance["changed"] is None
    assert guidance["act"] is None


def test_parse_guidance_clamps_out_of_range_noul():
    data = {"answers": {"short": {"type": "noul", "noul": 1.7}, "act": {"type": "noul", "noul": -2}}}
    guidance = parse_guidance(data)
    assert guidance["short"] == 1.0
    assert guidance["act"] == 0.0


def test_guidance_text_rules():
    text = guidance_text(parse_guidance(KEV_RESPONSE))
    assert "Réponds en une ou deux phrases" in text
    assert "Rien n'a changé depuis le dernier message" in text
    assert "ne redécris ni la scène ni ton état" in text
    assert "Fais agir le personnage" in text
    assert "Ne remplis pas la longueur autorisée" in text


def test_guidance_text_empty_when_all_neutral():
    data = {"answers": {"short": {"type": "noul", "noul": 0.2}, "changed": {"type": "noul", "noul": 0.9}, "act": {"type": "noul", "noul": 0.3}}}
    assert guidance_text(parse_guidance(data)) == ""
    assert guidance_text(parse_guidance({"answers": {}})) == ""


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
    assert data["answers"]["short"]["noul"] == 0.9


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
