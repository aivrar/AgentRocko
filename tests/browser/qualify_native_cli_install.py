"""Install the latest Codex SDK and Grok CLI through Agent Rocko's GUI.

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
    ("cli.codex", "Codex SDK"),
    ("cli.grok", "Grok CLI"),
)


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cdp-endpoint", default="http://127.0.0.1:9229")
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path, required=True)
    return parser.parse_args()


def install_components(page: Page) -> list[dict]:
    panel = page.locator("[data-runtime-updates]")
    for _, name in COMPONENTS:
        panel.get_by_role("checkbox", name=name, exact=False).check()
    with page.expect_response(lambda response: response.request.method == "POST" and
                              '"runtime_cli_update"' in (response.request.post_data or "")) as submitted:
        panel.get_by_role("button", name="Install or update selected CLIs", exact=True).click()
    require(submitted.value.ok, "Runtime update request failed")
    selected = submitted.value.json()["result"]["job_id"]
    job = panel.locator(f'[data-runtime-update-job="{selected}"]')
    job.get_by_text("Saved result", exact=True).wait_for(timeout=1_830_000)
    require(job.locator("strong").first.inner_text() == "completed", "Runtime update did not complete")
    rows = json.loads(job.locator("pre").text_content())["components"]
    require({row["component_id"] for row in rows} == {key for key, _ in COMPONENTS}, "Wrong accounts updated")
    for row in rows:
        require(row["update_phase"] in {"current", "updated"} and row["installed_version"], "No qualified release")
    return rows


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
            "http://localhost:10190/#/settings/system",
            wait_until="domcontentloaded",
            timeout=30_000,
        )
        # A same-URL CDP navigation may be a no-op. Reload so the evidence run
        # cannot reuse a stale in-memory component snapshot from a prior effect.
        page.reload(wait_until="domcontentloaded", timeout=30_000)
        wait_for_shell(page)
        results = install_components(page)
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
