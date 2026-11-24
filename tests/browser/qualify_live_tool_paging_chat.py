"""Qualify AR-owned dynamic tool discovery through the native conversation UI."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from qualify_full_ui import BrowserDiagnostics, require
from qualify_live_grok_ui import open_master, terminal_turn


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cdp-endpoint", default="http://127.0.0.1:9229")
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path, required=True)
    parser.add_argument("--marker", default="AR_DYNAMIC_TOOL_PAGE_OK")
    parser.add_argument("--provider-id", default="openrouter.worker")
    parser.add_argument("--configured-model", required=True)
    parser.add_argument("--declared-context-tokens", type=int, required=True)
    return parser.parse_args()


def main() -> int:
    args = arguments()
    require(512 <= args.declared_context_tokens <= 2_097_152, "Context is invalid")
    prompt_text = (
        "Use the available tool.catalog_page tool to find the read-only Agent Rocko "
        "system-health capability. Then use tool.schema for that exact tool ID and "
        "invoke the disclosed read-only health tool. Do not request or perform any "
        f"effect. After the tool result, reply with exactly {args.marker} and no other text."
    )
    started_at_ns = time.time_ns()
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.screenshot.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(args.cdp_endpoint)
        pages = [page for context in browser.contexts for page in context.pages]
        page = pages[0] if pages else None
        require(page is not None, "Agent Rocko WebView2 exposed no product page")
        diagnostics = BrowserDiagnostics(page)
        open_master(page, preserve_origin=True)
        prompt = page.get_by_label("Message Rocko", exact=True)
        prompt.fill(prompt_text)
        page.get_by_role("button", name="Send", exact=True).click()
        live = page.locator(".conversation-turn-live")
        live.wait_for(timeout=30_000)
        request_id = live.get_attribute("data-request-id")
        require(bool(request_id), "Live tool-paging turn omitted request identity")
        result = terminal_turn(page, str(request_id), args.marker)
        diagnostics.wait_for_quiescence(page, timeout_seconds=15)
        diagnostics.require_clean()
        page.screenshot(path=str(args.screenshot), full_page=False, animations="disabled")
        evidence = {
            "schema_version": 1,
            "qualification": "native-ar-owned-dynamic-tool-paging-chat",
            "started_at_ns": started_at_ns,
            "completed_at_ns": time.time_ns(),
            "controlled_surface": "native-agent-rocko-webview2",
            "provider_id": args.provider_id,
            "configured_model": args.configured_model,
            "declared_context_tokens": args.declared_context_tokens,
            "prompt_sha256": hashlib.sha256(prompt_text.encode()).hexdigest(),
            "result": result,
            "diagnostics": diagnostics.as_dict(),
            "screenshot": str(args.screenshot.resolve()),
        }
        args.evidence.write_text(
            json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(json.dumps(evidence, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
