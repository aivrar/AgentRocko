"""Server-side guard against raw secrets in a new chat message.

The page's token vault (ui/chat-token-vault.js) catches pasted tokens before a
message is sent. A tab left open across an update, or a direct API call, skips
that check, so the chat service repeats its high-signal part here before
anything is saved or sent to a model.

Only a non-secret category label is ever returned. Every pattern is a single
pass of bounded character classes behind a fixed literal prefix or boundary, so
the scan stays linear on adversarial input.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter

__all__ = ["detect_known_provider_secret", "detect_unvaulted_secret", "plausible_secret"]

MAX_TOKEN_CHARS = 8192
_PUNCTUATION = ".,;:!?)]}"
_OPENING_BRACKETS = "(["
_SHELL_PUNCTUATION = _PUNCTUATION.replace("}", "")

# Same boundaries as chat-token-vault.js: a token never starts or ends inside a longer word.
_E = r"(?![A-Za-z0-9_-])"


def _prefixed(prefix: str, body: str) -> str:
    # The fixed-width prefix comes first and its start boundary is checked behind it, so the scan can jump
    # straight to each literal prefix instead of testing a lookbehind at every position.
    return prefix + r"(?<![A-Za-z0-9_-]" + prefix + ")" + body + _E


# High-signal provider formats, in the page's priority order.
_KNOWN: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.ASCII), label)
    for pattern, label in (
        (_prefixed("github_pat_", r"[A-Za-z0-9_]{20,}"), "GitHub token"),
        (_prefixed("gh[pous]_", r"[A-Za-z0-9]{20,}"), "GitHub token"),
        (_prefixed("sk-or-v1-", r"[A-Za-z0-9]{20,}"), "OpenRouter API key"),
        (_prefixed("sk-ant-", r"[A-Za-z0-9_-]{20,}"), "Anthropic API key"),
        (_prefixed("sk-proj-", r"[A-Za-z0-9_-]{20,}"), "OpenAI API key"),
        (_prefixed("sk-svcacct-", r"[A-Za-z0-9_-]{20,}"), "OpenAI API key"),
        (_prefixed("sk-admin-", r"[A-Za-z0-9_-]{20,}"), "OpenAI API key"),
        (_prefixed("xai-", r"[A-Za-z0-9]{20,}"), "xAI API key"),
        (_prefixed("gsk_", r"[A-Za-z0-9]{20,}"), "Groq API key"),
        (_prefixed("hf_", r"[A-Za-z0-9]{20,}"), "Hugging Face API key"),
        (_prefixed("AIza", r"[0-9A-Za-z_-]{30,}"), "Gemini API key"),
        (_prefixed("xox[baprs]-", r"[A-Za-z0-9-]{12,}"), "Slack token"),
        # AWS access key IDs: permanent AKIA and temporary STS ASIA prefixes + 16 upper-case letters or digits.
        (_prefixed("AKIA", r"[0-9A-Z]{16}"), "AWS access key"),
        (_prefixed("ASIA", r"[0-9A-Z]{16}"), "AWS access key"),
        (r"-----BEGIN [A-Z0-9 ]{0,32}PRIVATE KEY-----", "private key"),
        (r"(?<![A-Za-z0-9_:-])[0-9]{8,11}:[A-Za-z0-9_-]{30,}" + _E, "Telegram bot token"),
        (r"(?<![A-Za-z0-9_.-])[MNO][A-Za-z0-9_-]{23,27}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}"
         + _E + r"(?!\.[A-Za-z0-9_-])", "Discord bot token"),
        (_prefixed("eyJ", r"[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{10,}"), "JWT token"),
        # Older OpenAI and DeepSeek keys share this shape.
        (_prefixed("sk-", r"[A-Za-z0-9]{32,}"), "OpenAI API key"),
    )
)
_VALUE = r"(?:\"[^\"\s<>]*\"|'[^'\s<>]*'|`[^`\s<>]*`|[^\s<>]+)"
# GITHUB_TOKEN=X, DISCORD_BOT_TOKEN=X, MY_CUSTOM_TOKEN=X
_ASSIGNED = re.compile(
    r"\b[A-Z][A-Z0-9_]*(?:TOKEN|SECRET|_KEY|_PAT|PASSWORD)[ \t]*=[ \t]*(" + _VALUE + ")",
    re.ASCII,
)
# Match the required credential keyword directly (including underscore-prefixed
# forms like api_key=, API_KEY:, access_token:, password:, and JSON/dict keys
# like {"api_key": "..."} while keeping scanning linear without backtracking).
_LABELED = re.compile(
    r"(?:(?<![A-Za-z0-9])|_)(?:token|secret|pat|key|password|passwd)\b"
    r"(?:[\"'`]?[ \t]*[:=][ \t]*|[ \t]+is[ \t]+)(" + _VALUE + ")",
    re.ASCII | re.IGNORECASE,
)
_BEARER = re.compile(
    r"\bAuthorization[ \t]*:[ \t]*Bearer[ \t]+(" + _VALUE + ")",
    re.ASCII | re.IGNORECASE,
)
_CREDENTIALED_URL = re.compile(
    r"[a-z][a-z0-9+.-]{1,15}://([^/\s:@\"'`<>]{1,128}):([^/\s@\"'`<>]{4,512})@[A-Za-z0-9._:-]{1,255}",
    re.ASCII | re.IGNORECASE,
)
_URL_PLACEHOLDER_PASSWORDS = frozenset({
    "pass", "passwd", "password", "secret", "token", "changeme", "example",
    "your_password", "your-password", "placeholder", "xxxx", "****",
})

_URL = re.compile(r"(?:[a-z][a-z0-9+.-]*://|www\.)", re.ASCII | re.IGNORECASE)
_GIT_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}", re.ASCII | re.IGNORECASE)
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.ASCII | re.IGNORECASE)
_PATH_START = re.compile(r"[\\/~]|\.{1,2}[\\/]|[A-Za-z]:[\\/]", re.ASCII)
_DIGEST_OR_DATA = re.compile(r"sha256:[0-9a-f]{64}\Z|data:", re.ASCII | re.IGNORECASE)
_RELATIVE_FILE = re.compile(r"[\w.-]+(?:[\\/][\w.-]+)+\.[\w-]+", re.ASCII)
_SHELL_REFERENCE = re.compile(r"\$[A-Za-z_]\w*|\$\{[A-Za-z_]\w*(?::-[^{}\s]*)?\}|%[A-Za-z_]\w*%", re.ASCII)
_LETTER = re.compile(r"[A-Za-z]")
_DIGIT = re.compile(r"[0-9]")


def _entropy(value: str) -> float:
    total = len(value)
    return -sum(count / total * math.log2(count / total) for count in Counter(value).values())


def plausible_secret(raw: str) -> bool:
    """Whether an assigned value looks like a credential (mirrors plausibleSecret in chat-token-vault.js)."""
    candidate = _credential_value(raw)
    return candidate is not None and _plausible_value(candidate[0])


def _plausible_url_password(password: str) -> bool:
    if not 6 <= len(password) <= 512:
        return False
    if _SHELL_REFERENCE.fullmatch(password) or password.casefold() in _URL_PLACEHOLDER_PASSWORDS:
        return False
    classes = sum((
        bool(_LETTER.search(password)),
        bool(_DIGIT.search(password)),
        any("A" <= c <= "Z" for c in password) and any("a" <= c <= "z" for c in password),
        any(not c.isalnum() for c in password),
    ))
    return classes >= 2


def _plausible_value(value: str) -> bool:
    if not 16 <= len(value) <= MAX_TOKEN_CHARS:
        return False
    if _CREDENTIALED_URL.match(value):
        match = _CREDENTIALED_URL.match(value)
        return match is not None and _plausible_url_password(match[2])
    if (_URL.match(value) or _GIT_SHA.fullmatch(value) or _UUID.fullmatch(value) or _PATH_START.match(value)
            or _DIGEST_OR_DATA.match(value) or _RELATIVE_FILE.fullmatch(value)):
        return False
    letters, digits = bool(_LETTER.search(value)), bool(_DIGIT.search(value))
    if letters and digits:
        return True
    return (any(char in ":_-" for char in value) and any("a" <= char <= "z" for char in value)
            and any("A" <= char <= "Z" for char in value) and _entropy(value) >= 3.8)


def _credential_value(raw: str) -> tuple[str, int] | None:
    # Keep the closing brace of a shell expansion until after checking it.
    offset = 0
    while offset < len(raw) and raw[offset] in _OPENING_BRACKETS:
        offset += 1
    trimmed = raw[offset:]
    end = len(trimmed.rstrip(_PUNCTUATION))
    starts_with_quote = end > 0 and trimmed[0] in "\"'`"
    closed_quote = starts_with_quote and end > 1 and trimmed[end - 1] == trimmed[0]
    if starts_with_quote:
        offset += 1
    value = trimmed[1:end - 1] if closed_quote else (trimmed[1:] if starts_with_quote else trimmed)
    inner = 0
    while inner < len(value) and value[inner] in _OPENING_BRACKETS:
        inner += 1
    if inner:
        offset += inner
        value = value[inner:]
    if _SHELL_REFERENCE.fullmatch(value.rstrip(_SHELL_PUNCTUATION)):
        return None
    return value.rstrip(_PUNCTUATION), offset


def detect_known_provider_secret(text: str) -> str | None:
    """Return a high-signal provider secret category label when `text` contains one, else None."""
    if not isinstance(text, str) or not text:
        return None
    for pattern, label in _KNOWN:
        if pattern.search(text):
            return label
    for match in _BEARER.finditer(text):
        candidate = _credential_value(match[1])
        if candidate is not None and _plausible_value(candidate[0]):
            return "Bearer token"
    if "://" in text and "@" in text:
        for match in _CREDENTIALED_URL.finditer(text):
            if _plausible_url_password(match[2]):
                return "credentialed URL"
    return None


def detect_unvaulted_secret(prompt: str, reviewed_sha256: tuple[str, ...] = ()) -> str | None:
    """Return a safe category label when `prompt` holds a raw secret, else None.

    The label names only the kind of credential. The value itself is never
    returned, logged or placed in an exception.
    """
    if not isinstance(prompt, str) or not prompt:
        return None
    remaining = Counter(reviewed_sha256)
    reviewed_spans = set()
    known_starts = set()

    def reviewed(start: int, value: str) -> bool:
        span = (start, start + len(value))
        if span in reviewed_spans:
            return True
        if not remaining:
            return False
        digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
        if digest not in remaining:
            return False
        remaining[digest] -= 1
        if remaining[digest] == 0:
            del remaining[digest]
        reviewed_spans.add(span)
        return True

    for pattern, label in _KNOWN:
        for match in pattern.finditer(prompt):
            if not reviewed(match.start(), match[0]):
                return label
            known_starts.add(match.start())
    if "://" in prompt and "@" in prompt:
        for match in _CREDENTIALED_URL.finditer(prompt):
            if _plausible_url_password(match[2]):
                if not reviewed(match.start(), match[0]):
                    return "credentialed URL"
                known_starts.add(match.start())
    for pattern, label in (
        (_BEARER, "Bearer token"),
        (_ASSIGNED, "credential assignment"),
        (_LABELED, "labeled credential"),
    ):
        for match in pattern.finditer(prompt):
            raw = match[1]
            start = match.start(1)
            end = len(raw)
            # A comma-delimited provider token is a separate occurrence, including
            # when the surrounding assignment captured both values.
            for comma in re.finditer(",", raw):
                next_start = start + comma.end()
                if prompt.startswith(("[token vaulted securely]", "[token removed]"), next_start):
                    end = comma.start()
                    break
                while prompt[next_start:next_start + 1] in '(["\'`':
                    next_start += 1
                if next_start in known_starts:
                    end = comma.start()
                    break
            candidate = _credential_value(raw[:end])
            if candidate is None:
                continue
            value, offset = candidate
            val_start = start + offset
            url_match = _CREDENTIALED_URL.match(value)
            if url_match is not None:
                if _plausible_url_password(url_match[2]) and not reviewed(val_start, url_match[0]):
                    return "credentialed URL"
                continue
            if _plausible_value(value) and not reviewed(val_start, value):
                return label
    return None
