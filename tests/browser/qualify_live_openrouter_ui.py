"""Qualify one bounded OpenRouter turn through the native Agent Rocko UI.

The caller owns the running product and its WebView2 CDP endpoint. This replay
does not launch a substitute browser, expose credentials, create a goal, or
shut down the product.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from qualify_full_ui import BASE_URL, BrowserDiagnostics, require, wait_for_shell


MARKER = "AR_OPENROUTER_UI_QUALIFICATION_20260904"
MODEL = "google/gemini-2.5-flash-lite"


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cdp-endpoint", default="http://127.0.0.1:9229")
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path, required=True)
    return parser.parse_args()


def open_rocko(page: Page) -> None:
    if page.url.startswith(("http://", "https://")):
        page.evaluate("location.hash = '#/chat/conversation'")
    else:
        page.goto(f"{BASE_URL}#/chat/conversation", wait_until="domcontentloaded")
    wait_for_shell(page)
    selector = page.get_by_label("Selected orchestrator", exact=True)
    page.wait_for_function(
        "() => document.querySelector('select.orchestrator-select')?.options.length >= 1",
        timeout=30_000,
    )
    selector.select_option("rocko")
    page.get_by_label("Message Rocko", exact=True).wait_for(
        state="visible", timeout=30_000
    )
    page.wait_for_function(
        "() => !document.querySelector('#conversation-prompt')?.disabled",
        timeout=30_000,
    )


def churn_workspaces(page: Page) -> int:
    clicks = 0
    for tab_id in (
        "canvas",
        "process",
        "team",
        "context",
        "artifacts",
        "evidence",
        "manage",
        "conversation",
    ):
        page.locator(f"#tab-chat-{tab_id}").click(timeout=10_000)
        clicks += 1
    page.locator("#tab-chat-conversation").click(timeout=10_000)
    return clicks + 1


def main() -> int:
    args = arguments()
    started_at_ns = time.time_ns()
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.screenshot.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(args.cdp_endpoint)
        pages = [page for context in browser.contexts for page in context.pages]
        page = next(
            (item for item in pages if item.url.startswith(BASE_URL)),
            pages[0] if pages else None,
        )
        require(page is not None, "Agent Rocko WebView2 exposed no product page")
        diagnostics = BrowserDiagnostics(page)
        open_rocko(page)
        prompt_text = f"Reply with exactly {MARKER} and no other text."
        prompt = page.get_by_label("Message Rocko", exact=True)
        prompt.fill(prompt_text)
        before_requests = diagnostics.as_dict()["request_total"]
        page.get_by_role("button", name="Send", exact=True).click()
        live = page.locator(".conversation-turn-live")
        live.wait_for(timeout=30_000)
        request_id = live.get_attribute("data-request-id")
        require(bool(request_id), "OpenRouter turn omitted its request identity")
        churn_clicks = churn_workspaces(page)
        page.get_by_label("Message Rocko", exact=True).wait_for(
            state="visible", timeout=30_000
        )
        terminal = page.locator(
            f'.conversation-turn:not(.conversation-turn-live)[data-request-id="{request_id}"]'
        )
        terminal.wait_for(timeout=300_000)
        assistant_node = terminal.locator(
            ".conversation-message.assistant .conversation-message-content"
        )
        require(assistant_node.count() == 1, "OpenRouter turn omitted its reply")
        assistant = (assistant_node.text_content() or "").strip()
        require(assistant == MARKER, "OpenRouter response differed from its exact marker")
        metadata_node = terminal.locator(
            ".conversation-message.assistant .conversation-message-meta"
        )
        metadata_node.filter(has_text=MODEL).wait_for(timeout=30_000)
        metadata = (metadata_node.text_content() or "").strip()
        require(MODEL in metadata, "The UI did not identify the configured OpenRouter model")
        diagnostics.wait_for_quiescence(page, timeout_seconds=15)
        diagnostics.require_clean()
        terminal.scroll_into_view_if_needed()
        page.screenshot(path=str(args.screenshot), full_page=False, animations="disabled")
        evidence = {
            "schema_version": 1,
            "qualification": "native-openrouter-rocko-conversation",
            "started_at_ns": started_at_ns,
            "completed_at_ns": time.time_ns(),
            "controlled_surface": "native-agent-rocko-webview2",
            "created_external_browser": False,
            "provider_id": "openrouter.worker",
            "configured_model": MODEL,
            "reviewer_provider_id": "openrouter.reviewer",
            "reviewer_model": "openai/gpt-4.1-mini",
            "prompt_sha256": hashlib.sha256(prompt_text.encode()).hexdigest(),
            "assistant_sha256": hashlib.sha256(assistant.encode()).hexdigest(),
            "assistant_bytes": len(assistant.encode()),
            "assistant_metadata": metadata,
            "request_id": request_id,
            "rapid_workspace_clicks": churn_clicks,
            "api_requests_during_turn": diagnostics.as_dict()["request_total"]
            - before_requests,
            "diagnostics": diagnostics.as_dict(),
            "screenshot": str(args.screenshot.resolve()),
            "secret_values_logged": False,
            "goal_created": False,
        }
        args.evidence.write_text(
            json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(json.dumps(evidence, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
