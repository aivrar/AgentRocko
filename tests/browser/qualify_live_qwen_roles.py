"""Qualify Qwen as adopted worker/reviewer roles through the native AR UI.

The caller owns the already-running Agent Rocko desktop window and its loaded
Qwen route.  This script attaches to that WebView2, creates no browser, uses no
Codex transport, creates no goal, and releases both the adopted team and model
route after recording the durable operation evidence.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Page, sync_playwright

from qualify_full_ui import BrowserDiagnostics, require, wait_for_shell
from qualify_live_orchestrator_roles import (
    inspect_completed_operation,
    labeled_control,
    navigate,
    panel,
    run_reviewed,
)


ALLOWED_PRODUCT_HOSTS = frozenset({"127.0.0.1", "localhost"})
MODEL_FLEET_PATH = "/api/ui/v1/models/fleet"
ORCHESTRATOR_ACTION_PATH = "/api/ui/v1/orchestrators/actions"
TEAM_SPEC_REF = "general.quality-gated@1.0.0"
ROUTE_REF = "local.qwen3.8-27b-q4-k-m"
WORKER_MARKER = "AR_QWEN_ROLE_OK"


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cdp-endpoint", default="http://127.0.0.1:9229")
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path, required=True)
    parser.add_argument("--suffix")
    return parser.parse_args()


def action_response(page: Page, path: str, action: str, click) -> dict[str, object]:
    with page.expect_response(
        lambda response: (
            response.request.method == "POST"
            and urlparse(response.url).path == path
            and response.request.post_data_json.get("action") == action
        ),
        timeout=600_000,
    ) as response_info:
        click()
    response = response_info.value
    body = response.json()
    require(
        response.status == 200,
        f"{action} returned HTTP {response.status}: {json.dumps(body, sort_keys=True)[:2000]}",
    )
    require(body.get("ok") is True, f"{action} was rejected")
    result = body.get("result")
    require(isinstance(result, dict), f"{action} omitted its result")
    return result


def adopt_team(page: Page, suffix: str) -> dict[str, object]:
    navigate(page, "models/capacity")
    page.get_by_role("heading", name="Model Capacity", exact=True).wait_for(timeout=30_000)
    root = page.locator("[data-model-team-adoption]")
    root.wait_for(timeout=30_000)
    root.locator("[data-model-team-spec]").select_option(TEAM_SPEC_REF)
    root.locator("[data-model-team-name]").fill(f"Qwen role team {suffix}"[:64])
    role_cards = root.locator("[data-model-team-role]")
    require(role_cards.count() == 4, "General quality team did not expose four role groups")
    for index in range(role_cards.count()):
        card = role_cards.nth(index)
        route = card.locator("[data-model-team-role-route]")
        require(route.count() == 1, "Inference-team role lost its route selector")
        route.select_option(ROUTE_REF)

    plan = action_response(
        page,
        MODEL_FLEET_PATH,
        "team_plan",
        root.locator("[data-model-team-review]").click,
    )
    require(plan.get("status") == "review_ready", "Qwen inference-team plan is blocked")
    require(plan.get("apply_available") is True, "Qwen inference-team plan is not applicable")
    require(plan.get("summary", {}).get("seats") == 5, "Qwen team did not bind five seats")
    require(plan.get("summary", {}).get("new_route_groups") == 0, "Team plan invented a model route")
    root.locator("[data-model-team-apply-confirm]").check()
    adoption = action_response(
        page,
        MODEL_FLEET_PATH,
        "team_apply",
        root.locator("[data-model-team-apply]").click,
    )
    require(adoption.get("state") == "active", "Qwen inference team did not become active")
    require(adoption.get("adopted_routes_owned") is False, "Team adoption took ownership of Qwen")
    require(len(adoption.get("capsules", [])) == 5, "Qwen inference team lost a role capsule")
    require(
        {item.get("route_ref") for item in adoption["capsules"]} == {ROUTE_REF},
        "Qwen inference team crossed its reviewed route",
    )
    return {"plan": plan, "adoption": adoption}


def create_and_run_operation(
    page: Page,
    *,
    operation_id: str,
    run_id: str,
    worker_capsule_id: str,
    reviewer_capsule_id: str,
    suffix: str,
) -> tuple[dict[str, object], dict[str, object], str, str]:
    navigate(page, "chat/process")
    page.get_by_label("Selected orchestrator", exact=True).select_option("rocko")
    create = panel(page, "Create a reviewed operation plan")
    create.get_by_label("Operation ID", exact=True).fill(operation_id)
    worker_id = f"qwen-worker-{suffix}"
    reviewer_id = f"qwen-reviewer-{suffix}"
    worker = create.locator("section.governance-control-panel").filter(
        has=page.get_by_role("heading", name="Worker 1", exact=True)
    )
    reviewer = create.locator("section.governance-control-panel").filter(
        has=page.get_by_role("heading", name="Reviewer 1", exact=True)
    )
    require(worker.count() == reviewer.count() == 1, "Operation editor lost its role rows")
    labeled_control(worker, "Workload ID", "input").fill(worker_id)
    labeled_control(worker, "Capsule", "select").select_option(worker_capsule_id)
    labeled_control(worker, "Routing phase", "select").select_option(
        "operation.repository-analysis.worker"
    )
    labeled_control(worker, "Maximum output tokens", "input").fill("128")
    labeled_control(worker, "Prompt", "textarea").fill(
        f"Reply with exactly {WORKER_MARKER} and no other text."
    )
    labeled_control(reviewer, "Workload ID", "input").fill(reviewer_id)
    labeled_control(reviewer, "Capsule", "select").select_option(reviewer_capsule_id)
    labeled_control(reviewer, "Routing phase", "select").select_option(
        "operation.repository-analysis.reviewer"
    )
    labeled_control(reviewer, "Maximum output tokens", "input").fill("512")
    labeled_control(reviewer, "Prompt", "textarea").fill(
        f"Approve only when the dependency content is exactly {WORKER_MARKER}. "
        "Return the exact strict verdict fields requested by the appended review contract."
    )
    labeled_control(reviewer, "Depends on workload IDs", "input").fill(worker_id)
    created = run_reviewed(page, create)
    require(created.get("execution_performed") is False, "Plan creation executed model work")

    run = panel(page, "Run an existing operation")
    run.get_by_label("Operation ID", exact=True).fill(operation_id)
    run.get_by_label("Run ID", exact=True).fill(run_id)
    run.get_by_label("Maximum concurrent workers", exact=True).fill("2")
    executed = run_reviewed(page, run, timeout=600_000)
    require(executed.get("supervisor_status") == "completed", "Qwen role operation failed")
    require(executed.get("failed_workload_ids") == [], "Qwen role operation reported failed work")
    require(executed.get("indeterminate_workload_ids") == [], "Qwen role operation became indeterminate")
    require(
        set(executed.get("executed_workload_ids", [])) == {worker_id, reviewer_id},
        "Qwen role operation did not execute both roles",
    )
    return created, executed, worker_id, reviewer_id


def release_team(page: Page, adoption_id: str) -> dict[str, object]:
    navigate(page, "models/capacity")
    status = page.locator("[data-model-team-status]")
    status.wait_for(timeout=30_000)
    require(adoption_id in status.inner_text(), "Capacity workspace lost its exact team adoption")
    status.locator("[data-model-team-release-confirm]").check()
    released = action_response(
        page,
        MODEL_FLEET_PATH,
        "team_release",
        status.locator("[data-model-team-release]").click,
    )
    require(released.get("state") == "released", "Qwen inference team was not released")
    require(released.get("logical_team", {}).get("present") is False, "Released logical team remains present")
    return released


def release_route(page: Page) -> dict[str, object]:
    navigate(page, "models/loaded")
    page.get_by_role("heading", name="Loaded Models", exact=True).wait_for(timeout=30_000)
    row = page.get_by_role("option").filter(has_text=ROUTE_REF)
    row.first.wait_for(timeout=30_000)
    require(row.count() == 1, "Loaded inventory lost the exact Qwen route")
    row.click()
    page.get_by_role("button", name="Review release readiness", exact=True).click()
    page.get_by_label("Release this exact owned route", exact=False).wait_for(timeout=30_000)
    page.get_by_label("Release this exact owned route", exact=False).check()
    released = action_response(
        page,
        MODEL_FLEET_PATH,
        "route_release",
        page.get_by_role("button", name="Release route", exact=True).click,
    )
    require(released.get("route", {}).get("state") == "stopped", "Qwen route did not stop")
    require(released.get("route", {}).get("contained_process_count") == 0, "Qwen worker survived release")
    return released


def main() -> int:
    args = arguments()
    started_at_ns = time.time_ns()
    suffix = args.suffix or str(started_at_ns)[-10:]
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.screenshot.parent.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(args.cdp_endpoint)
        pages = [page for context in browser.contexts for page in context.pages]
        page = next((item for item in pages if "10190" in item.url), None)
        require(page is not None, "Agent Rocko WebView2 exposed no product page")
        product_url = urlparse(page.url)
        require(
            product_url.scheme == "http"
            and product_url.hostname in ALLOWED_PRODUCT_HOSTS
            and product_url.port == 10190,
            f"Unexpected native product origin: {page.url}",
        )
        diagnostics = BrowserDiagnostics(page)
        wait_for_shell(page)

        team = adopt_team(page, suffix)
        capsules = team["adoption"]["capsules"]
        worker_capsule = next(item for item in capsules if item["role_id"] == "workers" and item["seat"] == 0)
        reviewer_capsule = next(item for item in capsules if item["role_id"] == "reviewer" and item["seat"] == 0)
        operation_id = f"ui-qwen-operation-{suffix}"
        run_id = f"ui-qwen-run-{suffix}"
        created, executed, worker_id, reviewer_id = create_and_run_operation(
            page,
            operation_id=operation_id,
            run_id=run_id,
            worker_capsule_id=worker_capsule["capsule_id"],
            reviewer_capsule_id=reviewer_capsule["capsule_id"],
            suffix=suffix,
        )
        durable = inspect_completed_operation(
            page,
            operation_id=operation_id,
            worker_id=worker_id,
            reviewer_id=reviewer_id,
            required=True,
        )
        page.locator("section.operation-detail-panel").scroll_into_view_if_needed()
        page.screenshot(path=str(args.screenshot), full_page=False, animations="disabled")
        diagnostics.wait_for_quiescence(page)
        diagnostics.require_clean()

        released_team = release_team(page, team["adoption"]["adoption_id"])
        released_route = release_route(page)
        diagnostics.wait_for_quiescence(page)
        diagnostics.require_clean()

        evidence = {
            "schema_version": 1,
            "qualification": "native-qwen-adopted-worker-reviewer-roles",
            "started_at_ns": started_at_ns,
            "completed_at_ns": time.time_ns(),
            "controlled_surface": "native-agent-rocko-webview2",
            "created_external_browser": False,
            "codex_used": False,
            "goal_created": False,
            "route_ref": ROUTE_REF,
            "team_plan": team["plan"],
            "team_adoption": team["adoption"],
            "worker_capsule_id": worker_capsule["capsule_id"],
            "reviewer_capsule_id": reviewer_capsule["capsule_id"],
            "operation_plan": created,
            "operation_execution": executed,
            "durable_operation": durable,
            "team_release": released_team,
            "route_release": released_route,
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
