import json

from app.json_reply import json_candidates, parse_json_reply, strip_thoughts


def test_parse_plain_json():
    assert parse_json_reply('{"a": 1}') == {"a": 1}


def test_parse_json_in_fenced_block():
    assert parse_json_reply('voici :\n```json\n{"a": 1}\n```\nfin') == {"a": 1}


def test_parse_keeps_last_valid_block():
    text = '{"a": 1}\n milieu \n{"a": 2}'
    assert parse_json_reply(text) == {"a": 2}


def test_parse_skips_invalid_blocks():
    text = '{"a": way}\n{"a": 2}'
    assert parse_json_reply(text) == {"a": 2}


def test_parse_with_thought_channel():
    text = '<|channel>thought\nJe réfléchis... {"brouillon": true}\n<channel|>```json\n{"a": 1}\n```'
    assert parse_json_reply(text) == {"a": 1}


def test_parse_returns_empty_on_garbage():
    assert parse_json_reply("pas de json") == {}


def test_parse_returns_empty_on_truncated_json():
    assert parse_json_reply('{"interactions": [{"characters": ["Jay"') == {}


def test_parse_realistic_thinking_output():
    first = json.dumps({"interactions": [{"start": "2087-0414T20:10"}]}, ensure_ascii=False)
    second = json.dumps(
        {"interactions": [{"characters": ["Jay", "Jason"], "start": "2087-04-14T20:10"}]},
        ensure_ascii=False,
    )
    text = (
        "<|channel>thought\nAnalyse des échanges...\nDrafting JSON...\n<channel|>"
        f"```json\n{first}\n```\n\nSelf-correction:\n```json\n{second}\n```"
    )
    data = parse_json_reply(text)
    assert data["interactions"][0]["characters"] == ["Jay", "Jason"]
    assert data["interactions"][0]["start"] == "2087-04-14T20:10"


def test_strip_thoughts_removes_unclosed_trailing_thought():
    text = 'avant <|channel>thought\ncorrompu sans fermeture {"a":'
    assert strip_thoughts(text) == "avant "


def test_candidates_handles_braces_in_strings():
    text = 'texte {"summary": "accolades } dans le texte", "n": 1} fin'
    assert json_candidates(text) == ['{"summary": "accolades } dans le texte", "n": 1}']
