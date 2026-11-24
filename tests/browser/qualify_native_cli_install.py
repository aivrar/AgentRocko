"""Install the exact qualified Codex and Grok CLIs through Agent Rocko's GUI.

The caller owns an already-running visible native Agent Rocko WebView2. This
script creates no browser, starts no model, and leaves shutdown to the caller.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from qualify_full_ui import require, wait_for_shell


COMPONENTS = (
    ("cli.codex", "Codex CLI", "0.153.2"),
    ("cli.grok", "Grok CLI", "1.0.13"),
)


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cdp-endpoint", default="http://127.0.0.1:9229")
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path, required=True)
    return parser.parse_args()


def selected_detail(page: Page):
    detail = page.locator("article.models-install-detail")
    detail.wait_for(state="visible", timeout=30_000)
    return detail


def install_component(
    page: Page,
    component_id: str,
    display_name: str,
    version: str,
) -> dict[str, object]:
    search = page.get_by_label("Search", exact=True)
    search.fill(display_name)
    row = page.locator(".models-component-row").filter(has_text=component_id)
    require(row.count() == 1, f"Expected one {component_id} row")
    row.click()
    detail = selected_detail(page)
    detail.get_by_role("heading", name=display_name, exact=True).wait_for(
        timeout=10_000
    )
    require(component_id in detail.inner_text(), "Selected component identity crossed")
    require(version in detail.inner_text(), "Selected component version crossed")

    if "Installed state\ninstalled" in detail.inner_text():
        return {
            "component_id": component_id,
            "version": version,
            "state": "installed",
            "reused": True,
        }

    review = detail.get_by_role(
        "button", name="Review installation", exact=True
    )
    require(review.is_enabled(), f"{component_id} native review is disabled")
    review.click()
    install = detail.get_by_role(
        "button", name="Install", exact=True
    )
    install.wait_for(state="visible", timeout=30_000)
    review_text = detail.locator(".models-management-review").inner_text()
    require("Execution ready\nyes" in review_text, f"{component_id} is not executable")
    require("Executes during review\nno" in review_text, "Review executed work")

    timeout = detail.get_by_label(
        "Download timeout (seconds)", exact=True
    )
    timeout.fill("895")
    timeout.blur()
    require(timeout.input_value() == "895", "Download timeout did not retain its bound")
    detail.get_by_role(
        "checkbox",
        name="Approve this installation",
        exact=True,
    ).check()
    install = detail.get_by_role(
        "button", name="Install", exact=True
    )
    require(install.is_enabled(), f"{component_id} install did not enable")
    started_at_ns = time.time_ns()
    with page.expect_response(
        lambda response: (
            response.request.method == "POST"
            and response.url.endswith("/api/ui/v1/components")
            and '"action":"native_install"' in (response.request.post_data or "")
        ),
        timeout=920_000,
    ) as response_info:
        install.click()
    response = response_info.value
    require(response.status == 200, f"{component_id} install returned HTTP {response.status}")
    receipt_panel = detail.locator("details.models-management-receipt")
    receipt_panel.wait_for(state="visible", timeout=30_000)
    receipt_panel.evaluate("element => { element.open = true; }")
    receipt = json.loads(receipt_panel.locator("pre").inner_text())
    require(receipt.get("component_id") == component_id, "Install receipt crossed identity")
    require(receipt.get("status") == "installed", "Install receipt is not terminal installed truth")

    with page.expect_response(
        lambda candidate: (
            candidate.request.method == "GET"
            and "/api/ui/v1/components?action=first_run" in candidate.url
        ),
        timeout=30_000,
    ):
        page.get_by_role(
            "button", name="Refresh authoritative state", exact=True
        ).click()
    page.wait_for_function(
        """componentId => {
            const row = [...document.querySelectorAll('.models-component-row')]
              .find(candidate => candidate.textContent.includes(componentId));
            return row && row.textContent.includes('INSTALLED');
        }""",
        arg=component_id,
        timeout=30_000,
    )
    return {
        "component_id": component_id,
        "version": version,
        "state": "installed",
        "reused": False,
        "duration_seconds": round((time.time_ns() - started_at_ns) / 1_000_000_000, 3),
        "operation_id": receipt.get("operation_id"),
        "payload_sha256": receipt.get("payload_sha256"),
        "installed_bytes": receipt.get("installed_bytes"),
    }


def main() -> int:
    args = arguments()
    started_at_ns = time.time_ns()
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.screenshot.parent.mkdir(parents=True, exist_ok=True)
    console_errors: list[str] = []
    page_errors: list[str] = []
    bad_responses: list[dict[str, object]] = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(args.cdp_endpoint)
        pages = [page for context in browser.contexts for page in context.pages]
        page = next(
            (
                candidate
                for candidate in pages
                if candidate.url.startswith("http://localhost:10190/")
            ),
            None,
        )
        require(page is not None, "Agent Rocko WebView2 exposed no product page")
        page.on(
            "console",
            lambda message: console_errors.append(message.text)
            if message.type == "error"
            else None,
        )
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.on(
            "response",
            lambda response: bad_responses.append(
                {"status": response.status, "url": response.url}
            )
            if response.status >= 400
            else None,
        )
        page.goto(
            "http://localhost:10190/#/models/install",
            wait_until="domcontentloaded",
            timeout=30_000,
        )
        # A same-URL CDP navigation may be a no-op. Reload so the evidence run
        # cannot reuse a stale in-memory component snapshot from a prior effect.
        page.reload(wait_until="domcontentloaded", timeout=30_000)
        wait_for_shell(page)
        page.get_by_label("Search", exact=True).fill("")
        page.wait_for_function(
            "() => document.querySelectorAll('.models-component-row').length === 35",
            timeout=30_000,
        )
        results = [install_component(page, *component) for component in COMPONENTS]
        page.get_by_label("Search", exact=True).fill("CLI")
        page.screenshot(
            path=str(args.screenshot), full_page=False, animations="disabled"
        )

        require(not console_errors, f"Console errors: {console_errors}")
        require(not page_errors, f"Page errors: {page_errors}")
        require(not bad_responses, f"Bad HTTP responses: {bad_responses}")
        evidence = {
            "schema_version": 1,
            "qualification": "native-agent-rocko-cli-install",
            "started_at_ns": started_at_ns,
            "completed_at_ns": time.time_ns(),
            "controlled_surface": "native-agent-rocko-webview2",
            "created_external_browser": False,
            "components": results,
            "diagnostics": {
                "console_errors": console_errors,
                "page_errors": page_errors,
                "bad_responses": bad_responses,
            },
            "screenshot": str(args.screenshot.resolve()),
        }
        args.evidence.write_text(
            json.dumps(evidence, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(evidence, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
