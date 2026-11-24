"""Provider-neutral web-search transports and shared result safety."""
from __future__ import annotations

import html.parser as html_parser
import json
import os
import re
import urllib.error
import urllib.parse
from dataclasses import dataclass, field

from agent.agent_errors import (
    CODE_BLOCKED,
    CODE_UPSTREAM,
    CODE_VALIDATION,
    ToolError,
)
from tools.web_search_engines import (
    DEFAULT_SEARCH_PROVIDER,
    ENGINE_PROFILES,
    TRANSPORT_BROWSER,
    TRANSPORT_HTTP,
    UNSUPPORTED_API_ALIASES,
    SearchEngineProfile,
    implemented_provider_ids,
)

_SEARCH_MAX_HTML_BYTES = 2 * 1024 * 1024
_DEFAULT_USER_AGENT = os.environ.get(
    "TQ_WEB_USER_AGENT",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36",
)


@dataclass(frozen=True)
class SearchRequest:
    query: str
    max_results: int
    domains: list[str]
    freshness: str
    timeout: int
    strategy: str
    provider: str = ""


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str = ""

    def as_dict(self) -> dict[str, str]:
        return {"title": self.title, "url": self.url, "snippet": self.snippet}


@dataclass
class SearchResponse:
    provider: str
    strategy: str
    results: list[SearchResult] = field(default_factory=list)
    browser_evidence: dict | None = None
    attempts: list[dict] = field(default_factory=list)
    fallback_used: bool = False


def compact_search_text(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def configured_search_provider() -> str:
    raw = os.environ.get("TQ_WEB_SEARCH_PROVIDER", "").strip().lower()
    return raw or DEFAULT_SEARCH_PROVIDER


def resolve_search_provider(name: str | None = "") -> SearchEngineProfile:
    selected = str(name or "").strip().lower() or configured_search_provider()
    if selected in UNSUPPORTED_API_ALIASES:
        raise ToolError(
            CODE_VALIDATION,
            f"{selected} is an unofficial or retired search API backend "
            "and is not supported.",
            details={
                "provider": selected,
                "implemented": implemented_provider_ids(),
            },
        )
    profile = ENGINE_PROFILES.get(selected)
    if profile is None:
        raise ToolError(
            CODE_VALIDATION,
            f"Unknown web search provider: {selected}.",
            details={
                "provider": selected,
                "implemented": implemented_provider_ids(),
            },
        )
    return profile


def _engine_or_default(engine: SearchEngineProfile | str | None
                       ) -> SearchEngineProfile:
    if isinstance(engine, SearchEngineProfile):
        return engine
    return resolve_search_provider(engine or DEFAULT_SEARCH_PROVIDER)


def build_results_url(
    engine: SearchEngineProfile | str | None,
    query: str,
    freshness: str = "",
) -> str:
    profile = _engine_or_default(engine)
    params = dict(profile.static_query)
    params[profile.query_param] = query
    fresh = str(freshness or "").strip().lower()
    if fresh and profile.freshness_param:
        mapped = dict(profile.freshness_values).get(fresh)
        if mapped:
            params[profile.freshness_param] = mapped
    return profile.results_url + "?" + urllib.parse.urlencode(params)


def host_matches(host: str, suffixes: tuple[str, ...]) -> bool:
    host = (host or "").lower().rstrip(".")
    if not host:
        return False
    for suffix in suffixes:
        suffix = (suffix or "").lower().rstrip(".")
        if not suffix:
            continue
        if host == suffix or host.endswith("." + suffix):
            return True
    return False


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
        return urllib.parse.urlunsplit((
            parsed.scheme.lower(), parsed.netloc, parsed.path or "/",
            parsed.query, "",
        ))
    except ValueError:
        return ""


def normalize_result_href(
    raw_href: str,
    engine: SearchEngineProfile | str | None = None,
) -> str:
    """Unwrap engine chrome redirects and keep a safe public HTTP(S) URL."""
    profile = _engine_or_default(engine)
    href = str(raw_href or "").strip()
    if not href:
        return ""
    if href.startswith("//"):
        href = "https:" + href
    elif href.startswith("/"):
        href = urllib.parse.urljoin(profile.results_url, href)

    try:
        parsed = urllib.parse.urlsplit(href)
    except ValueError:
        return ""
    host = (parsed.hostname or "").lower()
    if host_matches(host, profile.unwrap_host_suffixes):
        wrapped = ""
        query = urllib.parse.parse_qs(parsed.query)
        for key in profile.unwrap_keys:
            values = query.get(key) or []
            if values and values[0]:
                wrapped = values[0]
                break
        if not wrapped:
            return ""
        href = wrapped
        for _ in range(2):
            try:
                candidate = urllib.parse.urlsplit(href)
            except ValueError:
                return ""
            if candidate.scheme:
                break
            decoded = urllib.parse.unquote(href)
            if decoded == href:
                break
            href = decoded

    href = _safe_public_url(href)
    if not href:
        return ""
    try:
        host = (urllib.parse.urlsplit(href).hostname or "").lower()
    except ValueError:
        return ""
    if host_matches(host, profile.chrome_host_suffixes):
        return ""
    return href


class DuckDuckGoSearchParser(html_parser.HTMLParser):
    """Extract DuckDuckGo HTML result links without a third-party parser."""

    _VOID_TAGS = frozenset((
        "area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr",
    ))

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results: list[dict] = []
        self._capture = ""
        self._depth = 0
        self._parts: list[str] = []
        self._href = ""
        self._last_result: dict | None = None

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attrs_dict = dict(attrs)
        classes = set(str(attrs_dict.get("class") or "").split())
        if not self._capture and tag == "a" and "result__a" in classes:
            self._capture = "title"
            self._depth = 1
            self._parts = []
            self._href = str(attrs_dict.get("href") or "")
            return
        if (not self._capture
                and ("result__snippet" in classes)
                and tag in {"a", "div", "span"}):
            self._capture = "snippet"
            self._depth = 1
            self._parts = []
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
            result = {
                "title": value,
                "_raw_href": self._href,
                "snippet": "",
            }
            self.results.append(result)
            self._last_result = result
        elif self._capture == "snippet" and self._last_result is not None:
            self._last_result["snippet"] = value
        self._capture = ""
        self._depth = 0
        self._parts = []
        self._href = ""

    def handle_data(self, data):
        if self._capture:
            self._parts.append(data)


def parse_search_results(
    html: str,
    max_results: int,
    engine: SearchEngineProfile | str | None = None,
) -> list[dict]:
    profile = _engine_or_default(engine)
    parser = DuckDuckGoSearchParser()
    parser.feed(html)
    results = []
    seen = set()
    for raw in parser.results:
        url = normalize_result_href(raw.get("_raw_href", ""), profile)
        if not url or url in seen:
            continue
        seen.add(url)
        results.append({
            "title": compact_search_text(raw.get("title", "")),
            "url": url,
            "snippet": compact_search_text(raw.get("snippet", "")),
        })
        if len(results) >= max_results:
            break
    return results


def detect_search_challenge(
    engine: SearchEngineProfile | str | None,
    *,
    url: str = "",
    title: str = "",
    text: str = "",
) -> str:
    profile = _engine_or_default(engine)
    page_url = str(url or "").lower()
    page_title = compact_search_text(title).lower()
    page_text = compact_search_text(text).lower()
    for marker in profile.challenge_markers:
        needle = marker.lower()
        if needle in {"/sorry/", "cf-chl-"}:
            if needle in page_url:
                return marker
            continue
        if needle == "before you continue":
            if needle in page_title or page_text.startswith(needle):
                return marker
            continue
        if needle in {"captcha", "recaptcha"}:
            title_is_challenge = (
                page_title == needle
                or f"{needle} challenge" in page_title
                or f"{needle} verification" in page_title
            )
            body_is_challenge = any(phrase in page_text for phrase in (
                f"complete the {needle}",
                f"solve the {needle}",
                f"{needle} challenge",
                f"{needle} verification",
                f"schedule a {needle}",
                f"schedule the {needle}",
                f"scheduled a {needle}",
                f"{needle} has been scheduled",
            ))
            if title_is_challenge or body_is_challenge:
                return marker
            continue
        if needle in page_title or needle in page_text:
            return marker
    return ""


_BLOCKED_URL_MARKERS = (
    "/403",
    "/blocked",
    "/access-denied",
    "/access_denied",
    "/forbidden",
)

_BLOCKED_TITLE_MARKERS = (
    "403 forbidden",
    "access denied",
    "access blocked",
    "forbidden",
)

# Body-text markers are deliberately exact and are consulted only for a
# configured search-result page, mirroring the challenge detector's rule that
# an ordinary article discussing access controls must stay normal evidence.
_BLOCKED_BODY_MARKERS = (
    "403 forbidden",
    "access denied",
    "access blocked",
    "your request has been blocked",
    "you have been blocked",
    "access to this page has been blocked",
)

# Exact/prefix titles emitted by interstitial platforms are structural page
# evidence even outside a search-results URL. Keep this deliberately short:
# ordinary articles may discuss bot checks in their body, but their document
# title is not normally one of these interstitial labels.
_GENERIC_CHALLENGE_TITLE_MARKERS = (
    "just a moment",
    "attention required",
    "performing security verification",
    "security verification",
    "checking your browser",
)


def detect_generic_browser_challenge(*, title: str = "", text: str = "") -> str:
    page_title = compact_search_text(title).lower().rstrip(".! ")
    for marker in _GENERIC_CHALLENGE_TITLE_MARKERS:
        if page_title == marker or page_title.startswith(marker + " "):
            return marker
    # DataDome's verification shell can leave the outer document title as the
    # requested publisher while exposing only its compact bootstrap object in
    # body text.  Require both the bootstrap assignment and the service host;
    # an ordinary article that merely mentions CAPTCHA infrastructure must not
    # be classified as a challenge page.
    page_text = compact_search_text(text).lower()
    if "var dd={" in page_text and "captcha-delivery.com" in page_text:
        return "geo.captcha-delivery.com"
    return ""


def detect_page_blocked(
    matched_profile: SearchEngineProfile | None,
    *,
    url: str = "",
    title: str = "",
    text: str = "",
) -> str:
    """Return a deterministic blocked marker when page evidence proves a block.

    URL and title are always structural signals. Body text is consulted only
    for a configured search-result page so an ordinary article that merely
    mentions blocks or access controls does not become blocked evidence.
    """
    page_url = str(url or "").lower()
    page_title = compact_search_text(title).lower()
    page_text = compact_search_text(text).lower()
    for marker in _BLOCKED_URL_MARKERS:
        if marker in page_url:
            return marker
    for marker in _BLOCKED_TITLE_MARKERS:
        if marker in page_title:
            return marker
    if matched_profile is not None:
        for marker in _BLOCKED_BODY_MARKERS:
            if marker in page_text:
                return marker
    return ""



def classify_browser_page_evidence(
    *,
    url: str = "",
    title: str = "",
    text: str = "",
) -> dict:
    """Return the typed page-level evidence consumed by browser UIs.

    Challenge classification deliberately shares the web-search detector.
    Empty classification is narrower: a textless page is called empty only
    when it is one of the configured search-result pages. Image/canvas pages
    and other ordinary screenshots therefore remain normal evidence.
    """
    page_url = str(url or "")
    parsed = urllib.parse.urlsplit(page_url)
    matched_profile = None
    for profile in ENGINE_PROFILES.values():
        target = urllib.parse.urlsplit(profile.results_url)
        if (parsed.hostname or "").lower() != (target.hostname or "").lower():
            continue
        if parsed.path.rstrip("/") == target.path.rstrip("/"):
            matched_profile = profile
            break
    is_search_page = matched_profile is not None
    # URL/title are structural signals. Body text is consulted only for a
    # configured result page so an ordinary article discussing CAPTCHAs does
    # not become challenge evidence.
    marker = detect_generic_browser_challenge(title=title, text=text)
    if not marker:
        marker = detect_search_challenge(
            matched_profile, url=url, title=title,
        )
    if not marker and is_search_page:
        marker = detect_search_challenge(
            matched_profile, url=url, title=title, text=text,
        )
    if marker:
        return {
            "type": "browser_page_evidence",
            "version": 1,
            "state": "challenge",
            "challenge": compact_search_text(marker)[:120],
        }
    blocked_marker = detect_page_blocked(
        matched_profile, url=url, title=title, text=text,
    )
    if blocked_marker:
        return {
            "type": "browser_page_evidence",
            "version": 1,
            "state": "blocked",
            "blocked": compact_search_text(blocked_marker)[:120],
        }
    if is_search_page and not compact_search_text(title) and not compact_search_text(text):
        return {
            "type": "browser_page_evidence",
            "version": 1,
            "state": "empty",
        }
    return {
        "type": "browser_page_evidence",
        "version": 1,
        "state": "complete",
    }


def harvest_browser_results(
    engine: SearchEngineProfile | str | None,
    payload: dict,
    max_results: int,
) -> tuple[list[dict], dict]:
    profile = _engine_or_default(engine)
    page_url = str(payload.get("url") or "")
    page_title = str(payload.get("title") or "")
    page_text = str(payload.get("text") or "")
    # URL and title are structural page-level signals.  Check them before
    # trusting any links on the page.  Body text is deliberately checked only
    # when no usable result was harvested: an ordinary SERP can legitimately
    # contain result snippets about CAPTCHAs, unusual traffic, or phrases such
    # as "before you continue" without being a challenge page itself.
    marker = detect_search_challenge(
        profile, url=page_url, title=page_title)
    if marker:
        raise ToolError(
            CODE_UPSTREAM,
            f"{profile.id} returned a challenge or consent page instead of "
            "search results.",
            details={
                "provider": profile.id,
                "challenge": marker,
                "url": page_url[:300],
                "screenshot_path": payload.get("screenshot_path"),
                "page_evidence": classify_browser_page_evidence(
                    url=page_url, title=page_title),
            },
        )
    results = []
    seen = set()
    for link in payload.get("links") or []:
        if not isinstance(link, dict):
            continue
        url = normalize_result_href(link.get("href", ""), profile)
        if not url or url in seen:
            continue
        seen.add(url)
        results.append({
            "title": compact_search_text(link.get("text", ""))
                     or urllib.parse.urlsplit(url).hostname or url,
            "url": url,
            "snippet": "",
        })
        if len(results) >= max_results:
            break
    if results:
        evidence = {
            "url": page_url,
            "title": page_title,
            "screenshot_path": payload.get("screenshot_path"),
            "page_evidence": classify_browser_page_evidence(
                url=page_url, title=page_title, text=page_text),
        }
        return results, evidence

    marker = detect_search_challenge(
        profile, url=page_url, title=page_title, text=page_text[:4000])
    if marker:
        raise ToolError(
            CODE_UPSTREAM,
            f"{profile.id} returned a challenge or consent page instead of "
            "search results.",
            details={
                "provider": profile.id,
                "challenge": marker,
                "url": page_url[:300],
                "screenshot_path": payload.get("screenshot_path"),
                "page_evidence": classify_browser_page_evidence(
                    url=page_url, title=page_title, text=page_text[:4000]),
            },
        )
    raise ToolError(
        CODE_UPSTREAM,
        f"{profile.id} rendered an empty or still-loading search page.",
        details={
            "provider": profile.id,
            "state": "empty",
            "url": page_url[:300],
            "screenshot_path": payload.get("screenshot_path"),
            "page_evidence": {
                "type": "browser_page_evidence",
                "version": 1,
                "state": "empty",
            },
            "recommended_action": (
                "Report this failure and stop. Try another configured provider "
                "only when the caller explicitly requested fallback or a "
                "multi-provider comparison; never retry the same provider in "
                "this turn."
            ),
        },
        retryable=True,
    )


def search_http(
    search_url: str,
    max_results: int,
    timeout: int,
    engine: SearchEngineProfile | str | None = None,
) -> list[dict]:
    profile = _engine_or_default(engine)
    if TRANSPORT_HTTP not in profile.transports:
        raise ToolError(
            CODE_VALIDATION,
            f"http search is not available for {profile.id} until an "
            "official or self-hosted API is configured.",
            details={
                "provider": profile.id,
                "transports": sorted(profile.transports),
            },
        )
    try:
        from shared.url_safety import ssrf_safe_urlopen_following
        response_cm = ssrf_safe_urlopen_following(
            search_url,
            headers={
                "User-Agent": _DEFAULT_USER_AGENT,
                "Accept": "text/html,application/xhtml+xml",
            },
            method="GET",
            timeout=timeout,
        )
        with response_cm as response:
            buf = bytearray()
            while len(buf) < _SEARCH_MAX_HTML_BYTES:
                chunk = response.read(
                    min(65536, _SEARCH_MAX_HTML_BYTES - len(buf)))
                if not chunk:
                    break
                buf.extend(chunk)
        return parse_search_results(
            bytes(buf).decode("utf-8", errors="replace"),
            max_results,
            profile,
        )
    except urllib.error.HTTPError as exc:
        raise ToolError(
            CODE_UPSTREAM,
            f"Search provider returned HTTP {exc.code}: {exc.reason}",
            details={"http_status": exc.code, "provider": profile.id},
            retryable=exc.code >= 500,
        ) from exc
    except ValueError as exc:
        raise ToolError(
            CODE_BLOCKED,
            "Search provider URL failed the network safety check.",
            details={"provider": profile.id},
        ) from exc
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(
            CODE_UPSTREAM,
            f"Direct web search failed: {exc}",
            details={"provider": profile.id,
                     "exception_type": type(exc).__name__},
            retryable=True,
        ) from exc


def search_browser(
    search_url: str,
    max_results: int,
    timeout: int,
    engine: SearchEngineProfile | str | None = None,
) -> tuple[list[dict], dict]:
    profile = _engine_or_default(engine)
    if TRANSPORT_BROWSER not in profile.transports:
        raise ToolError(
            CODE_VALIDATION,
            f"browser search is not available for {profile.id}.",
            details={
                "provider": profile.id,
                "transports": sorted(profile.transports),
            },
        )
    try:
        from tools.browser_tools import browser_browse
        raw = browser_browse(
            url=search_url,
            wait_ms=1000,
            timeout_ms=timeout * 1000,
            max_text_chars=12000,
            max_links=max(80, max_results * 8),
            include_external_links=True,
        )
        if not isinstance(raw, str) or raw.lstrip().startswith("ERROR:"):
            raise RuntimeError(str(raw)[:500])
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("browser search returned a non-object payload")
        results, evidence = harvest_browser_results(
            profile, payload, max_results)
        if not evidence.get("url"):
            evidence["url"] = search_url
        return results, evidence
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(
            CODE_UPSTREAM,
            f"Rendered-browser web search failed: {exc}",
            details={"provider": profile.id,
                     "exception_type": type(exc).__name__},
            retryable=True,
        ) from exc


def assert_strategy_supported(
    engine: SearchEngineProfile,
    strategy: str,
) -> None:
    if strategy == "http" and TRANSPORT_HTTP not in engine.transports:
        raise ToolError(
            CODE_VALIDATION,
            f"http search is not available for {engine.id} until an "
            "official or self-hosted API is configured.",
            details={
                "provider": engine.id,
                "strategy": strategy,
                "transports": sorted(engine.transports),
            },
        )
    if strategy == "browser" and TRANSPORT_BROWSER not in engine.transports:
        raise ToolError(
            CODE_VALIDATION,
            f"browser search is not available for {engine.id}.",
            details={
                "provider": engine.id,
                "strategy": strategy,
                "transports": sorted(engine.transports),
            },
        )
