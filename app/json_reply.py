import json
import re

THOUGHT_OPEN = "<|channel>thought"
THOUGHT_CLOSE = "<channel|>"
FENCED_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def strip_thoughts(text: str) -> str:
    out = []
    rest = text or ""
    while True:
        idx = rest.find(THOUGHT_OPEN)
        if idx < 0:
            out.append(rest)
            break
        out.append(rest[:idx])
        rest = rest[idx + len(THOUGHT_OPEN):]
        end = rest.find(THOUGHT_CLOSE)
        if end < 0:
            break
        rest = rest[end + len(THOUGHT_CLOSE):]
    return "".join(out)


def json_candidates(text: str) -> list[str]:
    candidates = [block.strip() for block in FENCED_RE.findall(text) if block.strip()]
    start = None
    depth = 0
    in_string = False
    escaped = False
    for i, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            if depth == 0:
                start = i
            depth += 1
        elif char == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                candidates.append(text[start:i + 1])
                start = None
    return candidates


def parse_json_reply(text: str) -> dict:
    clean = strip_thoughts(text or "")
    for candidate in reversed(json_candidates(clean)):
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return {}
