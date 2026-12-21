"""Bounded TQ search/news workflow over AR-owned public browser sessions.

Provider URLs, redirect unwrapping, explicit fallback and multi-outlet evidence
are adapted from TQ tools/web_search_{engines,providers}.py and web_workflow.py.
No shared/user session is navigated. Provider failure never becomes empty success.
"""
from __future__ import annotations

import base64
import hashlib
import html.parser
import json
import math
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit

from .application_services import ApplicationServiceContext
from .browser_control import BrowserControlNotFound
from .web_search import compact_search_text, effective_query, host_matches, normalize_search_domains
from .mediated_web_requests import MediatedWebRequestError


PROVIDERS = {
    "duckduckgo": ("https://html.duckduckgo.com/html/", ("duckduckgo.com", "duck.com"), ("uddg",)),
    "google": ("https://www.google.com/search", ("google.com", "googleusercontent.com", "gstatic.com"), ("q", "url")),
    "bing": ("https://www.bing.com/search", ("bing.com", "live.com", "microsoftonline.com"), ("u", "url", "r")),
    "brave": ("https://search.brave.com/search", ("search.brave.com",), ("url",)),
}
FRESHNESS = {"day": "d", "week": "w", "month": "m", "year": "y"}
MAX_HTML = 512 * 1024
MAX_ARTICLE_BYTES = 8000


def bounded_response(result):
    """Fit the mediated tool's 64 KiB contract, including JSON escaping."""
    result["results_truncated"] = False
    def size():
        return len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    while size() > 60 * 1024 and result["results"]:
        result["results"].pop()
        result["results_truncated"] = True
    result["result_count"] = len(result["results"])
    while size() > 60 * 1024:
        article = max(result.get("articles", ()), key=lambda row: len(row.get("text", "")), default=None)
        if not article or not article.get("text"):
            raise ValueError("Research metadata exceeds the result bound")
        article["text"] = article["text"][:len(article["text"]) // 2]
        article["truncated"] = True
    return result


class ResearchCancelled(RuntimeError):
    pass


def _check(context):
    if context.cancelled() or context.deadline_expired():
        raise ResearchCancelled("Web research was cancelled or reached its deadline")


def _bounded(value, minimum, maximum, name):
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be {minimum} to {maximum}")
    return value


def research_request(value):
    if not isinstance(value, Mapping) or set(value) - {"query", "provider", "fallback_providers", "mode", "max_results", "domains", "freshness", "timeout_seconds"}:
        raise ValueError("Research request has unsupported fields")
    query = value.get("query")
    if not isinstance(query, str):
        raise ValueError("Research query must be text")
    domains = value.get("domains", ())
    if not isinstance(domains, (list, tuple)) or len(domains) > 5 or any(not isinstance(x, str) for x in domains):
        raise ValueError("Research domains must be a list of up to five domains")
    try:
        domains = normalize_search_domains(list(domains))
        query = effective_query(query, [])
    except MediatedWebRequestError as exc:
        raise ValueError(str(exc)) from exc
    provider = value.get("provider", "duckduckgo")
    fallback = value.get("fallback_providers", ())
    if (not isinstance(provider, str) or provider not in PROVIDERS or not isinstance(fallback, (list, tuple)) or len(fallback) > 2
            or any(not isinstance(name, str) or name not in PROVIDERS for name in fallback) or len(set([provider, *fallback])) != 1 + len(fallback)):
        raise ValueError("Choose a provider and up to two distinct explicit fallback providers")
    mode = value.get("mode", "search")
    freshness = value.get("freshness")
    if not isinstance(mode, str) or mode not in {"search", "news"} or (freshness is not None and (not isinstance(freshness, str) or freshness not in FRESHNESS)):
        raise ValueError("Research mode or freshness is invalid")
    return {"query": query, "domains": domains, "provider": provider, "fallback_providers": list(fallback),
            "mode": mode, "freshness": freshness,
            "max_results": _bounded(value.get("max_results", 8), 1, 20, "max_results"),
            "timeout_seconds": _bounded(value.get("timeout_seconds", 90), 1, 120, "timeout_seconds")}


def provider_url(provider, query, freshness):
    params = {"q": query}
    if freshness and provider == "duckduckgo":
        params["df"] = FRESHNESS[freshness]
    elif freshness and provider == "google":
        params["tbs"] = "qdr:" + FRESHNESS[freshness]
    return PROVIDERS[provider][0] + "?" + urlencode(params)


def result_url(provider, href):
    try:
        base, excluded, keys = PROVIDERS[provider]
        if not isinstance(href, str) or len(href) > 4096:
            return ""
        href = urljoin(base, href)
        parsed = urlsplit(href)
        if host_matches(parsed.hostname or "", excluded):
            query = parse_qs(parsed.query)
            href = next((query[key][0] for key in keys if query.get(key)), "")
            if provider == "bing" and href.startswith("a1"):
                encoded = href[2:]
                href = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode("utf-8")
            parsed = urlsplit(href)
        if (len(href) > 2048 or parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password
                or parsed.port not in {None, 80, 443} or host_matches(parsed.hostname, excluded)):
            return ""
        return urlunsplit((parsed.scheme, parsed.netloc.lower(), parsed.path or "/", parsed.query, ""))
    except (ValueError, UnicodeError):
        return ""


class PageText(html.parser.HTMLParser):
    """Bounded HTML input; extract visible text and links without executing it."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.parts, self.article_parts = [], [], []
        self.anchor = None
        self.article_depth = 0
        self.heading_depth = 0
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in {"script", "style", "noscript", "template"}:
            self.hidden += 1
        if tag in {"article", "main"}:
            self.article_depth += 1
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.heading_depth += 1
            if self.anchor is not None and not self.hidden:
                self.anchor[2] = True
        if tag == "a" and not self.hidden and len(self.links) < 1000:
            self.anchor = [attrs.get("href", ""), [], self.heading_depth > 0]
        if tag in {"p", "br", "div", "li", "h1", "h2", "h3"} and not self.hidden:
            self.parts.append(" ")
            if self.article_depth:
                self.article_parts.append(" ")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "template"}:
            self.hidden = max(0, self.hidden - 1)
        if tag in {"article", "main"}:
            self.article_depth = max(0, self.article_depth - 1)
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.heading_depth = max(0, self.heading_depth - 1)
        if tag == "a" and self.anchor:
            self.links.append((self.anchor[0], compact_search_text(" ".join(self.anchor[1])), self.anchor[2]))
            self.anchor = None

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)
            if self.article_depth:
                self.article_parts.append(data)
            if self.anchor:
                self.anchor[1].append(data)

    def text(self, article=False):
        return compact_search_text(" ".join(self.article_parts if article and self.article_parts else self.parts))


def _challenge(page, text=""):
    title = compact_search_text(page.get("title", "")).lower()
    path = urlsplit(page.get("url", "")).path.lower()
    if any(marker in path for marker in ("/sorry/", "/challenge/", "/captcha/")):
        return "Provider verification page"
    if any(title.startswith(marker) for marker in ("just a moment", "access denied", "verify you are human", "before you continue", "attention required")):
        return "Provider verification or access restriction"
    if any(marker in text.lower() for marker in ("made by a human", "unusual traffic", "verify you are human", "anomaly-modal")):
        return "Provider verification page"
    return None


def search_page(provider, page, limit, domains):
    parser = PageText()
    parser.feed(page["html"])
    blocked = _challenge(page)
    results, seen = [], set()
    if not blocked:
        # Provider cards often link the domain before the real headline.
        # Prefer heading links, preserving provider order within each group.
        for href, title, _heading in sorted(parser.links, key=lambda row: not row[2]):
            url = result_url(provider, href)
            host = urlsplit(url).hostname or ""
            if not url or url in seen or not title or (domains and not host_matches(host, tuple(domains))):
                continue
            seen.add(url)
            results.append({"url": url, "title": title[:500], "snippet": ""})
            if len(results) >= limit:
                break
        if not results:
            blocked = _challenge(page, parser.text()[:4000]) or "Provider returned no usable results"
    return {"results": results, "blocked": bool(blocked), "blocked_reason": blocked,
            "body_sha256": hashlib.sha256(page["html"].encode()).hexdigest()}


class BrowserResearch:
    def __init__(self, browser, *, http_search=None):
        self.browser = browser
        self.http_search = http_search

    def _page(self, context, url, *, require_http_success=False):
        _check(context)
        session = self.browser.open_session(context, viewport=(1280, 800))
        sid = session["session_id"]
        failure = None
        try:
            def remaining():
                _check(context)
                return max(1, min(20, math.ceil((context.deadline_monotonic_ns - time.monotonic_ns()) / 1e9)))
            navigation = self.browser.navigate(context, session_id=sid, url=url, policy="public", confirm_private=False, timeout_seconds=remaining())
            if require_http_success:
                status = navigation.get("http_status") if isinstance(navigation, dict) else None
                if type(status) is not int or not 200 <= status < 300:
                    raise ValueError("Source HTTP status is not successful: " + str(status))
            page = self.browser.extract_html(
                context, session_id=sid, max_bytes=MAX_HTML, wait_ms=250,
                timeout_seconds=remaining(),
                **({"source_only": True} if require_http_success else {}),
            )
            _check(context)
            if require_http_success:
                if page.get("url") != navigation.get("url"):
                    raise ValueError("Source changed navigation before extraction")
                page = {**page, "http_status": status}
            return page
        except BaseException as exc:
            failure = exc
            raise
        finally:
            # Closing is still required after the caller cancels. The runtime
            # owns bounded shutdown and retains uncertain H2 cleanup itself.
            try:
                self.browser.close_session(replace(context, cancel_event=None, cancel_signal=None, deadline_monotonic_ns=None), sid)
            except BrowserControlNotFound:
                # Cancellation/timeout can remove the session before this final
                # close. Preserve that failure; a successful page still requires
                # confirmed cleanup, and other cleanup failures remain visible.
                if failure is None:
                    raise
                failure.add_note("Research browser session was already removed during cleanup.")

    def _article(self, context, result):
        try:
            page = self._page(context, result["url"], require_http_success=True)
            parser = PageText()
            parser.feed(page["html"])
            text = parser.text(article=True)
            blocked = _challenge(page)
            if blocked or len(text) < 160:
                raise ValueError(blocked or "Page did not expose enough article text")
            raw = text.encode("utf-8")
            if len(page["url"].encode("utf-8")) > 2048:
                raise ValueError("Article redirect URL exceeds the evidence bound")
            return {"url": page["url"], "requested_url": result["url"], "title": page.get("title", result["title"])[:500],
                    "status": "extracted", "http_status": page["http_status"], "text": raw[:MAX_ARTICLE_BYTES].decode("utf-8", errors="ignore"),
                    "text_sha256": hashlib.sha256(raw).hexdigest(),
                    "truncated": len(raw) > MAX_ARTICLE_BYTES or page.get("html_truncated", False)}
        except ResearchCancelled:
            raise
        except Exception as exc:
            _check(context)
            return {"url": result["url"], "title": result["title"], "status": "failed", "error": str(exc)[:500]}

    def run(self, context: ApplicationServiceContext, value):
        request = research_request(value)
        deadline = time.monotonic_ns() + request["timeout_seconds"] * 10**9
        if context.deadline_monotonic_ns is not None:
            deadline = min(deadline, context.deadline_monotonic_ns)
        context = replace(context, deadline_monotonic_ns=deadline)
        query = effective_query(request["query"], request["domains"])
        attempts, found = [], None
        for provider in [request["provider"], *request["fallback_providers"]]:
            _check(context)
            try:
                if provider == "duckduckgo" and self.http_search is not None:
                    outcome = self.http_search(context, request)
                else:
                    page = self._page(context, provider_url(provider, query, request["freshness"]))
                    outcome = search_page(provider, page, request["max_results"], request["domains"])
                _check(context)
                reason = outcome.get("blocked_reason") if outcome.get("blocked") else None
                if not outcome.get("results"):
                    reason = reason or "Provider returned no usable results"
                attempts.append({"provider": provider, "status": "failed" if reason else "complete", "error": reason})
                if not reason:
                    found = {**outcome, "provider": provider}
                    break
            except ResearchCancelled:
                raise
            except Exception as exc:
                _check(context)
                attempts.append({"provider": provider, "status": "failed", "error": str(exc)[:500]})
        results = found["results"] if found else []
        articles = []
        if request["mode"] == "news" and results:
            selected, hosts = [], set()
            for result in results:
                parsed = urlsplit(result["url"])
                host = (parsed.hostname or "").removeprefix("www.")
                if host in hosts or parsed.path.strip("/") in {"", "news", "latest", "search"}:
                    continue
                hosts.add(host)
                selected.append(result)
                if len(selected) == 3:
                    break
            # Two workers bound browser/RAM usage; result order follows search
            # order. Every opened session is closed before this returns.
            occupied = len(self.browser.list_sessions(context)["sessions"])
            workers = max(1, min(2, self.browser.maximum_sessions_per_owner - occupied))
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ar-news") as executor:
                articles = list(executor.map(lambda row: self._article(context, row), selected))
        _check(context)
        return bounded_response({"schema_version": 1, "query": query, "provider": found["provider"] if found else request["provider"],
                "mode": request["mode"], "domains": request["domains"], "freshness": request["freshness"],
                "freshness_applied": request["freshness"] is None or (found or {}).get("provider") in {"duckduckgo", "google"},
                "results": results, "result_count": len(results), "attempts": attempts,
                "fallback_used": len(attempts) > 1, "blocked": found is None,
                "blocked_reason": None if found else "All requested providers failed; inspect attempts.",
                "articles": articles, "extracted_count": sum(row["status"] == "extracted" for row in articles),
                "source_diversity": "distinct result hostnames; publisher ownership is not inferred",
                "untrusted_external_content": True})
