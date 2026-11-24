"""Headed live Grok qualification through the real Agent Rocko conversation UI.

The caller owns the already-running portable product.  This replay sends one
bounded prompt to Rocko, churns between Rocko-owned workspaces while the turn is
live, proves that the canonical turn survives remounting, and retains concise
evidence without recording provider credentials or prompt-file contents.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from qualify_full_ui import (
    BASE_URL,
    BrowserDiagnostics,
    require,
    shutdown_from_ui,
    wait_for_shell,
)


MARKER = "AR_GROK_UI_QUALIFICATION_20260901"


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path, required=True)
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--cdp-endpoint")
    parser.add_argument("--shutdown", action="store_true")
    parser.add_argument("--provider-id", default="xai.grok-cli")
    parser.add_argument("--configured-model", default="grok-4.6")
    parser.add_argument("--marker", default=MARKER)
    parser.add_argument(
        "--qualification", default="live-grok-through-visible-rocko-ui"
    )
    return parser.parse_args()


def open_master(page: Page, *, preserve_origin: bool) -> None:
    if preserve_origin and page.url.startswith(("http://", "https://")):
        page.evaluate("location.hash = '#/chat/conversation'")
    else:
        page.goto(f"{BASE_URL}#/chat/conversation", wait_until="domcontentloaded")
    wait_for_shell(page)
    selector = page.get_by_label("Selected orchestrator", exact=True)
    page.wait_for_function(
        "() => document.querySelector('select.orchestrator-select')?.options.length >= 1",
        timeout=20_000,
    )
    selector.select_option("rocko")
    page.get_by_label("Message Rocko", exact=True).wait_for(
        state="visible", timeout=20_000
    )
    page.wait_for_function(
        "() => !document.querySelector('#conversation-prompt')?.disabled",
        timeout=20_000,
    )


def churn_rocko_tabs(page: Page) -> int:
    tab_ids = (
        "canvas",
        "process",
        "team",
        "context",
        "artifacts",
        "evidence",
        "manage",
        "conversation",
    )
    click_count = 0
    for _ in range(3):
        for tab_id in tab_ids:
            page.locator(f"#tab-chat-{tab_id}").click(timeout=10_000)
            click_count += 1
    page.locator("#tab-chat-conversation").click(timeout=10_000)
    click_count += 1
    return click_count


def terminal_turn(page: Page, request_id: str, marker: str) -> dict[str, object]:
    page.wait_for_function(
        """requestId => Boolean(document.querySelector(
          `.conversation-turn:not(.conversation-turn-live)[data-request-id="${requestId}"]`
        ))""",
        arg=request_id,
        timeout=300_000,
    )
    match = page.locator(
        f'.conversation-turn:not(.conversation-turn-live)[data-request-id="{request_id}"]'
    )
    require(match.count() == 1, "Canonical Grok turn was not retained")
    assistant_locator = match.locator(
        ".conversation-message.assistant .conversation-message-content"
    )
    require(assistant_locator.count() == 1, "Grok turn ended without an assistant reply")
    assistant = (assistant_locator.text_content() or "").strip()
    require(assistant == marker, "Provider response differed from the exact marker")
    metadata = match.locator(".conversation-message.assistant .conversation-message-meta")
    return {
        "request_id": match.get_attribute("data-request-id"),
        "assistant_sha256": hashlib.sha256(assistant.encode()).hexdigest(),
        "assistant_bytes": len(assistant.encode()),
        "assistant_metadata": (metadata.text_content() or "").strip(),
        "terminal_turn_count": page.locator(
            ".conversation-turn:not(.conversation-turn-live)"
        ).count(),
    }


def main() -> int:
    args = parse_arguments()
    started_at_ns = time.time_ns()
    prompt_text = f"Reply with exactly {args.marker} and no other text."
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.screenshot.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        attached_to_product = bool(args.cdp_endpoint)
        if attached_to_product:
            browser = playwright.chromium.connect_over_cdp(args.cdp_endpoint)
            pages = [page for context in browser.contexts for page in context.pages]
            page = next(
                (page for page in pages if page.title() == "Agent Rocko"),
                pages[0] if pages else None,
            )
            require(page is not None, "Agent Rocko WebView2 exposed no page")
        else:
            browser = playwright.chromium.launch(headless=args.headless)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
        diagnostics = BrowserDiagnostics(page)
        open_master(page, preserve_origin=attached_to_product)
        before_requests = diagnostics.as_dict()["request_total"]
        prompt = page.get_by_label("Message Rocko", exact=True)
        prompt.fill(prompt_text)
        page.get_by_role("button", name="Send", exact=True).click()
        live_turn = page.locator(".conversation-turn-live")
        live_turn.wait_for(timeout=30_000)
        request_id = live_turn.get_attribute("data-request-id")
        require(bool(request_id), "Live Grok turn omitted its request identity")
        churn_clicks = churn_rocko_tabs(page)
        page.get_by_label("Message Rocko", exact=True).wait_for(
            state="visible", timeout=30_000
        )
        result = terminal_turn(page, str(request_id), args.marker)
        diagnostics.wait_for_quiescence(page, timeout_seconds=15)
        diagnostics.require_clean()
        page.locator(
            f'.conversation-turn:not(.conversation-turn-live)[data-request-id="{request_id}"]'
        ).scroll_into_view_if_needed()
        page.wait_for_timeout(100)
        page.screenshot(path=str(args.screenshot), full_page=False)
        shutdown = shutdown_from_ui(page, diagnostics) if args.shutdown else None
        evidence = {
            "schema_version": 1,
            "qualification": args.qualification,
            "started_at_ns": started_at_ns,
            "completed_at_ns": time.time_ns(),
            "provider_id": args.provider_id,
            "configured_model": args.configured_model,
            "codex_used": args.provider_id == "openai.codex-cli",
            "prompt_sha256": hashlib.sha256(prompt_text.encode()).hexdigest(),
            "result": result,
            "rapid_chat_tab_clicks": churn_clicks,
            "api_requests_during_turn": diagnostics.as_dict()["request_total"]
            - before_requests,
            "diagnostics": diagnostics.as_dict(),
            "screenshot": str(args.screenshot.resolve()),
            "headed": not args.headless,
            "controlled_surface": (
                "native-agent-rocko-webview2"
                if attached_to_product
                else "playwright-chromium"
            ),
            "shutdown": shutdown,
        }
        args.evidence.write_text(
            json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(json.dumps(evidence, indent=2, sort_keys=True))
        if not attached_to_product:
            browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
