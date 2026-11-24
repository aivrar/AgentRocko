from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import re
import socket
import sys
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode, urlparse

from playwright.sync_api import sync_playwright


BASE_URL = "http://127.0.0.1:10190/"
EVIDENCE = Path(sys.argv[1])
SCREENSHOT = Path(sys.argv[2])
SCRIPT_PATH = Path(__file__).resolve()
SOURCE_ROOT = SCRIPT_PATH.parents[2]
QUALIFIED_SOURCE_FILES = (
    "src/agent_rocko/ui/index.html",
    "src/agent_rocko/ui/app.js",
    "src/agent_rocko/ui/app.css",
    "src/agent_rocko/ui/application-client.js",
    "src/agent_rocko/ui/poll-scheduler.js",
    "src/agent_rocko/ui/product-state-client.js",
    "src/agent_rocko/ui/settings-client.js",
    "src/agent_rocko/ui/orchestrator-client.js",
    "src/agent_rocko/ui/canvas-client.js",
    "src/agent_rocko/ui/workspace-registry.js",
    "src/agent_rocko/served_ui.py",
)
LEGACY_KEYS = (
    "agent-rocko.show-welcome",
    "agent-rocko.theme",
    "agent-rocko.density",
    "agent-rocko.motion",
)
EXPECTED_CANCEL_PATHS = (
    "/api/ui/v1/product/state",
    "/api/ui/v1/orchestrators",
    "/api/ui/v1/canvases",
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_json(value: object) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def source_hashes() -> dict[str, str]:
    return {
        relative: sha256_file(SOURCE_ROOT / relative)
        for relative in QUALIFIED_SOURCE_FILES
    }


def browser_session_csrf(page) -> str:
    token = page.evaluate(
        """async () => {
          const response = await fetch('/api/ui/session', {
            cache: 'no-store',
            credentials: 'same-origin',
            headers: {
              Accept: 'application/json',
              'X-Agent-Rocko-UI-Request': '1',
              'X-Agent-Rocko-Request-Id': crypto.randomUUID(),
              'X-Agent-Rocko-Timeout-Ms': '5000',
            },
          });
          const body = await response.json();
          if (!response.ok || typeof body.csrf_token !== 'string') {
            throw new Error(`First-party UI session resume failed: ${response.status}`);
          }
          return body.csrf_token;
        }"""
    )
    require(
        isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9_-]{43}", token) is not None,
        "First-party UI session returned an invalid CSRF token",
    )
    return token


def browser_result(page, path: str, csrf_token: str) -> dict[str, object]:
    value = page.evaluate(
        """async ({path, csrfToken}) => {
          const response = await fetch(path, {
            cache: 'no-store',
            credentials: 'same-origin',
            headers: {
              Accept: 'application/json',
              'X-Agent-Rocko-UI-Request': '1',
              'X-Agent-Rocko-Request-Id': crypto.randomUUID(),
              'X-Agent-Rocko-CSRF': csrfToken,
              'X-Agent-Rocko-Timeout-Ms': '10000',
            },
          });
          const body = await response.json();
          if (!response.ok || body.ok !== true || !body.result) {
            const code = body?.error?.code || 'unknown';
            throw new Error(`First-party API read failed: ${response.status} ${code}`);
          }
          return body.result;
        }""",
        {"path": path, "csrfToken": csrf_token},
    )
    require(isinstance(value, dict), "First-party API result was not an object")
    return value


def full_canvas_identity(
    page, capsule_id: str, session_id: str, csrf_token: str
) -> dict[str, object]:
    query = urlencode(
        {
            "action": "directory",
            "owner_capsule_id": capsule_id,
            "session_id": session_id,
            "limit": 100,
            "include_deleted": "false",
        }
    )
    directory = browser_result(page, f"/api/ui/v1/canvases?{query}", csrf_token)
    matches = [
        item
        for item in directory.get("summaries", [])
        if item.get("owner_capsule_id") == capsule_id
        and item.get("session_id") == session_id
        and item.get("operation_id") is None
        and item.get("project_id") is None
        and item.get("lifecycle") == "active"
    ]
    require(len(matches) == 1, f"Expected one exact active Canvas for {capsule_id}")
    summary = matches[0]
    snapshot_query = urlencode({"action": "snapshot", "canvas_id": summary["canvas_id"]})
    snapshot = browser_result(
        page, f"/api/ui/v1/canvases?{snapshot_query}", csrf_token
    )
    return {
        "canvas_id": snapshot["canvas_id"],
        "owner_capsule_id": snapshot["owner_capsule_id"],
        "session_id": snapshot["session_id"],
        "operation_id": snapshot["operation_id"],
        "project_id": snapshot["project_id"],
        "lifecycle": snapshot["lifecycle"],
        "revision": snapshot["revision"],
        "change_token": snapshot["change_token"],
        "generation": snapshot["generation"],
        "created_at_ns": snapshot["created_at_ns"],
        "updated_at_ns": snapshot["updated_at_ns"],
        "node_count": len(snapshot["nodes"]),
        "edge_count": len(snapshot["edges"]),
        "group_count": len(snapshot["groups"]),
    }


def wait_for_listener_close(timeout_seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", 10190), timeout=0.2):
                pass
        except OSError:
            return True
        time.sleep(0.05)
    return False


def canvas_identity(page) -> dict[str, str]:
    rows = page.locator(".canvas-details .state-list > div")
    values = rows.evaluate_all(
        "rows => Object.fromEntries(rows.map(row => ["
        "row.querySelector('dt').textContent.trim(), "
        "row.querySelector('dd').textContent.trim()]))"
    )
    require("Capsule" in values and "Session" in values, "Canvas identity is incomplete")
    return values


def wait_for_canvas(page, capsule_id: str) -> dict[str, str]:
    page.wait_for_function(
        "capsule => Array.from(document.querySelectorAll(" 
        "'.canvas-details .state-list > div')).some(row => "
        "row.querySelector('dt')?.textContent.trim() === 'Capsule' && "
        "row.querySelector('dd')?.textContent.trim() === capsule)",
        arg=capsule_id,
        timeout=10_000,
    )
    return canvas_identity(page)


def main() -> None:
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    SCREENSHOT.parent.mkdir(parents=True, exist_ok=True)
    attempt_id = f"{os.getpid()}-{time.time_ns()}"
    evidence_attempt = EVIDENCE.with_name(f"{EVIDENCE.name}.attempt-{attempt_id}")
    screenshot_attempt = SCREENSHOT.with_name(
        f"{SCREENSHOT.name}.attempt-{attempt_id}.png"
    )
    script_sha256_at_start = sha256_file(SCRIPT_PATH)
    source_hashes_at_start = source_hashes()
    result: dict[str, object] = {
        "schema_version": 1,
        "qualification": "browser-state-and-keyed-workspaces-phase-1",
        "base_url": BASE_URL,
        "started_at_ns": time.time_ns(),
        "qualification_script": {
            "path": str(SCRIPT_PATH),
            "sha256": script_sha256_at_start,
        },
        "source_identity": {
            "root": str(SOURCE_ROOT),
            "files": source_hashes_at_start,
        },
        "server_contract": {
            "command": "python -m agent_rocko.cli serve --checkpoint <isolated> --host 127.0.0.1 --port 10190",
            "public_port": 10190,
            "global_resource_broker": False,
            "embedded_engines": False,
            "model_harness": False,
        },
    }
    console_errors: list[str] = []
    page_errors: list[str] = []
    failed_requests: list[str] = []
    expected_request_cancellations: list[str] = []
    bad_responses: list[dict[str, object]] = []
    request_counts: Counter[str] = Counter()
    active_product_requests: set[object] = set()
    maximum_product_concurrency = 0
    successful_product_responses = 0

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            args=["--enable-precise-memory-info"],
        )
        result["browser_runtime"] = {
            "python": sys.version,
            "playwright": importlib.metadata.version("playwright"),
            "browser": "chromium",
            "browser_version": browser.version,
            "viewport": {"width": 1440, "height": 1000},
            "headless": True,
        }
        context = browser.new_context(viewport={"width": 1440, "height": 1000})
        context.add_init_script(
            """
            if (location.origin === 'http://127.0.0.1:10190' &&
                sessionStorage.getItem('ar-qualification-seeded') !== 'yes') {
              localStorage.setItem('agent-rocko.show-welcome', 'hidden');
              localStorage.setItem('agent-rocko.theme', 'contrast');
              localStorage.setItem('agent-rocko.density', 'compact');
              localStorage.setItem('agent-rocko.motion', 'reduced');
              sessionStorage.setItem('ar-qualification-seeded', 'yes');
            }
            """
        )
        page = context.new_page()

        def request_started(request) -> None:
            nonlocal maximum_product_concurrency
            path = urlparse(request.url).path
            if path.startswith("/api/"):
                request_counts[path] += 1
            if path.startswith("/api/ui/v1/product/state"):
                active_product_requests.add(request)
                maximum_product_concurrency = max(
                    maximum_product_concurrency, len(active_product_requests)
                )

        def request_finished(request) -> None:
            active_product_requests.discard(request)

        def request_failed(request) -> None:
            request_finished(request)
            failure = request.failure or "unknown failure"
            path = urlparse(request.url).path
            detail = f"{request.method} {request.url}: {failure}"
            if (
                request.method == "GET"
                and failure == "net::ERR_ABORTED"
                and path.startswith(EXPECTED_CANCEL_PATHS)
            ):
                expected_request_cancellations.append(detail)
            else:
                failed_requests.append(detail)

        def response_received(response) -> None:
            nonlocal successful_product_responses
            path = urlparse(response.url).path
            if path.startswith("/api/ui/v1/product/state") and response.status == 200:
                successful_product_responses += 1
            if response.status >= 400:
                bad_responses.append({"status": response.status, "url": response.url})

        page.on("request", request_started)
        page.on("requestfinished", request_finished)
        page.on("requestfailed", request_failed)
        page.on("console", lambda message: (
            console_errors.append(message.text) if message.type == "error" else None
        ))
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.on("response", response_received)

        page.goto(BASE_URL, wait_until="domcontentloaded", timeout=15_000)
        page.wait_for_function(
            """() => {
              const root = document.documentElement.dataset;
              return root.theme === 'contrast' &&
                root.density === 'compact' && root.motion === 'reduced';
            }""",
            timeout=10_000,
        )
        page.get_by_text("Ready", exact=True).first.wait_for(timeout=10_000)
        csrf_token = browser_session_csrf(page)
        page.wait_for_function(
            "keys => keys.every(key => localStorage.getItem(key) === null)",
            arg=list(LEGACY_KEYS),
            timeout=10_000,
        )
        migrated_storage = page.evaluate(
            "keys => Object.fromEntries(keys.map(key => [key, localStorage.getItem(key)]))",
            list(LEGACY_KEYS),
        )
        require(all(value is None for value in migrated_storage.values()),
                "Legacy preference keys were not removed after verified migration")
        require(page.get_by_label("Open Welcome", exact=True).count() == 0,
                "Welcome remained in navigation after hidden migration")

        page.get_by_role("button", name="Open Settings").click()
        page.get_by_role("tab", name="Appearance", exact=True).click()
        mono = page.get_by_role("button", name=re.compile(r"^Rocko Mono"))
        mono.wait_for(state="visible", timeout=5_000)
        require(mono.is_enabled(), "Appearance remained disabled after Settings connected")
        mono.click()
        page.wait_for_function(
            "() => document.documentElement.dataset.theme === 'mono'", timeout=5_000
        )
        page.get_by_role("tab", name="General", exact=True).click()
        show_welcome = page.get_by_role("button", name="Show Welcome", exact=True)
        show_welcome.wait_for(state="visible", timeout=5_000)
        show_welcome.click()
        page.get_by_label("Open Welcome", exact=True).wait_for(timeout=5_000)

        page.get_by_role("button", name="Open Chat").click()
        page.get_by_role("tab", name="Canvas", exact=True).click()
        selector = page.get_by_label("Selected orchestrator", exact=True)
        page.wait_for_function(
            "document.querySelector('select.orchestrator-select')?.options.length >= 2",
            timeout=10_000,
        )
        selector.select_option("rocko")
        master = wait_for_canvas(page, "rocko")
        master_full = full_canvas_identity(
            page, "rocko", master["Session"], csrf_token
        )
        require(master["Change token"] == master_full["change_token"][:12],
                "Rendered master token did not match its full Canvas token")
        canvas_requests_before_same_tab = sum(
            count for path, count in request_counts.items() if "/canvases" in path
        )
        page.get_by_role("tab", name="Canvas", exact=True).click()
        page.wait_for_timeout(500)
        canvas_requests_after_same_tab = sum(
            count for path, count in request_counts.items() if "/canvases" in path
        )
        require(canvas_requests_after_same_tab == canvas_requests_before_same_tab,
                "Clicking the active Canvas tab restarted its workspace")

        selector.select_option("browser-child")
        child = wait_for_canvas(page, "browser-child")
        child_full = full_canvas_identity(
            page, "browser-child", child["Session"], csrf_token
        )
        require(child["Change token"] == child_full["change_token"][:12],
                "Rendered child token did not match its full Canvas token")
        require(master["Session"] != child["Session"],
                "Master and child reused one orchestrator session")
        require(master["Change token"] != child["Change token"],
                "Master and child reused one Canvas")

        selector = page.get_by_label("Selected orchestrator", exact=True)
        selector.select_option("rocko")
        master_again = wait_for_canvas(page, "rocko")
        require(master_again["Session"] == master["Session"],
                "Master session changed during workspace switching")
        require(master_again["Change token"] == master["Change token"],
                "Master Canvas changed during workspace switching")

        refresh = page.get_by_role("button", name="Check for changes", exact=True)
        refresh.focus()
        page.wait_for_timeout(11_000)
        focused_after_refresh = page.evaluate(
            "document.activeElement?.textContent?.trim() || ''"
        )
        require(focused_after_refresh == "Check for changes",
                "Unchanged live refresh replaced the focused Canvas control")

        heap_before = page.evaluate(
            "performance.memory ? performance.memory.usedJSHeapSize : null"
        )
        for _ in range(6):
            page.get_by_role("button", name="Open Home").click()
            page.get_by_role("button", name="Open Chat").click()
            page.get_by_role("tab", name="Canvas", exact=True).click()
            wait_for_canvas(page, "rocko")
        heap_after = page.evaluate(
            "performance.memory ? performance.memory.usedJSHeapSize : null"
        )
        if heap_before is not None and heap_after is not None:
            require(heap_after - heap_before < 32 * 1024 * 1024,
                    "Route churn grew the browser heap by 32 MiB or more")

        product_before_suspend = sum(
            count for path, count in request_counts.items()
            if path.startswith("/api/ui/v1/product/state")
        )
        page.evaluate(
            """() => {
              Object.defineProperty(document, 'hidden', {configurable: true, value: true});
              document.dispatchEvent(new Event('visibilitychange'));
            }"""
        )
        page.wait_for_timeout(1_000)
        page.evaluate(
            """() => {
              Object.defineProperty(document, 'hidden', {configurable: true, value: false});
              document.dispatchEvent(new Event('visibilitychange'));
            }"""
        )
        page.wait_for_timeout(2_000)
        product_after_resume = sum(
            count for path, count in request_counts.items()
            if path.startswith("/api/ui/v1/product/state")
        )
        require(product_after_resume > product_before_suspend,
                "Visible resume did not restart bounded Product State collection")
        require(maximum_product_concurrency <= 1,
                "Product State requests overlapped")

        page.screenshot(path=str(screenshot_attempt), full_page=True)
        pre_shutdown_errors = {
            "console": list(console_errors),
            "page": list(page_errors),
            "requests": list(failed_requests),
            "responses": list(bad_responses),
        }
        require(not console_errors, f"Browser console errors: {console_errors}")
        require(not page_errors, f"Browser page errors: {page_errors}")
        require(not failed_requests, f"Browser request failures: {failed_requests}")
        require(not bad_responses, f"HTTP failures: {bad_responses}")
        product_stream_cancellations = sum(
            "/api/ui/v1/product/state" in detail
            for detail in expected_request_cancellations
        )
        require(
            product_stream_cancellations <= successful_product_responses,
            "A bounded Product State stream cancellation lacked a successful response",
        )
        require(
            len(expected_request_cancellations) <= 64,
            "First-party lifecycle cancellation volume exceeded its browser bound",
        )

        result.update({
            "status": "passed",
            "legacy_storage_after_migration": migrated_storage,
            "durable_preferences": {
                "theme": "mono",
                "show_welcome": True,
            },
            "master_canvas": master,
            "child_canvas": child,
            "master_canvas_full": master_full,
            "child_canvas_full": child_full,
            "same_tab_canvas_requests_added": (
                canvas_requests_after_same_tab - canvas_requests_before_same_tab
            ),
            "maximum_product_state_concurrency": maximum_product_concurrency,
            "product_state_requests_added_on_resume": (
                product_after_resume - product_before_suspend
            ),
            "heap_used_before_route_churn": heap_before,
            "heap_used_after_route_churn": heap_after,
            "request_counts": dict(sorted(request_counts.items())),
            "pre_shutdown_errors": pre_shutdown_errors,
            "expected_finite_stream_cancellations": expected_request_cancellations,
            "successful_product_state_responses": successful_product_responses,
            "screenshot": str(SCREENSHOT),
            "screenshot_sha256": sha256_file(screenshot_attempt),
        })

        page.get_by_role("button", name="Shut down Agent Rocko").click()
        with page.expect_response(
            lambda response: urlparse(response.url).path
            == "/api/ui/v1/system/shutdown",
            timeout=20_000,
        ) as shutdown_response:
            page.get_by_role("button", name="Stop everything", exact=True).click()
        shutdown_body = shutdown_response.value.json()
        shutdown_receipt = shutdown_body.get("result", {})
        require(shutdown_body.get("ok") is True, "Whole-product Stop was rejected")
        require(shutdown_receipt.get("clean") is True, "Shutdown receipt was not clean")
        require(shutdown_receipt.get("survivors") == [], "Shutdown retained survivors")
        require(
            shutdown_receipt.get("cgroup_survivor_pids") == [],
            "Shutdown retained cgroup survivors",
        )
        require(
            shutdown_receipt.get("completed_at_ns", 0) >= result["started_at_ns"],
            "Shutdown receipt predates the phase-one browser run",
        )
        result["shutdown_receipt"] = {
            "schema_version": shutdown_receipt.get("schema_version"),
            "shutdown_id": shutdown_receipt.get("shutdown_id"),
            "distro_instance_id": shutdown_receipt.get("distro_instance_id"),
            "canonical_sha256": sha256_json(shutdown_receipt),
            "participant_count": len(shutdown_receipt.get("participant_results", [])),
            "process_result_count": len(shutdown_receipt.get("process_results", [])),
            "survivors": shutdown_receipt.get("survivors"),
            "cgroup_survivor_pids": shutdown_receipt.get("cgroup_survivor_pids"),
            "survivor_count": len(shutdown_receipt.get("survivors", [])),
            "cgroup_survivor_count": len(
                shutdown_receipt.get("cgroup_survivor_pids", [])
            ),
            "clean": shutdown_receipt.get("clean"),
            "started_at_ns": shutdown_receipt.get("started_at_ns"),
            "completed_at_ns": shutdown_receipt.get("completed_at_ns"),
        }
        page.get_by_text(re.compile(r"^Stopped\.|^Agent Rocko stopped\.")).wait_for(
            timeout=20_000
        )
        context.close()
        browser.close()

    result["listener_closed_after_stop"] = wait_for_listener_close()
    require(result["listener_closed_after_stop"], "Port 10190 remained open after Stop")
    script_sha256_at_completion = sha256_file(SCRIPT_PATH)
    source_hashes_at_completion = source_hashes()
    require(
        script_sha256_at_completion == script_sha256_at_start,
        "Qualification script changed during the browser run",
    )
    require(
        source_hashes_at_completion == source_hashes_at_start,
        "Qualified source changed during the browser run",
    )
    result["qualification_script"]["sha256_at_completion"] = (
        script_sha256_at_completion
    )
    result["qualification_script"]["unchanged_during_qualification"] = True
    result["source_identity"]["files_at_completion"] = source_hashes_at_completion
    result["source_identity"]["unchanged_during_qualification"] = True
    result["completed_at_ns"] = time.time_ns()
    evidence_attempt.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    screenshot_attempt.replace(SCREENSHOT)
    evidence_attempt.replace(EVIDENCE)
    print(json.dumps({
        "status": result["status"],
        "master_session": result["master_canvas"]["Session"],
        "child_session": result["child_canvas"]["Session"],
        "maximum_product_state_concurrency": maximum_product_concurrency,
        "evidence": str(EVIDENCE),
    }, sort_keys=True))


if __name__ == "__main__":
    main()
