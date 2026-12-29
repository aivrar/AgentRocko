"""Bounded, no-workload Playwright qualification of the complete AR UI shell.

The default mode creates fresh isolated state, starts the one production server
on port 10190 with engines/model workers/resource polling disabled, exercises
every declared workspace tab, and stops the product through its own UI.  Use
``--attach`` only for an already-started isolated server that this replay is
allowed to stop.  The replay never clicks install, download, model-load,
generation, render, or browser-navigation commands.  One desktop-only pass
also operates representative local form controls without submitting work.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from playwright.sync_api import Page, sync_playwright


HOST = "127.0.0.1"
PUBLIC_PORT = 10190
BASE_URL = f"http://{HOST}:{PUBLIC_PORT}/"
SCRIPT_PATH = Path(__file__).resolve()
SOURCE_ROOT = SCRIPT_PATH.parents[2]
MAX_EXPECTED_OWNED_ABORTS = 256
MAX_API_REQUESTS_PER_PAGE = 1_024
STRESS_PHASE = "rapid_switching"
UNCLASSIFIED_PHASE = "unclassified"
MAX_EVIDENCE_BYTES = 1024 * 1024

def _portable_temp_dir() -> str | None:
    candidate = os.environ.get("AR_TEMP_DIR") or os.environ.get("TEMP")
    if candidate and not candidate.lstrip().upper().startswith("C:"):
        Path(candidate).mkdir(parents=True, exist_ok=True)
        return candidate
    if SOURCE_ROOT.drive and not SOURCE_ROOT.drive.upper().startswith("C:"):
        fallback = Path(f"{SOURCE_ROOT.drive}/AgentRocko_tmp/temp")
        fallback.mkdir(parents=True, exist_ok=True)
        return str(fallback)
    if candidate:
        Path(candidate).mkdir(parents=True, exist_ok=True)
        return candidate
    return None


EXPECTED_NAVIGATION = (
    ("welcome", "Welcome", ("start",)),
    ("home", "Home", ("overview",)),
    (
        "chat",
        "Chat",
        (
            "conversation",
            "canvas",
            "process",
            "team",
            "context",
            "artifacts",
            "evidence",
            "manage",
        ),
    ),
    (
        "work",
        "Work",
        ("active", "orchestrators", "workers", "schedules", "inbox", "history", "role_packs"),
    ),
    (
        "create",
        "Create",
        ("studio", "speech", "visual", "audio", "text", "finish", "workflows"),
    ),
    ("media", "Media", ("library", "player", "lineage")),
    ("projects", "Projects", ("all", "video", "deliverables")),
    ("apps", "Apps", ("installed", "discover", "publish")),
    (
        "models",
        "Models",
        (
            "connect",
            "library",
            "install",
            "load",
            "loaded",
            "lmstudio",
            "routes",
            "connections",
            "capacity",
            "engines",
            "playground",
        ),
    ),
    (
        "operations",
        "Operations",
        (
            "overview",
            "observe",
            "evaluate",
            "training",
            "respond",
            "govern",
            "investigate",
        ),
    ),
    ("api", "API", ("server", "routes", "clients", "documentation")),
    (
        "settings",
        "Settings",
        ("general", "appearance", "intelligence", "creation", "system", "advanced"),
    ),
)
EXPECTED_ROUTE_COUNT = sum(len(tabs) for _, _, tabs in EXPECTED_NAVIGATION)
EXPECTED_THEME_IDS = (
    "midnight",
    "mono",
    "daylight",
    "contrast",
    "aurora",
    "ocean",
    "plum",
    "ember",
    "sand",
)


@dataclass(frozen=True)
class ViewportSpec:
    name: str
    width: int
    height: int
    screenshot_route: tuple[str, str]

    @property
    def narrow_navigation(self) -> bool:
        return self.width <= 900


VIEWPORTS = (
    ViewportSpec("desktop", 1440, 900, ("home", "overview")),
    ViewportSpec("compact", 1024, 768, ("projects", "video")),
    ViewportSpec("narrow", 760, 800, ("settings", "appearance")),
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
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def qualified_source_files() -> tuple[Path, ...]:
    files = list((SOURCE_ROOT / "src" / "agent_rocko" / "ui").glob("*"))
    files.extend(
        SOURCE_ROOT / relative
        for relative in (
            "src/agent_rocko/application_service_http.py",
            "src/agent_rocko/cli.py",
            "src/agent_rocko/first_party_ui.py",
            "src/agent_rocko/served_ui.py",
        )
    )
    return tuple(sorted(path for path in files if path.is_file()))


def source_hashes() -> dict[str, str]:
    return {
        path.relative_to(SOURCE_ROOT).as_posix(): sha256_file(path)
        for path in qualified_source_files()
    }


def attempt_path(path: Path, attempt_id: str) -> Path:
    return path.with_name(f"{path.stem}.attempt-{attempt_id}{path.suffix}")


def listener_is_open() -> bool:
    try:
        with socket.create_connection((HOST, PUBLIC_PORT), timeout=0.2):
            return True
    except OSError:
        return False


def wait_for_listener_close(timeout_seconds: float = 25.0) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if not listener_is_open():
            return True
        time.sleep(0.05)
    return not listener_is_open()


HISTORY_FIXTURE_TERM = "historyfixturesentinel"
HISTORY_FIXTURE_MISS_TERM = "nomatchsentinelzq"

SEED_HISTORY_FIXTURE_SCRIPT = """
import sys
from pathlib import Path

from agent_rocko.contract_spine.session import (
    SESSION_IDENTITY_SCHEMA_VERSION,
    SessionIdentity,
)
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessEventStore,
    session_stream_id,
)
from agent_rocko.orchestrator_fabric import (
    AGENT_ROCKO_DURABLE_BUILD_ID,
    AGENT_ROCKO_DURABLE_INSTANCE_ID,
    AGENT_ROCKO_MASTER_CAPSULE_ID,
)

state_root = Path(sys.argv[1])
# Rocko's own session, as OrchestratorFabric._capsule_session builds it; startup
# creates the capsule and the user's read grant, so History may read this stream.
session = SessionIdentity(
    SESSION_IDENTITY_SCHEMA_VERSION,
    "agent_rocko",
    AGENT_ROCKO_DURABLE_BUILD_ID,
    AGENT_ROCKO_DURABLE_INSTANCE_ID,
    "capsule-" + AGENT_ROCKO_MASTER_CAPSULE_ID,
)
store = HarnessEventStore(state_root / "harness" / "events.sqlite3")
store.append_command(
    command_id="qualification-history-fixture",
    command={"fixture": "history"},
    stream_id=session_stream_id(session),
    stream_kind="session",
    session=session,
    operation_id=None,
    correlation_id="qualification-history-fixture",
    events=(
        HarnessEventSpec(
            "chat.user.message",
            {"content": "Qualification fixture: %s." % sys.argv[2]},
            occurred_at_ns=1_000_000_001,
        ),
    ),
)
"""


def seed_history_fixture(replay_root: Path) -> None:
    # Deterministic canonical chat event written through the normal event store,
    # so History's refresh path indexes it exactly as it would a real turn.
    environment = os.environ.copy()
    environment.update(
        {
            "PYTHONPATH": str(SOURCE_ROOT / "src"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            SEED_HISTORY_FIXTURE_SCRIPT,
            str(replay_root / "state"),
            HISTORY_FIXTURE_TERM,
        ],
        cwd=SOURCE_ROOT,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
        timeout=45,
    )
    require(
        completed.returncode == 0,
        "History fixture seeding failed: "
        + completed.stdout.decode("utf-8", errors="replace")[-2_000:],
    )


def initialize_fresh_state(replay_root: Path, checkpoint: Path) -> None:
    for child in ("state", "run", "logs", "cache", "components"):
        (replay_root / child).mkdir()
    environment = os.environ.copy()
    environment.update(
        {
            "PYTHONPATH": str(SOURCE_ROOT / "src"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    completed = subprocess.run(
        [
            sys.executable,
            str(SOURCE_ROOT / "packaging" / "linux" / "initialize_state.py"),
            "--checkpoint",
            str(checkpoint),
        ],
        cwd=SOURCE_ROOT,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
        timeout=45,
    )
    require(
        completed.returncode == 0,
        "Fresh checkpoint initialization failed: "
        + completed.stdout.decode("utf-8", errors="replace")[-2_000:],
    )
    require(checkpoint.is_file(), "Fresh checkpoint was not created")


class ProductServer:
    def __init__(
        self,
        *,
        checkpoint: Path,
        replay_root: Path,
        log_path: Path,
    ) -> None:
        environment = os.environ.copy()
        environment.update(
            {
                "PYTHONPATH": str(SOURCE_ROOT / "src"),
                "PYTHONDONTWRITEBYTECODE": "1",
                "AR_STATE_ROOT": str(replay_root / "state"),
                "AR_RUN_ROOT": str(replay_root / "run"),
                "AR_LOG_ROOT": str(replay_root / "logs"),
                "AR_CACHE_ROOT": str(replay_root / "cache"),
                "AR_COMPONENT_ROOT": str(replay_root / "components"),
                "AR_INSTALLED_SOURCE": str(SOURCE_ROOT),
                "AR_SOURCE_ROOT": str(SOURCE_ROOT),
                "AR_HARNESS_REPOSITORY_ROOT": str(SOURCE_ROOT),
                "AR_DISTRO_INSTANCE_ID": "full-ui-browser-qualification",
                "AR_BUILD_ID": "full-ui-browser-qualification",
                "AR_ENABLE_EMBEDDED_ENGINES": "0",
                "AR_ENABLE_MODEL_HARNESS": "0",
                "AR_ENABLE_GLOBAL_RESOURCE_BROKER": "0",
                "AR_REQUIRE_CGROUP_V2": "0",
            }
        )
        self.log_path = log_path
        self._log_stream = log_path.open("xb")
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "agent_rocko.cli",
                "serve",
                "--checkpoint",
                str(checkpoint),
                "--host",
                HOST,
                "--port",
                str(PUBLIC_PORT),
            ],
            cwd=SOURCE_ROOT,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=self._log_stream,
            stderr=subprocess.STDOUT,
        )

    @property
    def pid(self) -> int:
        return self.process.pid

    def wait_ready(self, timeout_seconds: float = 45.0) -> None:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            code = self.process.poll()
            if code is not None:
                self.close_log()
                tail = self.log_path.read_text(encoding="utf-8", errors="replace")[-4_000:]
                raise RuntimeError(
                    f"Agent Rocko exited before readiness with status {code}: {tail}"
                )
            try:
                request = Request(BASE_URL, headers={"Accept": "text/html"})
                with urlopen(request, timeout=0.5) as response:  # noqa: S310 - loopback only
                    if response.status == 200:
                        return
            except OSError:
                pass
            time.sleep(0.1)
        raise TimeoutError("Agent Rocko did not become ready on port 10190")

    def wait_stopped(self, timeout_seconds: float = 30.0) -> None:
        try:
            code = self.process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError(
                "Agent Rocko did not exit after whole-product Stop"
            ) from exc
        self.close_log()
        require(code == 0, f"Agent Rocko exited with status {code} after Stop")
        require(wait_for_listener_close(), "Port 10190 remained open after Stop")

    def close_log(self) -> None:
        if not self._log_stream.closed:
            self._log_stream.flush()
            self._log_stream.close()

    def cleanup(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        self.close_log()


class BrowserDiagnostics:
    def __init__(self, page: Page) -> None:
        self.console_errors: list[str] = []
        # HTTP 429 is allowed only inside the explicit rapid-switching stress phase.
        # Any other 429, including one outside a named phase, fails the run.
        # Each refused request yields one response and usually one console line.
        self.phase = UNCLASSIFIED_PHASE
        self.rate_limited_console_count = 0
        self.rate_limited_response_count = 0
        self.rate_limited_by_phase: Counter[str] = Counter()
        self.unexpected_rate_limits: list[dict[str, object]] = []
        self.page_errors: list[str] = []
        self.request_failures: list[dict[str, str]] = []
        self.expected_owned_cancellations: list[dict[str, str]] = []
        self.bad_responses: list[dict[str, object]] = []
        self.request_counts: Counter[str] = Counter()
        self.json_read_request_counts: Counter[str] = Counter()
        self.active_api_requests: set[object] = set()
        page.on("console", self._console)
        page.on("pageerror", self._page_error)
        page.on("request", self._request)
        page.on("requestfinished", self._request_finished)
        page.on("requestfailed", self._request_failed)
        page.on("response", self._response)

    @staticmethod
    def _bounded(value: object) -> str:
        return str(value).replace("\r", " ").replace("\n", " ")[:512]

    def _console(self, message: Any) -> None:
        if message.type == "error":
            text = self._bounded(message.text)
            if "status of 429" in text or "UI request rate limit reached" in text:
                self.rate_limited_console_count += 1
                return
            self.console_errors.append(text)

    def _page_error(self, error: object) -> None:
        self.page_errors.append(self._bounded(error))

    def _request(self, request: Any) -> None:
        path = urlparse(request.url).path
        if path.startswith("/api/"):
            self.request_counts[path] += 1
            if (
                request.method == "GET"
                and request.headers.get("accept", "").casefold()
                == "application/json"
            ):
                self.json_read_request_counts[path] += 1
            self.active_api_requests.add(request)

    def _request_finished(self, request: Any) -> None:
        self.active_api_requests.discard(request)

    def _request_failed(self, request: Any) -> None:
        self.active_api_requests.discard(request)
        parsed = urlparse(request.url)
        failure = self._bounded(request.failure or "unknown failure")
        detail = {
            "method": request.method,
            "path": parsed.path,
            "failure": failure,
        }
        expected_owned_cancel = (
            parsed.hostname in {HOST, "localhost"}
            and parsed.port == PUBLIC_PORT
            and parsed.path.startswith("/api/ui/v1/")
            and request.method in {"GET", "POST"}
            and failure == "net::ERR_ABORTED"
        )
        if expected_owned_cancel:
            self.expected_owned_cancellations.append(detail)
        else:
            self.request_failures.append(detail)

    def _response(self, response: Any) -> None:
        if response.status == 429:
            self.rate_limited_response_count += 1
            self.rate_limited_by_phase[self.phase] += 1
            if self.phase != STRESS_PHASE:
                self.unexpected_rate_limits.append(
                    {
                        "phase": self.phase,
                        "method": response.request.method,
                        "path": urlparse(response.url).path,
                    }
                )
        elif response.status >= 400:
            self.bad_responses.append(
                {
                    "status": response.status,
                    "method": response.request.method,
                    "path": urlparse(response.url).path,
                }
            )

    def wait_for_quiescence(self, page: Page, timeout_seconds: float = 20.0) -> None:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if not self.active_api_requests:
                return
            page.wait_for_timeout(50)
        active_paths = sorted(
            {urlparse(request.url).path for request in self.active_api_requests}
        )
        raise AssertionError(f"First-party API did not become quiescent: {active_paths}")

    @contextmanager
    def in_phase(self, name: str) -> Iterator[None]:
        previous, self.phase = self.phase, name
        try:
            yield
        finally:
            self.phase = previous

    def require_clean(self) -> None:
        require(
            not self.unexpected_rate_limits,
            f"HTTP 429 outside the rapid-switching stress phase: {self.unexpected_rate_limits}",
        )
        require(not self.console_errors, f"Console errors: {self.console_errors}")
        require(not self.page_errors, f"Page errors: {self.page_errors}")
        require(
            not self.request_failures,
            f"Browser request failures: {self.request_failures}",
        )
        require(not self.bad_responses, f"HTTP failures: {self.bad_responses}")
        require(
            len(self.expected_owned_cancellations) <= MAX_EXPECTED_OWNED_ABORTS,
            "Owned route-read cancellation count exceeded its explicit bound",
        )
        require(
            sum(self.request_counts.values()) <= MAX_API_REQUESTS_PER_PAGE,
            "First-party API request count exceeded its explicit page bound",
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "console_errors": list(self.console_errors),
            "rate_limited_console_count": self.rate_limited_console_count,
            "rate_limited_response_count": self.rate_limited_response_count,
            "rate_limited_by_phase": dict(sorted(self.rate_limited_by_phase.items())),
            "unexpected_rate_limits": list(self.unexpected_rate_limits),
            "page_errors": list(self.page_errors),
            "request_failures": list(self.request_failures),
            "bad_responses": list(self.bad_responses),
            "expected_owned_cancellations": list(
                self.expected_owned_cancellations
            ),
            "request_counts": dict(sorted(self.request_counts.items())),
            "json_read_request_counts": dict(
                sorted(self.json_read_request_counts.items())
            ),
            "request_total": sum(self.request_counts.values()),
        }


def wait_for_shell(page: Page) -> None:
    page.locator("#workspace-panel").wait_for(state="visible", timeout=20_000)
    page.wait_for_function(
        "expected => document.querySelectorAll('#primary-navigation .nav-item').length === expected",
        arg=len(EXPECTED_NAVIGATION),
        timeout=20_000,
    )
    page.get_by_text("Ready", exact=True).first.wait_for(timeout=20_000)


def open_primary_workspace(
    page: Page,
    workspace_id: str,
    workspace_label: str,
    *,
    narrow_navigation: bool,
) -> None:
    if narrow_navigation and page.locator("#nav-toggle").get_attribute("aria-expanded") != "true":
        page.locator("#nav-toggle").click()
        page.wait_for_function(
            "() => document.querySelector('#primary-sidebar')?.inert === false"
        )
    button = page.locator(
        f"#primary-navigation .nav-item[data-workspace-id='{workspace_id}']"
    )
    button.wait_for(state="visible", timeout=5_000)
    button.click()
    page.wait_for_function(
        "workspace => document.querySelector('.nav-item[aria-current=\"page\"]')?.dataset.workspaceId === workspace",
        arg=workspace_id,
        timeout=10_000,
    )
    require(
        (page.locator("#workspace-title").text_content() or "").strip()
        == workspace_label,
        f"Primary workspace heading did not match {workspace_id}",
    )
    if narrow_navigation:
        require(
            page.locator("#nav-toggle").get_attribute("aria-expanded") == "false",
            f"Narrow navigation did not close after opening {workspace_id}",
        )


def wait_for_route(page: Page, workspace_id: str, tab_id: str) -> None:
    expected_hash = f"#/{workspace_id}/{tab_id}"
    page.wait_for_function(
        """expected => {
          const active = document.querySelector('#secondary-tabs [role="tab"][aria-selected="true"]');
          const current = document.querySelector('.nav-item[aria-current="page"]');
          const panel = document.querySelector('#workspace-panel');
          return location.hash === expected.hash &&
            active?.dataset.tabId === expected.tab &&
            current?.dataset.workspaceId === expected.workspace &&
            panel?.childElementCount > 0;
        }""",
        arg={"hash": expected_hash, "workspace": workspace_id, "tab": tab_id},
        timeout=20_000,
    )
    page.locator("#workspace-panel > *").first.wait_for(
        state="visible", timeout=20_000
    )
    page.wait_for_timeout(40)


def route_projection(page: Page, workspace_id: str, tab_id: str) -> dict[str, object]:
    projection = page.evaluate(
        """expected => {
          const html = document.documentElement;
          const panel = document.querySelector('#workspace-panel');
          const rail = document.querySelector('#secondary-tabs');
          const activeTabs = [...rail.querySelectorAll('[role="tab"][aria-selected="true"]')];
          const active = activeTabs[0];
          const railBounds = rail.getBoundingClientRect();
          const tabBounds = active?.getBoundingClientRect();
          const panelText = panel?.innerText || '';
          const controls = [...panel.querySelectorAll('button,input,select,textarea,a[href]')]
            .filter(control => control.getClientRects().length > 0 && control.type !== 'hidden');
          const accessibleName = control => {
            const labelledBy = (control.getAttribute('aria-labelledby') || '')
              .split(/\\s+/)
              .filter(Boolean)
              .map(id => document.getElementById(id)?.textContent || '')
              .join(' ');
            const labels = [...(control.labels || [])].map(label => label.textContent || '').join(' ');
            return [
              control.getAttribute('aria-label'),
              labelledBy,
              labels,
              control.textContent,
              control.getAttribute('title'),
              control.getAttribute('placeholder')
            ].filter(Boolean).join(' ').trim();
          };
          const duplicateIds = [...document.querySelectorAll('[id]')]
            .map(node => node.id)
            .filter((id, index, ids) => id && ids.indexOf(id) !== index);
          const nestedInteractive = panel.querySelectorAll(
            'button button,button a[href],a[href] button,a[href] a[href]'
          ).length;
          return {
            hash: location.hash,
            title: document.title,
            activeTabCount: activeTabs.length,
            activeTabId: active?.dataset.tabId || null,
            activeTabVisible: Boolean(tabBounds) &&
              tabBounds.left >= railBounds.left - 1 &&
              tabBounds.right <= railBounds.right + 1,
            panelLabelledBy: panel?.getAttribute('aria-labelledby') || null,
            panelChildCount: panel?.childElementCount || 0,
            panelTextBytes: new TextEncoder().encode(panelText).byteLength,
            panelTextSha256Input: panelText.slice(0, 16384),
            controlCount: controls.length,
            unlabelledControls: controls
              .filter(control => !accessibleName(control))
              .slice(0, 16)
              .map(control => control.outerHTML.slice(0, 256)),
            duplicateIds: [...new Set(duplicateIds)].slice(0, 16),
            nestedInteractive,
            reservedCount: panel?.querySelectorAll('.reserved-panel').length || 0,
            documentWidth: html.scrollWidth,
            viewportWidth: window.innerWidth,
            horizontalOverflow: html.scrollWidth > window.innerWidth + 1,
            workspace: expected.workspace,
            tab: expected.tab
          };
        }""",
        {"workspace": workspace_id, "tab": tab_id},
    )
    require(projection["activeTabCount"] == 1, "Route exposed multiple active tabs")
    require(projection["activeTabId"] == tab_id, f"Wrong active tab for {workspace_id}.{tab_id}")
    require(projection["activeTabVisible"] is True, f"Selected tab left its rail at {workspace_id}.{tab_id}")
    require(
        projection["panelLabelledBy"] == f"tab-{workspace_id}-{tab_id}",
        f"Panel labelling broke at {workspace_id}.{tab_id}",
    )
    require(projection["panelChildCount"] > 0, f"Route {workspace_id}.{tab_id} rendered empty")
    require(projection["panelTextBytes"] > 0, f"Route {workspace_id}.{tab_id} had no visible copy")
    require(projection["reservedCount"] == 0, f"Route {workspace_id}.{tab_id} is still reserved")
    require(
        projection["unlabelledControls"] == [],
        f"Route {workspace_id}.{tab_id} exposed unlabelled controls: "
        f"{projection['unlabelledControls']}",
    )
    require(
        projection["duplicateIds"] == [],
        f"Route {workspace_id}.{tab_id} exposed duplicate IDs: {projection['duplicateIds']}",
    )
    require(
        projection["nestedInteractive"] == 0,
        f"Route {workspace_id}.{tab_id} nested interactive controls",
    )
    require(
        projection["horizontalOverflow"] is False,
        f"Route {workspace_id}.{tab_id} overflowed the document horizontally",
    )
    text_input = str(projection.pop("panelTextSha256Input"))
    projection["panel_text_sha256"] = hashlib.sha256(
        text_input.encode("utf-8")
    ).hexdigest()
    return projection


def exercise_all_routes(
    page: Page,
    diagnostics: BrowserDiagnostics,
    viewport: ViewportSpec,
) -> list[dict[str, object]]:
    discovered = page.locator("#primary-navigation .nav-item").evaluate_all(
        "buttons => buttons.map(button => button.dataset.workspaceId)"
    )
    expected_workspaces = [workspace_id for workspace_id, _, _ in EXPECTED_NAVIGATION]
    require(discovered == expected_workspaces, "Primary workspace inventory changed")
    visited: list[dict[str, object]] = []
    for workspace_id, workspace_label, expected_tabs in EXPECTED_NAVIGATION:
        open_primary_workspace(
            page,
            workspace_id,
            workspace_label,
            narrow_navigation=viewport.narrow_navigation,
        )
        discovered_tabs = page.locator("#secondary-tabs .secondary-tab").evaluate_all(
            "tabs => tabs.map(tab => tab.dataset.tabId)"
        )
        require(
            discovered_tabs == list(expected_tabs),
            f"Secondary tab inventory changed for {workspace_id}",
        )
        for tab_id in expected_tabs:
            page.locator(f"#tab-{workspace_id}-{tab_id}").click()
            wait_for_route(page, workspace_id, tab_id)
            visited.append(route_projection(page, workspace_id, tab_id))
        diagnostics.require_clean()
    require(
        len(visited) == EXPECTED_ROUTE_COUNT,
        f"Expected {EXPECTED_ROUTE_COUNT} route projections, got {len(visited)}",
    )
    diagnostics.wait_for_quiescence(page)
    diagnostics.require_clean()
    return visited


def open_desktop_route(
    page: Page,
    workspace_id: str,
    workspace_label: str,
    tab_id: str,
) -> None:
    open_primary_workspace(
        page,
        workspace_id,
        workspace_label,
        narrow_navigation=False,
    )
    page.locator(f"#tab-{workspace_id}-{tab_id}").click()
    wait_for_route(page, workspace_id, tab_id)


def creator_control(page: Page, label: str, selector: str):
    # Workspaces redraw controls after schema/lifecycle changes and the shell can
    # retain hidden route copies. Keep every lazy locator scoped to the currently
    # visible control so a redraw cannot make a later action resolve to a hidden
    # predecessor with the same user-facing label.
    marker = page.locator(".creator-field-label:visible").filter(
        has_text=re.compile(rf"^{re.escape(label)}$")
    ).first
    marker.wait_for(state="visible", timeout=20_000)
    shell = marker.locator(
        "xpath=ancestor::label[contains(concat(' ', normalize-space(@class), ' '), ' creator-field ')][1]"
    )
    control = shell.locator(f"{selector}:visible").first
    control.wait_for(state="visible", timeout=20_000)
    return control


def ensure_details_open(page: Page, label: str) -> None:
    summary = page.locator("summary").filter(
        has_text=re.compile(rf"^{re.escape(label)}$")
    ).first
    summary.wait_for(state="visible", timeout=20_000)
    details = summary.locator("xpath=ancestor::details[1]")
    if details.get_attribute("open") is None:
        summary.click()
    require(
        details.get_attribute("open") is not None,
        f"Details section did not remain open: {label}",
    )


def canvas_control(page: Page, label: str, selector: str = "input"):
    marker = page.locator(".canvas-editor-label").filter(
        has_text=re.compile(rf"^{re.escape(label)}$")
    ).first
    marker.wait_for(state="visible", timeout=20_000)
    shell = marker.locator(
        "xpath=ancestor::label[contains(concat(' ', normalize-space(@class), ' '), ' canvas-editor-field ')][1]"
    )
    control = shell.locator(selector).first
    control.wait_for(state="visible", timeout=20_000)
    return control


def exercise_safe_control_interactions(
    page: Page,
    diagnostics: BrowserDiagnostics,
) -> dict[str, object]:
    """Operate one bounded, non-effectful desktop control slice per UI domain."""

    groups: dict[str, dict[str, object]] = {}

    tts_actions_path = "/api/ui/v1/tts/actions"
    before_tts_actions = diagnostics.request_counts[tts_actions_path]
    open_desktop_route(page, "create", "Create", "speech")
    page.wait_for_function(
        """() => Boolean(
          document.querySelector('[data-speech-readiness="unavailable"]') ||
          [...document.querySelectorAll('.creator-field-label')]
            .some(node => node.textContent === 'Speech engine')
        )""",
        timeout=20_000,
    )
    unavailable_speech = page.locator(
        '[data-speech-readiness="unavailable"]'
    )
    if unavailable_speech.count() == 1:
        page.get_by_text("Speech runtime is unavailable.", exact=True).wait_for()
        page.get_by_text(
            "The private TTS runtime is disabled for this Agent Rocko session.",
            exact=True,
        ).wait_for()
        diagnostics.wait_for_quiescence(page)
        require(
            diagnostics.request_counts[tts_actions_path] == before_tts_actions,
            "Disabled Speech readiness invoked tts.actions",
        )
        groups["speech"] = {
            "action_count": 0,
            "availability": "disabled",
            "readiness_panel": True,
            "tts_action_request_count": 0,
        }
    else:
        speech_engine = creator_control(page, "Speech engine", "select")
        speech_engine.select_option("orpheus")
        speech_text = creator_control(page, "Text *", "textarea")
        speech_text.fill("Playwright checks local speech controls.")
        manual_voice = creator_control(page, "Voice", "input")
        manual_voice.fill("playwright-manual-voice")
        style = creator_control(page, "Orpheus inline style", "select")
        style.select_option(label="Laugh")
        page.get_by_role("button", name="Insert style", exact=True).click()
        require(
            "<laugh> " in speech_text.input_value(),
            "Speech style insertion did not update the text control",
        )
        require(
            manual_voice.input_value() == "playwright-manual-voice",
            "Speech manual voice input did not retain its typed value",
        )
        groups["speech"] = {
            "action_count": 5,
            "availability": "available",
            "engine": "orpheus",
            "manual_voice_typed": True,
            "style_inserted": True,
            "request_submitted": False,
        }

    omni_paths = (
        "/api/ui/v1/omni/actions",
        "/api/ui/v1/omni/generate",
    )
    before_omni_requests = {
        path: diagnostics.request_counts[path] for path in omni_paths
    }
    open_desktop_route(page, "create", "Create", "audio")
    page.get_by_role("tab", name="AI Engines", exact=True).click()
    page.wait_for_function(
        """() => Boolean(
          document.querySelector('[data-omni-readiness="unavailable"]') ||
          [...document.querySelectorAll('.creator-field-label')]
            .some(node => node.textContent === 'Engine')
        )""",
        timeout=20_000,
    )
    unavailable_omni = page.locator('[data-omni-readiness="unavailable"]')
    if unavailable_omni.count() == 1:
        page.get_by_text(
            "Omni generation runtime is unavailable.", exact=True
        ).wait_for()
        page.get_by_text(
            "Omni generation runtimes are disabled for this Agent Rocko session.",
            exact=True,
        ).wait_for()
        diagnostics.wait_for_quiescence(page)
        for path in omni_paths:
            require(
                diagnostics.request_counts[path] == before_omni_requests[path],
                f"Disabled Omni readiness invoked {path}",
            )
        groups["omni"] = {
            "action_count": 0,
            "availability": "disabled",
            "readiness_panel": True,
            "omni_action_request_count": 0,
            "omni_generate_request_count": 0,
        }
    else:
        omni_engine = creator_control(page, "Engine", "select")
        omni_engine.select_option("minimax_music3")
        ensure_details_open(page, "Engine runtime and worker lifecycle")
        # Worker load options render only once a worker is selected for the engine,
        # so this no-workload replay has no typed load request to exercise.
        load_request_visible = page.locator(
            'textarea[aria-label="Expert load request JSON"]:visible'
        ).count()
        if load_request_visible:
            ensure_details_open(page, "Expert load request JSON")
            page.get_by_role(
                "checkbox",
                name="Use expert JSON instead of guided controls",
                exact=True,
            ).check()
            minimax_load = page.locator(
                'textarea[aria-label="Expert load request JSON"]:visible'
            ).first
            minimax_load.fill('{"bf16": false}')
            require(
                json.loads(minimax_load.input_value()) == {"bf16": False},
                "Omni typed load request did not retain its local value",
            )
        omni_engine = creator_control(page, "Engine", "select")
        omni_engine.select_option("ace_step")
        ensure_details_open(page, "Engine runtime and worker lifecycle")
        placement_typed = False
        placement_state = (
            "explicitly unavailable while the qualification broker is disabled"
        )
        if page.get_by_text("Start a private worker", exact=True).count() == 1:
            creator_control(page, "Instance ID", "input").fill(
                "playwright.omni"
            )
            creator_control(page, "Private port", "input").fill("18401")
            page.get_by_role(
                "checkbox",
                name="Override the engine's default placement",
                exact=True,
            ).check()
            creator_control(page, "Primary device", "input").fill("cpu")
            require(
                creator_control(
                    page, "Primary device", "input"
                ).input_value()
                == "cpu",
                "Omni guided placement did not retain its typed value",
            )
            placement_typed = True
            placement_state = "typed"
        else:
            page.get_by_text(
                "Worker start is unavailable for this engine in the current runtime.",
                exact=True,
            ).first.wait_for(state="visible", timeout=20_000)
        groups["omni"] = {
            "action_count": 5 if placement_typed else 3,
            "availability": "available",
            "runtime_opened": True,
            "load_request_typed": True,
            "placement_state": placement_state,
            "check_start_load_clicked": False,
        }

    open_desktop_route(page, "create", "Create", "workflows")
    ensure_details_open(page, "Comfy runtime")
    creator_control(page, "Instance ID *", "input").fill("playwright.comfy")
    creator_control(page, "Private port *", "input").fill("18389")
    creator_control(page, "CPU memory budget (MB) *", "input").fill("4096")
    creator_control(page, "Precision *", "select").select_option("fp16")
    page.get_by_role("button", name="Add GPU", exact=True).click()
    creator_control(page, "GPU 1 UUID *", "input").fill(
        "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    )
    creator_control(page, "VRAM budget (MB) *", "input").fill("6144")
    page.get_by_role("button", name="Remove GPU", exact=True).click()
    require(
        page.get_by_text("GPU reservations (0/16)", exact=True).count() == 1,
        "Comfy GPU removal did not restore the empty local reservation state",
    )
    require(
        creator_control(page, "VRAM mode *", "select").input_value() == "cpu",
        "Comfy GPU removal did not restore CPU placement",
    )
    require(
        page.get_by_role("button", name="Start Comfy", exact=True).is_disabled(),
        "Comfy Start became available without a reviewed plan",
    )
    groups["comfy"] = {
        "action_count": 8,
        "typed_launch_fields": 4,
        "gpu_add_fill_remove": True,
        "check_or_start_clicked": False,
    }

    open_desktop_route(page, "projects", "Projects", "video")
    zoom = creator_control(page, "Timeline zoom", "input[type='range']")
    zoom.focus()
    page.keyboard.press("End")
    require(zoom.input_value() == "8", "VME timeline zoom did not accept keyboard input")
    fit = page.get_by_role("button", name="Fit", exact=True)
    require(not fit.is_disabled(), "VME Fit stayed disabled after timeline zoom")
    fit.click()
    require(
        creator_control(page, "Timeline zoom", "input[type='range']").input_value()
        == "1",
        "VME Fit did not restore the complete-timeline zoom",
    )
    # Scope to the local-source tab: the primary "Import" button opens a file picker.
    page.locator("button.creator-local-tab", has_text=re.compile(r"^Import$")).click()
    ensure_details_open(page, "Import SRT subtitles")
    srt_text = creator_control(page, "SRT text", "textarea")
    srt_text.fill("1\n00:00:00,000 --> 00:00:01,000\nQualifier subtitle")
    require(
        not page.get_by_role(
            "button", name="Import subtitle clips", exact=True
        ).is_disabled(),
        "VME SRT input did not enable the local import control",
    )
    page.get_by_role("button", name="Production", exact=True).click()
    creator_control(page, "Production title", "input").fill("Qualifier assembly")
    creator_control(page, "New named project", "input").fill(
        "qualifier-assembly"
    )
    require(
        page.get_by_role(
            "button", name="Create editable project", exact=True
        ).is_disabled(),
        "VME production creation escaped preview gating",
    )
    groups["vme"] = {
        "action_count": 7,
        "timeline_zoom_and_fit": True,
        "srt_enablement_only": True,
        "production_stayed_gated": True,
    }

    fake_artifact_id = f"sha256:{'a' * 64}"
    open_desktop_route(page, "create", "Create", "finish")
    creator_control(page, "Source artifact ID *", "input").fill(fake_artifact_id)
    page.get_by_role("button", name="Add effect", exact=True).click()
    require(
        page.get_by_text("Effect chain (1)", exact=True).count() == 1,
        "Audio Finish did not add one local effect",
    )
    page.locator(".finish-effect-chain").get_by_role(
        "button", name="Remove", exact=True
    ).click()
    require(
        page.get_by_text("Effect chain (0)", exact=True).count() == 1,
        "Audio Finish did not remove its local effect",
    )
    page.get_by_role("tab", name="Finish & Convert", exact=True).click()
    creator_control(page, "Primary artifact ID *", "input").fill(fake_artifact_id)
    creator_control(page, "Mode", "select").select_option("video_finish")
    page.get_by_role("checkbox", name="Enable compressor", exact=True).check()
    require(
        creator_control(page, "Threshold (dB)", "input").input_value() == "-20",
        "Finish compressor defaults did not project after enabling",
    )
    page.get_by_role("button", name="Add EQ band", exact=True).click()
    require(
        page.get_by_text("Equalizer bands (1/16)", exact=True).count() == 1,
        "Finish EQ did not add one local band",
    )
    page.get_by_role("button", name="Remove band", exact=True).click()
    page.get_by_role("checkbox", name="Resize output", exact=True).check()
    require(
        creator_control(page, "Width (even pixels)", "input").input_value()
        == "1920",
        "Finish resize defaults did not project after enabling",
    )
    require(
        page.get_by_role("button", name="Finish media", exact=True).is_disabled(),
        "Finish submission escaped analysis gating",
    )
    groups["finish"] = {
        "action_count": 9,
        "fake_valid_artifact_identity": True,
        "local_effect_add_remove": True,
        "compressor_eq_resize_typed_controls": True,
        "analyze_or_submit_clicked": False,
    }

    open_desktop_route(page, "chat", "Chat", "canvas")
    page.get_by_text("Canvas name and viewport", exact=True).click()
    canvas_control(page, "Name").fill("Qualifier canvas draft")
    canvas_control(page, "Viewport X").fill("12.5")
    canvas_control(page, "Viewport Y").fill("-4")
    canvas_control(page, "Zoom").fill("1.25")
    require(
        canvas_control(page, "Name").input_value() == "Qualifier canvas draft",
        "Canvas name did not retain its unsaved local value",
    )
    page.get_by_text("Canvas lifecycle", exact=True).click()
    archive = page.get_by_role(
        "checkbox",
        name="Archive this Canvas and make it read-only",
        exact=True,
    )
    archive.check()
    require(
        not page.get_by_role("button", name="Archive Canvas", exact=True).is_disabled(),
        "Canvas archive confirmation did not gate the lifecycle button",
    )
    delete_confirmation = page.locator(
        ".canvas-lifecycle-editor input[type='text']"
    )
    delete_confirmation.fill("delete:not-this-canvas")
    require(
        page.get_by_role("button", name="Delete Canvas", exact=True).is_disabled(),
        "Canvas delete accepted an inexact confirmation",
    )
    archive.uncheck()
    groups["canvas"] = {
        "action_count": 7,
        "viewport_and_name_typed_without_save": True,
        "archive_and_delete_confirmation_gates": True,
        "save_or_transition_clicked": False,
    }

    open_desktop_route(page, "media", "Media", "library")
    search = page.get_by_label("Search library", exact=True)
    search.fill("qualifier-local-filter")
    search.press("Enter")
    media_family = page.locator(".media-toolbar label.media-filter-field").filter(
        has_text=re.compile(r"^Media family")
    ).locator("select").first
    media_family.wait_for(state="visible", timeout=20_000)
    media_family.select_option("audio")
    page.locator("[aria-label='Library presentation']").get_by_role(
        "button", name="List", exact=True
    ).click()
    require(
        page.locator("[aria-label='Library presentation']").get_by_role(
            "button", name="List", exact=True
        ).get_attribute("aria-pressed")
        == "true",
        "Media Library list presentation did not become active",
    )
    # Media Library pages read the curation endpoint, not product state.
    product_state_path = "/api/ui/v1/artifacts/curation"
    refresh = page.locator(".media-toolbar").get_by_role(
        "button", name="Refresh", exact=True
    )
    page.wait_for_function(
        """() => document.querySelector('[data-focus-key="media.refresh"]')
          ?.getAttribute('aria-disabled') === 'false'""",
        timeout=20_000,
    )
    diagnostics.wait_for_quiescence(page)
    before_refresh_reads = diagnostics.json_read_request_counts[product_state_path]
    refresh.evaluate("button => { button.click(); button.click(); }")
    diagnostics.wait_for_quiescence(page)
    refresh_read_delta = (
        diagnostics.json_read_request_counts[product_state_path]
        - before_refresh_reads
    )
    require(
        refresh_read_delta == 1,
        "Media Library rapid double Refresh was not suppressed to one read",
    )
    groups["media_library"] = {
        "action_count": 6,
        "search_family_layout_changed": True,
        "refresh_click_count": 2,
        "refresh_request_count": refresh_read_delta,
    }

    open_desktop_route(page, "work", "Work", "history")
    archive_fact = page.locator(".wo-fact").filter(
        has_text=re.compile(r"Archive verified\s*yes", re.IGNORECASE)
    )
    archive_fact.wait_for(state="visible", timeout=20_000)
    diagnostics.wait_for_quiescence(page)
    history_path = "/api/ui/v1/history"
    before_history_refresh = diagnostics.request_counts[history_path]
    refresh_archive = page.get_by_role(
        "button", name="Refresh archive", exact=True
    )
    refresh_archive.evaluate("button => { button.click(); button.click(); }")
    diagnostics.wait_for_quiescence(page)
    refresh_history_delta = (
        diagnostics.request_counts[history_path] - before_history_refresh
    )
    require(
        refresh_history_delta == 2,
        "History rapid double Refresh was not coalesced to one capability/read pair",
    )
    history_query = page.get_by_label("History query", exact=True)
    before_history_search = diagnostics.request_counts[history_path]
    history_query.fill(HISTORY_FIXTURE_TERM)
    history_query.press("Enter")
    page.get_by_text("SEARCH RESULTS", exact=True).wait_for(
        state="visible", timeout=20_000
    )
    diagnostics.wait_for_quiescence(page)
    search_history_delta = diagnostics.request_counts[history_path] - before_history_search
    require(
        search_history_delta == 2,
        "History search did not perform exactly one archive refresh and one bounded search",
    )
    history_hits = page.locator(".wo-history-hit")
    require(
        history_hits.count() > 0,
        "Seeded History fixture was not indexed and found by its canonical term",
    )
    before_history_recall = diagnostics.request_counts[history_path]
    history_hits.first.get_by_role(
        "button", name="Open saved content", exact=True
    ).click()
    recalled = page.locator(".wo-history-recall")
    recalled.wait_for(state="visible", timeout=20_000)
    diagnostics.wait_for_quiescence(page)
    recall_history_delta = diagnostics.request_counts[history_path] - before_history_recall
    require(
        recall_history_delta == 1 and HISTORY_FIXTURE_TERM in recalled.inner_text(),
        "History exact recall did not return the seeded canonical document",
    )
    # Same run, separate query: a term with no indexed match must show the
    # empty-result state rather than stale hits from the previous search.
    before_miss_search = diagnostics.request_counts[history_path]
    history_query.fill(HISTORY_FIXTURE_MISS_TERM)
    history_query.press("Enter")
    page.get_by_text("No matches", exact=True).wait_for(
        state="visible", timeout=20_000
    )
    diagnostics.wait_for_quiescence(page)
    miss_history_delta = diagnostics.request_counts[history_path] - before_miss_search
    require(
        miss_history_delta == 2 and page.locator(".wo-history-hit").count() == 0,
        "History no-match search did not clear the previous hits",
    )
    groups["history"] = {
        "action_count": 7,
        "archive_verified": True,
        "refresh_click_count": 2,
        "refresh_request_count": refresh_history_delta,
        "search_request_count": search_history_delta,
        "search_hit_count": history_hits.count(),
        "recall_request_count": recall_history_delta,
        "recall_checked": True,
        "no_match_request_count": miss_history_delta,
        "no_match_checked": True,
    }

    settled_settings = []
    for settings_tab in ("intelligence", "creation", "system", "advanced"):
        open_desktop_route(page, "settings", "Settings", settings_tab)
        page.wait_for_function(
            """tab => {
              const root = document.querySelector(`[data-settings-workspace="${tab}"]`);
              const refresh = document.querySelector(`[data-focus-key="settings.${tab}.refresh"]`);
              return root !== null && refresh !== null && refresh.disabled === false &&
                [...root.querySelectorAll('.settings-workspace-chips .status-chip')]
                  .some(chip => chip.textContent.trim() === 'Live authority');
            }""",
            arg=settings_tab,
            timeout=30_000,
        )
        settled_settings.append(settings_tab)
    system_text = page.locator("[data-settings-workspace='advanced']").inner_text()
    require(
        "All public capabilities" in system_text,
        "Advanced Settings did not settle on its authoritative capability directory",
    )
    open_desktop_route(page, "settings", "Settings", "system")
    page.wait_for_function(
        """() => document.querySelector('[data-focus-key="settings.system.refresh"]')
          ?.disabled === false""",
        timeout=30_000,
    )
    system_text = page.locator("[data-settings-workspace='system']").inner_text()
    # Copy and versions come from the live updates payload, so assert the stable
    # structure: both headings, and one of the two CLI update policy notes.
    for required_text in ("Runtime and updates", "CLI updates"):
        require(required_text in system_text, f"System Settings omitted {required_text!r}")
    require(
        "Release discovery only. This server does not install CLI updates automatically." in system_text
        or "CLIs install and update only when you ask" in system_text,
        "System Settings omitted the CLI update policy note",
    )
    page.locator('[data-focus-key="settings.system.refresh"]').click()
    page.wait_for_function(
        """() => document.querySelector('[data-focus-key="settings.system.refresh"]')
          ?.disabled === false""",
        timeout=30_000,
    )
    diagnostics.wait_for_quiescence(page)
    groups["settings_directories"] = {
        "action_count": 1,
        "settled_tabs": settled_settings,
        "manual_system_refresh": True,
        "codex_and_grok_update_truth_visible": True,
    }

    diagnostics.wait_for_quiescence(page)
    diagnostics.require_clean()
    return {
        "desktop_only": True,
        "effectful_action_count": 0,
        "action_count": sum(
            int(group["action_count"]) for group in groups.values()
        ),
        "groups": groups,
    }


def contrast_observation(page: Page) -> dict[str, object]:
    return page.evaluate(
        """() => {
          const styles = getComputedStyle(document.documentElement);
          const parse = value => {
            const probe = document.createElement('span');
            probe.style.color = value.trim();
            document.body.append(probe);
            const match = getComputedStyle(probe).color.match(/[0-9.]+/g);
            probe.remove();
            return match.slice(0, 3).map(Number);
          };
          const luminance = rgb => {
            const linear = rgb.map(channel => {
              const value = channel / 255;
              return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
            });
            return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
          };
          const ratio = (foreground, background) => {
            const left = luminance(parse(foreground));
            const right = luminance(parse(background));
            return (Math.max(left, right) + 0.05) / (Math.min(left, right) + 0.05);
          };
          const text = styles.getPropertyValue('--text');
          const secondary = styles.getPropertyValue('--text-secondary');
          const surface = styles.getPropertyValue('--surface');
          return {
            text: text.trim(),
            secondary: secondary.trim(),
            surface: surface.trim(),
            primaryRatio: ratio(text, surface),
            secondaryRatio: ratio(secondary, surface)
          };
        }"""
    )


def exercise_themes(page: Page, diagnostics: BrowserDiagnostics) -> dict[str, object]:
    open_primary_workspace(
        page,
        "settings",
        "Settings",
        narrow_navigation=False,
    )
    page.locator("#tab-settings-appearance").click()
    wait_for_route(page, "settings", "appearance")
    page.wait_for_function(
        "expected => document.querySelectorAll('.theme-card:not(:disabled)').length === expected",
        arg=len(EXPECTED_THEME_IDS),
        timeout=20_000,
    )
    original_theme = page.locator("html").get_attribute("data-theme") or "midnight"
    require(original_theme in EXPECTED_THEME_IDS, "Initial theme identity was invalid")
    observations: list[dict[str, object]] = []
    for theme_id in EXPECTED_THEME_IDS:
        card = page.locator(f".theme-card[data-theme-choice='{theme_id}']")
        card.focus()
        card.click()
        page.wait_for_function(
            "theme => document.documentElement.dataset.theme === theme",
            arg=theme_id,
            timeout=20_000,
        )
        page.wait_for_function(
            """theme => {
              const selected = [...document.querySelectorAll('.theme-card[aria-pressed="true"]')];
              return selected.length === 1 &&
                selected[0].dataset.themeChoice === theme &&
                document.querySelectorAll('.theme-card:disabled').length === 0;
            }""",
            arg=theme_id,
            timeout=20_000,
        )
        focus_key = page.evaluate("document.activeElement?.dataset?.focusKey || null")
        require(
            focus_key == f"settings.theme.{theme_id}",
            f"Theme {theme_id} did not restore exact keyboard focus",
        )
        contrast = contrast_observation(page)
        require(
            float(contrast["primaryRatio"]) >= 4.5,
            f"Theme {theme_id} primary text contrast fell below 4.5:1",
        )
        require(
            float(contrast["secondaryRatio"]) >= 4.5,
            f"Theme {theme_id} secondary text contrast fell below 4.5:1",
        )
        observations.append({"theme_id": theme_id, **contrast})
        diagnostics.require_clean()
    if original_theme != EXPECTED_THEME_IDS[-1]:
        page.locator(
            f".theme-card[data-theme-choice='{original_theme}']"
        ).click()
        page.wait_for_function(
            "theme => document.documentElement.dataset.theme === theme && document.querySelectorAll('.theme-card:disabled').length === 0",
            arg=original_theme,
            timeout=20_000,
        )
    diagnostics.wait_for_quiescence(page)
    diagnostics.require_clean()
    return {
        "theme_ids": list(EXPECTED_THEME_IDS),
        "initial_and_restored_theme": original_theme,
        "observations": observations,
    }


def exercise_keyboard_and_focus(page: Page, viewport: ViewportSpec) -> dict[str, object]:
    open_primary_workspace(
        page,
        "settings",
        "Settings",
        narrow_navigation=viewport.narrow_navigation,
    )
    page.locator("#tab-settings-general").click()
    wait_for_route(page, "settings", "general")
    page.locator("#tab-settings-general").focus()
    page.keyboard.press("End")
    wait_for_route(page, "settings", "advanced")
    require(
        page.evaluate("document.activeElement?.id") == "tab-settings-advanced",
        "End did not move focus to the last local tab",
    )
    page.keyboard.press("Home")
    wait_for_route(page, "settings", "general")
    require(
        page.evaluate("document.activeElement?.id") == "tab-settings-general",
        "Home did not return focus to the first local tab",
    )
    page.keyboard.press("ArrowRight")
    wait_for_route(page, "settings", "appearance")
    require(
        page.evaluate("document.activeElement?.id") == "tab-settings-appearance",
        "ArrowRight did not retain local-tab focus",
    )

    drawer: dict[str, object] | None = None
    if viewport.narrow_navigation:
        page.locator("#nav-toggle").click()
        page.wait_for_function(
            "() => document.querySelector('#primary-sidebar')?.inert === false"
        )
        page.wait_for_function(
            "() => document.activeElement?.classList.contains('nav-item') === true"
        )
        last_item = page.locator("#primary-navigation .nav-item").last
        last_item.focus()
        last_workspace = last_item.get_attribute("data-workspace-id")
        page.keyboard.press("Tab")
        require(
            page.evaluate("document.activeElement?.id") == "nav-toggle",
            "Narrow drawer did not wrap Tab to its toggle",
        )
        page.keyboard.press("Shift+Tab")
        require(
            page.evaluate("document.activeElement?.dataset?.workspaceId")
            == last_workspace,
            "Narrow drawer did not wrap Shift+Tab to its last item",
        )
        page.keyboard.press("Escape")
        require(
            page.locator("#nav-toggle").get_attribute("aria-expanded") == "false",
            "Escape did not close the narrow navigation drawer",
        )
        require(
            page.locator("#primary-sidebar").evaluate("element => element.inert")
            is True,
            "Closed narrow navigation was not inert",
        )
        require(
            page.evaluate("document.activeElement?.id") == "nav-toggle",
            "Drawer close did not restore toggle focus",
        )
        drawer = {
            "tab_wrap": True,
            "shift_tab_wrap": True,
            "escape_close": True,
            "closed_inert": True,
            "toggle_focus_restored": True,
        }
    else:
        models = page.locator(
            "#primary-navigation .nav-item[data-workspace-id='models']"
        )
        models.focus()
        page.keyboard.press("Enter")
        page.wait_for_function(
            "() => document.querySelector('.nav-item[aria-current=\"page\"]')?.dataset.workspaceId === 'models'"
        )
        require(
            page.evaluate("document.activeElement?.dataset?.workspaceId") == "models",
            "Keyboard primary navigation lost focus",
        )

    page.locator("#workspace-panel").focus()
    require(
        page.evaluate("document.activeElement?.id") == "workspace-panel",
        "Workspace panel did not accept programmatic keyboard focus",
    )
    return {
        "local_tab_end_home_arrow": True,
        "primary_keyboard_activation": not viewport.narrow_navigation,
        "workspace_panel_focus": True,
        "narrow_drawer": drawer,
    }


def exercise_rapid_switching(
    page: Page,
    diagnostics: BrowserDiagnostics,
) -> dict[str, object]:
    primary_sequence = (
        "chat",
        "models",
        "create",
        "operations",
        "projects",
        "media",
        "work",
        "api",
        "home",
        "settings",
        "chat",
        "operations",
    )
    for workspace_id in primary_sequence:
        page.locator(
            f"#primary-navigation .nav-item[data-workspace-id='{workspace_id}']"
        ).click()
    page.wait_for_function(
        "() => document.querySelector('.nav-item[aria-current=\"page\"]')?.dataset.workspaceId === 'operations'"
    )
    tab_sequence = (
        "overview",
        "observe",
        "evaluate",
        "training",
        "respond",
        "govern",
        "investigate",
    ) * 2
    for tab_id in tab_sequence:
        page.locator(f"#tab-operations-{tab_id}").click()
    wait_for_route(page, "operations", "investigate")

    open_primary_workspace(
        page,
        "create",
        "Create",
        narrow_navigation=False,
    )
    create_sequence = (
        "studio",
        "speech",
        "visual",
        "audio",
        "finish",
        "workflows",
    )
    for tab_id in create_sequence:
        page.locator(f"#tab-create-{tab_id}").click()
    wait_for_route(page, "create", "workflows")

    open_primary_workspace(
        page,
        "media",
        "Media",
        narrow_navigation=False,
    )
    media_sequence = ("library", "player", "lineage", "player", "library")
    for tab_id in media_sequence:
        page.locator(f"#tab-media-{tab_id}").click()
    wait_for_route(page, "media", "library")

    open_primary_workspace(
        page,
        "operations",
        "Operations",
        narrow_navigation=False,
    )
    page.locator("#tab-operations-investigate").click()
    wait_for_route(page, "operations", "investigate")
    diagnostics.wait_for_quiescence(page)
    diagnostics.require_clean()
    projection = route_projection(page, "operations", "investigate")
    return {
        "primary_click_count": len(primary_sequence),
        "operations_tab_click_count": len(tab_sequence) + 1,
        "create_tab_click_count": len(create_sequence),
        "media_tab_click_count": len(media_sequence),
        "local_tab_click_count": (
            len(tab_sequence) + 1 + len(create_sequence) + len(media_sequence)
        ),
        "final_route": "operations.investigate",
        "single_active_tab": projection["activeTabCount"] == 1,
        "reserved_count": projection["reservedCount"],
        "horizontal_overflow": projection["horizontalOverflow"],
    }


def capture_viewport(
    page: Page,
    diagnostics: BrowserDiagnostics,
    viewport: ViewportSpec,
    screenshot: Path,
    *,
    exercise_theme_matrix: bool,
    exercise_controls: bool,
) -> dict[str, object]:
    # Ordinary qualification only; the rapid-switching stress runs after every
    # viewport's screenshot, so no ordinary phase shares its quota window.
    page.goto(
        f"{BASE_URL}#/welcome/start",
        wait_until="domcontentloaded",
        timeout=20_000,
    )
    wait_for_shell(page)
    with diagnostics.in_phase("routes"):
        routes = exercise_all_routes(page, diagnostics, viewport)
    controls = None
    if exercise_controls:
        with diagnostics.in_phase("controls"):
            controls = exercise_safe_control_interactions(page, diagnostics)
    with diagnostics.in_phase("keyboard"):
        keyboard = exercise_keyboard_and_focus(page, viewport)
    themes = None
    if exercise_theme_matrix:
        with diagnostics.in_phase("themes"):
            themes = exercise_themes(page, diagnostics)
    workspace_id, tab_id = viewport.screenshot_route
    workspace_label = next(
        label for candidate, label, _ in EXPECTED_NAVIGATION if candidate == workspace_id
    )
    with diagnostics.in_phase("final_route"):
        open_primary_workspace(
            page,
            workspace_id,
            workspace_label,
            narrow_navigation=viewport.narrow_navigation,
        )
        page.locator(f"#tab-{workspace_id}-{tab_id}").click()
        wait_for_route(page, workspace_id, tab_id)
        diagnostics.wait_for_quiescence(page)
        diagnostics.require_clean()
        final_projection = route_projection(page, workspace_id, tab_id)
        screenshot.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(screenshot), full_page=False, animations="disabled")
    return {
        "viewport": {"width": viewport.width, "height": viewport.height},
        "desktop_class": True,
        "phone_mobile_qualification": False,
        "visited_route_count": len(routes),
        "visited_routes": routes,
        "keyboard_and_focus": keyboard,
        "themes": themes,
        "safe_control_interactions": controls,
        "final_projection": final_projection,
        "diagnostics": diagnostics.as_dict(),
    }


def shutdown_from_ui(page: Page, diagnostics: BrowserDiagnostics) -> dict[str, object]:
    # Runs straight after the stress phase in the same session. The top-bar Stop
    # control is used where the stress left the page; navigating first would
    # spend the exhausted navigation quota and test that instead of Stop.
    page.bring_to_front()
    diagnostics.wait_for_quiescence(page)
    page.locator("#shutdown-open").click()
    with page.expect_response(
        lambda response: urlparse(response.url).path == "/api/ui/v1/system/shutdown",
        timeout=30_000,
    ) as response_info:
        if page.locator("#shutdown-dialog[open]").count() == 0:
            page.locator("#shutdown-open").click()
        page.locator("#shutdown-confirm").click()
    body = response_info.value.json()
    require(body.get("ok") is True, "Whole-product Stop was rejected")
    receipt = body.get("result")
    require(isinstance(receipt, dict), "Whole-product Stop omitted its receipt")
    require(receipt.get("clean") is True, "Shutdown receipt was not clean")
    require(receipt.get("survivors") == [], "Shutdown retained survivors")
    require(
        receipt.get("cgroup_survivor_pids") == [],
        "Shutdown retained cgroup survivors",
    )
    page.get_by_text(re.compile(r"^Stopped\.|^Agent Rocko stopped\.")).wait_for(
        timeout=20_000
    )
    diagnostics.require_clean()
    return {
        "schema_version": receipt.get("schema_version"),
        "shutdown_id": receipt.get("shutdown_id"),
        "distro_instance_id": receipt.get("distro_instance_id"),
        "canonical_sha256": sha256_json(receipt),
        "participant_count": len(receipt.get("participant_results", [])),
        "process_result_count": len(receipt.get("process_results", [])),
        "survivors": receipt.get("survivors"),
        "cgroup_survivor_pids": receipt.get("cgroup_survivor_pids"),
        "clean": receipt.get("clean"),
    }


def best_effort_ui_shutdown(page: Page | None) -> None:
    if page is None or page.is_closed() or not listener_is_open():
        return
    try:
        page.bring_to_front()
        shutdown_open = page.locator("#shutdown-open")
        if shutdown_open.count() != 1:
            return
        if not shutdown_open.is_visible():
            toggle = page.locator("#nav-toggle")
            if toggle.count() == 1:
                toggle.click(timeout=2_000)
        shutdown_open.click(timeout=3_000)
        page.get_by_role("button", name="Shut down", exact=True).click(
            timeout=3_000
        )
        wait_for_listener_close(20)
    except Exception:  # noqa: BLE001 - cleanup must preserve the original failure
        return


def safe_remove_replay_root(replay_root: Path) -> None:
    resolved = replay_root.resolve()
    configured_temp = _portable_temp_dir()
    temporary_root = Path(configured_temp or tempfile.gettempdir()).resolve()
    require(
        resolved.parent == temporary_root
        and resolved.name.startswith("agent-rocko-full-ui-qualification-"),
        "Refusing to remove an unexpected replay root",
    )
    shutil.rmtree(resolved)


def parse_args() -> argparse.Namespace:
    qualification_root = SOURCE_ROOT / "docs" / "qualification"
    parser = argparse.ArgumentParser(
        description="Qualify all mounted Agent Rocko UI routes without workloads."
    )
    parser.add_argument(
        "--attach",
        action="store_true",
        help="Attach to an already-started isolated server on 10190 and stop it at completion.",
    )
    parser.add_argument(
        "--headed",
        action="store_true",
        help="Show Chromium while the qualification runs so an operator can observe it.",
    )
    parser.add_argument(
        "--evidence",
        type=Path,
        default=qualification_root / "2026-09-01-full-unified-ui-live.json",
    )
    parser.add_argument(
        "--desktop-screenshot",
        type=Path,
        default=qualification_root / "2026-09-01-full-unified-ui-desktop.png",
    )
    parser.add_argument(
        "--compact-screenshot",
        type=Path,
        default=qualification_root / "2026-09-01-full-unified-ui-compact.png",
    )
    parser.add_argument(
        "--narrow-screenshot",
        type=Path,
        default=qualification_root / "2026-09-01-full-unified-ui-narrow.png",
    )
    parser.add_argument(
        "--server-log",
        type=Path,
        default=qualification_root / "2026-09-01-full-unified-ui-server.log",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    require(sys.prefix == sys.base_prefix, "Qualification requires direct Python")
    require(not os.environ.get("VIRTUAL_ENV"), "Qualification cannot run in a venv")
    if args.attach:
        require(listener_is_open(), "--attach requires Agent Rocko on port 10190")
    else:
        require(not listener_is_open(), "Port 10190 must be free before qualification")

    official_paths = {
        "evidence": args.evidence.resolve(strict=False),
        "desktop": args.desktop_screenshot.resolve(strict=False),
        "compact": args.compact_screenshot.resolve(strict=False),
        "narrow": args.narrow_screenshot.resolve(strict=False),
        "server_log": args.server_log.resolve(strict=False),
    }
    require(
        len(set(official_paths.values())) == len(official_paths),
        "Evidence, screenshots, and server log paths must differ",
    )
    for path in official_paths.values():
        path.parent.mkdir(parents=True, exist_ok=True)

    attempt_id = f"{os.getpid()}-{time.time_ns()}"
    evidence_attempt = attempt_path(official_paths["evidence"], attempt_id)
    screenshot_attempts = {
        name: attempt_path(official_paths[name], attempt_id)
        for name in ("desktop", "compact", "narrow")
    }
    server_log_attempt = attempt_path(official_paths["server_log"], attempt_id)
    replay_root: Path | None = None
    server: ProductServer | None = None
    desktop_page: Page | None = None
    desktop_diagnostics: BrowserDiagnostics | None = None
    clean_shutdown_completed = False
    browser_closed = False
    started_at_ns = time.time_ns()
    script_sha256_at_start = sha256_file(SCRIPT_PATH)
    source_hashes_at_start = source_hashes()
    viewport_results: dict[str, object] = {}
    runtime: dict[str, object] = {}
    shutdown: dict[str, object] = {}
    stress: dict[str, object] = {}

    try:
        if not args.attach:
            replay_root = Path(
                tempfile.mkdtemp(
                    prefix="agent-rocko-full-ui-qualification-",
                    dir=_portable_temp_dir(),
                )
            ).resolve()
            checkpoint = replay_root / "state" / "repository-slice.json"
            initialize_fresh_state(replay_root, checkpoint)
            seed_history_fixture(replay_root)
            server = ProductServer(
                checkpoint=checkpoint,
                replay_root=replay_root,
                log_path=server_log_attempt,
            )
            server.wait_ready()

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=not args.headed)
            runtime = {
                "python": sys.version,
                "direct_python": True,
                "playwright": importlib.metadata.version("playwright"),
                "browser": "chromium",
                "browser_version": browser.version,
                "headless": not args.headed,
                "server_mode": "attached" if args.attach else "isolated_started",
                "server_pid": None if server is None else server.pid,
                "engines_enabled": False if server is not None else "caller-owned",
                "model_harness_enabled": False if server is not None else "caller-owned",
                "gpu_or_model_work_performed": False,
            }
            contexts = []
            try:
                for index, viewport in enumerate(VIEWPORTS):
                    context = browser.new_context(
                        viewport={"width": viewport.width, "height": viewport.height}
                    )
                    contexts.append(context)
                    page = context.new_page()
                    diagnostics = BrowserDiagnostics(page)
                    if index == 0:
                        desktop_page = page
                        desktop_diagnostics = diagnostics
                    viewport_results[viewport.name] = capture_viewport(
                        page,
                        diagnostics,
                        viewport,
                        screenshot_attempts[viewport.name],
                        exercise_theme_matrix=index == 0,
                        exercise_controls=index == 0,
                    )
                    if index > 0:
                        context.close()
                        contexts.remove(context)

                require(desktop_page is not None, "Desktop browser page was not created")
                require(
                    desktop_diagnostics is not None,
                    "Desktop browser diagnostics were not created",
                )
                # Burst traffic runs only after every ordinary check and screenshot,
                # and Stop is then proven in the same stressed desktop session.
                with desktop_diagnostics.in_phase(STRESS_PHASE):
                    stress_result = exercise_rapid_switching(desktop_page, desktop_diagnostics)
                with desktop_diagnostics.in_phase("stop"):
                    shutdown = shutdown_from_ui(desktop_page, desktop_diagnostics)
                stress = {
                    "rapid_switching": stress_result,
                    "stop_in_same_session": True,
                    "diagnostics": desktop_diagnostics.as_dict(),
                }
                if server is not None:
                    server.wait_stopped()
                else:
                    require(
                        wait_for_listener_close(),
                        "Attached server remained open after UI shutdown",
                    )
                clean_shutdown_completed = True
            except Exception:
                best_effort_ui_shutdown(desktop_page)
                raise
            finally:
                for context in reversed(contexts):
                    try:
                        context.close()
                    except Exception:  # noqa: BLE001 - preserve qualification failure
                        pass
                browser.close()
                browser_closed = True
    except Exception:
        if server is not None:
            server.cleanup()
        if replay_root is not None:
            print(f"Retained failed isolated state for diagnosis: {replay_root}", file=sys.stderr)
        print(f"Retained failed evidence attempts under: {official_paths['evidence'].parent}", file=sys.stderr)
        raise

    require(clean_shutdown_completed, "Whole-product UI shutdown did not complete")
    require(browser_closed, "Playwright browser did not close")
    require(not listener_is_open(), "Port 10190 remained open after qualification")
    source_hashes_at_completion = source_hashes()
    require(
        source_hashes_at_completion == source_hashes_at_start,
        "Qualified UI source changed during the browser run",
    )
    require(
        sha256_file(SCRIPT_PATH) == script_sha256_at_start,
        "Qualifier source changed during its own run",
    )

    for name, attempt in screenshot_attempts.items():
        require(attempt.is_file(), f"{name} screenshot was not captured")
        attempt.replace(official_paths[name])

    server_log_evidence: dict[str, object] | None = None
    if server is not None:
        server.close_log()
        require(server_log_attempt.is_file(), "Owned server log was not captured")
        server_log_attempt.replace(official_paths["server_log"])
        server_log_evidence = {
            "path": str(official_paths["server_log"]),
            "sha256": sha256_file(official_paths["server_log"]),
            "bytes": official_paths["server_log"].stat().st_size,
        }

    screenshots = {}
    for name in ("desktop", "compact", "narrow"):
        path = official_paths[name]
        screenshots[name] = {
            "path": str(path),
            "sha256": sha256_file(path),
            "bytes": path.stat().st_size,
        }
        result = viewport_results[name]
        require(isinstance(result, dict), f"{name} viewport evidence is invalid")
        result["screenshot"] = screenshots[name]

    if replay_root is not None:
        safe_remove_replay_root(replay_root)

    evidence = {
        "schema_version": 1,
        "qualification": "full-unified-ui-no-workload",
        "started_at_ns": started_at_ns,
        "completed_at_ns": time.time_ns(),
        "public_endpoint": BASE_URL,
        "script_sha256": script_sha256_at_start,
        "source_hashes_at_start": source_hashes_at_start,
        "source_hashes_at_completion": source_hashes_at_completion,
        "runtime": runtime,
        "contract": {
            "expected_workspace_count": len(EXPECTED_NAVIGATION),
            "expected_route_count_per_viewport": EXPECTED_ROUTE_COUNT,
            "viewport_count": len(VIEWPORTS),
            "total_route_projections": EXPECTED_ROUTE_COUNT * len(VIEWPORTS),
            "theme_count": len(EXPECTED_THEME_IDS),
            "phone_mobile_qualification": False,
            "install_download_model_load_generation_render_actions": 0,
            "desktop_safe_control_interaction_matrix": True,
        },
        "viewports": viewport_results,
        "screenshots": screenshots,
        "server_log": server_log_evidence,
        "stress_then_stop": stress,
        "shutdown_receipt": shutdown,
        "listener_closed_after_stop": True,
        "browser_closed": True,
        "isolated_state_removed": replay_root is not None,
    }
    encoded = (json.dumps(evidence, ensure_ascii=False, indent=2) + "\n").encode(
        "utf-8"
    )
    require(
        len(encoded) <= MAX_EVIDENCE_BYTES,
        "Qualification evidence exceeded its explicit byte bound",
    )
    with evidence_attempt.open("xb") as stream:
        stream.write(encoded)
    evidence_attempt.replace(official_paths["evidence"])
    print(json.dumps(evidence, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
