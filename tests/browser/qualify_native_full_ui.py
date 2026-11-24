"""Qualify the full UI inside an already-running native Agent Rocko WebView2.

This wrapper deliberately creates no browser or server.  It attaches to the
debug endpoint of the visible product window, reuses the bounded full-UI
qualification primitives, and leaves product shutdown to the caller unless
``--shutdown`` is requested.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from qualify_full_ui import (
    BrowserDiagnostics,
    EXPECTED_ROUTE_COUNT,
    EXPECTED_THEME_IDS,
    ViewportSpec,
    exercise_all_routes,
    exercise_keyboard_and_focus,
    exercise_rapid_switching,
    exercise_safe_control_interactions,
    exercise_themes,
    open_primary_workspace,
    require,
    route_projection,
    shutdown_from_ui,
    wait_for_route,
    wait_for_shell,
)


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cdp-endpoint", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path, required=True)
    parser.add_argument("--reload", action="store_true")
    parser.add_argument("--shutdown", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_arguments()
    started_at_ns = time.time_ns()
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.screenshot.parent.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(args.cdp_endpoint)
        pages = [page for context in browser.contexts for page in context.pages]
        page = next(
            (candidate for candidate in pages if candidate.title() == "Agent Rocko"),
            pages[0] if pages else None,
        )
        require(page is not None, "Agent Rocko WebView2 exposed no page")
        if not page.url.startswith(("http://localhost:", "http://127.0.0.1:")):
            page.wait_for_url(
                re.compile(r"^http://(?:localhost|127\.0\.0\.1):\d+/"),
                timeout=20_000,
            )
        require(
            page.url.startswith(("http://localhost:", "http://127.0.0.1:")),
            f"Unexpected native product origin: {page.url}",
        )
        if args.reload:
            page.reload(wait_until="domcontentloaded", timeout=20_000)

        require(
            page.evaluate("typeof window.closeApp === 'function'"),
            "Native close binding was lost during the startup handoff",
        )
        diagnostics = BrowserDiagnostics(page)
        page.evaluate("location.hash = '#/welcome/start'")
        wait_for_shell(page)
        viewport_size = page.evaluate(
            "() => ({ width: window.innerWidth, height: window.innerHeight })"
        )
        viewport = ViewportSpec(
            "native",
            int(viewport_size["width"]),
            int(viewport_size["height"]),
            ("home", "overview"),
        )

        routes = exercise_all_routes(page, diagnostics, viewport)
        controls = exercise_safe_control_interactions(page, diagnostics)
        keyboard = exercise_keyboard_and_focus(page, viewport)
        themes = exercise_themes(page, diagnostics)
        stress = exercise_rapid_switching(page, diagnostics)

        open_primary_workspace(
            page,
            "home",
            "Home",
            narrow_navigation=viewport.narrow_navigation,
        )
        page.locator("#tab-home-overview").click()
        wait_for_route(page, "home", "overview")
        diagnostics.wait_for_quiescence(page)
        diagnostics.require_clean()
        final_projection = route_projection(page, "home", "overview")
        page.screenshot(path=str(args.screenshot), full_page=False, animations="disabled")
        shutdown = shutdown_from_ui(page, diagnostics) if args.shutdown else None

        evidence = {
            "schema_version": 1,
            "qualification": "native-agent-rocko-full-ui",
            "started_at_ns": started_at_ns,
            "completed_at_ns": time.time_ns(),
            "controlled_surface": "native-agent-rocko-webview2",
            "created_external_browser": False,
            "origin": page.url.split("#", 1)[0],
            "viewport": viewport_size,
            "visited_route_count": len(routes),
            "expected_route_count": EXPECTED_ROUTE_COUNT,
            "visited_routes": routes,
            "safe_control_interactions": controls,
            "keyboard_and_focus": keyboard,
            "themes": themes,
            "expected_theme_count": len(EXPECTED_THEME_IDS),
            "rapid_switching": stress,
            "final_projection": final_projection,
            "diagnostics": diagnostics.as_dict(),
            "screenshot": str(args.screenshot.resolve()),
            "shutdown": shutdown,
        }
        args.evidence.write_text(
            json.dumps(evidence, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(evidence, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
