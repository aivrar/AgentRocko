"""Apply one explicit reviewed routing-policy rebind in native Agent Rocko."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from qualify_full_ui import BrowserDiagnostics, require
from qualify_live_orchestrator_roles import navigate, panel, run_reviewed


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cdp-endpoint", default="http://127.0.0.1:9229")
    parser.add_argument("--capsule-id", default="rocko")
    parser.add_argument("--expected-previous-policy-sha256", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path, required=True)
    return parser.parse_args()


def main() -> int:
    args = arguments()
    require(
        len(args.expected_previous_policy_sha256) == 64
        and all(item in "0123456789abcdef" for item in args.expected_previous_policy_sha256),
        "Expected previous policy must be lowercase SHA-256",
    )
    started_at_ns = time.time_ns()
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.screenshot.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(args.cdp_endpoint)
        pages = [page for context in browser.contexts for page in context.pages]
        page = pages[0] if pages else None
        require(page is not None, "Agent Rocko WebView2 exposed no product page")
        diagnostics = BrowserDiagnostics(page)
        navigate(page, "chat/manage")
        page.get_by_label("Selected orchestrator", exact=True).select_option(
            args.capsule_id
        )
        root = panel(page, "Rebind this idle session to installed routing")
        root.get_by_label("Expected previous policy SHA-256", exact=True).fill(
            args.expected_previous_policy_sha256
        )
        root.get_by_label("Observed at (epoch ns)", exact=True).fill(
            str(time.time_ns())
        )
        result = run_reviewed(page, root)
        require(
            result.get("session_id") == f"capsule-{args.capsule_id}",
            "Rebind crossed capsule session",
        )
        require(
            result.get("status") in {"rebound", "already_current"},
            "Routing policy did not reach a current state",
        )
        require(
            result.get("policy_sha256") == result.get("previous_policy_sha256")
            or result.get("changed") is True,
            "Routing policy result has inconsistent prior/current identity",
        )
        page.screenshot(path=str(args.screenshot), full_page=False, animations="disabled")
        diagnostics.require_clean()
        evidence = {
            "schema_version": 1,
            "qualification": "explicit-reviewed-live-routing-policy-rebind",
            "started_at_ns": started_at_ns,
            "completed_at_ns": time.time_ns(),
            "capsule_id": args.capsule_id,
            "expected_previous_policy_sha256": args.expected_previous_policy_sha256,
            "result": result,
            "result_sha256": hashlib.sha256(
                json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest(),
            "diagnostics": diagnostics.as_dict(),
            "screenshot": str(args.screenshot.resolve()),
        }
        args.evidence.write_text(
            json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(json.dumps(evidence, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
