"""Playwright qualification for Models > Loaded and Models > Routes."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import sys
import time
from pathlib import Path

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
QUALIFIED_SOURCE_FILES = (
    "src/agent_rocko/ui/index.html",
    "src/agent_rocko/ui/app.js",
    "src/agent_rocko/ui/app.css",
    "src/agent_rocko/ui/application-client.js",
    "src/agent_rocko/ui/operations-client.js",
    "src/agent_rocko/ui/operations-view-model.js",
    "src/agent_rocko/served_ui.py",
    "src/agent_rocko/first_party_ui.py",
)


def wait_for_runtime_read(page: Page) -> None:
    page.wait_for_function(
        """() => {
          const rows = [...document.querySelectorAll('.models-runtime-header dt')];
          const state = rows.find((node) => node.textContent === 'Workspace state');
          const value = state?.nextElementSibling?.textContent;
          return value && !['idle', 'loading', 'refreshing'].includes(value);
        }""",
        timeout=20_000,
    )


def require_no_runtime_commands(page: Page, label: str) -> None:
    require(
        page.locator(".models-runtime-grid button, .models-route-grid button").count()
        == 0,
        f"{label} exposed a lifecycle command",
    )


def loaded_identity(page: Page) -> list[str]:
    return page.locator(".models-runtime-card h3").all_text_contents()


def exercise_desktop(
    page: Page,
    diagnostics: BrowserDiagnostics,
    loaded_screenshot: Path,
    routes_screenshot: Path,
) -> dict[str, object]:
    page.goto(
        f"{BASE_URL}#/models/loaded",
        wait_until="domcontentloaded",
        timeout=20_000,
    )
    page.get_by_role(
        "heading", name="Loaded model and engine workers", exact=True
    ).wait_for(timeout=20_000)
    wait_for_runtime_read(page)
    wait_for_api_quiescence(page, diagnostics)
    require(page.locator(".reserved-panel").count() == 0, "Loaded remained reserved")
    require(
        page.get_by_role(
            "heading", name="Instances are not model definitions", exact=True
        ).count()
        == 1,
        "Loaded omitted its identity boundary",
    )
    worker_ids = loaded_identity(page)
    require(len(worker_ids) == len(set(worker_ids)), "Loaded repeated a worker identity")
    require_no_runtime_commands(page, "Models Loaded")
    require_no_horizontal_overflow(page, "Desktop Models Loaded")
    require_active_tab_visible(page, "Desktop Models Loaded")
    loaded_screenshot.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(loaded_screenshot), full_page=False)

    page.evaluate("() => { window.location.hash = '#/models/routes'; }")
    page.get_by_role(
        "heading", name="Worker and reviewer routes", exact=True
    ).wait_for(timeout=20_000)
    wait_for_runtime_read(page)
    wait_for_api_quiescence(page, diagnostics)
    require(page.locator(".reserved-panel").count() == 0, "Routes remained reserved")
    roles = [value.strip().lower() for value in page.locator(".models-route-card h3").all_text_contents()]
    require(len(roles) == len(set(roles)), "Routes repeated an orchestration role")
    require(
        set(roles).issubset({"worker", "reviewer"}),
        f"Unexpected route roles: {roles}",
    )
    require(
        page.get_by_role(
            "heading", name="Two orchestration roles, without secret material", exact=True
        ).count()
        == 1,
        "Routes omitted its coverage boundary",
    )
    require_no_runtime_commands(page, "Models Routes")
    require_no_horizontal_overflow(page, "Desktop Models Routes")
    require_active_tab_visible(page, "Desktop Models Routes")

    refresh = page.get_by_role("button", name="Refresh model routes", exact=True)
    refresh.click()
    page.get_by_role("button", name="Refresh model routes", exact=True).wait_for(
        timeout=20_000
    )
    wait_for_runtime_read(page)
    require(
        page.evaluate(
            "document.activeElement?.dataset?.focusKey === 'models.routes.refresh'"
        ),
        "Routes refresh did not preserve focus",
    )
    wait_for_api_quiescence(page, diagnostics)
    page.screenshot(path=str(routes_screenshot), full_page=False)
    diagnostics.require_clean()
    return {
        "viewport": {"width": 1440, "height": 1000},
        "loaded_worker_count": len(worker_ids),
        "unique_loaded_worker_count": len(set(worker_ids)),
        "route_roles": roles,
        "refresh_focus_preserved": True,
        "lifecycle_commands": 0,
        "horizontal_overflow": False,
        "diagnostics": diagnostics.as_dict(),
        "loaded_screenshot": str(loaded_screenshot.relative_to(SOURCE_ROOT)),
        "loaded_screenshot_sha256": sha256_file(loaded_screenshot),
        "routes_screenshot": str(routes_screenshot.relative_to(SOURCE_ROOT)),
        "routes_screenshot_sha256": sha256_file(routes_screenshot),
    }


def exercise_mobile(
    page: Page,
    diagnostics: BrowserDiagnostics,
    screenshot: Path,
) -> dict[str, object]:
    page.goto(
        f"{BASE_URL}#/models/routes",
        wait_until="domcontentloaded",
        timeout=20_000,
    )
    page.get_by_role(
        "heading", name="Worker and reviewer routes", exact=True
    ).wait_for(timeout=20_000)
    wait_for_runtime_read(page)
    wait_for_api_quiescence(page, diagnostics)
    require_no_runtime_commands(page, "Mobile Models Routes")
    require_no_horizontal_overflow(page, "Mobile Models Routes")
    require_active_tab_visible(page, "Mobile Models Routes")
    nav_toggle = page.get_by_role("button", name="Open navigation", exact=True)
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
    page.evaluate("window.scrollTo(0, 0)")
    screenshot.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(screenshot), full_page=False)
    diagnostics.require_clean()
    return {
        "viewport": {"width": 390, "height": 844},
        "route": "models.routes",
        "navigation_drawer_opened_and_closed": True,
        "lifecycle_commands": 0,
        "horizontal_overflow": False,
        "diagnostics": diagnostics.as_dict(),
        "screenshot": str(screenshot.relative_to(SOURCE_ROOT)),
        "screenshot_sha256": sha256_file(screenshot),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Qualify the live read-only Models runtime views."
    )
    base = SOURCE_ROOT / "docs/qualification"
    parser.add_argument(
        "--evidence",
        type=Path,
        default=base / "2026-08-31-models-runtime-views-live.json",
    )
    parser.add_argument(
        "--loaded-screenshot",
        type=Path,
        default=base / "2026-08-31-models-loaded-desktop.png",
    )
    parser.add_argument(
        "--routes-screenshot",
        type=Path,
        default=base / "2026-08-31-models-routes-desktop.png",
    )
    parser.add_argument(
        "--mobile-screenshot",
        type=Path,
        default=base / "2026-08-31-models-routes-mobile.png",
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
            desktop_page,
            desktop_diagnostics,
            args.loaded_screenshot,
            args.routes_screenshot,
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
        "qualification": "models-runtime-read-only-ui",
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
