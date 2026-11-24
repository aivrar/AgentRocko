"""Qualify OpenRouter worker and independent reviewer paths in native AR.

This bounded replay uses the existing operation editor and executor in the
visible WebView2 product. It neither creates a goal nor launches a browser.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from qualify_full_ui import BrowserDiagnostics, require
from qualify_live_orchestrator_roles import (
    create_and_run_operation,
    create_child,
    inspect_completed_operation,
)


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cdp-endpoint", default="http://127.0.0.1:9229")
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path, required=True)
    parser.add_argument("--suffix")
    parser.add_argument("--identity-prefix", default="openrouter")
    parser.add_argument(
        "--qualification", default="native-openrouter-worker-independent-reviewer"
    )
    parser.add_argument("--worker-provider", default="openrouter.worker")
    parser.add_argument("--worker-model", default="google/gemini-2.5-flash-lite")
    parser.add_argument("--worker-context", type=int, default=1_048_576)
    parser.add_argument("--reviewer-provider", default="openrouter.reviewer")
    parser.add_argument("--reviewer-model", default="openai/gpt-4.1-mini")
    parser.add_argument("--reviewer-context", type=int, default=1_047_576)
    return parser.parse_args()


def main() -> int:
    args = arguments()
    started_at_ns = time.time_ns()
    suffix = args.suffix or f"{started_at_ns % 10_000_000_000:010d}"
    require(suffix.isdigit() and len(suffix) <= 20, "Suffix must be bounded decimal text")
    require(
        re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", args.identity_prefix) is not None,
        "Identity prefix must be bounded lowercase identifier text",
    )
    identities = {
        "worker": f"ui-{args.identity_prefix}-worker-{suffix}",
        "reviewer": f"ui-{args.identity_prefix}-reviewer-{suffix}",
        "operation": f"ui-{args.identity_prefix}-operation-{suffix}",
        "run": f"ui-{args.identity_prefix}-run-{suffix}",
    }
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.screenshot.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(args.cdp_endpoint)
        pages = [page for context in browser.contexts for page in context.pages]
        page = next(
            (item for item in pages if item.url.startswith("http://localhost:10190/")),
            pages[0] if pages else None,
        )
        require(page is not None, "Agent Rocko WebView2 exposed no product page")
        diagnostics = BrowserDiagnostics(page)
        children = {
            "worker": create_child(
                page,
                capsule_id=identities["worker"],
                name=f"{args.identity_prefix} UI worker",
                kind="worker",
                objective="Perform one bounded provider worker qualification.",
            ),
            "reviewer": create_child(
                page,
                capsule_id=identities["reviewer"],
                name=f"{args.identity_prefix} UI reviewer",
                kind="reviewer",
                objective="Independently review one bounded provider result.",
            ),
        }
        created, executed = create_and_run_operation(
            page,
            operation_id=identities["operation"],
            run_id=identities["run"],
            worker_capsule_id=identities["worker"],
            reviewer_capsule_id=identities["reviewer"],
            suffix=suffix,
        )
        worker_id = f"worker-{suffix}"
        reviewer_id = f"reviewer-{suffix}"
        inspection = inspect_completed_operation(
            page,
            operation_id=identities["operation"],
            worker_id=worker_id,
            reviewer_id=reviewer_id,
            required=True,
        )
        operation_card = page.locator("li.operation-card").filter(
            has_text=identities["operation"]
        )
        operation_card.filter(has_text="COMPLETED").wait_for(timeout=30_000)
        outputs = executed.get("outputs")
        require(isinstance(outputs, dict), "Provider execution omitted outputs")
        worker = outputs.get(worker_id)
        reviewer = outputs.get(reviewer_id)
        require(isinstance(worker, dict), "Provider worker receipt is absent")
        require(isinstance(reviewer, dict), "Provider reviewer receipt is absent")
        worker_artifact = worker.get("artifact")
        review = reviewer.get("review")
        require(isinstance(worker_artifact, dict), "Worker artifact receipt is absent")
        require(worker_artifact.get("size_bytes") == 17, "Worker marker size differs")
        require(isinstance(review, dict), "Independent review receipt is absent")
        require(review.get("verdict") == "approved", "Independent reviewer did not approve")
        page.screenshot(path=str(args.screenshot), full_page=False, animations="disabled")
        diagnostics.require_clean()
        result = {
            "supervisor_status": executed.get("supervisor_status"),
            "passes": executed.get("passes"),
            "executed_workload_ids": executed.get("executed_workload_ids"),
            "failed_workload_ids": executed.get("failed_workload_ids"),
            "indeterminate_workload_ids": executed.get("indeterminate_workload_ids"),
            "worker_artifact_sha256": worker_artifact.get("sha256"),
            "worker_artifact_bytes": worker_artifact.get("size_bytes"),
            "reviewer_verdict": review.get("verdict"),
            "reviewer_summary_sha256": review.get("summary_sha256"),
        }
        evidence = {
            "schema_version": 1,
            "qualification": args.qualification,
            "started_at_ns": started_at_ns,
            "completed_at_ns": time.time_ns(),
            "controlled_surface": "native-agent-rocko-webview2",
            "created_external_browser": False,
            "goal_created": False,
            "configured_routes": {
                "worker": {
                    "provider_id": args.worker_provider,
                    "model": args.worker_model,
                    "context_tokens": args.worker_context or None,
                },
                "reviewer": {
                    "provider_id": args.reviewer_provider,
                    "model": args.reviewer_model,
                    "context_tokens": args.reviewer_context or None,
                },
            },
            "identities": identities,
            "child_capsule_count": len(children),
            "plan_execution_performed": created.get("execution_performed"),
            "operation_result": result,
            "operation_inspection": inspection,
            "diagnostics": diagnostics.as_dict(),
            "screenshot": str(args.screenshot.resolve()),
            "secret_values_logged": False,
            "canonical_result_sha256": hashlib.sha256(
                json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest(),
        }
        args.evidence.write_text(
            json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(json.dumps(evidence, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
