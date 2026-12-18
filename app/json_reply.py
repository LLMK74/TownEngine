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


VALID_ESCAPES = set('"\\/bfnrtu')
BYTE_RUN_RE = re.compile(r"(?:\\[0-9A-Fa-f]{2})+")
NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")
WORD_RE = re.compile(r"[A-Za-z\u00c0-\u00ff_]+")


def _copy_string(text: str, i: int) -> tuple[str, int]:
    out = ['"']
    i += 1
    n = len(text)
    while i < n:
        char = text[i]
        if char == '"':
            out.append('"')
            return "".join(out), i + 1
        if char == "\\" and i + 1 < n:
            run = BYTE_RUN_RE.match(text, i)
            if run:
                hexes = re.findall(r"\\([0-9A-Fa-f]{2})", run.group(0))
                out.append(bytes.fromhex("".join(hexes)).decode("utf-8", errors="replace"))
                i = run.end()
                continue
            nxt = text[i + 1]
            if nxt in VALID_ESCAPES:
                out.append(text[i:i + 2])
            else:
                out.append(nxt)
            i += 2
            continue
        out.append(char)
        i += 1
    out.append('"')
    return "".join(out), i


def _resync(text: str) -> str:
    out = []
    stack = []
    state = "value"
    i = 0
    n = len(text)
    while i < n:
        char = text[i]
        if char.isspace():
            out.append(char)
            i += 1
            continue
        if state == "key":
            if char == '"':
                frag, i = _copy_string(text, i)
                out.append(frag)
                state = "colon"
            elif char == "}" and stack:
                out.append(char)
                stack.pop()
                state = "sep"
                i += 1
            else:
                i += 1
        elif state == "colon":
            if char == ":":
                out.append(char)
                state = "value"
            i += 1
        elif state == "value":
            if char == '"':
                frag, i = _copy_string(text, i)
                out.append(frag)
                state = "sep"
            elif char == "{":
                out.append(char)
                stack.append("o")
                state = "key"
                i += 1
            elif char == "[":
                out.append(char)
                stack.append("a")
                state = "value"
                i += 1
            elif char == "]" and stack and stack[-1] == "a":
                out.append(char)
                stack.pop()
                state = "sep"
                i += 1
            else:
                number = NUMBER_RE.match(text, i)
                if number and (char.isdigit() or char == "-"):
                    out.append(number.group(0))
                    i = number.end()
                    state = "sep"
                    continue
                word = WORD_RE.match(text, i)
                if word:
                    token = word.group(0)
                    if token in ("true", "false", "null"):
                        out.append(token)
                    else:
                        out.append(json.dumps(token, ensure_ascii=False))
                    i = word.end()
                    state = "sep"
                    continue
                i += 1
        else:
            if char == ",":
                out.append(char)
                state = "key" if stack and stack[-1] == "o" else "value"
            elif char == "}" and stack and stack[-1] == "o":
                out.append(char)
                stack.pop()
                i += 1
                if not stack:
                    break
            elif char == "]" and stack and stack[-1] == "a":
                out.append(char)
                stack.pop()
                i += 1
                if not stack:
                    break
            else:
                i += 1
    return "".join(out)


def parse_json_reply(text: str) -> dict:
    clean = strip_thoughts(text or "")
    candidates = json_candidates(clean)
    for candidate in reversed(candidates):
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    for candidate in reversed(candidates):
        try:
            data = json.loads(_resync(candidate))
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return {}
