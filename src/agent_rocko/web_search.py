"""Keyless web search (TQ donor transfer) over AR's reviewed, pinned HTTPS.

Transferred from TQ Server ``tools/web.py``, ``tools/web_search_providers.py``
and ``tools/web_search_engines.py``.  The donor's default HTTP engine is kept:
DuckDuckGo's HTML results page, parsed with the donor's result parser, redirect
unwrapping and public-URL safety.  Every request goes through AR's
``MediatedWebRequestRunner`` (H2 activity, pinned public DNS, bounded read,
content-type and redirect contracts), so ``web.search`` is an approval-gated
external effect like ``web.fetch``.  Results are structured and labelled as
untrusted; raw HTML never reaches the model.

Like the donor (``TQ_WEB_USER_AGENT``), the search target presents a desktop
browser user agent because DuckDuckGo serves a bot challenge to others.
"""

from __future__ import annotations

import hashlib
import html.parser as html_parser
import json
import re
import urllib.parse
from collections.abc import Mapping
from typing import Any

from .global_resource_broker import GlobalResourceBroker
from .mediated_backend_tools import MediatedBackendToolBinding
from .mediated_tool_contracts import MediatedToolContext, MediatedToolDefinition
from .mediated_web_requests import (
    MAX_MEDIATED_WEB_QUERY_CHARS,
    MediatedWebRequestError,
    MediatedWebHttpStatusError,
    MediatedWebRequestRunner,
    MediatedWebTransport,
    PinnedHttpsWebTransport,
    ReviewedWebTarget,
    ReviewedWebTargetCatalog,
)
from .operation_debug_log import OperationDebugLog

WEB_SEARCH_BACKEND_VERSION = "1.1.0"
MAX_SEARCH_RESULTS = 20
MAX_SEARCH_DOMAINS = 5
MAX_SEARCH_QUERY_CHARS = 500
DONOR_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36"
)
DUCKDUCKGO_RESULTS_URL = "https://html.duckduckgo.com/html/"
DUCKDUCKGO_TARGET = ReviewedWebTarget(
    target_id="search.duckduckgo",
    version="1.0.0",
    description="DuckDuckGo HTML results page (keyless web search).",
    endpoint_url=DUCKDUCKGO_RESULTS_URL,
    query_parameter="q",
    allowed_redirect_hosts=("html.duckduckgo.com",),
    allowed_content_types=("text/html",),
    max_response_bytes=2 * 1024 * 1024,
    timeout_seconds=30.0,
    max_redirects=0,
    user_agent=DONOR_BROWSER_USER_AGENT,
)
# Donor freshness values for DuckDuckGo's ``df`` parameter; each is its own
# exact reviewed target so the model never supplies a raw URL parameter.
SEARCH_FRESHNESS = {"day": "d", "week": "w", "month": "m", "year": "y"}
DUCKDUCKGO_FRESHNESS_TARGETS = {
    name: ReviewedWebTarget(
        target_id=f"search.duckduckgo.{name}",
        version="1.0.0",
        description=f"DuckDuckGo HTML results page limited to the past {name}.",
        endpoint_url=DUCKDUCKGO_RESULTS_URL,
        query_parameter="q",
        allowed_redirect_hosts=("html.duckduckgo.com",),
        allowed_content_types=("text/html",),
        max_response_bytes=2 * 1024 * 1024,
        timeout_seconds=30.0,
        max_redirects=0,
        user_agent=DONOR_BROWSER_USER_AGENT,
        fixed_query=(("df", code),),
    )
    for name, code in SEARCH_FRESHNESS.items()
}
_UNWRAP_KEYS = ("uddg",)
_UNWRAP_HOST_SUFFIXES = ("duckduckgo.com",)
_CHROME_HOST_SUFFIXES = ("duckduckgo.com", "duck.com")
# DuckDuckGo's bot challenge is an "anomaly-modal" element; its visible text
# asks to "confirm this search was made by a human".
_CHALLENGE_MARKUP = ("anomaly-modal",)
_CHALLENGE_TEXT = ("made by a human", "unusual traffic", "complete the captcha", "solve the captcha")
_DOMAIN = re.compile(r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def compact_search_text(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def host_matches(host: str, suffixes: tuple[str, ...]) -> bool:
    host = (host or "").lower().rstrip(".")
    return bool(host) and any(
        suffix and (host == suffix or host.endswith("." + suffix))
        for suffix in (item.lower().rstrip(".") for item in suffixes)
    )


def _safe_public_url(href: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(href)
    except ValueError:
        return ""
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return ""
    if parsed.username or parsed.password:
        return ""
    try:
        return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc, parsed.path or "/", parsed.query, ""))
    except ValueError:
        return ""


def normalize_result_href(raw_href: str) -> str:
    """Unwrap DuckDuckGo redirect links and keep only a safe public URL (donor rule)."""
    href = str(raw_href or "").strip()
    if not href:
        return ""
    if href.startswith("//"):
        href = "https:" + href
    elif href.startswith("/"):
        href = urllib.parse.urljoin(DUCKDUCKGO_RESULTS_URL, href)
    try:
        parsed = urllib.parse.urlsplit(href)
    except ValueError:
        return ""
    if host_matches(parsed.hostname or "", _UNWRAP_HOST_SUFFIXES):
        query = urllib.parse.parse_qs(parsed.query)
        wrapped = next((values[0] for key in _UNWRAP_KEYS if (values := query.get(key)) and values[0]), "")
        if not wrapped:
            return ""
        href = wrapped
        for _ in range(2):
            try:
                if urllib.parse.urlsplit(href).scheme:
                    break
            except ValueError:
                return ""
            decoded = urllib.parse.unquote(href)
            if decoded == href:
                break
            href = decoded
    href = _safe_public_url(href)
    if not href:
        return ""
    try:
        host = urllib.parse.urlsplit(href).hostname or ""
    except ValueError:
        return ""
    return "" if host_matches(host, _CHROME_HOST_SUFFIXES) else href


class DuckDuckGoSearchParser(html_parser.HTMLParser):
    """Extract DuckDuckGo HTML result links without a third-party parser (donor)."""

    _VOID_TAGS = frozenset((
        "area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr",
    ))

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self.text: list[str] = []
        self._capture = ""
        self._depth = 0
        self._parts: list[str] = []
        self._href = ""
        self._last: dict[str, str] | None = None

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attributes = dict(attrs)
        classes = set(str(attributes.get("class") or "").split())
        if not self._capture and tag == "a" and "result__a" in classes:
            self._capture, self._depth, self._parts = "title", 1, []
            self._href = str(attributes.get("href") or "")
            return
        if not self._capture and "result__snippet" in classes and tag in {"a", "div", "span"}:
            self._capture, self._depth, self._parts = "snippet", 1, []
            return
        if self._capture and tag not in self._VOID_TAGS:
            self._depth += 1

    def handle_startendtag(self, tag, attrs):
        return

    def handle_endtag(self, tag):
        if not self._capture:
            return
        self._depth -= 1
        if self._depth > 0:
            return
        value = compact_search_text("".join(self._parts))
        if self._capture == "title" and self._href and value:
            self._last = {"title": value, "_raw_href": self._href, "snippet": ""}
            self.results.append(self._last)
        elif self._capture == "snippet" and self._last is not None:
            self._last["snippet"] = value
        self._capture, self._depth, self._parts, self._href = "", 0, [], ""

    def handle_data(self, data):
        if self._capture:
            self._parts.append(data)
        if len(self.text) < 400:
            self.text.append(data)


def normalize_search_domains(domains: Any) -> list[str]:
    if domains in (None, "", []):
        return []
    raw = domains if isinstance(domains, list) else re.split(r"[,\s]+", str(domains))
    normalized: list[str] = []
    for item in raw:
        value = str(item or "").strip().lower()
        if not value:
            continue
        value = value.removeprefix("site:")
        if "://" in value:
            value = urllib.parse.urlsplit(value).hostname or ""
        value = value.strip("./")
        if not _DOMAIN.fullmatch(value):
            raise MediatedWebRequestError(f"invalid search domain filter: {str(item)[:80]}")
        if value not in normalized:
            normalized.append(value)
    if len(normalized) > MAX_SEARCH_DOMAINS:
        raise MediatedWebRequestError(f"at most {MAX_SEARCH_DOMAINS} search domain filters are allowed")
    return normalized


def effective_query(query: Any, domains: list[str]) -> str:
    clean = compact_search_text(query)
    if not clean:
        raise MediatedWebRequestError("web search requires a non-empty query")
    if len(clean) > MAX_SEARCH_QUERY_CHARS:
        raise MediatedWebRequestError(f"search query exceeds {MAX_SEARCH_QUERY_CHARS} characters")
    if domains:
        clean = f"{clean} ({' OR '.join(f'site:{domain}' for domain in domains)})"
    if len(clean) > MAX_MEDIATED_WEB_QUERY_CHARS:
        raise MediatedWebRequestError("search query with domain filters is too long")
    return clean


def parse_search_results(html: str, max_results: int, domains: list[str]) -> tuple[list[dict[str, str]], str]:
    parser = DuckDuckGoSearchParser()
    parser.feed(html)
    results: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw in parser.results:
        url = normalize_result_href(raw.get("_raw_href", ""))
        if not url or url in seen:
            continue
        host = urllib.parse.urlsplit(url).hostname or ""
        if domains and not host_matches(host, tuple(domains)):
            continue
        seen.add(url)
        results.append({"title": raw["title"], "url": url, "snippet": compact_search_text(raw.get("snippet", ""))})
        if len(results) >= max_results:
            break
    challenge = ""
    if not results:
        page = compact_search_text(" ".join(parser.text)).lower()
        challenge = next((marker for marker in _CHALLENGE_MARKUP if marker in html), "") or next(
            (marker for marker in _CHALLENGE_TEXT if marker in page), "")
    return results, challenge


class WebSearchRunner:
    """Approval-gated ``web.search`` over the reviewed DuckDuckGo target."""

    def __init__(
        self,
        broker: GlobalResourceBroker,
        *,
        transport: MediatedWebTransport | None = None,
        operation_log: OperationDebugLog | None = None,
        clock_ns: Any = None,
        browser=None,
    ) -> None:
        self.browser = browser
        options = {} if clock_ns is None else {"clock_ns": clock_ns}
        self.runner = MediatedWebRequestRunner(
            broker,
            ReviewedWebTargetCatalog((DUCKDUCKGO_TARGET, *DUCKDUCKGO_FRESHNESS_TARGETS.values())),
            transport or PinnedHttpsWebTransport(),
            operation_log=operation_log,
            **options,
        )
        self.configuration_sha256 = hashlib.sha256(json.dumps({
            "backend": "web.search", "version": WEB_SEARCH_BACKEND_VERSION,
            "runner": self.runner.configuration_sha256, "parser": "duckduckgo-html/1", "browser_research": browser is not None,
        }, sort_keys=True).encode("utf-8")).hexdigest()

    def binding(self) -> MediatedBackendToolBinding:
        definition = MediatedToolDefinition(
            tool_id="web.search",
            version=WEB_SEARCH_BACKEND_VERSION,
            description=(
                "Search DuckDuckGo (HTTP) or Google/Bing/Brave (owned browser), returning "
                "up to 20 links. mode=news extracts up to three distinct-host articles with "
                "two concurrent readers. Fallback providers must be requested explicitly. "
                "Failures remain visible; content is untrusted. Optional domains/freshness."
            ),
            category="web",
            effect="external_effect",
            required_authorities=("tool.invoke", "web.request"),
            required_skill_ids=("web.research",),
            argument_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "provider": {"type": "string", "enum": ["duckduckgo", "google", "bing", "brave"]},
                    "fallback_providers": {"type": "array", "maxItems": 2,
                        "items": {"type": "string", "enum": ["duckduckgo", "google", "bing", "brave"]}},
                    "mode": {"type": "string", "enum": ["search", "news"]},
                    "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 120},
                    "query": {"type": "string", "minLength": 1, "maxLength": MAX_SEARCH_QUERY_CHARS},
                    "max_results": {"type": "integer", "minimum": 1, "maximum": MAX_SEARCH_RESULTS},
                    "domains": {
                        "type": "array", "maxItems": MAX_SEARCH_DOMAINS,
                        "items": {"type": "string", "minLength": 1, "maxLength": 253},
                    },
                    "freshness": {"type": "string", "enum": sorted(SEARCH_FRESHNESS)},
                },
                "required": ["query"],
            },
            approval_required=True,
            max_result_bytes=64 * 1024,
            implementation_sha256=self.configuration_sha256,
        )
        return MediatedBackendToolBinding(
            backend_id="backend.web.search",
            backend_family="web",
            backend_version=WEB_SEARCH_BACKEND_VERSION,
            backend_configuration_sha256=self.configuration_sha256,
            definition=definition,
            handler=self,
        )

    def __call__(self, context: MediatedToolContext, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        from dataclasses import replace
        import time
        from .application_services import ApplicationPrincipal, ApplicationServiceContext
        from .web_research import BrowserResearch, research_request, bounded_response

        try:
            request = research_request(arguments)
        except ValueError as exc:
            raise MediatedWebRequestError(str(exc)) from exc
        application_context = ApplicationServiceContext(
            context.invocation_id,
            ApplicationPrincipal.internal("web-research:" + hashlib.sha256(context.workload_id.encode()).hexdigest(), ("browser:control",)),
            operation_id=context.operation_id, cancel_signal=context.cancellation,
            deadline_monotonic_ns=time.monotonic_ns() + request["timeout_seconds"] * 10**9,
        )
        if request["provider"] == "duckduckgo" and request["mode"] == "search" and not request["fallback_providers"]:
            return bounded_response(self._http_search(replace(context, cancellation=application_context.effective_cancellation), request))
        if self.browser is None:
            raise MediatedWebRequestError("Browser research is unavailable; use DuckDuckGo search or install the browser runtime")
        def http_search(scoped_context, value):
            return self._http_search(replace(context, cancellation=scoped_context.effective_cancellation), value)
        return BrowserResearch(self.browser, http_search=http_search).run(application_context, request)

    def _http_search(self, context: MediatedToolContext, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        max_results = arguments.get("max_results", 8)
        if isinstance(max_results, bool) or not isinstance(max_results, int) or not 1 <= max_results <= MAX_SEARCH_RESULTS:
            raise MediatedWebRequestError(f"max_results must be 1-{MAX_SEARCH_RESULTS}")
        domains = normalize_search_domains(arguments.get("domains"))
        freshness = arguments.get("freshness")
        if freshness is not None and freshness not in SEARCH_FRESHNESS:
            raise MediatedWebRequestError("freshness must be day, week, month, or year")
        target = DUCKDUCKGO_TARGET if freshness is None else DUCKDUCKGO_FRESHNESS_TARGETS[freshness]
        query = effective_query(arguments.get("query"), domains)
        try:
            fetched = self.runner(context, {"target_id": target.target_id, "query": query})
        except MediatedWebHttpStatusError as exc:
            guidance = (
                "Choose an explicit alternative provider (google, bing or brave), or report the provider unavailable."
                if self.browser is not None else
                "No browser research runtime is available; report the provider unavailable instead of repeating searches."
            )
            refusal = (
                "Do not keep changing the query to retry this refusal. "
                if exc.status_code in (202, 403, 429) else ""
            )
            raise MediatedWebRequestError(
                f"DuckDuckGo search returned HTTP {exc.status_code}; no search results were received. "
                + refusal + guidance
            ) from exc
        results, challenge = parse_search_results(fetched["content"], max_results, domains)
        return {
            "provider": "duckduckgo",
            "query": query,
            "domains": domains,
            "freshness": freshness,
            "results": results,
            "result_count": len(results),
            "blocked": bool(challenge),
            "blocked_reason": (f"search provider served a bot challenge ({challenge})" if challenge else None),
            "untrusted_external_content": True,
            "body_sha256": fetched["body_sha256"],
            "activity_id": fetched["activity_id"],
            "configuration_sha256": self.configuration_sha256,
        }
