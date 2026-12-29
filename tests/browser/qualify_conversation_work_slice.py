from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from playwright.sync_api import Page, sync_playwright


HOST = "127.0.0.1"
PUBLIC_PORT = 10190
BASE_URL = f"http://{HOST}:{PUBLIC_PORT}/"
COMPLETED_PROMPT = "QUALIFY_COMPLETED_STREAM_OVER_128_EVENTS"
CANCELLED_PROMPT = "QUALIFY_EXPLICIT_VISIBLE_STOP"
COMPLETED_STREAM_EVENTS = 150
MAX_EVIDENCE_BYTES = 256 * 1024
EXPECTED_READ_CANCEL_PATHS = (
    "/api/ui/v1/product/state",
    "/api/ui/v1/orchestrators",
    "/api/ui/v1/canvases",
)
SCRIPT_PATH = Path(__file__).resolve()
SOURCE_ROOT = SCRIPT_PATH.parents[2]
QUALIFIED_SOURCE_FILES = (
    "src/agent_rocko/ui/index.html",
    "src/agent_rocko/ui/app.js",
    "src/agent_rocko/ui/app.css",
    "src/agent_rocko/ui/application-client.js",
    "src/agent_rocko/ui/conversation-client.js",
    "src/agent_rocko/ui/orchestrator-client.js",
    "src/agent_rocko/ui/product-state-client.js",
    "src/agent_rocko/ui/work-view-model.js",
    "src/agent_rocko/served_ui.py",
    "src/agent_rocko/first_party_ui.py",
    "src/agent_rocko/application_service_http.py",
    "src/agent_rocko/orchestrator_application_services.py",
    "src/agent_rocko/orchestrator_fabric.py",
    "src/agent_rocko/harness_event_store.py",
    "src/agent_rocko/model_harness_runtime.py",
    "src/agent_rocko/model_provider.py",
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


def source_hashes() -> dict[str, str]:
    return {
        relative: sha256_file(SOURCE_ROOT / relative)
        for relative in QUALIFIED_SOURCE_FILES
    }


def attempt_path(path: Path, attempt_id: str) -> Path:
    return path.with_name(f"{path.stem}.attempt-{attempt_id}{path.suffix}")


def listener_is_open(port: int = PUBLIC_PORT) -> bool:
    try:
        with socket.create_connection((HOST, port), timeout=0.2):
            return True
    except OSError:
        return False


def wait_for_listener_close(timeout_seconds: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if not listener_is_open():
            return True
        time.sleep(0.05)
    return not listener_is_open()


class FixtureState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.request_modes: list[str] = []
        self.completed_events_emitted = 0
        self.slow_events_emitted = 0
        self.completed_started = threading.Event()
        self.slow_started = threading.Event()
        self.slow_disconnected = threading.Event()

    def begin(self, mode: str) -> None:
        with self.lock:
            self.request_modes.append(mode)
        if mode == "completed":
            self.completed_started.set()
        elif mode == "slow":
            self.slow_started.set()

    def emitted(self, mode: str) -> None:
        with self.lock:
            if mode == "completed":
                self.completed_events_emitted += 1
            elif mode == "slow":
                self.slow_events_emitted += 1

    def snapshot(self) -> dict[str, object]:
        with self.lock:
            return {
                "request_count": len(self.request_modes),
                "request_modes": list(self.request_modes),
                "completed_events_emitted": self.completed_events_emitted,
                "slow_events_emitted": self.slow_events_emitted,
                "slow_disconnect_observed": self.slow_disconnected.is_set(),
            }


class FixtureHttpServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, state: FixtureState) -> None:
        self.fixture_state = state
        super().__init__((HOST, 0), FixtureHandler)


class FixtureHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "AgentRockoQualificationFixture/1"
    sys_version = ""

    @property
    def state(self) -> FixtureState:
        return self.server.fixture_state  # type: ignore[attr-defined,no-any-return]

    def log_message(self, *_args: object) -> None:
        return

    def _json_error(self, status: int, code: str) -> None:
        body = json.dumps(
            {
                "error": {
                    "code": code,
                    "message": "qualification fixture rejected input",
                }
            },
            separators=(",", ":"),
        ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _sse_headers(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def _event(self, payload: object) -> None:
        encoded = json.dumps(
            payload,
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
        self.wfile.write(b"data: " + encoded + b"\n\n")
        self.wfile.flush()

    def _completed_stream(self) -> None:
        self._sse_headers()
        for index in range(COMPLETED_STREAM_EVENTS):
            payload: dict[str, object] = {
                "model": "qualification-observed-model",
                "choices": [
                    {
                        "delta": {"content": f"chunk-{index:03d}|"},
                        "finish_reason": (
                            "stop" if index == COMPLETED_STREAM_EVENTS - 1 else None
                        ),
                    }
                ],
            }
            if index == COMPLETED_STREAM_EVENTS - 1:
                payload["usage"] = {
                    "prompt_tokens": 4,
                    "completion_tokens": COMPLETED_STREAM_EVENTS,
                    "total_tokens": COMPLETED_STREAM_EVENTS + 4,
                }
            self._event(payload)
            self.state.emitted("completed")
            time.sleep(0.012)
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    def _slow_stream(self) -> None:
        self._sse_headers()
        try:
            for index in range(10_000):
                self._event(
                    {
                        "model": "qualification-observed-model",
                        "choices": [
                            {
                                "delta": {"content": f"slow-{index:04d}|"},
                                "finish_reason": None,
                            }
                        ],
                    }
                )
                self.state.emitted("slow")
                time.sleep(0.02)
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.state.slow_disconnected.set()

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler contract
        if self.path != "/v1/chat/completions":
            self._json_error(404, "route_not_found")
            return
        raw_length = self.headers.get("Content-Length")
        try:
            length = int(raw_length or "")
        except ValueError:
            self._json_error(400, "invalid_content_length")
            return
        if not 1 <= length <= 1024 * 1024:
            self._json_error(413, "request_too_large")
            return
        try:
            payload = json.loads(self.rfile.read(length))
        except (UnicodeError, json.JSONDecodeError):
            self._json_error(400, "invalid_json")
            return
        if not isinstance(payload, dict) or payload.get("stream") is not True:
            self._json_error(400, "stream_required")
            return
        messages = payload.get("messages")
        if not isinstance(messages, list):
            self._json_error(400, "messages_required")
            return
        prompts = [
            item.get("content")
            for item in messages
            if isinstance(item, dict) and item.get("role") == "user"
        ]
        prompt = prompts[-1] if prompts else None
        if prompt == COMPLETED_PROMPT:
            self.state.begin("completed")
            self._completed_stream()
            return
        if prompt == CANCELLED_PROMPT:
            self.state.begin("slow")
            self._slow_stream()
            return
        self.state.begin("unexpected")
        self._json_error(400, "unexpected_qualification_prompt")


class LoopbackFixture:
    def __init__(self) -> None:
        self.state = FixtureState()
        self.server = FixtureHttpServer(self.state)
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            name="ar-qualification-provider",
            daemon=True,
        )

    @property
    def endpoint(self) -> str:
        return f"http://{HOST}:{self.server.server_address[1]}/v1"

    def __enter__(self) -> "LoopbackFixture":
        self.thread.start()
        return self

    def __exit__(self, *_args: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)


class ProductServer:
    def __init__(
        self,
        *,
        checkpoint: Path,
        replay_root: Path,
        fixture_endpoint: str,
        instance_id: str,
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
                "AR_DISTRO_INSTANCE_ID": instance_id,
                "AR_BUILD_ID": "conversation-work-browser-qualification",
                "AR_ENABLE_EMBEDDED_ENGINES": "0",
                "AR_ENABLE_MODEL_HARNESS": "1",
                "AR_ENABLE_GLOBAL_RESOURCE_BROKER": "0",
                "AR_REQUIRE_CGROUP_V2": "0",
                "AR_HARNESS_MODEL_TIMEOUT_SECONDS": "45",
                "AR_HARNESS_WORKER_TRANSPORT": "openai_compatible",
                "AR_HARNESS_WORKER_PROVIDER_ID": "qualification.loopback.worker",
                "AR_HARNESS_WORKER_ENDPOINT": fixture_endpoint,
                "AR_HARNESS_WORKER_MODEL": "qualification-worker",
                "AR_HARNESS_WORKER_PRIVACY": "local_only",
                "AR_HARNESS_WORKER_API_KEY_ENV": "",
                "AR_HARNESS_REVIEWER_TRANSPORT": "openai_compatible",
                "AR_HARNESS_REVIEWER_PROVIDER_ID": "qualification.loopback.reviewer",
                "AR_HARNESS_REVIEWER_ENDPOINT": fixture_endpoint,
                "AR_HARNESS_REVIEWER_MODEL": "qualification-reviewer",
                "AR_HARNESS_REVIEWER_PRIVACY": "local_only",
                "AR_HARNESS_REVIEWER_API_KEY_ENV": "",
            }
        )
        self.instance_id = instance_id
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
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def wait_ready(self, timeout_seconds: float = 45.0) -> None:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            code = self.process.poll()
            if code is not None:
                raise RuntimeError(
                    f"Agent Rocko exited before readiness with status {code}"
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

    def wait_stopped(self, timeout_seconds: float = 25.0) -> None:
        try:
            code = self.process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError(
                "Agent Rocko did not exit after whole-product Stop"
            ) from exc
        require(code == 0, f"Agent Rocko exited with status {code} after Stop")
        require(wait_for_listener_close(), "Port 10190 remained open after Stop")

    def cleanup(self) -> None:
        if self.process.poll() is not None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)


class BrowserDiagnostics:
    def __init__(self, page: Page) -> None:
        self.console_errors: list[str] = []
        self.page_errors: list[str] = []
        self.request_failures: list[dict[str, str]] = []
        self.expected_owned_cancellations: list[dict[str, str]] = []
        self.bad_responses: list[dict[str, object]] = []
        self.request_counts: Counter[str] = Counter()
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
            self.console_errors.append(self._bounded(message.text))

    def _page_error(self, error: object) -> None:
        self.page_errors.append(self._bounded(error))

    def _request(self, request: Any) -> None:
        path = urlparse(request.url).path
        if path.startswith("/api/"):
            self.request_counts[path] += 1
            self.active_api_requests.add(request)

    def _request_finished(self, request: Any) -> None:
        self.active_api_requests.discard(request)

    def _request_failed(self, request: Any) -> None:
        self.active_api_requests.discard(request)
        failure = self._bounded(request.failure or "unknown failure")
        detail = {
            "method": request.method,
            "path": urlparse(request.url).path,
            "failure": failure,
        }
        expected_read_cancel = (
            detail["method"] == "GET"
            and failure == "net::ERR_ABORTED"
            and detail["path"].startswith(EXPECTED_READ_CANCEL_PATHS)
        )
        expected_chat_stream_close = (
            detail["method"] == "POST"
            and detail["path"] == "/api/ui/v1/orchestrators/chat"
            and failure == "net::ERR_ABORTED"
        )
        if expected_read_cancel or expected_chat_stream_close:
            self.expected_owned_cancellations.append(detail)
        else:
            self.request_failures.append(detail)

    def _response(self, response: Any) -> None:
        if response.status >= 400:
            self.bad_responses.append(
                {"status": response.status, "path": urlparse(response.url).path}
            )

    def require_clean(self) -> None:
        require(
            not self.console_errors, f"Browser console errors: {self.console_errors}"
        )
        require(not self.page_errors, f"Browser page errors: {self.page_errors}")
        require(
            not self.request_failures,
            f"Browser request failures: {self.request_failures}",
        )
        require(not self.bad_responses, f"HTTP failures: {self.bad_responses}")
        require(
            len(self.expected_owned_cancellations) <= 16,
            "Owned stale-read and finite-stream cancellation count exceeded its bound",
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "console_errors": list(self.console_errors),
            "page_errors": list(self.page_errors),
            "request_failures": list(self.request_failures),
            "bad_responses": list(self.bad_responses),
            "expected_owned_cancellations": list(self.expected_owned_cancellations),
            "request_counts": dict(sorted(self.request_counts.items())),
        }


def wait_for_api_quiescence(
    page: Page,
    diagnostics: BrowserDiagnostics,
    timeout_seconds: float = 5.0,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if not diagnostics.active_api_requests:
            return
        page.wait_for_timeout(50)
    raise AssertionError("First-party API requests did not become quiescent")


def open_master_conversation(page: Page, *, expected_turns: int) -> dict[str, str]:
    page.goto(
        f"{BASE_URL}#/chat/conversation",
        wait_until="domcontentloaded",
        timeout=20_000,
    )
    page.get_by_text("Ready", exact=True).first.wait_for(timeout=20_000)
    selector = page.get_by_label("Selected orchestrator", exact=True)
    page.wait_for_function(
        "document.querySelector('select.orchestrator-select')?.options.length >= 1",
        timeout=20_000,
    )
    selector.select_option("rocko")
    heading = page.locator(".conversation-heading h2")
    heading.wait_for(timeout=20_000)
    require(
        (heading.text_content() or "").strip() == "Rocko", "Master heading is wrong"
    )
    identity = (page.locator(".conversation-heading p").text_content() or "").strip()
    match = re.search(r"session\s+([A-Za-z0-9._:/-]+)", identity)
    require(
        match is not None, "Master conversation did not expose its session identity"
    )
    page.wait_for_function(
        "expected => document.querySelectorAll('.conversation-turn:not(.conversation-turn-live)').length === expected",
        arg=expected_turns,
        timeout=20_000,
    )
    prompt = page.get_by_label("Message Rocko", exact=True)
    prompt.wait_for(state="visible", timeout=10_000)
    page.wait_for_function(
        "() => !document.querySelector('#conversation-prompt')?.disabled",
        timeout=20_000,
    )
    require(selector.input_value() == "rocko", "Master orchestrator was not selected")
    return {"capsule_id": "rocko", "session_id": match.group(1)}


def complete_large_streamed_turn(
    page: Page,
    fixture: LoopbackFixture,
) -> dict[str, object]:
    prompt = page.get_by_label("Message Rocko", exact=True)
    prompt.fill(COMPLETED_PROMPT)
    page.get_by_role("button", name="Send", exact=True).click()
    require(
        fixture.state.completed_started.wait(5),
        "Deterministic completed provider request did not start",
    )
    page.locator(".conversation-turn-live").wait_for(timeout=10_000)
    page.wait_for_function(
        """minimum => {
          const text = document.querySelector(
            '.conversation-turn-live .conversation-message.assistant .conversation-message-meta'
          )?.textContent || '';
          const match = text.match(/([0-9,]+) events/);
          return match !== null && Number(match[1].replaceAll(',', '')) >= minimum;
        }""",
        arg=129,
        timeout=20_000,
    )
    observed_events = page.locator(
        ".conversation-turn-live .conversation-message.assistant .conversation-message-meta"
    ).evaluate(
        "element => Number((element.textContent.match(/([0-9,]+) events/)?.[1] || '0').replaceAll(',', ''))"
    )
    page.wait_for_function(
        """prompt => {
          const turns = Array.from(document.querySelectorAll(
            '.conversation-turn:not(.conversation-turn-live)'
          ));
          return turns.length === 1 &&
            turns[0].querySelector('.conversation-message.user .conversation-message-content')?.textContent === prompt &&
            turns[0].querySelector('.conversation-message.assistant') !== null;
        }""",
        arg=COMPLETED_PROMPT,
        timeout=30_000,
    )
    turn = page.locator(".conversation-turn:not(.conversation-turn-live)").first
    request_id = turn.get_attribute("data-request-id")
    assistant = (
        turn.locator(
            ".conversation-message.assistant .conversation-message-content"
        ).text_content()
        or ""
    )
    expected = "".join(
        f"chunk-{index:03d}|" for index in range(COMPLETED_STREAM_EVENTS)
    )
    require(request_id is not None, "Completed turn lost its request identity")
    require(
        assistant == expected, "Completed UI transcript differs from provider output"
    )
    require(observed_events >= 129, "UI did not visibly pass the former 128-event cap")
    require(
        fixture.state.completed_events_emitted == COMPLETED_STREAM_EVENTS,
        "Fixture did not emit its exact completed event count",
    )
    return {
        "request_id": request_id,
        "visible_stream_events_observed": observed_events,
        "provider_stream_events": fixture.state.completed_events_emitted,
        "assistant_sha256": hashlib.sha256(assistant.encode("utf-8")).hexdigest(),
        "assistant_bytes": len(assistant.encode("utf-8")),
    }


def cancel_slow_turn(
    page: Page,
    fixture: LoopbackFixture,
) -> dict[str, object]:
    prompt = page.get_by_label("Message Rocko", exact=True)
    prompt.fill(CANCELLED_PROMPT)
    page.get_by_role("button", name="Send", exact=True).click()
    require(
        fixture.state.slow_started.wait(5),
        "Deterministic slow provider request did not start",
    )
    live = page.locator(".conversation-turn-live")
    live.wait_for(timeout=10_000)
    request_id = live.get_attribute("data-request-id")
    require(request_id is not None, "Slow turn lost its request identity")
    stop = page.locator(".conversation-actions").get_by_role(
        "button", name="Stop", exact=True
    )
    page.wait_for_function(
        "() => !document.querySelector('[data-focus-key=\"conversation.stop\"]')?.disabled",
        timeout=10_000,
    )
    stop.click()
    require(
        fixture.state.slow_disconnected.wait(10),
        "Cancelled provider connection did not close",
    )
    cancelled = page.locator(f'.conversation-turn[data-request-id="{request_id}"]')
    refreshes_after_stop = 0
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        state = cancelled.locator(".conversation-turn-state strong")
        if (
            state.count() == 1
            and (state.text_content() or "").strip() == "Turn cancelled"
        ):
            break
        refresh = page.locator("[data-focus-key='conversation.refresh']")
        if refresh.count() == 1 and refresh.is_enabled():
            refresh.click()
            refreshes_after_stop += 1
        page.wait_for_timeout(200)
    else:
        raise AssertionError(
            "Visible Stop never reconciled to canonical cancelled truth"
        )
    page.wait_for_function(
        """() => {
          const phase = document.querySelector('.conversation-actions [role=status]');
          const stop = document.querySelector('[data-focus-key="conversation.stop"]');
          return phase?.textContent === 'Ready' && stop?.disabled === true;
        }""",
        timeout=20_000,
    )
    page.wait_for_timeout(300)
    require(
        page.locator(".conversation-turn:not(.conversation-turn-live)").count() == 2,
        "Canonical transcript did not retain exactly two qualified turns",
    )
    require(
        (
            cancelled.locator(
                ".conversation-message.user .conversation-message-content"
            ).text_content()
            or ""
        )
        == CANCELLED_PROMPT,
        "Cancelled canonical turn lost its exact user message",
    )
    require(
        cancelled.locator(".conversation-message.assistant").count() == 0,
        "Cancelled canonical turn falsely retained a completed assistant message",
    )
    return {
        "request_id": request_id,
        "canonical_status": "cancelled",
        "provider_events_before_disconnect": fixture.state.slow_events_emitted,
        "provider_disconnect_observed": fixture.state.slow_disconnected.is_set(),
        "visible_refreshes_after_stop": refreshes_after_stop,
    }


def state_list(section_selector: str, page: Page) -> dict[str, str]:
    return page.locator(f"{section_selector} .state-list > div").evaluate_all(
        """rows => Object.fromEntries(rows.map(row => [
          row.querySelector('dt')?.textContent?.trim() || '',
          row.querySelector('dd')?.textContent?.trim() || ''
        ]))"""
    )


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


def exercise_work_views(page: Page) -> dict[str, object]:
    page.get_by_role("button", name="Open Work", exact=True).click()
    active_tab = page.get_by_role("tab", name="Active", exact=True)
    active_tab.wait_for(timeout=10_000)
    active_tab.click()
    page.get_by_role(
        "heading", name="Tasks", exact=True
    ).wait_for(timeout=10_000)
    page.get_by_role("heading", name="Tasks on this page", exact=True).wait_for(
        timeout=10_000
    )
    require(
        page.locator(".reserved-card").count() == 0,
        "Work Active rendered a reserved placeholder",
    )
    active = state_list("section[aria-labelledby='work-active-summary-title']", page)
    require("Summaries on this page" in active, "Work Active omitted page-only truth")
    require(
        "Provider health" in active and active["Provider health"] != "",
        "Work Active omitted provider health",
    )

    page.get_by_role("tab", name="Agents", exact=True).click()
    page.get_by_role(
        "heading", name="Your agents", exact=True
    ).wait_for(timeout=10_000)
    page.get_by_role("heading", name="Agents and their team leaders", exact=True).wait_for(
        timeout=10_000
    )
    master = page.locator(".capsule-card").filter(
        has=page.locator(".work-card-id", has_text="Rocko")
    )
    master.wait_for(timeout=20_000)
    require(master.count() == 1, "Work Agents did not render one Rocko coordinator")
    require(
        (master.locator(".work-card-label").text_content() or "").strip()
        == "Coordinator",
        "Rocko was not labelled as the coordinator",
    )
    master_metadata = master.locator(".work-card-meta > div").evaluate_all(
        """rows => Object.fromEntries(rows.map(row => [
          row.querySelector('dt')?.textContent?.trim() || '',
          row.querySelector('dd')?.textContent?.trim() || ''
        ]))"""
    )
    require(
        master_metadata.get("Parent") == "Graph root", "Rocko parent truth is wrong"
    )
    orchestrators = state_list(
        "section[aria-labelledby='work-orchestrator-summary-title']", page
    )
    require(
        orchestrators.get("Main agent") == "Rocko"
        and orchestrators.get("Coordinator") == "rocko",
        "Work Agents coordinator summary is wrong",
    )
    return {
        "active_page": active,
        "orchestrator_page": orchestrators,
        "master": {"capsule_id": "rocko", **master_metadata},
    }


def shutdown_from_ui(page: Page, diagnostics: BrowserDiagnostics) -> dict[str, object]:
    shutdown_open = page.locator("#shutdown-open")
    if not shutdown_open.is_visible():
        page.get_by_role("button", name="Open navigation", exact=True).click()
        shutdown_open.wait_for(state="visible", timeout=5_000)
    wait_for_api_quiescence(page, diagnostics)
    shutdown_open.click()
    with page.expect_response(
        lambda response: urlparse(response.url).path == "/api/ui/v1/system/shutdown",
        timeout=25_000,
    ) as response_info:
        page.get_by_role("button", name="Shut down", exact=True).click()
    body = response_info.value.json()
    require(body.get("ok") is True, "Whole-product Stop was rejected")
    receipt = body.get("result")
    require(isinstance(receipt, dict), "Whole-product Stop omitted its receipt")
    require(receipt.get("clean") is True, "Whole-product Stop receipt was not clean")
    require(receipt.get("survivors") == [], "Whole-product Stop retained survivors")
    require(
        receipt.get("cgroup_survivor_pids") == [],
        "Whole-product Stop retained cgroup survivors",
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
        "started_at_ns": receipt.get("started_at_ns"),
        "completed_at_ns": receipt.get("completed_at_ns"),
    }


def initialize_fresh_state(replay_root: Path, checkpoint: Path) -> None:
    for child in ("state", "run", "logs", "cache", "components"):
        (replay_root / child).mkdir()
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(SOURCE_ROOT / "src")
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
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
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    require(completed.returncode == 0, "Fresh checkpoint initialization failed")
    require(checkpoint.is_file(), "Fresh checkpoint was not created")


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Qualify the served Conversation and read-only Work UI slice."
    )
    parser.add_argument("evidence", type=Path)
    parser.add_argument("desktop_screenshot", type=Path)
    parser.add_argument("mobile_screenshot", type=Path)
    return parser.parse_args()


def main() -> None:
    args = parse_arguments()
    require(sys.prefix == sys.base_prefix, "Qualification requires direct Python")
    require(not os.environ.get("VIRTUAL_ENV"), "Qualification cannot run in a venv")
    require(not listener_is_open(), "Port 10190 must be free before qualification")
    official_paths = [
        args.evidence.resolve(strict=False),
        args.desktop_screenshot.resolve(strict=False),
        args.mobile_screenshot.resolve(strict=False),
    ]
    require(len(set(official_paths)) == 3, "Evidence and screenshot paths must differ")
    for path in official_paths:
        path.parent.mkdir(parents=True, exist_ok=True)

    attempt_id = f"{os.getpid()}-{time.time_ns()}"
    evidence_attempt = attempt_path(args.evidence, attempt_id)
    desktop_attempt = attempt_path(args.desktop_screenshot, attempt_id)
    mobile_attempt = attempt_path(args.mobile_screenshot, attempt_id)
    replay_root = Path(
        tempfile.mkdtemp(
            prefix="agent-rocko-conversation-work-qualification-",
            dir=_portable_temp_dir(),
        )
    ).resolve()
    checkpoint = replay_root / "state" / "repository-slice.json"
    initialize_fresh_state(replay_root, checkpoint)

    script_sha256_at_start = sha256_file(SCRIPT_PATH)
    source_hashes_at_start = source_hashes()
    started_at_ns = time.time_ns()
    phase_one_server: ProductServer | None = None
    phase_two_server: ProductServer | None = None
    phase_one: dict[str, object] = {}
    phase_two: dict[str, object] = {}

    with LoopbackFixture() as fixture:
        try:
            phase_one_server = ProductServer(
                checkpoint=checkpoint,
                replay_root=replay_root,
                fixture_endpoint=fixture.endpoint,
                instance_id="conversation-work-qualification-phase-1",
            )
            phase_one_server.wait_ready()
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(
                    headless=True,
                    args=["--enable-precise-memory-info"],
                )
                browser_runtime = {
                    "python": sys.version,
                    "direct_python": True,
                    "playwright": importlib.metadata.version("playwright"),
                    "browser": "chromium",
                    "browser_version": browser.version,
                    "headless": True,
                }

                desktop_context = browser.new_context(
                    viewport={"width": 1440, "height": 1000}
                )
                desktop_page = desktop_context.new_page()
                desktop_diagnostics = BrowserDiagnostics(desktop_page)
                master = open_master_conversation(desktop_page, expected_turns=0)
                require(
                    desktop_page.get_by_text(
                        "This conversation is ready.", exact=True
                    ).count()
                    == 1,
                    "Fresh master conversation was not visibly empty",
                )
                completed_turn = complete_large_streamed_turn(desktop_page, fixture)
                cancelled_turn = cancel_slow_turn(desktop_page, fixture)
                work = exercise_work_views(desktop_page)
                desktop_page.get_by_role("button", name="Open Chat", exact=True).click()
                desktop_page.get_by_role("tab", name="Chat", exact=True).click()
                desktop_page.wait_for_function(
                    "() => document.querySelectorAll('.conversation-turn:not(.conversation-turn-live)').length === 2",
                    timeout=20_000,
                )
                desktop_page.screenshot(path=str(desktop_attempt), full_page=True)
                require(
                    desktop_page.evaluate(
                        "document.documentElement.scrollWidth <= window.innerWidth + 1"
                    ),
                    "Desktop shell overflowed horizontally",
                )
                desktop_diagnostics.require_clean()
                phase_one_shutdown = shutdown_from_ui(
                    desktop_page,
                    desktop_diagnostics,
                )
                desktop_context.close()
                phase_one_server.wait_stopped()
                chat_stream_closes = [
                    item
                    for item in desktop_diagnostics.expected_owned_cancellations
                    if item["method"] == "POST"
                    and item["path"] == "/api/ui/v1/orchestrators/chat"
                ]
                require(
                    len(chat_stream_closes) == 2,
                    "Phase one did not close exactly the completed and cancelled chat streams",
                )
                phase_one = {
                    "instance_id": phase_one_server.instance_id,
                    "viewport": {"width": 1440, "height": 1000},
                    "master": master,
                    "initial_hydration_turns": 0,
                    "completed_turn": completed_turn,
                    "cancelled_turn": cancelled_turn,
                    "work": work,
                    "diagnostics": desktop_diagnostics.as_dict(),
                    "screenshot": str(args.desktop_screenshot),
                    "screenshot_sha256": sha256_file(desktop_attempt),
                    "shutdown_receipt": phase_one_shutdown,
                    "listener_closed_after_stop": True,
                }

                require(
                    fixture.state.snapshot()["request_count"] == 2,
                    "Phase one made an unexpected provider request",
                )
                phase_two_server = ProductServer(
                    checkpoint=checkpoint,
                    replay_root=replay_root,
                    fixture_endpoint=fixture.endpoint,
                    instance_id="conversation-work-qualification-phase-2",
                )
                phase_two_server.wait_ready()
                mobile_context = browser.new_context(
                    viewport={"width": 390, "height": 844}
                )
                mobile_page = mobile_context.new_page()
                mobile_diagnostics = BrowserDiagnostics(mobile_page)
                restarted_master = open_master_conversation(
                    mobile_page,
                    expected_turns=2,
                )
                require(
                    restarted_master == master, "Master session changed after restart"
                )
                restarted_turns = mobile_page.locator(
                    ".conversation-turn:not(.conversation-turn-live)"
                )
                restarted_ids = restarted_turns.evaluate_all(
                    "turns => turns.map(turn => turn.dataset.requestId)"
                )
                require(
                    restarted_ids
                    == [completed_turn["request_id"], cancelled_turn["request_id"]],
                    "Restarted transcript changed durable turn identities or order",
                )
                first_assistant = (
                    restarted_turns.first.locator(
                        ".conversation-message.assistant .conversation-message-content"
                    ).text_content()
                    or ""
                )
                require(
                    hashlib.sha256(first_assistant.encode("utf-8")).hexdigest()
                    == completed_turn["assistant_sha256"],
                    "Completed assistant content changed after restart",
                )
                require(
                    (
                        restarted_turns.nth(1)
                        .locator(".conversation-turn-state strong")
                        .text_content()
                        or ""
                    ).strip()
                    == "Turn cancelled",
                    "Cancelled canonical truth did not hydrate after restart",
                )
                require(
                    fixture.state.snapshot()["request_count"] == 2,
                    "Transcript hydration replayed a provider request",
                )
                require(
                    mobile_page.evaluate(
                        "document.documentElement.scrollWidth <= window.innerWidth + 1"
                    ),
                    "Mobile shell overflowed horizontally",
                )
                shell_height = mobile_page.locator(".app-shell").evaluate(
                    "element => element.getBoundingClientRect().height"
                )
                viewport_height = mobile_page.evaluate("window.innerHeight")
                require(
                    abs(shell_height - viewport_height) <= 1,
                    "Mobile shell did not use the dynamic viewport",
                )
                sidebar = mobile_page.locator("#primary-sidebar")
                require(
                    sidebar.get_attribute("aria-hidden") == "true",
                    "Closed mobile navigation was not hidden",
                )
                require(
                    sidebar.evaluate("element => element.inert") is True,
                    "Closed mobile navigation was not inert",
                )
                mobile_page.screenshot(path=str(mobile_attempt), full_page=False)
                mobile_diagnostics.require_clean()
                phase_two_shutdown = shutdown_from_ui(
                    mobile_page,
                    mobile_diagnostics,
                )
                mobile_context.close()
                phase_two_server.wait_stopped()
                phase_two = {
                    "instance_id": phase_two_server.instance_id,
                    "viewport": {"width": 390, "height": 844},
                    "master": restarted_master,
                    "hydrated_turn_ids": restarted_ids,
                    "hydrated_statuses": ["completed", "cancelled"],
                    "provider_requests_after_hydration": fixture.state.snapshot()[
                        "request_count"
                    ],
                    "responsive": {
                        "no_horizontal_overflow": True,
                        "dynamic_viewport_height": True,
                        "closed_navigation_hidden": True,
                        "closed_navigation_inert": True,
                    },
                    "diagnostics": mobile_diagnostics.as_dict(),
                    "screenshot": str(args.mobile_screenshot),
                    "screenshot_sha256": sha256_file(mobile_attempt),
                    "shutdown_receipt": phase_two_shutdown,
                    "listener_closed_after_stop": True,
                }
                browser.close()
        finally:
            if phase_two_server is not None:
                phase_two_server.cleanup()
            if phase_one_server is not None:
                phase_one_server.cleanup()

        fixture_evidence = fixture.state.snapshot()

    require(not listener_is_open(), "Port 10190 remained open after qualification")
    require(
        fixture_evidence
        == {
            "request_count": 2,
            "request_modes": ["completed", "slow"],
            "completed_events_emitted": COMPLETED_STREAM_EVENTS,
            "slow_events_emitted": fixture_evidence["slow_events_emitted"],
            "slow_disconnect_observed": True,
        },
        "Loopback fixture observed an unexpected request lifecycle",
    )
    require(
        isinstance(fixture_evidence["slow_events_emitted"], int)
        and fixture_evidence["slow_events_emitted"] > 0,
        "Slow provider stream emitted no event before Stop",
    )
    require(
        phase_one["shutdown_receipt"]["distro_instance_id"]
        != phase_two["shutdown_receipt"]["distro_instance_id"],
        "Restart reused the stopped distro instance identity",
    )
    require(
        phase_one["shutdown_receipt"]["shutdown_id"]
        != phase_two["shutdown_receipt"]["shutdown_id"],
        "Restart replayed the prior shutdown identity",
    )

    script_sha256_at_completion = sha256_file(SCRIPT_PATH)
    source_hashes_at_completion = source_hashes()
    require(
        script_sha256_at_completion == script_sha256_at_start,
        "Qualification script changed during replay",
    )
    require(
        source_hashes_at_completion == source_hashes_at_start,
        "Qualified product source changed during replay",
    )
    result: dict[str, object] = {
        "schema_version": 1,
        "qualification": "conversation-and-read-only-work-served-ui",
        "status": "passed",
        "started_at_ns": started_at_ns,
        "completed_at_ns": time.time_ns(),
        "base_url": BASE_URL,
        "fresh_state_root": str(replay_root),
        "state_deleted_after_replay": False,
        "server_contract": {
            "command": "python -m agent_rocko.cli serve --checkpoint <fresh> --host 127.0.0.1 --port 10190",
            "public_port": PUBLIC_PORT,
            "first_party_ui_only": True,
            "model_harness": True,
            "deterministic_provider": "dynamic loopback private port",
            "global_resource_broker_h2": False,
            "embedded_engines": False,
            "provider_credentials_configured": False,
        },
        "qualification_script": {
            "path": str(SCRIPT_PATH),
            "sha256": script_sha256_at_start,
            "sha256_at_completion": script_sha256_at_completion,
            "unchanged_during_qualification": True,
        },
        "source_identity": {
            "root": str(SOURCE_ROOT),
            "files": source_hashes_at_start,
            "files_at_completion": source_hashes_at_completion,
            "unchanged_during_qualification": True,
        },
        "browser_runtime": browser_runtime,
        "provider_fixture": fixture_evidence,
        "phase_one": phase_one,
        "phase_two": phase_two,
        "final_listener_closed": True,
    }
    encoded = (
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    require(
        len(encoded) <= MAX_EVIDENCE_BYTES, "Qualification evidence exceeds its bound"
    )
    evidence_attempt.write_bytes(encoded)
    desktop_attempt.replace(args.desktop_screenshot)
    mobile_attempt.replace(args.mobile_screenshot)
    evidence_attempt.replace(args.evidence)
    print(
        json.dumps(
            {
                "status": "passed",
                "completed_stream_events": COMPLETED_STREAM_EVENTS,
                "cancelled_turn": "cancelled",
                "durable_restart_turns": 2,
                "final_listener_closed": True,
                "evidence": str(args.evidence),
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
