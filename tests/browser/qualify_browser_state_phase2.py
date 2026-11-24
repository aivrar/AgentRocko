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
PHASE_ONE = Path(sys.argv[1])
EVIDENCE = Path(sys.argv[2])
SCREENSHOT = Path(sys.argv[3])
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
DURABLE_CANVAS_FIELDS = (
    "canvas_id",
    "owner_capsule_id",
    "session_id",
    "operation_id",
    "project_id",
    "lifecycle",
    "revision",
    "change_token",
    "created_at_ns",
    "updated_at_ns",
    "node_count",
    "edge_count",
    "group_count",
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
    directory_query = urlencode(
        {
            "action": "directory",
            "owner_capsule_id": capsule_id,
            "session_id": session_id,
            "limit": 100,
            "include_deleted": "false",
        }
    )
    directory = browser_result(
        page, f"/api/ui/v1/canvases?{directory_query}", csrf_token
    )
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
    snapshot_query = urlencode(
        {"action": "snapshot", "canvas_id": matches[0]["canvas_id"]}
    )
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
    return rows.evaluate_all(
        "rows => Object.fromEntries(rows.map(row => ["
        "row.querySelector('dt').textContent.trim(), "
        "row.querySelector('dd').textContent.trim()]))"
    )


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
    phase_one = json.loads(PHASE_ONE.read_text(encoding="utf-8"))
    require(phase_one.get("status") == "passed", "Phase-one evidence did not pass")
    require(
        phase_one.get("listener_closed_after_stop") is True,
        "Phase one did not prove listener closure",
    )
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    SCREENSHOT.parent.mkdir(parents=True, exist_ok=True)
    attempt_id = f"{os.getpid()}-{time.time_ns()}"
    evidence_attempt = EVIDENCE.with_name(f"{EVIDENCE.name}.attempt-{attempt_id}")
    screenshot_attempt = SCREENSHOT.with_name(
        f"{SCREENSHOT.name}.attempt-{attempt_id}.png"
    )
    script_sha256_at_start = sha256_file(SCRIPT_PATH)
    source_hashes_at_start = source_hashes()
    require(
        phase_one.get("source_identity", {}).get("files") == source_hashes_at_start,
        "Phase two is not running against the exact phase-one source",
    )
    result: dict[str, object] = {
        "schema_version": 1,
        "qualification": "browser-state-and-keyed-workspaces-phase-2",
        "base_url": BASE_URL,
        "phase_one_evidence": str(PHASE_ONE),
        "phase_one_sha256": sha256_file(PHASE_ONE),
        "started_at_ns": time.time_ns(),
        "qualification_script": {
            "path": str(SCRIPT_PATH),
            "sha256": script_sha256_at_start,
        },
        "source_identity": {
            "root": str(SOURCE_ROOT),
            "files": source_hashes_at_start,
        },
    }
    console_errors: list[str] = []
    page_errors: list[str] = []
    failed_requests: list[str] = []
    expected_cancellations: list[str] = []
    bad_responses: list[dict[str, object]] = []
    request_counts: Counter[str] = Counter()
    active_product_requests: set[object] = set()
    maximum_product_concurrency = 0

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        result["browser_runtime"] = {
            "python": sys.version,
            "playwright": importlib.metadata.version("playwright"),
            "browser": "chromium",
            "browser_version": browser.version,
            "desktop_viewport": {"width": 1280, "height": 900},
            "mobile_viewport": {"width": 390, "height": 844},
            "headless": True,
        }
        context = browser.new_context(viewport={"width": 1280, "height": 900})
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
            path = urlparse(request.url).path
            failure = request.failure or "unknown failure"
            detail = f"{request.method} {request.url}: {failure}"
            if (
                request.method == "GET"
                and failure == "net::ERR_ABORTED"
                and path.startswith(EXPECTED_CANCEL_PATHS)
            ):
                expected_cancellations.append(detail)
            else:
                failed_requests.append(detail)

        page.on("request", request_started)
        page.on("requestfinished", request_finished)
        page.on("requestfailed", request_failed)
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

        page.goto(BASE_URL, wait_until="domcontentloaded", timeout=15_000)
        page.get_by_text("Ready", exact=True).first.wait_for(timeout=10_000)
        csrf_token = browser_session_csrf(page)
        page.wait_for_function(
            "() => document.documentElement.dataset.theme === 'mono'", timeout=10_000
        )
        require(
            page.get_by_label("Open Welcome", exact=True).count() == 1,
            "Durable Welcome visibility did not survive restart",
        )
        storage = page.evaluate(
            "keys => Object.fromEntries(keys.map(key => [key, localStorage.getItem(key)]))",
            list(LEGACY_KEYS),
        )
        require(
            all(value is None for value in storage.values()),
            "Legacy preference storage reappeared after restart",
        )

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
        selector.select_option("browser-child")
        child = wait_for_canvas(page, "browser-child")
        child_full = full_canvas_identity(
            page, "browser-child", child["Session"], csrf_token
        )
        require(master == phase_one["master_canvas"], "Master Canvas changed after restart")
        require(child == phase_one["child_canvas"], "Child Canvas changed after restart")
        for label, current, previous in (
            ("Master", master_full, phase_one["master_canvas_full"]),
            ("Child", child_full, phase_one["child_canvas_full"]),
        ):
            require(
                all(current[field] == previous[field] for field in DURABLE_CANVAS_FIELDS),
                f"{label} full durable Canvas identity changed after restart",
            )

        page.get_by_role("button", name="Open Settings").click()
        page.get_by_role("tab", name="Appearance", exact=True).click()
        mono = page.get_by_role("button", name=re.compile(r"^Rocko Mono"))
        mono.wait_for(state="visible", timeout=5_000)
        mono.focus()
        mono.click()
        page.wait_for_function(
            "() => document.activeElement?.dataset.focusKey === 'settings.theme.mono' "
            "&& !document.activeElement.disabled",
            timeout=10_000,
        )
        settings_focus_restored = True
        page.get_by_role("button", name="Open Chat").click()
        page.get_by_role("tab", name="Canvas", exact=True).click()
        wait_for_canvas(page, "browser-child")

        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(300)
        sidebar = page.locator("#primary-sidebar")
        toggle = page.locator("#nav-toggle")
        require(await_property(sidebar, "inert") is True, "Closed mobile drawer was not inert")
        require(sidebar.get_attribute("aria-hidden") == "true", "Closed drawer was not hidden")
        require(toggle.get_attribute("aria-expanded") == "false", "Closed drawer was expanded")
        service_text = page.locator("#service-state-label")
        require((service_text.text_content() or "").strip() != "", "Mobile status text was empty")
        require(
            service_text.evaluate("element => getComputedStyle(element).display") != "none",
            "Mobile status text left the accessibility tree",
        )
        shell_height = page.locator(".app-shell").evaluate(
            "element => element.getBoundingClientRect().height"
        )
        viewport_height = page.evaluate("window.innerHeight")
        require(abs(shell_height - viewport_height) <= 1, "Shell did not use the dynamic viewport")

        toggle.click()
        page.wait_for_function(
            "() => document.body.classList.contains('nav-open') && "
            "document.activeElement?.classList.contains('nav-item')",
            timeout=5_000,
        )
        require(await_property(sidebar, "inert") is False, "Open mobile drawer remained inert")
        require(sidebar.get_attribute("aria-hidden") is None, "Open drawer remained hidden")
        first_focused_workspace = page.evaluate("document.activeElement?.dataset.workspaceId")
        page.screenshot(path=str(screenshot_attempt), full_page=False)

        nav_items = sidebar.locator(".nav-item")
        last_item = nav_items.nth(nav_items.count() - 1)
        last_workspace = last_item.get_attribute("data-workspace-id")
        last_item.focus()
        page.keyboard.press("Tab")
        require(page.evaluate("document.activeElement?.id") == "nav-toggle", "Tab escaped drawer")
        page.keyboard.press("Shift+Tab")
        require(
            page.evaluate("document.activeElement?.dataset.workspaceId") == last_workspace,
            "Reverse Tab did not wrap to the final drawer control",
        )
        page.keyboard.press("Escape")
        require(toggle.get_attribute("aria-expanded") == "false", "Escape did not close drawer")
        require(await_property(sidebar, "inert") is True, "Closed drawer did not regain inert")
        require(page.evaluate("document.activeElement?.id") == "nav-toggle", "Drawer close did not restore focus")

        require(maximum_product_concurrency <= 1, "Product State requests overlapped after restart")
        require(len(expected_cancellations) <= 32, "Lifecycle cancellation volume exceeded its bound")
        require(not console_errors, f"Browser console errors: {console_errors}")
        require(not page_errors, f"Browser page errors: {page_errors}")
        require(not failed_requests, f"Browser request failures: {failed_requests}")
        require(not bad_responses, f"HTTP failures: {bad_responses}")

        result.update(
            {
                "status": "passed",
                "durable_preferences_after_restart": {
                    "theme": page.evaluate("document.documentElement.dataset.theme"),
                    "show_welcome": True,
                },
                "legacy_storage_after_restart": storage,
                "master_canvas_after_restart": master,
                "child_canvas_after_restart": child,
                "master_canvas_full_after_restart": master_full,
                "child_canvas_full_after_restart": child_full,
                "settings_focus_restored_after_save": settings_focus_restored,
                "mobile_drawer": {
                    "closed_inert": True,
                    "open_focus_workspace": first_focused_workspace,
                    "tab_wraps_to_toggle": True,
                    "reverse_tab_wraps_to_last_control": True,
                    "escape_restores_toggle_focus": True,
                    "status_text_accessible": True,
                    "dynamic_viewport_height": True,
                },
                "maximum_product_state_concurrency": maximum_product_concurrency,
                "expected_owned_cancellations": expected_cancellations,
                "request_counts": dict(sorted(request_counts.items())),
                "pre_shutdown_errors": {
                    "console": console_errors,
                    "page": page_errors,
                    "requests": failed_requests,
                    "responses": bad_responses,
                },
                "screenshot": str(SCREENSHOT),
                "screenshot_sha256": sha256_file(screenshot_attempt),
            }
        )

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
            "Shutdown receipt predates the phase-two browser run",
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
    require(
        result["shutdown_receipt"]["distro_instance_id"]
        != phase_one["shutdown_receipt"]["distro_instance_id"],
        "Phase two reused the stopped phase-one process identity",
    )
    require(
        result["shutdown_receipt"]["shutdown_id"]
        != phase_one["shutdown_receipt"]["shutdown_id"],
        "Phase two replayed the phase-one shutdown receipt",
    )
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
    print(
        json.dumps(
            {
                "status": result["status"],
                "persistent_master": master["Change token"],
                "persistent_child": child["Change token"],
                "mobile_drawer": result["mobile_drawer"],
                "evidence": str(EVIDENCE),
            },
            sort_keys=True,
        )
    )


def await_property(locator, name: str):
    return locator.evaluate("(element, property) => element[property]", name)


if __name__ == "__main__":
    main()
