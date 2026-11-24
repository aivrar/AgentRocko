"""Exercise production self-awareness and sealed self-build in the native UI.

This qualification attaches to the already-visible Agent Rocko WebView2 window.
It never opens another browser and never promotes or mutates the running source.
When a candidate file is supplied, AR itself assesses the gap, proposes the exact
file, prepares a sealed candidate, qualifies it, records independent review, and
creates the path-free guardian handoff exposed by the product UI.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Locator, Page, sync_playwright

from qualify_full_ui import open_primary_workspace, require, wait_for_route


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cdp-endpoint", default="http://127.0.0.1:9229")
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path, required=True)
    parser.add_argument("--candidate-file", type=Path)
    parser.add_argument("--candidate-relative-path")
    return parser.parse_args()


def panel(page: Page, title: str) -> Locator:
    selected = page.locator("section.governance-control-panel").filter(
        has=page.get_by_role("heading", name=title, exact=True)
    )
    selected.first.wait_for(state="visible", timeout=30_000)
    require(
        selected.count() == 1,
        f"Expected one governance panel titled {title!r}; visible headings were "
        f"{page.locator('#workspace-panel h2, #workspace-panel h3').all_text_contents()!r}",
    )
    return selected


def run_reviewed(selected: Locator) -> dict[str, object]:
    review = selected.get_by_role("button", name="Review exact request", exact=True)
    execute = selected.get_by_role("button", name="Run reviewed request", exact=True)
    review.click()
    require(not execute.is_disabled(), "Reviewed request did not enable execution")
    execute.click()
    notice = selected.locator("p.creator-field-help")
    selected.page.wait_for_function(
        "node => !node.textContent.startsWith('Applying the exact reviewed request')",
        arg=notice.element_handle(),
        timeout=120_000,
    )
    require(
        notice.inner_text().startswith("The reviewed request completed"),
        f"Reviewed request failed: {notice.inner_text()}",
    )
    raw = selected.locator("pre.governance-review-preview").inner_text()
    result = json.loads(raw)
    require(isinstance(result, dict), "Reviewed response was not a JSON object")
    return result


def fill(selected: Locator, label: str, value: str) -> None:
    control = selected.get_by_label(label, exact=True)
    require(control.count() == 1, f"Expected one field labelled {label!r}")
    control.fill(value)


def main() -> int:
    args = arguments()
    if (args.candidate_file is None) != (args.candidate_relative_path is None):
        raise ValueError("candidate file and candidate relative path must be supplied together")
    started_at_ns = time.time_ns()
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.screenshot.parent.mkdir(parents=True, exist_ok=True)
    console_errors: list[str] = []
    page_errors: list[str] = []
    bad_responses: list[dict[str, object]] = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(args.cdp_endpoint)
        pages = [item for context in browser.contexts for item in context.pages]
        require(bool(pages), "Agent Rocko WebView2 exposed no page")
        page = next(
            (
                item
                for item in pages
                if item.url.startswith(("http://localhost:10190/", "http://127.0.0.1:10190/"))
            ),
            pages[0],
        )
        require(
            page.url.startswith(("http://localhost:10190/", "http://127.0.0.1:10190/")),
            f"Unexpected native product origin: {page.url}",
        )
        # Every qualification run needs a fresh workbench. Successful reviewed
        # forms intentionally stay disabled to prevent accidental replay.
        page.reload(wait_until="domcontentloaded", timeout=20_000)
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

        page.locator("#workspace-panel").wait_for(state="visible", timeout=20_000)
        narrow = int(page.evaluate("innerWidth")) <= 900
        open_primary_workspace(page, "operations", "Operations", narrow_navigation=narrow)
        page.locator("#tab-operations-govern").click()
        wait_for_route(page, "operations", "govern")

        awareness = panel(page, "What Agent Rocko knows about itself")
        awareness.scroll_into_view_if_needed()
        awareness_text = awareness.inner_text()
        require("Self-build authority" in awareness_text, "Self-build authority is absent")
        require("available" in awareness_text, "Production self-build is unavailable")
        first_screenshot = args.screenshot.with_name(
            f"{args.screenshot.stem}-awareness{args.screenshot.suffix}"
        )
        awareness.screenshot(path=str(first_screenshot), animations="disabled")

        implementation = panel(page, "Search code and capability ownership")
        refresh_result: dict[str, object] | None = None
        refresh_button = implementation.get_by_role(
            "button", name="Refresh implementation graph", exact=True
        )
        refresh_available = refresh_button.count() == 1
        if refresh_available:
            refresh_button.click()
            refresh_output = implementation.locator("pre.media-json").nth(0)
            page.wait_for_function(
                "node => node.textContent.includes('generation') && !node.textContent.includes('not_refreshed')",
                arg=refresh_output.element_handle(),
                timeout=120_000,
            )
            refresh_result = json.loads(refresh_output.inner_text())
            require(
                int(refresh_result.get("generation", 0)) > 0,
                "Implementation refresh did not populate a generation",
            )
        implementation.get_by_label("Implementation query", exact=True).fill(
            "llama"
        )
        implementation.get_by_role(
            "button", name="Search implementation", exact=True
        ).click()
        search_output = implementation.locator("pre.media-json").nth(
            1 if refresh_available else 0
        )
        search_output.wait_for(timeout=30_000)
        page.wait_for_function(
            "node => node.textContent !== 'No search run.'",
            arg=search_output.element_handle(),
            timeout=30_000,
        )
        implementation_result = json.loads(search_output.inner_text())
        if refresh_available:
            require(
                bool(implementation_result.get("hits")),
                "Refreshed implementation search returned no llama.cpp evidence",
            )

        stamp = str(started_at_ns)
        assessment_panel = panel(page, "Assess an exact capability gap")
        fill(assessment_panel, "Assessment ID", f"assessment-stock-cuda-{stamp}")
        fill(assessment_panel, "Requested capability", "inference.llama-cpp.stock-cuda")
        fill(
            assessment_panel,
            "Requirement IDs",
            "runtime.cuda.optional,runtime.cpu.fallback,engine.stock.upstream",
        )
        assessment = run_reviewed(assessment_panel)
        require(assessment.get("gap_present") is True, "AR did not recognize the capability gap")
        require(
            isinstance(assessment.get("assessment_sha256"), str),
            "Assessment did not return its canonical hash",
        )

        self_build: dict[str, object] = {"assessment": assessment}
        if args.candidate_file is not None:
            content = args.candidate_file.read_text(encoding="utf-8")
            require(len(content) <= 4096, "Candidate content exceeds AR's mediated limit")
            change = {
                "path": args.candidate_relative_path,
                "action": "add",
                "expected_after_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                "after_content": content,
            }
            proposal_panel = panel(page, "Propose a sealed candidate change")
            fill(proposal_panel, "Operation ID", f"operation-stock-cuda-{stamp}")
            fill(proposal_panel, "Proposer capsule", "rocko")
            fill(proposal_panel, "Assessment SHA-256", str(assessment["assessment_sha256"]))
            fill(proposal_panel, "Changes JSON", json.dumps([change], indent=2))
            proposed = run_reviewed(proposal_panel)

            prepare_panel = panel(page, "Approve and prepare the exact proposal")
            fill(prepare_panel, "Approval ID", f"approval-stock-cuda-{stamp}")
            prepared = run_reviewed(prepare_panel)
            candidate_id = str(prepared["candidate_id"])

            qualify_panel = panel(page, "Run independent candidate qualification")
            qualified = run_reviewed(qualify_panel)
            outcome = qualified.get("qualification_outcome")
            require(
                isinstance(outcome, dict) and outcome.get("accepted") is True,
                "Sealed candidate qualification did not pass",
            )
            qualification = qualified.get("candidate_qualification")
            require(isinstance(qualification, dict), "Qualification detail is absent")
            evaluations = qualification.get("evaluations")
            require(isinstance(evaluations, list) and evaluations, "Qualification evidence is absent")
            evidence_ids = evaluations[0].get("evidence_ids")
            require(isinstance(evidence_ids, list) and evidence_ids, "Evidence IDs are absent")

            review_panel = panel(page, "Record an independent review")
            fill(review_panel, "Review ID", f"review-stock-cuda-{stamp}")
            fill(review_panel, "Evidence IDs", ",".join(str(item) for item in evidence_ids))
            reviewed = run_reviewed(review_panel)

            readiness_panel = panel(page, "Readiness and guardian handoff")
            readiness_panel.get_by_role(
                "button", name="Check promotion readiness", exact=True
            ).click()
            promotion_output = readiness_panel.locator("pre.media-json")
            page.wait_for_function(
                "node => node.textContent.includes('ready_for_installed_promotion')",
                arg=promotion_output.element_handle(),
                timeout=30_000,
            )
            readiness = json.loads(promotion_output.inner_text())
            require(
                readiness.get("native_guardian_required") is True,
                "Self-build bypassed the native guardian",
            )
            fill(readiness_panel, "Recovery checkpoint ID", f"checkpoint-stock-cuda-{stamp}")
            readiness_panel.get_by_role("button", name="Review handoff", exact=True).click()
            create_handoff = readiness_panel.get_by_role(
                "button", name="Create reviewed handoff", exact=True
            )
            require(not create_handoff.is_disabled(), "Reviewed handoff was not enabled")
            create_handoff.click()
            page.wait_for_function(
                "node => node.textContent.includes('host_portable_builder_then_native_guardian')",
                arg=promotion_output.element_handle(),
                timeout=30_000,
            )
            handoff = json.loads(promotion_output.inner_text())
            require(handoff.get("promotion_performed") is False, "UI self-build promoted in process")
            self_build.update(
                {
                    "proposed": proposed,
                    "prepared": prepared,
                    "candidate_id": candidate_id,
                    "qualified": qualified,
                    "reviewed": reviewed,
                    "readiness_before_handoff": readiness,
                    "handoff": handoff,
                }
            )

        page.screenshot(path=str(args.screenshot), full_page=False, animations="disabled")
        require(not console_errors, f"Console errors: {console_errors}")
        require(not page_errors, f"Page errors: {page_errors}")
        require(not bad_responses, f"Bad HTTP responses: {bad_responses}")
        result = {
            "schema_version": 1,
            "qualification": "native-agent-rocko-self-awareness-and-self-build",
            "started_at_ns": started_at_ns,
            "completed_at_ns": time.time_ns(),
            "controlled_surface": "native-agent-rocko-webview2",
            "created_external_browser": False,
            "origin": page.url.split("#", 1)[0],
            "awareness": awareness_text,
            "implementation_search": implementation_result,
            "implementation_refresh": refresh_result,
            "self_build": self_build,
            "diagnostics": {
                "console_errors": console_errors,
                "page_errors": page_errors,
                "bad_responses": bad_responses,
            },
            "screenshots": [str(first_screenshot.resolve()), str(args.screenshot.resolve())],
        }
        args.evidence.write_text(
            json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(
            json.dumps(
                {
                    "qualification": result["qualification"],
                    "evidence": str(args.evidence.resolve()),
                    "candidate_id": self_build.get("candidate_id"),
                    "handoff_created": isinstance(self_build.get("handoff"), dict),
                    "diagnostics": result["diagnostics"],
                },
                indent=2,
                sort_keys=True,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
