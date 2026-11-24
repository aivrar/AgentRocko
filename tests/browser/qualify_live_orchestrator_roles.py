"""Qualify Grok-backed master, sub-orchestrator, worker, and reviewer UI paths.

The caller owns an already-running native Agent Rocko WebView2 with CDP on
loopback.  This script never launches or closes a browser and never selects
Codex.  It deliberately creates no goal.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeoutError, sync_playwright

from qualify_full_ui import BrowserDiagnostics, require, wait_for_shell


BASE_URL = "http://127.0.0.1:10190/"
ACTION_PATH = "/api/ui/v1/orchestrators/actions"


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cdp-endpoint", default="http://127.0.0.1:9229")
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path, required=True)
    parser.add_argument("--suffix")
    return parser.parse_args()


def panel(page: Page, heading: str):
    heading_node = page.get_by_role("heading", name=heading, exact=True, include_hidden=True)
    heading_node.wait_for(state="attached", timeout=30_000)
    result = page.locator("section.governance-control-panel").filter(
        has=heading_node
    )
    require(result.count() == 1, f"Expected one {heading!r} panel, found {result.count()}")
    section = result.locator("..")
    if section.evaluate("node => node.matches('details.governance-section') && !node.open"):
        section.locator(":scope > summary").click()
    result.wait_for(state="visible")
    return result


def labeled_control(root, label: str, selector: str):
    labels = root.locator("span.creator-field-label").filter(
        has_text=re.compile(f"^{re.escape(label)}$")
    )
    result = labels.locator("..").locator(selector)
    require(result.count() == 1, f"Expected one {label!r} {selector} control, found {result.count()}")
    return result


def navigate(page: Page, route: str) -> None:
    page.goto(f"{BASE_URL}#/{route}", wait_until="domcontentloaded")
    wait_for_shell(page)
    if route.startswith("chat/"):
        page.get_by_label("Selected orchestrator", exact=True).wait_for(timeout=30_000)


def inspect_completed_operation(
    page: Page,
    *,
    operation_id: str,
    worker_id: str,
    reviewer_id: str,
    required: bool,
) -> dict[str, object] | None:
    navigate(page, "work/active")
    page.get_by_role("heading", name="Bounded operation inventory", exact=True).wait_for(
        timeout=30_000
    )
    try:
        page.get_by_text(operation_id, exact=True).first.wait_for(timeout=15_000)
    except PlaywrightTimeoutError:
        if required:
            raise AssertionError("Completed Grok operation is absent from Work > Active") from None
        return None
    card = page.locator("li.operation-card").filter(has_text=operation_id)
    require(card.count() == 1, "Work inventory crossed the exact Grok operation")
    card.get_by_role("button", name="Inspect exact detail", exact=True).click()
    page.get_by_role("button", name="Detail selected", exact=True).wait_for(timeout=30_000)
    detail = page.locator("section.operation-detail-panel")
    detail.locator(".operation-detail-header").wait_for(timeout=30_000)
    page.wait_for_function(
        "operationId => document.querySelector('section.operation-detail-panel')?.textContent?.includes(operationId)",
        arg=operation_id,
        timeout=30_000,
    )
    text = detail.inner_text()
    require("COMPLETED" in text, "Exact Grok operation detail is not completed")
    require(worker_id in text and reviewer_id in text, "Exact operation lost a role job")
    require(text.count("100%") >= 2, "Both Grok role jobs did not reach 100%")
    require("operation_graph.status_changed" in text, "Operation terminal event is absent")
    return {
        "operation_id": operation_id,
        "state": "completed",
        "worker_id": worker_id,
        "reviewer_id": reviewer_id,
        "completed_job_count": 2,
        "failed_job_count": 0,
        "terminal_event": "operation_graph.status_changed",
        "reused": True,
    }


def run_reviewed(page: Page, root, *, timeout: int = 120_000) -> dict[str, object]:
    root.get_by_role("button", name="Review exact request", exact=True).click()
    execute = root.get_by_role("button", name="Run reviewed request", exact=True)
    require(execute.is_enabled(), "Reviewed request did not enable its exact execution")
    with page.expect_response(
        lambda response: (
            response.request.method == "POST"
            and urlparse(response.url).path == ACTION_PATH
        ),
        timeout=timeout,
    ) as response_info:
        execute.click()
    response = response_info.value
    body = response.json()
    require(
        response.status == 200,
        f"Orchestrator action returned HTTP {response.status}: {json.dumps(body, sort_keys=True)[:2000]}",
    )
    require(body.get("ok") is True, "Orchestrator action was rejected")
    result = body.get("result")
    require(isinstance(result, dict), "Orchestrator action omitted its result object")
    return result


def create_child(
    page: Page,
    *,
    capsule_id: str,
    name: str,
    kind: str,
    objective: str,
) -> dict[str, object]:
    navigate(page, "chat/team")
    page.get_by_label("Selected orchestrator", exact=True).select_option("rocko")
    page.get_by_role("heading", name="Rocko Team", exact=True).wait_for(timeout=30_000)
    if page.get_by_text(capsule_id, exact=True).count() > 0:
        return {"reused": True, "capsule_id": capsule_id, "capsule_kind": kind}
    root = panel(page, "Create a child capsule")
    root.get_by_label("Capsule ID", exact=True).fill(capsule_id)
    root.get_by_label("Display name", exact=True).fill(name)
    root.get_by_label("Role kind", exact=False).select_option(kind)
    root.get_by_label("Objective", exact=True).fill(objective)
    root.get_by_label("Maximum descendant depth", exact=True).fill("0")
    result = run_reviewed(page, root)
    capsule = result.get("capsule")
    require(isinstance(capsule, dict), "Child creation omitted its capsule")
    require(capsule.get("capsule_id") == capsule_id, "Child creation crossed identity")
    require(capsule.get("capsule_kind") == kind, "Child creation crossed role kind")
    return result


def grant_child_chat(page: Page, *, capsule_id: str, grant_id: str) -> dict[str, object]:
    navigate(page, "chat/conversation")
    selector = page.get_by_label("Selected orchestrator", exact=True)
    selector.select_option(capsule_id)
    page.wait_for_function(
        """() => Boolean(document.querySelector('#conversation-prompt'))
          || document.querySelector('main')?.textContent?.includes('CONVERSATION UNAVAILABLE')""",
        timeout=30_000,
    )
    prompt = page.locator("#conversation-prompt")
    if prompt.count() == 1 and prompt.is_visible() and prompt.is_enabled():
        return {"reused": True, "grant_id": grant_id, "subject_capsule_id": capsule_id}
    navigate(page, "chat/manage")
    page.get_by_label("Selected orchestrator", exact=True).select_option("rocko")
    root = panel(page, "Grant explicit scoped authority")
    root.get_by_label("Subject capsule", exact=False).select_option(capsule_id)
    root.get_by_label("Grant ID", exact=True).fill(grant_id)
    root.get_by_label("Grantee kind", exact=False).select_option("user")
    root.get_by_label("Grantee ID", exact=True).fill("user")
    root.get_by_label("Scope kind", exact=False).select_option("capsule")
    require(
        root.get_by_label("Scope ID", exact=True).input_value() == capsule_id,
        "Capsule grant scope did not follow its exact subject",
    )
    for permission in ("read_content", "publish_content"):
        control = root.locator("label.creator-check").filter(has_text=permission).locator("input")
        require(control.count() == 1, f"Missing {permission} grant control")
        control.check()
    result = run_reviewed(page, root)
    require(result.get("subject_capsule_id") == capsule_id, "Grant crossed child subject")
    require(result.get("grantee_kind") == "user", "Grant crossed grantee kind")
    require(result.get("grantee_id") == "user", "Grant crossed first-party grantee")
    require(
        {"read_content", "publish_content"}.issubset(result.get("permissions", [])),
        "Grant omitted required chat permissions",
    )
    return result


def chat_with_sub(page: Page, capsule_id: str, marker: str) -> dict[str, object]:
    navigate(page, "chat/conversation")
    selector = page.get_by_label("Selected orchestrator", exact=True)
    page.wait_for_function(
        "capsuleId => [...document.querySelectorAll('select.orchestrator-select option')].some(option => option.value === capsuleId)",
        arg=capsule_id,
        timeout=30_000,
    )
    selector.select_option(capsule_id)
    prompt = page.locator("#conversation-prompt")
    prompt.wait_for(state="visible", timeout=30_000)
    page.wait_for_function(
        "() => !document.querySelector('#conversation-prompt')?.disabled",
        timeout=30_000,
    )
    existing = page.locator(".conversation-turn:not(.conversation-turn-live)").filter(
        has=page.locator(".conversation-message.assistant .conversation-message-content").filter(
            has_text=marker
        )
    )
    if existing.count() > 0:
        terminal = existing.last
        assistant = (
            terminal.locator(".conversation-message.assistant .conversation-message-content").text_content()
            or ""
        ).strip()
        metadata_node = terminal.locator(
            ".conversation-message.assistant .conversation-message-meta"
        )
        metadata_node.filter(has_text="grok-4.6").wait_for(timeout=30_000)
        metadata = (metadata_node.text_content() or "").strip()
        require("grok-4.6" in metadata, "Sub-orchestrator did not visibly report Grok 4.6")
        return {
            "reused": True,
            "capsule_id": capsule_id,
            "request_id": terminal.get_attribute("data-request-id"),
            "assistant_sha256": hashlib.sha256(assistant.encode()).hexdigest(),
            "assistant_bytes": len(assistant.encode()),
            "assistant_metadata": metadata,
            "rapid_workspace_clicks": 0,
        }
    prompt.fill(f"Reply with exactly {marker} and no other text.")
    page.get_by_role("button", name="Send", exact=True).click()
    live = page.locator(".conversation-turn-live")
    live.wait_for(timeout=30_000)
    request_id = live.get_attribute("data-request-id")
    require(bool(request_id), "Sub-orchestrator live turn omitted request identity")
    churn = 0
    for tab_id in ("canvas", "process", "team", "context", "artifacts", "evidence", "manage", "conversation"):
        page.locator(f"#tab-chat-{tab_id}").click(timeout=10_000)
        churn += 1
    page.locator("#tab-chat-conversation").click(timeout=10_000)
    churn += 1
    terminal = page.locator(
        f'.conversation-turn:not(.conversation-turn-live)[data-request-id="{request_id}"]'
    )
    terminal.wait_for(timeout=300_000)
    assistant = (
        terminal.locator(".conversation-message.assistant .conversation-message-content").text_content()
        or ""
    ).strip()
    require(assistant == marker, "Sub-orchestrator Grok response differed from marker")
    metadata_node = terminal.locator(
        ".conversation-message.assistant .conversation-message-meta"
    )
    metadata_node.filter(has_text="grok-4.6").wait_for(timeout=30_000)
    metadata = (metadata_node.text_content() or "").strip()
    require("grok-4.6" in metadata, "Sub-orchestrator did not visibly report Grok 4.6")
    return {
        "capsule_id": capsule_id,
        "request_id": request_id,
        "assistant_sha256": hashlib.sha256(assistant.encode()).hexdigest(),
        "assistant_bytes": len(assistant.encode()),
        "assistant_metadata": metadata,
        "rapid_workspace_clicks": churn,
    }


def create_and_run_operation(
    page: Page,
    *,
    operation_id: str,
    run_id: str,
    worker_capsule_id: str,
    reviewer_capsule_id: str,
    suffix: str,
) -> tuple[dict[str, object], dict[str, object]]:
    navigate(page, "chat/process")
    page.get_by_label("Selected orchestrator", exact=True).select_option("rocko")
    create = panel(page, "Create a reviewed operation plan")
    create.get_by_label("Operation ID", exact=True).fill(operation_id)
    worker_id = f"worker-{suffix}"
    reviewer_id = f"reviewer-{suffix}"
    worker = create.locator("section.governance-control-panel").filter(
        has=page.get_by_role("heading", name="Worker 1", exact=True)
    )
    reviewer = create.locator("section.governance-control-panel").filter(
        has=page.get_by_role("heading", name="Reviewer 1", exact=True)
    )
    require(worker.count() == reviewer.count() == 1, "Operation editor lost its worker/reviewer rows")
    labeled_control(worker, "Workload ID", "input").fill(worker_id)
    labeled_control(worker, "Capsule", "select").select_option(worker_capsule_id)
    labeled_control(worker, "Routing phase", "select").select_option(
        "operation.repository-analysis.worker"
    )
    labeled_control(worker, "Maximum output tokens", "input").fill("128")
    labeled_control(worker, "Prompt", "textarea").fill(
        "Reply with exactly AR_GROK_WORKER_OK and no other text."
    )
    labeled_control(reviewer, "Workload ID", "input").fill(reviewer_id)
    labeled_control(reviewer, "Capsule", "select").select_option(reviewer_capsule_id)
    labeled_control(reviewer, "Routing phase", "select").select_option(
        "operation.repository-analysis.reviewer"
    )
    labeled_control(reviewer, "Maximum output tokens", "input").fill("256")
    labeled_control(reviewer, "Prompt", "textarea").fill(
        "Approve only when the dependency content is exactly AR_GROK_WORKER_OK. "
        "Return the exact strict verdict fields requested by the appended review contract."
    )
    labeled_control(reviewer, "Depends on workload IDs", "input").fill(worker_id)
    created = run_reviewed(page, create)
    require(created.get("execution_performed") is False, "Plan creation executed model work")

    page.get_by_role("heading", name="Run an existing operation", exact=True).wait_for(
        timeout=30_000
    )
    run = panel(page, "Run an existing operation")
    run.get_by_label("Operation ID", exact=True).fill(operation_id)
    run.get_by_label("Run ID", exact=True).fill(run_id)
    run.get_by_label("Maximum concurrent workers", exact=True).fill("2")
    executed = run_reviewed(page, run, timeout=600_000)
    require(executed.get("supervisor_status") == "completed", "Grok operation did not complete")
    require(executed.get("failed_workload_ids") == [], "Grok operation reported failed workloads")
    require(executed.get("indeterminate_workload_ids") == [], "Grok operation became indeterminate")
    require(
        set(executed.get("executed_workload_ids", [])) == {worker_id, reviewer_id},
        "Grok operation did not execute both exact roles",
    )
    outputs = executed.get("outputs")
    require(isinstance(outputs, dict), "Grok operation omitted output receipts")
    require(set(outputs) == {worker_id, reviewer_id}, "Grok output identities differ")
    return created, executed


def main() -> int:
    args = arguments()
    started_at_ns = time.time_ns()
    suffix = args.suffix or f"{started_at_ns % 10_000_000_000:010d}"
    require(suffix.isdigit() and len(suffix) <= 20, "Suffix must be bounded decimal text")
    identities = {
        "sub": f"ui-grok-sub-{suffix}",
        "worker": f"ui-grok-worker-{suffix}",
        "reviewer": f"ui-grok-reviewer-{suffix}",
        "operation": f"ui-grok-operation-{suffix}",
        "run": f"ui-grok-run-{suffix}",
    }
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
        children = {
            "sub": create_child(
                page,
                capsule_id=identities["sub"],
                name="Grok UI sub-orchestrator",
                kind="sub_orchestrator",
                objective="Qualify a retained delegated Grok conversation.",
            ),
            "worker": create_child(
                page,
                capsule_id=identities["worker"],
                name="Grok UI worker",
                kind="worker",
                objective="Perform one bounded Grok worker qualification.",
            ),
            "reviewer": create_child(
                page,
                capsule_id=identities["reviewer"],
                name="Grok UI reviewer",
                kind="reviewer",
                objective="Independently review one bounded Grok result.",
            ),
        }
        child_grant = grant_child_chat(
            page,
            capsule_id=identities["sub"],
            grant_id=f"ui-grok-chat-grant-{suffix}",
        )
        sub_chat = chat_with_sub(page, identities["sub"], "AR_GROK_SUB_OK")
        worker_id = f"worker-{suffix}"
        reviewer_id = f"reviewer-{suffix}"
        inspection = inspect_completed_operation(
            page,
            operation_id=identities["operation"],
            worker_id=worker_id,
            reviewer_id=reviewer_id,
            required=False,
        )
        if inspection is None:
            created, executed = create_and_run_operation(
                page,
                operation_id=identities["operation"],
                run_id=identities["run"],
                worker_capsule_id=identities["worker"],
                reviewer_capsule_id=identities["reviewer"],
                suffix=suffix,
            )
            inspection = inspect_completed_operation(
                page,
                operation_id=identities["operation"],
                worker_id=worker_id,
                reviewer_id=reviewer_id,
                required=True,
            )
        else:
            created = {"reused": True, "operation_id": identities["operation"]}
            executed = inspection
        page.screenshot(path=str(args.screenshot), full_page=False, animations="disabled")
        diagnostics.require_clean()
        evidence = {
            "schema_version": 1,
            "qualification": "native-grok-master-sub-worker-reviewer",
            "started_at_ns": started_at_ns,
            "completed_at_ns": time.time_ns(),
            "controlled_surface": "native-agent-rocko-webview2",
            "created_external_browser": False,
            "codex_used": False,
            "goal_created": False,
            "configured_routes": {
                "orchestrator": {"provider_id": "xai.grok-cli", "model": "grok-4.6"},
                "worker": {"provider_id": "xai.grok-cli", "model": "grok-4.6"},
                "reviewer": {"provider_id": "xai.grok-cli", "model": "grok-4.5"},
            },
            "identities": identities,
            "children": children,
            "child_chat_grant": child_grant,
            "sub_orchestrator_chat": sub_chat,
            "operation_plan": created,
            "operation_execution": executed,
            "operation_inspection": inspection,
            "diagnostics": diagnostics.as_dict(),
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
