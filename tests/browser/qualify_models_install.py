"""Bounded Playwright qualification for the real Models > Install route.

Run against an already-started isolated Agent Rocko server on port 10190.  The
replay performs read-only UI actions, captures desktop/mobile screenshots, and
uses the product Stop control so the exact server owns its cleanup.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import Page, sync_playwright

from qualify_operations_core import (
    BASE_URL,
    BrowserDiagnostics,
    SOURCE_ROOT,
    listener_is_open,
    require,
    require_active_tab_visible,
    require_no_horizontal_overflow,
    sha256_file,
    shutdown_from_ui,
    wait_for_api_quiescence,
    wait_for_listener_close,
)


SCRIPT_PATH = Path(__file__).resolve()
EXPECTED_OFFER_COUNT = 35
QUALIFIED_SOURCE_FILES = (
    "src/agent_rocko/ui/index.html",
    "src/agent_rocko/ui/app.js",
    "src/agent_rocko/ui/app.css",
    "src/agent_rocko/ui/components-client.js",
    "src/agent_rocko/ui/application-client.js",
    "src/agent_rocko/served_ui.py",
    "src/agent_rocko/first_party_ui.py",
    "src/agent_rocko/component_application_services.py",
    "src/agent_rocko/optional_components.py",
    "config/product/optional-components.json",
)


def is_components_action(response: object, action: str) -> bool:
    parsed = urlparse(response.url)  # type: ignore[attr-defined]
    return (
        parsed.path == "/api/ui/v1/components"
        and parse_qs(parsed.query).get("action") == [action]
    )


def wait_for_catalog(page: Page) -> None:
    page.get_by_role(
        "heading",
        name="Build only what this Agent Rocko installation needs",
        exact=True,
    ).wait_for(timeout=20_000)
    page.wait_for_function(
        """expected =>
          document.querySelectorAll('.models-component-row').length === expected
        """,
        arg=EXPECTED_OFFER_COUNT,
        timeout=20_000,
    )


def catalog_identity(page: Page) -> list[str]:
    return page.locator(".models-component-row code").all_text_contents()


def require_lean_contract(page: Page) -> None:
    contract = page.get_by_label("Lean installation contract", exact=True)
    require(contract.get_by_text("3.14.7", exact=True).count() == 1, "Python contract drifted")
    require(
        contract.get_by_text("No default venv", exact=True).count() == 1,
        "The Models UI claimed a default venv",
    )
    require(
        contract.get_by_text("None", exact=True).count() == 1,
        "The Models UI did not preserve the no-automatic-work contract",
    )
    require(
        contract.get_by_text(str(EXPECTED_OFFER_COUNT), exact=True).count() == 1,
        "Catalog count did not match the component authority",
    )


def exercise_desktop(
    page: Page,
    diagnostics: BrowserDiagnostics,
    screenshot: Path,
) -> dict[str, object]:
    page.goto(
        f"{BASE_URL}#/models/install",
        wait_until="domcontentloaded",
        timeout=20_000,
    )
    wait_for_catalog(page)
    wait_for_api_quiescence(page, diagnostics)
    require_lean_contract(page)
    initial_ids = catalog_identity(page)
    require(len(initial_ids) == EXPECTED_OFFER_COUNT, "Catalog identity count drifted")
    require(len(set(initial_ids)) == EXPECTED_OFFER_COUNT, "Catalog repeated an identity")
    require_no_horizontal_overflow(page, "Desktop Models Install")
    require_active_tab_visible(page, "Desktop Models Install")

    search = page.get_by_label("Search", exact=True)
    search.fill("Headless browser control")
    page.get_by_text("1 of 35 optional capabilities shown", exact=True).wait_for(
        timeout=5_000
    )
    browser_row = page.get_by_role(
        "option", name="Headless browser control", exact=False
    )
    require(browser_row.count() == 1, "Browser-control capability was not uniquely searchable")
    browser_row.click()
    page.get_by_role(
        "heading", name="Headless browser control", exact=True
    ).wait_for(timeout=5_000)
    require(
        page.get_by_text("tools.browser-control", exact=True).count() >= 1,
        "Selected component identity was not exposed",
    )

    with page.expect_response(
        lambda response: is_components_action(response, "plan"), timeout=20_000
    ) as plan_response:
        page.get_by_role(
            "button", name="Review selected impact", exact=True
        ).click()
    plan_body = plan_response.value.json()
    require(plan_body.get("ok") is True, "Read-only component preflight was rejected")
    plan = plan_body.get("result")
    require(isinstance(plan, dict), "Component preflight omitted its result")
    require(plan.get("executes_commands") is False, "Component preflight executed commands")
    page.locator("#models-install-preflight-status").get_by_text(
        "No", exact=True
    ).wait_for(timeout=10_000)

    search = page.get_by_label("Search", exact=True)
    search.fill("")
    page.get_by_text("35 of 35 optional capabilities shown", exact=True).wait_for(
        timeout=5_000
    )
    selected_before = page.locator('.models-component-row[aria-selected="true"]')
    selected_before.focus()
    before_keyboard_id = selected_before.locator("code").text_content()
    page.keyboard.press("ArrowDown")
    selected_after = page.locator('.models-component-row[aria-selected="true"]')
    selected_after.wait_for(timeout=5_000)
    after_keyboard_id = selected_after.locator("code").text_content()
    require(
        after_keyboard_id != before_keyboard_id,
        "ArrowDown did not move listbox selection",
    )
    require(
        selected_after.evaluate("node => node === document.activeElement"),
        "Keyboard-selected capability did not retain focus",
    )

    refresh = page.get_by_role(
        "button", name="Refresh authoritative state", exact=True
    )
    with page.expect_response(
        lambda response: is_components_action(response, "first_run"), timeout=20_000
    ):
        refresh.click()
    page.get_by_role(
        "button", name="Refresh authoritative state", exact=True
    ).wait_for(timeout=10_000)
    require(
        page.evaluate(
            "document.activeElement?.dataset?.focusKey === 'models.install.refresh'"
        ),
        "Refresh did not preserve keyboard focus",
    )
    wait_for_api_quiescence(page, diagnostics)
    require_lean_contract(page)
    require_no_horizontal_overflow(page, "Desktop Models Install after refresh")
    screenshot.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(screenshot), full_page=False)
    diagnostics.require_clean()
    return {
        "viewport": {"width": 1440, "height": 1000},
        "route": "models.install",
        "offer_count": EXPECTED_OFFER_COUNT,
        "unique_offer_ids": len(set(initial_ids)),
        "browser_component_preflight_executes_commands": False,
        "listbox_keyboard_navigation": True,
        "refresh_focus_preserved": True,
        "horizontal_overflow": False,
        "diagnostics": diagnostics.as_dict(),
        "screenshot": str(screenshot.relative_to(SOURCE_ROOT)),
        "screenshot_sha256": sha256_file(screenshot),
    }


def exercise_mobile(
    page: Page,
    diagnostics: BrowserDiagnostics,
    screenshot: Path,
) -> dict[str, object]:
    page.goto(
        f"{BASE_URL}#/models/install",
        wait_until="domcontentloaded",
        timeout=20_000,
    )
    wait_for_catalog(page)
    wait_for_api_quiescence(page, diagnostics)
    require_lean_contract(page)
    require_no_horizontal_overflow(page, "Mobile Models Install")
    require_active_tab_visible(page, "Mobile Models Install")
    nav_toggle = page.get_by_role("button", name="Open navigation", exact=True)
    require(nav_toggle.is_visible(), "Mobile navigation trigger was not visible")
    nav_toggle.click()
    require(
        page.locator("body").evaluate("node => node.classList.contains('nav-open')"),
        "Mobile navigation did not open",
    )
    page.keyboard.press("Escape")
    require(
        not page.locator("body").evaluate(
            "node => node.classList.contains('nav-open')"
        ),
        "Mobile navigation did not close",
    )
    page.get_by_label("Search", exact=True).fill("Headless browser control")
    page.get_by_text("1 of 35 optional capabilities shown", exact=True).wait_for(
        timeout=5_000
    )
    require_no_horizontal_overflow(page, "Filtered mobile Models Install")
    screenshot.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(screenshot), full_page=True)
    diagnostics.require_clean()
    return {
        "viewport": {"width": 390, "height": 844},
        "route": "models.install",
        "navigation_drawer_opened_and_closed": True,
        "filtered_offer_count": 1,
        "horizontal_overflow": False,
        "diagnostics": diagnostics.as_dict(),
        "screenshot": str(screenshot.relative_to(SOURCE_ROOT)),
        "screenshot_sha256": sha256_file(screenshot),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Qualify the live read-only Models > Install UI route."
    )
    parser.add_argument(
        "--evidence",
        type=Path,
        default=SOURCE_ROOT
        / "docs/qualification/2026-08-31-models-install-live.json",
    )
    parser.add_argument(
        "--desktop-screenshot",
        type=Path,
        default=SOURCE_ROOT
        / "docs/qualification/2026-08-31-models-install-desktop.png",
    )
    parser.add_argument(
        "--mobile-screenshot",
        type=Path,
        default=SOURCE_ROOT
        / "docs/qualification/2026-08-31-models-install-mobile.png",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    require(sys.prefix == sys.base_prefix, "Qualification requires direct Python")
    require(not os.environ.get("VIRTUAL_ENV"), "Qualification cannot run in a venv")
    require(listener_is_open(), "Agent Rocko is not listening on port 10190")
    source_hashes_at_start = {
        relative: sha256_file(SOURCE_ROOT / relative)
        for relative in QUALIFIED_SOURCE_FILES
    }
    started_at_ns = time.time_ns()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        runtime = {
            "python": sys.version,
            "direct_python": True,
            "playwright": importlib.metadata.version("playwright"),
            "browser": "chromium",
            "browser_version": browser.version,
            "headless": True,
        }
        desktop_context = browser.new_context(viewport={"width": 1440, "height": 1000})
        desktop_page = desktop_context.new_page()
        desktop_diagnostics = BrowserDiagnostics(desktop_page)
        desktop = exercise_desktop(
            desktop_page, desktop_diagnostics, args.desktop_screenshot
        )

        mobile_context = browser.new_context(viewport={"width": 390, "height": 844})
        mobile_page = mobile_context.new_page()
        mobile_diagnostics = BrowserDiagnostics(mobile_page)
        mobile = exercise_mobile(mobile_page, mobile_diagnostics, args.mobile_screenshot)
        mobile_context.close()

        shutdown = shutdown_from_ui(desktop_page, desktop_diagnostics)
        desktop_context.close()
        browser.close()

    require(wait_for_listener_close(), "Port 10190 remained open after UI shutdown")
    source_hashes_at_completion = {
        relative: sha256_file(SOURCE_ROOT / relative)
        for relative in QUALIFIED_SOURCE_FILES
    }
    require(
        source_hashes_at_completion == source_hashes_at_start,
        "Qualified source changed during the browser run",
    )
    evidence = {
        "schema_version": 1,
        "qualification": "models-install-read-only-ui",
        "started_at_ns": started_at_ns,
        "completed_at_ns": time.time_ns(),
        "public_endpoint": BASE_URL,
        "script_sha256": sha256_file(SCRIPT_PATH),
        "source_hashes_at_start": source_hashes_at_start,
        "source_hashes_at_completion": source_hashes_at_completion,
        "runtime": runtime,
        "desktop": desktop,
        "mobile": mobile,
        "shutdown_receipt": shutdown,
        "listener_closed_after_stop": True,
    }
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(evidence, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
