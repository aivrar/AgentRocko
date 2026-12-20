"""Browser action journal records and replay-script generation (TQ transfer).

Transferred from TQ Server ``tools/browser_journal.py`` (sha256
7f368cf0ed07b5b1772a644d22ae57f1eafee59262d072392453be8e4835eaad): the
password-shaped fill redaction and the Playwright Python, Playwright
JavaScript and Gherkin emitters.  AR changes: records are built by the
browser worker from its own snapshot descriptors (role, name and nth index,
never raw selectors); the host stores the script as an artifact instead of
writing a directory; and the header timestamp is supplied by the caller.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

CODEGEN_FORMATS = {
    "playwright_python": ("text/x-python", "py"),
    "playwright_js": ("text/javascript", "js"),
    "gherkin": ("text/plain", "feature"),
}
MAX_BROWSER_ACTION_JOURNAL_ENTRIES = 500
REDACTED = "<redacted>"

# Donor B-30: never keep verbatim passwords, one-time codes or keys.
_REDACT_FIELD_TOKENS = (
    "password", "passwd", "passw", "passcode",
    "secret", "token", "api_key", "apikey", "api-key",
    "csrf", "verification_code", "otp", "totp", "2fa",
)


def looks_secret_field(*, name: str, password_input: bool) -> bool:
    if password_input:
        return True
    haystack = str(name or "").lower()
    return any(token in haystack for token in _REDACT_FIELD_TOKENS)


def action_record(
    action: str,
    args: Mapping[str, Any],
    *,
    page_url: str,
    at_unix_ms: int,
) -> dict[str, Any]:
    return {
        "at_unix_ms": int(at_unix_ms),
        "action": str(action),
        "args": dict(args),
        "page_url": str(page_url)[:2048],
    }


def _py_repr(value: Any) -> str:
    return repr(value if isinstance(value, str) else str(value))


def _js_repr(value: Any) -> str:
    return json.dumps(value if isinstance(value, str) else str(value))


def _gherkin_quote(value: Any) -> str:
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    escaped = escaped.replace("\r", "\\r").replace("\n", "\\n")
    return '"' + escaped + '"'


def _target_description(args: Mapping[str, Any]) -> str:
    role = str(args.get("role") or "")
    name = str(args.get("name") or "")
    suffix = ""
    if int(args.get("semantic_count") or 0) > 1:
        suffix = f" at index {int(args.get('semantic_index') or 0)}"
    return f"role {role!r} named {name!r}{suffix}"


def _python_locator(args: Mapping[str, Any]) -> str:
    role = str(args.get("role") or "")
    if not role or args.get("semantic_index") is None:
        return ""
    expr = f"page.get_by_role({_py_repr(role)}, name={_py_repr(str(args.get('name') or ''))}, exact=True)"
    if int(args.get("semantic_count") or 0) > 1:
        expr += f".nth({int(args['semantic_index'])})"
    return expr


def _js_locator(args: Mapping[str, Any]) -> str:
    role = str(args.get("role") or "")
    if not role or args.get("semantic_index") is None:
        return ""
    name = _js_repr(str(args.get("name") or ""))
    expr = f"page.getByRole({_js_repr(role)}, {{ name: {name}, exact: true }})"
    if int(args.get("semantic_count") or 0) > 1:
        expr += f".nth({int(args['semantic_index'])})"
    return expr


def _upload_files(args: Mapping[str, Any]) -> list[str]:
    raw = args.get("files")
    if raw is None:
        return []
    if isinstance(raw, (str, bytes, bytearray)):
        text = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else raw
        return [text] if text else []
    return [str(name) for name in raw]


def _python_lines(records: Sequence[Mapping[str, Any]]) -> list[str]:
    lines: list[str] = []
    for record in records:
        action, args = record["action"], record.get("args") or {}
        if action == "browse":
            lines.append(f"    page.goto({_py_repr(args.get('url', ''))})")
            continue
        if action == "screenshot":
            lines.append(f"    page.screenshot(path={_py_repr(args.get('path', 'screenshot.png'))})")
            continue
        locator = _python_locator(args)
        if not locator:
            lines.append(f"    # unresolved {action}: {_target_description(args)!r}")
        elif action == "fill":
            lines.append(f"    {locator}.fill({_py_repr(args.get('value', ''))})")
        elif action == "select_option":
            lines.append(f"    {locator}.select_option({_py_repr(args.get('option', ''))})")
        elif action == "press":
            lines.append(f"    {locator}.press({_py_repr(args.get('key', ''))})")
        elif action in {"click", "check", "uncheck", "hover"}:
            lines.append(f"    {locator}.{action}()")
        elif action == "upload":
            names = _upload_files(args)
            lines.append(f"    {locator}.set_input_files({names!r})  # files exported from AR artifacts")
        else:
            lines.append(f"    # {action}: {dict(args)!r}")
    return lines


def _js_lines(records: Sequence[Mapping[str, Any]]) -> list[str]:
    lines: list[str] = []
    for record in records:
        action, args = record["action"], record.get("args") or {}
        if action == "browse":
            lines.append(f"  await page.goto({_js_repr(args.get('url', ''))});")
            continue
        if action == "screenshot":
            lines.append(f"  await page.screenshot({{ path: {_js_repr(args.get('path', 'screenshot.png'))} }});")
            continue
        locator = _js_locator(args)
        if not locator:
            lines.append(f"  // unresolved {action}: {_target_description(args)}")
        elif action == "fill":
            lines.append(f"  await {locator}.fill({_js_repr(args.get('value', ''))});")
        elif action == "select_option":
            lines.append(f"  await {locator}.selectOption({_js_repr(args.get('option', ''))});")
        elif action == "press":
            lines.append(f"  await {locator}.press({_js_repr(args.get('key', ''))});")
        elif action in {"click", "check", "uncheck", "hover"}:
            lines.append(f"  await {locator}.{action}();")
        elif action == "upload":
            names = json.dumps(_upload_files(args))
            lines.append(f"  await {locator}.setInputFiles({names}); // files exported from AR artifacts")
        else:
            lines.append(f"  // {action}: {json.dumps(dict(args), sort_keys=True)}")
    return lines


def _gherkin_lines(records: Sequence[Mapping[str, Any]]) -> list[str]:
    lines: list[str] = []
    for index, record in enumerate(records):
        keyword = "Given" if index == 0 else "And"
        action, args = record["action"], record.get("args") or {}
        target = _gherkin_quote(_target_description(args))
        if action == "browse":
            lines.append(f"  {keyword} I open {_gherkin_quote(args.get('url', ''))}")
        elif action == "fill":
            lines.append(f"  When I fill {target} with {_gherkin_quote(args.get('value', ''))}")
        elif action == "select_option":
            lines.append(f"  When I select {_gherkin_quote(args.get('option', ''))} in {target}")
        elif action == "press":
            lines.append(f"  When I press {_gherkin_quote(args.get('key', ''))} on {target}")
        elif action in {"click", "check", "uncheck", "hover"}:
            lines.append(f"  When I {action} {target}")
        elif action == "screenshot":
            lines.append(f"  When I take a screenshot named {_gherkin_quote(args.get('path', 'screenshot'))}")
        elif action == "upload":
            names = ", ".join(_upload_files(args))
            lines.append(f"  When I upload {_gherkin_quote(names)} to {target}")
        else:
            lines.append(f"  # {action}: {json.dumps(dict(args), sort_keys=True)}")
    return lines


def build_script(
    records: Sequence[Mapping[str, Any]],
    *,
    format: str,
    session_id: str,
    recorded_at: str,
) -> str:
    """Render recorded actions; values redacted at record time stay redacted."""
    if format not in CODEGEN_FORMATS:
        raise ValueError(f"codegen format must be one of {sorted(CODEGEN_FORMATS)}")
    if not records:
        raise ValueError("no browser actions were recorded")
    header = f"Agent Rocko browser codegen — session {session_id}; {len(records)} action(s) at {recorded_at}"
    if format == "playwright_python":
        return (
            f"# {header}\n"
            "from playwright.sync_api import sync_playwright\n\n"
            "with sync_playwright() as p:\n"
            "    browser = p.chromium.launch()\n"
            "    page = browser.new_page()\n"
            + "\n".join(_python_lines(records))
            + "\n    browser.close()\n"
        )
    if format == "playwright_js":
        return (
            f"// {header}\n"
            "import { chromium } from 'playwright';\n\n"
            "(async () => {\n"
            "  const browser = await chromium.launch();\n"
            "  const page = await browser.newPage();\n"
            + "\n".join(_js_lines(records))
            + "\n  await browser.close();\n})();\n"
        )
    return (
        f"# {header}\n"
        "Feature: Recorded browser session\n\n"
        f"  Scenario: Replay {len(records)} recorded action(s)\n"
        + "\n".join(_gherkin_lines(records))
        + "\n"
    )


__all__ = [
    "CODEGEN_FORMATS",
    "MAX_BROWSER_ACTION_JOURNAL_ENTRIES",
    "REDACTED",
    "action_record",
    "build_script",
    "looks_secret_field",
]
