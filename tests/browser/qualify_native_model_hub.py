"""Qualify the transferred Model Hub in the visible native Agent Rocko window."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

from qualify_full_ui import open_primary_workspace, require, wait_for_route


REPOSITORY = "bartowski/Qwen3.8-27B-GGUF"
REVISION = "f0eec4a4bb4975114a030d048952d83c0a53c034"
FILENAME = "Qwen3.8-27B-Q4_K_M.gguf"
SHA256 = "e103abf9d914d1d7b2f2592f055f2759a71195c350a01c135f71aaae86bca52b"


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cdp-endpoint", default="http://127.0.0.1:9229")
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path, required=True)
    parser.add_argument("--start-or-resume", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = arguments()
    started_at_ns = time.time_ns()
    console_errors: list[str] = []
    page_errors: list[str] = []
    bad_responses: list[dict[str, object]] = []
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.screenshot.parent.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(args.cdp_endpoint)
        pages = [page for context in browser.contexts for page in context.pages]
        require(bool(pages), "Agent Rocko WebView2 exposed no page")
        page = next(
            (candidate for candidate in pages if candidate.url.startswith("http://localhost:10190/")),
            pages[0],
        )
        require(
            page.url.startswith(("http://localhost:10190/", "http://127.0.0.1:10190/")),
            f"Unexpected native product origin: {page.url}",
        )
        page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.on(
            "response",
            lambda response: bad_responses.append({"status": response.status, "url": response.url})
            if response.status >= 400
            else None,
        )

        page.locator("#workspace-panel").wait_for(state="visible", timeout=20_000)
        page.locator("#primary-navigation .nav-item").first.wait_for(timeout=20_000)
        open_primary_workspace(page, "models", "Models", narrow_navigation=False)
        page.locator("#tab-models-library").click()
        wait_for_route(page, "models", "library")
        search_button = page.get_by_role("button", name="Search Hugging Face", exact=True)
        search_button.wait_for(timeout=30_000)

        selects = page.locator("select")
        require(selects.count() >= 2, "Model Hub format and sort controls are absent")
        format_options = selects.nth(0).locator("option").all_text_contents()
        sort_options = selects.nth(1).locator("option").all_text_contents()
        require(
            format_options == [
                "GGUF / llama.cpp",
                "Safetensors / vLLM",
                "GPTQ",
                "AWQ",
                "All model formats",
            ],
            "Model Hub format options differ",
        )
        require(
            sort_options == [
                "Most downloaded",
                "Most liked",
                "Recently updated",
                "Recently created",
            ],
            "Model Hub sort options differ",
        )

        query = page.locator("input[placeholder='Model name or repository']")
        query.fill("Qwen3.8 27B")
        search_button.click()
        result_card = page.locator("section[aria-label='Live Hugging Face search results'] article").filter(
            has_text=REPOSITORY
        )
        result_card.get_by_role("button", name="Browse exact files", exact=True).wait_for(timeout=30_000)
        search_result_count = page.get_by_role("button", name="Browse exact files", exact=True).count()
        result_card.get_by_role("button", name="Browse exact files", exact=True).click()

        repository = page.locator("section.models-runtime-boundary").filter(
            has_text="EXACT REPOSITORY REVISION"
        )
        repository.wait_for(timeout=30_000)
        repository_text = repository.inner_text()
        require(REVISION in repository_text, "Exact Hub revision differs")
        file_card = repository.locator("article").filter(has_text=FILENAME)
        file_text = file_card.inner_text()
        require(SHA256 in file_text, "Exact Hub file SHA-256 differs")
        file_card.get_by_role("button", name="Review download", exact=True).click()

        plan = page.locator("section.models-preflight").filter(has_text="NO-EFFECT DOWNLOAD REVIEW")
        plan.wait_for(timeout=30_000)
        plan_text = plan.inner_text()
        require(REPOSITORY in plan_text and REVISION in plan_text, "Download review lost repository identity")
        require("One shared cache copy" in plan_text, "Download review lost single-copy storage truth")
        start = plan.get_by_role("button", name="Start reviewed download", exact=True)
        require(start.is_disabled(), "Download effect was enabled before explicit confirmation")

        started_response: dict[str, object] | None = None
        active_before_start = page.locator("details.creator-advanced").filter(
            has_text=FILENAME
        ).filter(has_text="DOWNLOADING").count() == 1
        if args.start_or_resume and not active_before_start:
            plan.get_by_role("checkbox", name="Download this exact reviewed plan").check()
            start = page.get_by_role("button", name="Start reviewed download", exact=True)
            require(not start.is_disabled(), "Download effect remained disabled after confirmation")
            with page.expect_response(
                lambda response: urlparse(response.url).path == "/api/ui/v1/models/hub/actions",
                timeout=30_000,
            ) as response_info:
                start.click()
            response = response_info.value
            require(response.status == 200, f"Download start returned HTTP {response.status}")
            started_response = response.json().get("result")
        elif args.start_or_resume:
            started_response = {"reused_existing_active_download": True}

        activity = page.locator("details.creator-advanced").filter(has_text=FILENAME)
        activity.wait_for(timeout=30_000)
        if args.start_or_resume:
            page.wait_for_function(
                r"""filename => {
                    const panels = [...document.querySelectorAll('details.creator-advanced')];
                    const panel = panels.find(item => item.textContent.includes(filename));
                    return panel
                        && panel.textContent.includes('Progress')
                        && !panel.textContent.includes('Progress0 B');
                }""",
                arg=FILENAME,
                timeout=120_000,
            )
        activity.evaluate("element => { element.open = true; }")
        activity.scroll_into_view_if_needed()
        page.wait_for_timeout(300)
        activity_text = activity.inner_text()
        page.screenshot(path=str(args.screenshot), full_page=False, animations="disabled")

        require(not console_errors, f"Console errors: {console_errors}")
        require(not page_errors, f"Page errors: {page_errors}")
        require(not bad_responses, f"Bad HTTP responses: {bad_responses}")
        evidence = {
            "schema_version": 1,
            "qualification": "native-agent-rocko-model-hub",
            "started_at_ns": started_at_ns,
            "completed_at_ns": time.time_ns(),
            "controlled_surface": "native-agent-rocko-webview2",
            "created_external_browser": False,
            "origin": page.url.split("#", 1)[0],
            "repository_id": REPOSITORY,
            "revision": REVISION,
            "filename": FILENAME,
            "sha256": SHA256,
            "search_result_count": search_result_count,
            "format_options": format_options,
            "sort_options": sort_options,
            "review": plan_text,
            "activity": activity_text,
            "started_response": started_response,
            "diagnostics": {
                "console_errors": console_errors,
                "page_errors": page_errors,
                "bad_responses": bad_responses,
            },
            "screenshot": str(args.screenshot.resolve()),
        }
        args.evidence.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps(evidence, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
