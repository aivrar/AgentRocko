from __future__ import annotations

import argparse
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
from typing import Any
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import Page, sync_playwright


HOST = "127.0.0.1"
PUBLIC_PORT = 10190
BASE_URL = f"http://{HOST}:{PUBLIC_PORT}/"
SCRIPT_PATH = Path(__file__).resolve()
SOURCE_ROOT = SCRIPT_PATH.parents[2]
QUALIFIED_SOURCE_FILES = (
    "src/agent_rocko/ui/index.html",
    "src/agent_rocko/ui/app.js",
    "src/agent_rocko/ui/app.css",
    "src/agent_rocko/ui/application-client.js",
    "src/agent_rocko/ui/operations-client.js",
    "src/agent_rocko/ui/operations-view-model.js",
    "src/agent_rocko/ui/product-state-client.js",
    "src/agent_rocko/served_ui.py",
    "src/agent_rocko/first_party_ui.py",
    "src/agent_rocko/application_service_http.py",
    "src/agent_rocko/orchestrator_application_services.py",
    "src/agent_rocko/observability.py",
    "src/agent_rocko/operation_debug_log.py",
    # page7 (slice 7): the failures view and what it reads.
    "src/agent_rocko/ui/work-operations-workspaces.js",
    "src/agent_rocko/log_application_services.py",
    "src/agent_rocko/log_failure.py",
)
EXPECTED_READ_CANCELLATION_PATHS = (
    "/api/ui/v1/product/state",
    "/api/ui/v1/orchestrators",
    "/api/ui/v1/operations",
    "/api/ui/v1/observability",
    "/api/ui/v1/resources",
)
FORBIDDEN_CONTROL_PATTERN = (
    r"^(approve|reject|cancel|retry|delete|unload|spawn|kill|recover)\b"
)
# page7 (slice 7): the failures view as the page words it (operations-view-model.js LOG_FAILURE_KINDS, factsText,
# LOG_SPANS). A change there is a change of what the person reads, so this script fails until it is checked again.
LOGS_PATH = "/api/ui/v1/logs"
KIND_LABELS = {
    "network": "Network", "provider": "Model service (provider)", "clock": "Timeouts (clock)",
    "process": "A program exited (process)", "input": "Bad input", "permission": "Permission",
    "resource": "Resources and limits (resource)", "internal": "Inside the app (internal)",
    "cancelled": "Cancelled", "unknown": "Unknown",
}
FACT_NAMES = {"http_status": "HTTP status", "returncode": "exit code", "signal": "signal", "limit": "limit",
              "stopped_by": "stopped by", "attempts": "attempts"}
SPAN_LABELS = ["Last 15 minutes", "Last hour", "Last 24 hours", "Pick a start and end time"]
# The fixed span choices (operations-view-model.js LOG_SPANS) a read-only run may pick by label, and the minutes each
# one asks the service for. "Pick a start and end time" is not offered: it would need times typed.
SPAN_MINUTES = {"Last 15 minutes": 15, "Last hour": 60, "Last 24 hours": 1440}
DEFAULT_SPAN = "Last 24 hours"
COUNT_GROUPS = ("by_kind", "by_code", "by_event_type", "by_component")
NO_VALUE = "(none)"
# page8 (P1, fix round, RESULT-D): the index states (log_application_services.py) that show a line in plain sight; the
# page's LOG_INDEX_STATES_SHOWN. Every other state's words stay inside "What was searched".
INDEX_STATES_SHOWN = ("behind", "waiting", "missing", "error", "unreadable", "not_running")
# What the failures view showed, read by read, kept for the evidence file of a failed run (RESULT-D: a failed run was
# blind). Filled as each value is read, before it is compared.
FOUND: dict[str, list] = {"reads": [], "expectations": []}
# The keys a log row keeps its reason code under (log_failure.CODE_KEYS), for finding a non-failure's row by its code.
CODE_KEYS = ("error_code", "failure_code", "stop_code", "code", "reason", "why", "cleanup_failure_code",
             "primary_failure_code", "assistant_error", "terminal_reason")
PARTIAL_WORDS = "Partial answer: see What was searched"
CUT_WORDS = "The search ran out of time"
TOTAL_CUT_WORDS = " Not complete: the search was cut short, so the true counts may be higher. See the warnings below."
# The page's own time formulas (operations-view-model.js logTimeText, work-operations-workspaces.js timestamp), run in
# the same browser so the text is exact; a change to either formula needs this copy changed too.
TIME_TEXTS = """(items) => items.map((item) => {
  if (item.rule === 'row') {
    const date = item.at !== null ? new Date(item.at) : new Date(item.ns === null ? NaN : Number(item.ns) / 1e6);
    return Number.isNaN(date.getTime()) ? 'Unknown time' : date.toLocaleString();
  }
  const millis = item.is_text && /^[0-9]{1,19}$/.test(item.ns) ? Number(BigInt(item.ns) / 1000000n)
    : !item.is_text && item.ns !== null ? Number(item.ns) / 1e6 : NaN;
  if (!Number.isFinite(millis)) return 'Unavailable';
  const date = new Date(millis);
  return Number.isFinite(date.getTime()) ? date.toLocaleString() : 'Unavailable';
})"""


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


def listener_is_open() -> bool:
    try:
        with socket.create_connection((HOST, PUBLIC_PORT), timeout=0.2):
            return True
    except OSError:
        return False


def wait_for_listener_close(timeout_seconds: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if not listener_is_open():
            return True
        time.sleep(0.05)
    return not listener_is_open()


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
        expected = (
            detail["method"] == "GET"
            and failure == "net::ERR_ABORTED"
            and detail["path"].startswith(EXPECTED_READ_CANCELLATION_PATHS)
        )
        if expected:
            self.expected_owned_cancellations.append(detail)
        else:
            self.request_failures.append(detail)

    def _response(self, response: Any) -> None:
        if response.status >= 400:
            self.bad_responses.append(
                {"status": response.status, "path": urlparse(response.url).path}
            )

    def require_clean(self) -> None:
        require(not self.console_errors, f"Console errors: {self.console_errors}")
        require(not self.page_errors, f"Page errors: {self.page_errors}")
        require(
            not self.request_failures,
            f"Browser request failures: {self.request_failures}",
        )
        require(not self.bad_responses, f"HTTP failures: {self.bad_responses}")
        require(
            len(self.expected_owned_cancellations) <= 20,
            "Owned finite-read cancellation count exceeded its bound",
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "console_errors": list(self.console_errors),
            "page_errors": list(self.page_errors),
            "request_failures": list(self.request_failures),
            "bad_responses": list(self.bad_responses),
            "expected_owned_cancellations": list(
                self.expected_owned_cancellations
            ),
            "request_counts": dict(sorted(self.request_counts.items())),
        }


def wait_for_api_quiescence(
    page: Page,
    diagnostics: BrowserDiagnostics,
    timeout_seconds: float = 8.0,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if not diagnostics.active_api_requests:
            return
        page.wait_for_timeout(50)
    raise AssertionError("First-party API requests did not become quiescent")


def require_no_horizontal_overflow(page: Page, label: str) -> None:
    require(
        page.evaluate(
            "document.documentElement.scrollWidth <= window.innerWidth + 1"
        ),
        f"{label} overflowed horizontally",
    )


def require_no_forbidden_controls(page: Page, label: str) -> None:
    visible_labels = page.locator("button:visible").all_text_contents()
    forbidden = [
        text.strip()
        for text in visible_labels
        if re.search(
            FORBIDDEN_CONTROL_PATTERN,
            text.strip(),
            re.IGNORECASE,
        )
    ]
    require(not forbidden, f"{label} exposed command controls: {forbidden}")


def require_active_tab_visible(page: Page, label: str) -> None:
    require(
        page.evaluate(
            """() => {
              const rail = document.querySelector('#secondary-tabs');
              const tab = rail?.querySelector('[role="tab"][aria-selected="true"]');
              if (!rail || !tab) return false;
              const railBounds = rail.getBoundingClientRect();
              const tabBounds = tab.getBoundingClientRect();
              return tabBounds.left >= railBounds.left - 1 &&
                tabBounds.right <= railBounds.right + 1;
            }"""
        ),
        f"{label} did not keep its selected tab visible",
    )


def activate_route(page: Page, route: str, heading: str) -> None:
    page.evaluate("route => { window.location.hash = route; }", route)
    page.get_by_role("heading", name=heading, exact=True).wait_for(timeout=20_000)


def exercise_desktop(
    page: Page,
    diagnostics: BrowserDiagnostics,
    screenshot: Path,
) -> dict[str, object]:
    page.goto(
        f"{BASE_URL}#/operations/overview",
        wait_until="domcontentloaded",
        timeout=20_000,
    )
    page.get_by_role(
        "heading", name="Current Agent Rocko state", exact=True
    ).wait_for(timeout=20_000)
    page.get_by_role(
        "heading", name="Donor depth, AR authority", exact=True
    ).wait_for(timeout=20_000)
    wait_for_api_quiescence(page, diagnostics)
    require_no_horizontal_overflow(page, "Desktop Operations overview")
    require_no_forbidden_controls(page, "Desktop Operations overview")

    page.get_by_role(
        "button", name="Observe workers & resources", exact=True
    ).click()
    page.get_by_role("heading", name="Operational inventory", exact=True).wait_for(
        timeout=20_000
    )
    page.wait_for_function(
        """() => {
          const rows = [...document.querySelectorAll('.operations-observe-header dt')];
          const state = rows.find((node) => node.textContent === 'Workspace state');
          return state?.nextElementSibling?.textContent !== 'loading';
        }""",
        timeout=20_000,
    )
    require(
        page.locator(".operations-observe-card").count() == 5,
        "Observe did not render four providers and one host card",
    )
    require(
        page.get_by_text("Automatic continuation", exact=True).count() == 1,
        "Observe did not expose its continuation boundary",
    )
    wait_for_api_quiescence(page, diagnostics)
    before_manual_refresh = dict(diagnostics.request_counts)
    page.get_by_role("button", name="Refresh now", exact=True).click()
    page.get_by_role("button", name="Refresh now", exact=True).wait_for(
        timeout=20_000
    )
    wait_for_api_quiescence(page, diagnostics)
    require(
        diagnostics.request_counts["/api/ui/v1/resources"]
        > before_manual_refresh.get("/api/ui/v1/resources", 0),
        "Observe manual refresh did not issue a bounded host read",
    )
    require_no_horizontal_overflow(page, "Desktop Observe")
    require_no_forbidden_controls(page, "Desktop Observe")
    screenshot.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(screenshot), full_page=True)

    activate_route(page, "#/work/active", "Bounded operation inventory")
    page.get_by_role("heading", name="Operation summaries", exact=True).wait_for(
        timeout=20_000
    )
    wait_for_api_quiescence(page, diagnostics)
    require(
        page.get_by_text("Counts and filters here describe only the loaded page", exact=False).count()
        == 1,
        "Job Center omitted its page-only truth boundary",
    )
    require_no_horizontal_overflow(page, "Desktop Job Center")
    require_no_forbidden_controls(page, "Desktop Job Center")

    activate_route(page, "#/work/inbox", "Selected orchestrator messages")
    page.wait_for_function(
        """() => {
          const panel = document.querySelector('.inbox-panel');
          return panel && !panel.textContent.includes('Reading the selected mailbox');
        }""",
        timeout=20_000,
    )
    wait_for_api_quiescence(page, diagnostics)
    require(
        page.get_by_text("It is not a global approval directory", exact=False).count()
        == 1,
        "Inbox omitted its exact-mailbox boundary",
    )
    require(
        page.locator("select.orchestrator-select").input_value() == "rocko",
        "Inbox did not retain the selected master capsule",
    )
    require_no_horizontal_overflow(page, "Desktop Inbox")
    require_no_forbidden_controls(page, "Desktop Inbox")

    # lf1 (slice 4): Investigate is the log dashboard: failures with their counts first, every log row on request.
    activate_route(page, "#/operations/investigate", "Failures in this span")
    page.get_by_role("button", name="Refresh", exact=True).wait_for(
        timeout=20_000
    )
    wait_for_api_quiescence(page, diagnostics)
    require(
        page.get_by_text("What was searched", exact=True).count() == 1,
        "Investigate omitted what its search read",
    )
    require(
        page.get_by_text("Refresh by itself every 30 seconds", exact=True).count() == 1,
        "Investigate omitted its quiet-refresh control",
    )
    page.locator(
        "label.operations-log-filter:has(> span:text-is('Show')) select"
    ).select_option("records")
    wait_for_api_quiescence(page, diagnostics)
    log_input = page.get_by_label(
        "Event type (end with . or * for every type starting with it)", exact=True
    )
    log_input.fill("operation.completed")
    page.get_by_role("button", name="Refresh", exact=True).click()
    page.get_by_role("button", name="Refresh", exact=True).wait_for(
        timeout=20_000
    )
    wait_for_api_quiescence(page, diagnostics)
    require(
        page.get_by_text("operation.completed", exact=True).count() >= 1,
        "Investigate did not retain its exact event-type filter",
    )
    require_no_horizontal_overflow(page, "Desktop Investigate")
    require_no_forbidden_controls(page, "Desktop Investigate")
    diagnostics.require_clean()
    return {
        "viewport": {"width": 1440, "height": 1000},
        "routes": [
            "operations.overview",
            "operations.observe",
            "work.active",
            "work.inbox",
            "operations.investigate",
        ],
        "observe_card_count": 5,
        "selected_inbox_capsule": "rocko",
        "manual_log_filter": "operation.completed",
        "horizontal_overflow": False,
        "command_controls_found": [],
        "diagnostics": diagnostics.as_dict(),
        "screenshot": str(screenshot.relative_to(SOURCE_ROOT)),
        "screenshot_sha256": sha256_file(screenshot),
    }


def _shown(value: object) -> str:
    """A value as JavaScript's template string shows it."""
    return "true" if value is True else "false" if value is False else "null" if value is None else str(value)


def facts_text(facts: object) -> str:
    """The facts as the page's factsText shows them: the known names in the standard's order (log_failure.py
    FACT_NAMES, the order of FACT_NAMES here), then any other name in the answer's order."""
    if not isinstance(facts, dict):
        return ""
    order = [name for name in FACT_NAMES if name in facts] + [name for name in facts if name not in FACT_NAMES]
    return ", ".join(f"{FACT_NAMES.get(name, name)} {_shown(facts[name])}" for name in order)


def expected_row(record: dict, time_text: str) -> list[str]:
    """The six cells of one failures-view row, as logRowCells and rowNode make them: time, component, event type, the
    kind as its label (page8 P3), code, and the reason: the words and the facts (the page never reads failure.line)."""
    failure = record.get("failure") if isinstance(record.get("failure"), dict) else {}
    kind = failure.get("kind")
    words = failure.get("words") if isinstance(failure.get("words"), str) else ""
    reason = " · ".join(part for part in (words, facts_text(failure.get("facts"))) if part)
    component = record.get("component") if isinstance(record.get("component"), str) else ""
    event_type = record.get("event_type")
    return [time_text, component, "" if event_type is None else _shown(event_type),
            KIND_LABELS.get(kind, _shown(kind)) if kind else "", _shown(failure.get("code") or ""),
            reason or "No words given"]


def expected_count_labels(counts: dict) -> list[str]:
    labels = []
    for key in COUNT_GROUPS:
        for name, count in (counts.get(key) or {}).items():
            shown = KIND_LABELS.get(name, name) if key == "by_kind" else name
            labels.append(f"{shown}: {count} {'failure' if count == 1 else 'failures'}"
                          + ("" if name == NO_VALUE else ". Show only these"))
    return sorted(labels)


def expected_count_groups(counts: dict) -> list[dict[str, object]]:
    """Per count card, in the page's order: the buttons' visible text (name, middle dot, count) and whether the
    "More names than fit here" note shows (the answer's more_<group>)."""
    return [{"texts": sorted(f"{KIND_LABELS.get(name, name) if key == 'by_kind' else name} · {count}"
                             for name, count in (counts.get(key) or {}).items()),
             "more": counts.get("more_" + key) is True} for key in COUNT_GROUPS]


def time_texts(page: Page, items: list[dict]) -> list[str]:
    return page.evaluate(TIME_TEXTS, items)


def read_logs(page: Page, diagnostics: BrowserDiagnostics, action, logs_action: str = "failures") -> tuple[dict, dict]:
    """Do one read-side action (a filter, Refresh, the Show choice) and return the logs answer of that action the
    page received, with its query."""
    def logs_read(response: Any) -> bool:
        parsed = urlparse(response.url)
        return parsed.path == LOGS_PATH and parse_qs(parsed.query).get("action") == [logs_action]

    with page.expect_response(logs_read, timeout=40_000) as info:
        action()
    response = info.value
    body = response.json()
    require(body.get("ok") is True and isinstance(body.get("result"), dict), f"The {logs_action} read did not answer")
    wait_for_api_quiescence(page, diagnostics, 40.0)
    page.wait_for_function(
        """() => ![...document.querySelectorAll('.status-chip')].some((chip) => chip.textContent === 'Reading…')""",
        timeout=40_000,
    )
    return parse_qs(urlparse(response.url).query), body["result"]


def read_failures(page: Page, diagnostics: BrowserDiagnostics, action) -> tuple[dict, dict]:
    return read_logs(page, diagnostics, action, "failures")


def require_page_shows(page: Page, answer: dict, label: str) -> dict[str, object]:
    """The failures view shows exactly what the service answered: the total with its from / to times, every count
    (visible text, accessible label, the "More names" notes), every row's six cells (time, component, event type, kind,
    code, reason), the searched / index words, and the partial / time-cut words both when they apply and their absence
    when they do not. Times are compared as the page's own formulas make them in this browser (TIME_TEXTS).
    NOT compared: the "None in this span." notes, each row's closed "Row details", and the words inside "What was
    searched" beyond the index's own why."""
    counts = answer.get("failures") if isinstance(answer.get("failures"), dict) else {}
    total = counts.get("total")
    require(isinstance(total, int), f"{label}: the answer has no failure total")
    partial = answer.get("state") == "partial"
    searched = answer.get("searched") if isinstance(answer.get("searched"), dict) else {}
    seen: dict[str, object] = {"label": label, "answer_state": answer.get("state"), "total": total,
                               "searched_source": searched.get("source"), "searched_index": searched.get("index"),
                               "cut_by_time": searched.get("cut_by_time") is True}
    FOUND["reads"].append(seen)
    time_cut = searched.get("cut_by_time") is True
    index_said = searched.get("index") if isinstance(searched.get("index"), dict) else {}
    # row1 (R3): an early answer (a carried index still reading its newest rows) is a pass of its own: no cut words.
    early = (answer.get("lower_bound") is True and not time_cut and index_said.get("reason") == "carried"
             and index_said.get("state") == "behind")
    seen["early"] = early
    cut = (partial or time_cut) and not early
    records = [record for record in answer.get("records") or [] if isinstance(record, dict)]
    stamps = [{"rule": "total", "ns": None if counts.get(key) is None else str(counts.get(key)),
               "is_text": isinstance(counts.get(key), str)} for key in ("first_ns", "last_ns")]
    rows_newest_first = list(reversed(records))
    row_times = [{"rule": "row", "at": record.get("occurred_at") if isinstance(record.get("occurred_at"), str) else None,
                  "ns": None if record.get("occurred_at_ns") is None else str(record.get("occurred_at_ns"))}
                 for record in rows_newest_first]
    texts = time_texts(page, stamps + row_times)
    first, last, row_texts = texts[0], texts[1], texts[2:]
    expected_total = (("None found so far: the newest rows are still being read." if total == 0 else
                       f"At least {total} {'failure' if total == 1 else 'failures'}: the newest rows are still being read.")
                      if early else "No failures in this span." if total == 0
                      else f"{total} {'failure' if total == 1 else 'failures'}, from {first} to {last}.")
    expected_total += TOTAL_CUT_WORDS if cut else ""
    total_text = page.get_by_text(re.compile(
        r"^(No failures in this span\.|\d+ failures?, from |At least \d+ failures?: |None found so far: )")).first.text_content()
    seen.update(total_text=total_text, expected_total=expected_total)
    require(total_text == expected_total, f"{label}: the page total differs from the answer: {total_text!r}, "
                                          f"expected {expected_total!r}")
    shown_counts = sorted(page.evaluate(
        "() => [...document.querySelectorAll('ul.operations-log-count-list button')].map((b) => b.getAttribute('aria-label'))"))
    seen.update(count_labels=shown_counts, expected_count_labels=expected_count_labels(counts))
    require(shown_counts == expected_count_labels(counts), f"{label}: the counts' labels differ from the answer")
    shown_groups = page.evaluate(
        """() => [...document.querySelectorAll('ul.operations-log-count-list')].map((list) => {
          const more = [...list.parentElement.querySelectorAll('p')]
            .find((node) => node.textContent === 'More names than fit here: the least counted are left out.');
          return { texts: [...list.querySelectorAll('button')].map((b) => b.textContent).sort(),
                   more: Boolean(more) && !more.hidden && more.offsetParent !== null };
        })""")
    for group in shown_groups:  # Python's sort, the same as expected's (JavaScript's default sort is by UTF-16 units).
        group["texts"] = sorted(group["texts"])
    seen.update(count_groups=shown_groups, expected_count_groups=expected_count_groups(counts))
    require(shown_groups == expected_count_groups(counts),
            f"{label}: the counts' visible text or More-names notes differ from the answer: {shown_groups}")
    shown_rows = page.evaluate(
        """() => [...document.querySelectorAll('ol.operations-log-table > li.operations-log-table-row:not(.operations-log-table-head)')]
          .map((row) => [...row.querySelectorAll(':scope > span.operations-log-cell:not(.operations-log-wide)')]
            .map((cell) => cell.textContent).slice(0, 6))""")
    expected_rows = [expected_row(record, text) for record, text in zip(rows_newest_first, row_texts)]
    seen.update(rows=shown_rows, expected_rows=expected_rows)
    require(shown_rows == expected_rows, f"{label}: the rows' cells differ from the answer")
    searched_part = page.locator("details.wo-details:has(> summary:text-is('What was searched'))")
    searched_part.evaluate("node => { node.open = true; }")
    # Each fact as the page made it (label, value): textContent, not innerText, which the page's CSS writes in
    # capitals for the labels (app.css .wo-fact dt: text-transform uppercase).
    searched_facts = searched_part.evaluate(
        """(node) => [...node.querySelectorAll('.wo-fact')].map((fact) => [
          fact.querySelector('dt')?.textContent ?? '', fact.querySelector('dd')?.textContent ?? ''])""")
    index = searched.get("index") if isinstance(searched.get("index"), dict) else {}
    why = index.get("why") if index.get("state") != "complete" and isinstance(index.get("why"), str) else None
    shown_why = [value for name, value in searched_facts if name == "Search index"]
    seen.update(searched_facts=searched_facts, expected_index_words=why)
    # Any state with its own words: they show inside "What was searched", as before page8; none when complete.
    require(shown_why == ([] if why is None else [why]),
            f"{label}: the index's words inside What was searched differ from the answer: {shown_why}")
    # page8 (P1): in plain sight, one line, only for the listed states (the index could not serve as it should).
    in_sight = why if index.get("state") in INDEX_STATES_SHOWN else None
    expected_in_sight = [] if in_sight is None else [f"Search index: {in_sight}"]
    if index.get("state") == "complete" and type(index.get("pass_age_s")) is int:  # idx2 (R5): served from a pass N s old.
        expected_in_sight.append(f"Search index: as of its last pass, {index['pass_age_s']} s ago; rows written since "
                                 "then may not be in this answer.")
    shown_index = page.evaluate(
        """() => [...document.querySelectorAll('p.operations-inline-warning')]
          .filter((node) => !node.hidden && node.offsetParent !== null && node.textContent.startsWith('Search index: '))
          .map((node) => node.textContent)""")
    seen.update(index_line_in_sight=shown_index, expected_index_line=expected_in_sight)
    require(shown_index == expected_in_sight,
            f"{label}: the index line in plain sight differs from the answer: {shown_index}")
    partial_shown = page.get_by_text(PARTIAL_WORDS, exact=True).count()
    seen.update(partial=partial, partial_words_shown=partial_shown)
    require(partial_shown == (1 if partial else 0),
            f"{label}: the partial words are {'missing' if partial else 'shown for a complete answer'}")
    cut_shown = page.get_by_text(CUT_WORDS, exact=False).count()
    seen.update(cut_by_time_answer=time_cut, cut_words_shown=cut_shown)
    require((cut_shown >= 1) if time_cut else (cut_shown == 0),
            f"{label}: the time-cut words are {'missing' if time_cut else 'shown for an answer not cut by time'}")
    return {"total": total, "rows_compared": len(records), "counts_compared": len(shown_counts),
            "index_state": index.get("state"), "first_reading": index.get("first_reading") is True,
            "index_words_shown": why, "index_line_in_sight": in_sight, "partial": partial, "cut_by_time": time_cut,
            "early": early}


def parse_expected_failure(text: str) -> tuple[str, str, dict[str, str]]:
    """KIND:CODE[:fact=value,...], e.g. input:logs.invalid_request:http_status=400. A code may hold ":" (the page's
    filter allows it); facts are read only from a last part that holds "=", which no code can (no "=" in a code)."""
    kind, _, rest = text.partition(":")
    code, given = rest, ""
    head, colon, tail = rest.rpartition(":")
    if colon and "=" in tail:
        code, given = head, tail
    require(kind in KIND_LABELS and bool(code), f"Expected failure {text!r}: give KIND:CODE[:fact=value,...]")
    facts = {}
    for part in filter(None, given.split(",")):
        name, _, value = part.partition("=")
        require(name in FACT_NAMES and bool(value), f"Expected failure {text!r}: unknown fact {name!r}")
        facts[name] = value
    return kind, code, facts


def _row_codes(value: object, depth: int = 0) -> set[str]:
    """The codes a row's details keep under CODE_KEYS, top level and a few levels deep."""
    found: set[str] = set()
    if depth > 4:
        return found
    if isinstance(value, dict):
        for key, item in value.items():
            if key in CODE_KEYS and isinstance(item, str):
                found.add(item)
            found |= _row_codes(item, depth + 1)
    elif isinstance(value, list):
        for item in value[:64]:
            found |= _row_codes(item, depth + 1)
    return found


def exercise_failures_view(
    page: Page,
    diagnostics: BrowserDiagnostics,
    expected: list[str],
    absent: list[list[str]],
    span_label: str = DEFAULT_SPAN,
) -> dict[str, object]:
    """page7 (slice 7): READ ONLY. Filters, the Show choice and Refresh only (the page's own read controls); no
    command button, no setting, nothing typed into chat. The 30-second self refresh is switched off on this page only,
    so the answer read is the one shown (it is page state, not a setting). An absent code is proven twice: no failure
    with that code in the span, AND a row of its event type carrying that code in the records view of the same span
    (else "nothing to test"); the records view is only searched there, its cells are not compared."""
    page.goto(f"{BASE_URL}#/operations/investigate", wait_until="domcontentloaded", timeout=20_000)
    page.get_by_role("heading", name="Failures in this span", exact=True).wait_for(timeout=20_000)
    page.get_by_role("button", name="Refresh", exact=True).wait_for(timeout=20_000)
    wait_for_api_quiescence(page, diagnostics, 40.0)
    page.get_by_label(re.compile(r"^Refresh by itself every \d+ seconds$")).uncheck()

    span = page.locator("label.operations-log-filter:has(> span:text-is('Time span')) select")
    require(span.locator("option").all_text_contents() == SPAN_LABELS, "The span control's choices changed")
    require(span.input_value() == "60m", "The span control does not start at the last hour")
    start = page.locator("label.operations-log-filter:has(> span:text-is('Start time'))")
    require(not start.is_visible(), "Start time shows for a fixed span")
    span.select_option("range")
    require(start.is_visible(), "Picking a start and end time does not show the start field")
    require(span_label in SPAN_MINUTES, f"The span {span_label!r} is not one of the page's fixed choices")
    minutes = str(SPAN_MINUTES[span_label])
    # From the picked range, choosing a fixed span reads at once (the page's span change); selected by visible label.
    query, answer = read_failures(page, diagnostics, lambda: span.select_option(label=span_label))
    require(query.get("last_minutes") == [minutes] and not start.is_visible(),
            f"{span_label} did not read {minutes} minutes")
    span_read = require_page_shows(page, answer, f"Failures, {span_label.lower()}")

    code_field = page.get_by_label("Failure code", exact=True)
    event_field = page.locator("label.operations-log-filter:has(> span:text-matches('^Event type')) input")
    show = page.locator("label.operations-log-filter:has(> span:text-is('Show')) select")
    refresh = page.get_by_role("button", name="Refresh", exact=True)
    checked = []
    for text in expected:
        kind, code, facts = parse_expected_failure(text)
        code_field.fill(code)
        _, found = read_failures(page, diagnostics, refresh.click)
        shown = require_page_shows(page, found, f"Failure code {code}")
        rows = [record for record in found.get("records") or [] if isinstance(record, dict)
                and isinstance(record.get("failure"), dict) and record["failure"].get("kind") == kind
                and record["failure"].get("code") == code
                and all(_shown((record["failure"].get("facts") or {}).get(name)) == value
                        for name, value in facts.items())]
        require(rows, f"No {kind} / {code} failure with {facts} in the {span_label.lower()} (needs its check first)")
        checked.append({"expected": text, "matching_rows": len(rows), "total_for_code": shown["total"]})
        FOUND["expectations"].append(checked[-1])
    for code, event_type in absent:  # A non-failure (a Decline, a person's Stop) is not counted as a failure.
        code_field.fill(code)
        _, found = read_failures(page, diagnostics, refresh.click)
        require_page_shows(page, found, f"Failure code {code}")
        require(found["failures"]["total"] == 0, f"{code} is counted as a failure")
        # The event did happen: the records view of the same span, the page's Event type filter.
        code_field.fill("")
        event_field.fill(event_type)
        query, rows_answer = read_logs(page, diagnostics, lambda: show.select_option("records"), "records")
        require(query.get("last_minutes") == [minutes], f"{code}: the records view did not read the same span")
        rows = [record for record in rows_answer.get("records") or [] if isinstance(record, dict)
                and record.get("event_type") == event_type and not record.get("failure")
                and code in _row_codes(record.get("details"))]
        require(rows, f"{code}: nothing to test: no {event_type} row with code {code} in the {span_label.lower()}")
        shown_rows = page.locator(
            "ol.operations-log-table > li.operations-log-table-row:not(.operations-log-table-head)").count()
        require(shown_rows == len(rows_answer.get("records") or []), f"{code}: the records view shows other rows")
        event_field.fill("")
        read_logs(page, diagnostics, lambda: show.select_option("failures"), "failures")
        checked.append({"absent": code, "event_type": event_type, "total_for_code": 0, "rows_of_the_event": len(rows)})
        FOUND["expectations"].append(checked[-1])
    if expected or absent:
        code_field.fill("")
        read_failures(page, diagnostics, refresh.click)
    require_no_horizontal_overflow(page, "Failures view")
    require_no_forbidden_controls(page, "Failures view")
    diagnostics.require_clean()
    return {"span_choices": SPAN_LABELS, "span": span_label, "span_read": span_read, "expectations": checked,
            "self_refresh_switched_off_on_this_page": True, "diagnostics": diagnostics.as_dict()}


def exercise_mobile(
    page: Page,
    diagnostics: BrowserDiagnostics,
    screenshot: Path,
) -> dict[str, object]:
    page.goto(
        f"{BASE_URL}#/operations/observe",
        wait_until="domcontentloaded",
        timeout=20_000,
    )
    page.get_by_role("heading", name="Operational inventory", exact=True).wait_for(
        timeout=20_000
    )
    page.get_by_role("button", name="Refresh now", exact=True).wait_for(
        timeout=20_000
    )
    page.wait_for_timeout(50)
    wait_for_api_quiescence(page, diagnostics)
    require_no_horizontal_overflow(page, "Mobile Observe")
    require_active_tab_visible(page, "Mobile Observe")
    require_no_forbidden_controls(page, "Mobile Observe")
    nav_toggle = page.get_by_role("button", name="Open navigation", exact=True)
    require(nav_toggle.is_visible(), "Mobile navigation trigger is not visible")
    nav_toggle.click()
    require(
        page.locator("body").evaluate("node => node.classList.contains('nav-open')"),
        "Mobile navigation drawer did not open",
    )
    page.keyboard.press("Escape")
    require(
        not page.locator("body").evaluate(
            "node => node.classList.contains('nav-open')"
        ),
        "Mobile navigation drawer did not close",
    )

    activate_route(page, "#/work/inbox", "Selected orchestrator messages")
    page.wait_for_function(
        """() => {
          const panel = document.querySelector('.inbox-panel');
          return panel && !panel.textContent.includes('Reading the selected mailbox');
        }""",
        timeout=20_000,
    )
    wait_for_api_quiescence(page, diagnostics)
    require_no_horizontal_overflow(page, "Mobile Inbox")
    require_active_tab_visible(page, "Mobile Inbox")
    require_no_forbidden_controls(page, "Mobile Inbox")

    activate_route(page, "#/operations/investigate", "Failures in this span")
    page.get_by_role("button", name="Refresh", exact=True).wait_for(
        timeout=20_000
    )
    wait_for_api_quiescence(page, diagnostics)
    require_no_horizontal_overflow(page, "Mobile Investigate")
    require_active_tab_visible(page, "Mobile Investigate")
    require_no_forbidden_controls(page, "Mobile Investigate")
    screenshot.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(screenshot), full_page=True)
    diagnostics.require_clean()
    return {
        "viewport": {"width": 390, "height": 844},
        "routes": [
            "operations.observe",
            "work.inbox",
            "operations.investigate",
        ],
        "navigation_drawer_opened_and_closed": True,
        "horizontal_overflow": False,
        "command_controls_found": [],
        "diagnostics": diagnostics.as_dict(),
        "screenshot": str(screenshot.relative_to(SOURCE_ROOT)),
        "screenshot_sha256": sha256_file(screenshot),
    }


def shutdown_from_ui(page: Page, diagnostics: BrowserDiagnostics) -> dict[str, object]:
    page.evaluate("() => { window.location.hash = '#/operations/overview'; }")
    page.get_by_role(
        "heading", name="Current Agent Rocko state", exact=True
    ).wait_for(timeout=20_000)
    wait_for_api_quiescence(page, diagnostics)
    page.locator("#shutdown-open").click()
    with page.expect_response(
        lambda response: urlparse(response.url).path == "/api/ui/v1/system/shutdown",
        timeout=25_000,
    ) as response_info:
        page.get_by_role("button", name="Stop everything", exact=True).click()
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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Qualify the live read-only Agent Rocko Operations UI core."
    )
    parser.add_argument(
        "--evidence",
        type=Path,
        default=None,
        help="Evidence file. The full run defaults to docs/qualification/2026-08-30-operations-core-live.json; a "
             "--failures-view-only run must name its own.",
    )
    parser.add_argument(
        "--desktop-screenshot",
        type=Path,
        default=SOURCE_ROOT
        / "docs/qualification/2026-08-30-operations-core-desktop.png",
    )
    parser.add_argument(
        "--mobile-screenshot",
        type=Path,
        default=SOURCE_ROOT
        / "docs/qualification/2026-08-30-operations-core-mobile.png",
    )
    # page7 (slice 7): the failures view, read only.
    parser.add_argument(
        "--failures-view-only",
        action="store_true",
        help="Read only the failures view (no other page, no screenshots, no whole-product Stop at the end).",
    )
    parser.add_argument(
        "--expect-failure",
        action="append",
        default=[],
        metavar="KIND:CODE[:fact=value,...]",
        help="A failure row that must be in the span (--span) and shown, e.g. input:logs.invalid_request:http_status=400.",
    )
    parser.add_argument(
        "--expect-absent",
        action="append",
        default=[],
        nargs=2,
        metavar=("CODE", "EVENT_TYPE"),
        help="A code that must not be counted as a failure in the span (--span), and the event type of the row that "
             "carries it (which must be there), e.g. approval_declined task_approval.declined.",
    )
    parser.add_argument(
        "--span",
        choices=list(SPAN_MINUTES),
        default=DEFAULT_SPAN,
        help="With --failures-view-only: the page's own span choice to read, by its label (default Last 24 hours).",
    )
    args = parser.parse_args()
    args.evidence_named = args.evidence is not None  # Only a named file ever gets a failed run's evidence.
    require(args.failures_view_only or args.span == DEFAULT_SPAN, "--span is for a --failures-view-only run")
    if args.evidence is None:
        require(not args.failures_view_only, "A --failures-view-only run must name its --evidence file")
        args.evidence = SOURCE_ROOT / "docs/qualification/2026-08-30-operations-core-live.json"
    for text in args.expect_failure:
        parse_expected_failure(text)
    return args


def main() -> int:
    args = parse_args()
    started_at_ns = time.time_ns()
    try:
        return run(args)
    except BaseException as error:
        if args.evidence_named and not isinstance(error, (KeyboardInterrupt, SystemExit)):
            write_failed_evidence(args, started_at_ns, error)
        raise


def write_failed_evidence(args: argparse.Namespace, started_at_ns: int, error: BaseException) -> None:
    """A failed check (or a browser error) leaves what was found so far in the --evidence file the run was given, so a
    failed run is not blind; the run still fails. Only the failures view's reads are kept (FOUND)."""
    evidence = {
        "schema_version": 1,
        "qualification": "read-only-failures-view" if args.failures_view_only else "read-only-operations-core",
        "result": "failed",
        "failed_check": str(error),
        "error_class": type(error).__name__,
        "started_at_ns": started_at_ns,
        "failed_at_ns": time.time_ns(),
        "public_endpoint": BASE_URL,
        "span": args.span,
        "found_in_the_failures_view": FOUND,
    }
    try:
        args.evidence.parent.mkdir(parents=True, exist_ok=True)
        args.evidence.write_text(json.dumps(evidence, ensure_ascii=False, indent=2, default=str) + "\n",
                                 encoding="utf-8")
        print(f"Failed: what was found is in {args.evidence}", file=sys.stderr)
    except OSError as write_error:  # The run's own failure stays the one raised.
        print(f"Failed, and the evidence file could not be written: {write_error}", file=sys.stderr)


def run(args: argparse.Namespace) -> int:
    require(sys.prefix == sys.base_prefix, "Qualification requires direct Python")
    require(not os.environ.get("VIRTUAL_ENV"), "Qualification cannot run in a venv")
    require(listener_is_open(), "Agent Rocko is not listening on port 10190")
    script_sha256 = sha256_file(SCRIPT_PATH)
    source_hashes_at_start = {
        relative: sha256_file(SOURCE_ROOT / relative)
        for relative in QUALIFIED_SOURCE_FILES
    }
    started_at_ns = time.time_ns()
    if args.failures_view_only:
        return failures_view_only(args, script_sha256, source_hashes_at_start, started_at_ns)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        runtime = {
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
        desktop = exercise_desktop(
            desktop_page,
            desktop_diagnostics,
            args.desktop_screenshot,
        )

        failures_page = desktop_context.new_page()
        failures = exercise_failures_view(
            failures_page,
            BrowserDiagnostics(failures_page),
            args.expect_failure,
            args.expect_absent,
        )
        failures_page.close()

        mobile_context = browser.new_context(viewport={"width": 390, "height": 844})
        mobile_page = mobile_context.new_page()
        mobile_diagnostics = BrowserDiagnostics(mobile_page)
        mobile = exercise_mobile(
            mobile_page,
            mobile_diagnostics,
            args.mobile_screenshot,
        )
        mobile_context.close()

        shutdown = shutdown_from_ui(desktop_page, desktop_diagnostics)
        desktop_context.close()
        browser.close()

    require(wait_for_listener_close(), "Port 10190 remained open after UI shutdown")
    source_hashes_at_completion = {
        relative: sha256_file(SOURCE_ROOT / relative)
        for relative in QUALIFIED_SOURCE_FILES
    }
    require(
        source_hashes_at_completion == source_hashes_at_start,
        "Qualified source changed during the browser run",
    )
    evidence = {
        "schema_version": 1,
        "qualification": "read-only-operations-core",
        "started_at_ns": started_at_ns,
        "completed_at_ns": time.time_ns(),
        "public_endpoint": BASE_URL,
        "script_sha256": script_sha256,
        "source_hashes_at_start": source_hashes_at_start,
        "source_hashes_at_completion": source_hashes_at_completion,
        "runtime": runtime,
        "desktop": desktop,
        "mobile": mobile,
        "failures_view": failures,
        "shutdown_receipt": shutdown,
        "listener_closed_after_stop": True,
    }
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(evidence, ensure_ascii=False, indent=2))
    return 0


def failures_view_only(args: argparse.Namespace, script_sha256: str, source_hashes_at_start: dict[str, str],
                       started_at_ns: int) -> int:
    """page7: the failures view alone, read only; AR keeps running."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 1000})
        page = context.new_page()
        failures = exercise_failures_view(page, BrowserDiagnostics(page), args.expect_failure, args.expect_absent,
                                          args.span)
        browser_version = browser.version
        context.close()
        browser.close()
    source_hashes_at_completion = {
        relative: sha256_file(SOURCE_ROOT / relative)
        for relative in QUALIFIED_SOURCE_FILES
    }
    require(source_hashes_at_completion == source_hashes_at_start, "Qualified source changed during the browser run")
    evidence = {
        "schema_version": 1,
        "qualification": "read-only-failures-view",
        "started_at_ns": started_at_ns,
        "completed_at_ns": time.time_ns(),
        "public_endpoint": BASE_URL,
        "script_sha256": script_sha256,
        "source_hashes_at_start": source_hashes_at_start,
        "browser_version": browser_version,
        "failures_view": failures,
    }
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(evidence, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
