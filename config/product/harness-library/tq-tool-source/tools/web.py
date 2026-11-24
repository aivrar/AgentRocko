"""Web tools: fetch URLs and search."""
import html.parser as html_parser
import json
import logging
import os
import re
import urllib.error
import urllib.parse

from agent.agent_errors import (
    CODE_BLOCKED,
    CODE_HANDLER,
    CODE_UPSTREAM,
    CODE_VALIDATION,
    ToolError,
)
from agent.agent_tools import register_tool
from shared.url_safety import build_ssrf_safe_request, check_url_safety  # noqa: F401 — re-export
from tools.builtin import _ALLOWED_AGENT_PREFIXES, _validate_agent_path
from tools.web_search_engines import (
    DEFAULT_SEARCH_PROVIDER,
    ENGINE_PROFILES,
    TRANSPORT_BROWSER,
    TRANSPORT_HTTP,
    implemented_provider_ids,
)
from tools.web_search_providers import (
    DuckDuckGoSearchParser as _DuckDuckGoSearchParser,  # noqa: F401
    assert_strategy_supported,
    build_results_url,
    compact_search_text as _compact_search_text,
    normalize_result_href as _normalize_search_href,  # noqa: F401
    parse_search_results as _parse_search_results,
    resolve_search_provider,
    search_browser as _search_browser,
    search_http as _search_http,
)

log = logging.getLogger("bridge.tools.web")

# Phase 5.2 size-cap defaults. Per user's "configurable limits" preference,
# exposed via env + per-call kwargs so operators can tune without code edits.
_DEFAULT_DOWNLOAD_MAX_BYTES = int(os.environ.get("TQ_DOWNLOAD_MAX_BYTES",
                                                  str(500 * 1024 * 1024)))
# web_fetch byte cap multiplier: char-cap × N, since HTML/JSON overhead
# produces more bytes than the final char-truncated output. 8x covers
# typical inline scripts + CSS without ever exceeding a hard memory ceiling.
_WEB_FETCH_BYTE_MULTIPLIER = 8

# Phase 7.6: realistic default User-Agent. The ``LlamaTQ-Agent/1.0``
# string we shipped previously gets filtered by Cloudflare / PerimeterX
# / most commercial bot-detection layers — a research tool needs to
# look like a real browser. Operators who WANT the bot-identifying UA
# back can set ``TQ_WEB_USER_AGENT`` to that string.
_DEFAULT_USER_AGENT = os.environ.get(
    "TQ_WEB_USER_AGENT",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36",
)
_FALLBACK_USER_AGENT = os.environ.get(
    "TQ_WEB_FALLBACK_USER_AGENT",
    "TQ-Research/1.0",
)

_SEARCH_MAX_QUERY_CHARS = 500
_SEARCH_FRESHNESS = frozenset({"", "day", "week", "month", "year"})
_SEARCH_DOMAIN_RX = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$",
    re.IGNORECASE,
)


def _normalize_search_domains(domains: str) -> list[str]:
    normalized = []
    for raw in re.split(r"[,\s]+", str(domains or "").strip()):
        value = raw.strip().lower()
        if not value:
            continue
        if value.startswith("site:"):
            value = value[5:]
        if "://" in value:
            try:
                parsed = urllib.parse.urlsplit(value)
                value = parsed.hostname or ""
            except ValueError:
                value = ""
        value = value.strip("./")
        if (not value or len(value) > 253 or ".." in value
                or not _SEARCH_DOMAIN_RX.fullmatch(value)):
            raise ToolError(
                CODE_VALIDATION,
                f"Invalid search domain filter: {raw}",
                details={"domains": str(domains)[:300]},
            )
        if value not in normalized:
            normalized.append(value)
        if len(normalized) > 5:
            raise ToolError(
                CODE_VALIDATION,
                "At most 5 search domain filters are allowed.",
                details={"domains": normalized},
            )
    return normalized


def _prepare_search_query(
    query: str,
    domains: str,
    freshness: str,
) -> tuple[str, str, list[str]]:
    clean_query = _compact_search_text(query)
    if not clean_query:
        raise ToolError(CODE_VALIDATION, "web_search requires a non-empty query.")
    if len(clean_query) > _SEARCH_MAX_QUERY_CHARS:
        raise ToolError(
            CODE_VALIDATION,
            f"Search query exceeds {_SEARCH_MAX_QUERY_CHARS} characters.",
            details={"query_chars": len(clean_query)},
        )
    fresh = str(freshness or "").strip().lower()
    if fresh not in _SEARCH_FRESHNESS:
        raise ToolError(
            CODE_VALIDATION,
            "freshness must be empty, day, week, month, or year.",
            details={"freshness": fresh},
        )
    domain_list = _normalize_search_domains(domains)
    effective_query = clean_query
    if domain_list:
        site_filter = " OR ".join(f"site:{domain}" for domain in domain_list)
        effective_query = f"{clean_query} ({site_filter})"
    return effective_query, fresh, domain_list


def _filter_search_results(
    results: list[dict],
    domains: list[str],
    max_results: int,
) -> list[dict]:
    """Enforce domain constraints independently of the search provider.

    ``site:`` is useful for provider recall but it is only a query hint.  A
    constrained research request must not trust the provider to exclude an
    unrelated result.  Match the exact host or one of its subdomains and
    preserve provider ordering.
    """
    filtered = []
    for result in results:
        try:
            host = (urllib.parse.urlsplit(
                str(result.get("url") or "")).hostname or "").lower().rstrip(".")
        except (TypeError, ValueError):
            host = ""
        if domains and not any(
                host == domain or host.endswith("." + domain)
                for domain in domains):
            continue
        filtered.append(result)
        if len(filtered) >= max_results:
            break
    return filtered


@register_tool(
    "web_search_providers",
    "List the currently registered public web-search engines and their "
    "available transports. This is a local catalog lookup with no network "
    "request. Use it before selecting a non-default provider; then call "
    "web_search with one exact provider id.",
    category="web",
)
def web_search_providers() -> str:
    """Return the dynamic provider catalog used by web_search."""
    providers = []
    for provider_id in implemented_provider_ids():
        profile = ENGINE_PROFILES[provider_id]
        providers.append({
            "id": provider_id,
            "transports": sorted(profile.transports),
            "freshness": bool(profile.freshness_param),
        })
    return json.dumps({
        "default": DEFAULT_SEARCH_PROVIDER,
        "count": len(providers),
        "providers": providers,
    }, ensure_ascii=False)


@register_tool(
    "web_search",
    "Search the current public web and return structured title, URL, and "
    "snippet results. The default engine is DuckDuckGo HTML. Optional "
    "provider selects an exact id returned by web_search_providers; "
    "browser-only engines "
    "open one first results page. strategy=auto uses HTTP when the engine "
    "supports it and otherwise one rendered browse; strategy=http or "
    "browser forces one route. The browser route includes screenshot_path "
    "evidence that the Canvas can display. Use domains for comma-separated "
    "site filters and freshness for day, week, month, or year. Cite "
    "returned URLs in the answer.",
    category="web",
    # strategy=auto can fall back to Camoufox, so the scheduler must treat
    # every invocation as potentially browser-backed.
    parallel_safe=False,
)
def web_search(query: str, max_results: int = 8, domains: str = "",
               freshness: str = "", strategy: str = "auto",
               timeout: int = 20, provider: str = "") -> str:
    """Search the public web through a direct or rendered-browser route.

    Args:
        query: Search terms, up to 500 characters.
        max_results: Number of results to return, clamped to 1 through 20.
        domains: Optional comma-separated domains to constrain the search.
        freshness: Empty, day, week, month, or year.
        strategy: auto, http, or browser.
        timeout: Per-route deadline in seconds, clamped to 5 through 45.
        provider: Optional exact id from web_search_providers. Empty uses
            TQ_WEB_SEARCH_PROVIDER or duckduckgo.
    """
    try:
        max_results = max(1, min(20, int(max_results)))
    except (TypeError, ValueError):
        max_results = 8
    try:
        timeout = max(5, min(45, int(timeout)))
    except (TypeError, ValueError):
        timeout = 20
    selected = str(strategy or "auto").strip().lower()
    if selected not in {"auto", "http", "browser"}:
        raise ToolError(
            CODE_VALIDATION,
            "strategy must be auto, http, or browser.",
            details={"strategy": selected},
        )

    engine = resolve_search_provider(provider)
    assert_strategy_supported(engine, selected)
    effective_query, fresh, domain_list = _prepare_search_query(
        query, domains, freshness)
    search_url = build_results_url(engine, effective_query, fresh)
    # Scan beyond the requested output count when an allowlist is active so
    # an unrelated provider result cannot crowd out a later allowed result.
    scan_limit = (min(60, max_results * 4) if domain_list else max_results)
    attempts = []
    browser_evidence = None
    failures = []
    try_http = selected == "http" or (
        selected == "auto" and TRANSPORT_HTTP in engine.transports)
    try_browser = selected == "browser" or (
        selected == "auto" and TRANSPORT_BROWSER in engine.transports)

    if try_http:
        try:
            results = _filter_search_results(
                _search_http(search_url, scan_limit, timeout, engine),
                domain_list,
                max_results,
            )
            attempts.append({"strategy": "http", "count": len(results)})
            if results or selected == "http":
                return json.dumps({
                    "query": _compact_search_text(query),
                    "effective_query": effective_query,
                    "provider": engine.id,
                    "strategy": "http",
                    "domains": domain_list,
                    "count": len(results),
                    "results": results,
                    "attempts": attempts,
                }, ensure_ascii=False)
        except ToolError as exc:
            if selected == "http":
                raise
            failures.append(exc)
            attempts.append({"strategy": "http", "status": "failed"})

    if try_browser:
        try:
            results, browser_evidence = _search_browser(
                search_url, scan_limit, timeout, engine)
            results = _filter_search_results(
                results, domain_list, max_results)
            attempts.append({"strategy": "browser", "count": len(results)})
            output = {
                "query": _compact_search_text(query),
                "effective_query": effective_query,
                "provider": engine.id,
                "strategy": "browser",
                "domains": domain_list,
                "fallback_used": selected == "auto",
                "count": len(results),
                "results": results,
                "attempts": attempts,
                "browser_evidence": browser_evidence,
            }
            if browser_evidence and browser_evidence.get("screenshot_path"):
                output["canvas_path"] = browser_evidence["screenshot_path"]
            return json.dumps(output, ensure_ascii=False)
        except ToolError as exc:
            failures.append(exc)
            attempts.append({"strategy": "browser", "status": "failed"})
            if selected == "browser" or exc.details.get("state") == "empty":
                raise

    if failures:
        failure_details = {
            "provider": engine.id,
            "attempts": attempts,
            "causes": [failure.to_dict() for failure in failures],
        }
        for failure in reversed(failures):
            screenshot_path = failure.details.get("screenshot_path")
            if screenshot_path:
                failure_details["screenshot_path"] = screenshot_path
                break
        raise ToolError(
            CODE_UPSTREAM,
            "Web search failed through every requested strategy.",
            details=failure_details,
            retryable=any(failure.retryable for failure in failures),
        )
    return json.dumps({
        "query": _compact_search_text(query),
        "effective_query": effective_query,
        "provider": engine.id,
        "strategy": selected,
        "domains": domain_list,
        "count": 0,
        "results": [],
        "attempts": attempts,
    }, ensure_ascii=False)


@register_tool(
    "web_fetch",
    "Fetch the content of a URL. Returns the page text (HTML stripped to text for readability).",
    category="web",
)
def web_fetch(url: str, max_chars: int = 20000, user_agent: str = "") -> str:
    """Fetch a URL and return its text content.

    Phase 7.6: ``user_agent`` kwarg overrides the realistic default
    (Chrome/132 per ``TQ_WEB_USER_AGENT``); pass the old
    ``LlamaTQ-Agent/1.0`` string explicitly if you want to re-identify
    as a bot."""
    log.info("WEB_FETCH url=%s", url[:200])
    ua = user_agent.strip() if user_agent else _DEFAULT_USER_AGENT
    # A few documentation CDNs reject a browser-looking UA when the request
    # (correctly) lacks a browser's full Client-Hints fingerprint. On a 403
    # from the default UA only, retry once with an honest research-client UA.
    # Explicit caller UAs are never overridden. Both attempts retain the same
    # DNS-pinning and per-hop SSRF checks.
    request_uas = [ua]
    if not user_agent and ua != _FALLBACK_USER_AGENT:
        request_uas.append(_FALLBACK_USER_AGENT)
    for attempt, request_ua in enumerate(request_uas):
        try:
            # SBX-004: follow redirects with per-hop SSRF re-validation.
            from shared.url_safety import ssrf_safe_urlopen_following
            _resp_cm = ssrf_safe_urlopen_following(
                url,
                headers={
                    "User-Agent": request_ua,
                    "Accept": "text/html,application/json,text/plain",
                },
                method="GET",
                timeout=30,
            )
            break
        except urllib.error.HTTPError as e:
            if e.code == 403 and attempt + 1 < len(request_uas):
                log.info("WEB_FETCH 403 with default UA; retrying honest UA url=%s",
                         url[:200])
                continue
            raise ToolError(
                CODE_UPSTREAM,
                f"HTTP {e.code}: {e.reason} â€” {url}",
                details={"http_status": e.code, "url": url},
                retryable=(e.code >= 500),
            ) from e
        except ValueError as e:
            log.warning("WEB_FETCH SSRF blocked url=%s", url[:200])
            raise ToolError(
                CODE_BLOCKED,
                "URL targets a private/localhost address (or redirects to one) "
                "and is not allowed.",
                details={"url": url[:200]},
            ) from e
        except Exception as e:
            raise ToolError(
                CODE_UPSTREAM,
                f"Fetch failed: {e}",
                details={"url": url, "exception_type": type(e).__name__},
                retryable=True,
            ) from e
    try:
        with _resp_cm as resp:
            content_type = resp.headers.get("Content-Type", "")
            # Bounded read: stop at max_chars * byte-multiplier. Previously
            # resp.read() was unbounded — a misbehaving page could consume
            # unlimited memory in the bridge process before the truncate.
            byte_cap = max_chars * _WEB_FETCH_BYTE_MULTIPLIER
            buf = bytearray()
            while len(buf) < byte_cap:
                chunk = resp.read(min(65536, byte_cap - len(buf)))
                if not chunk:
                    break
                buf.extend(chunk)
            raw = bytes(buf).decode("utf-8", errors="replace")

            # If JSON, return formatted
            if "json" in content_type:
                try:
                    data = json.loads(raw)
                    formatted = json.dumps(data, indent=2)
                    if len(formatted) > max_chars:
                        formatted = formatted[:max_chars] + "\n...[truncated]"
                    return formatted
                except json.JSONDecodeError:
                    pass

            # Strip HTML tags for readability
            if "html" in content_type:
                raw = _strip_html(raw)

            if len(raw) > max_chars:
                raw = raw[:max_chars] + "\n...[truncated]"
            return raw
    except urllib.error.HTTPError as e:
        raise ToolError(
            CODE_UPSTREAM,
            f"HTTP {e.code}: {e.reason} — {url}",
            details={"http_status": e.code, "url": url},
            retryable=(e.code >= 500),
        ) from e
    except Exception as e:
        raise ToolError(
            CODE_UPSTREAM,
            f"Fetch failed: {e}",
            details={"url": url, "exception_type": type(e).__name__},
            retryable=True,
        ) from e


@register_tool(
    "download_file",
    "Download a file from a URL and save it to disk. "
    "Use for downloading scripts, datasets, models, archives, etc. "
    "Returns the saved file path and size.",
    category="web",
    parallel_safe=False,
)
def download_file(url: str, save_path: str, timeout: int = 60,
                  max_bytes: int | None = None,
                  user_agent: str = "") -> str:
    """Download a URL to a local file path.

    Phase 5.2: ``max_bytes`` is a per-call kwarg (with env override
    ``TQ_DOWNLOAD_MAX_BYTES``) — no more hardcoded 500MB literal in the
    middle of the read loop.

    Phase 7.6: ``user_agent`` kwarg overrides the realistic default.
    """
    log.info("DOWNLOAD_FILE url=%s save_path=%s", url[:200], save_path)
    if max_bytes is None:
        max_bytes = _DEFAULT_DOWNLOAD_MAX_BYTES
    ua = user_agent.strip() if user_agent else _DEFAULT_USER_AGENT

    # Phase 9.5: validate save_path via the shared path-safety helper in
    # builtin. Previously this used ``posixpath.normpath`` alone, which did
    # not resolve symlinks. ``_validate_agent_path`` uses ``realpath`` +
    # traversal guard so a download target that resolves outside the
    # allowed prefix chain (via a symlinked intermediate directory) is
    # rejected up-front.
    #
    # Audit M-tools-3 (2026-04-20): the VALIDATED path is now the one
    # used for all downstream filesystem operations. Previously the
    # validator ran, its result was discarded, and the original
    # ``save_path`` drove ``open``/``os.path.dirname``/``unlink`` —
    # re-introducing the symlink-escape the validator was added to
    # close. Using the canonical ``validated`` path everywhere makes
    # the check load-bearing.
    validated = _validate_agent_path(save_path)
    if validated is None:
        raise ToolError(
            CODE_BLOCKED,
            f"Download path blocked: {save_path}. Allowed prefixes: {', '.join(_ALLOWED_AGENT_PREFIXES)}",
            details={"save_path": save_path},
        )

    try:
        # SBX-004: DNS-pin, SNI-preserving HTTPS, with per-hop redirect
        # re-validation so a 3xx can't reach an internal target.
        from shared.url_safety import ssrf_safe_urlopen_following
        _dl_resp_cm = ssrf_safe_urlopen_following(
            url,
            headers={"User-Agent": ua},
            method="GET",
            timeout=timeout,
        )
    except ValueError:
        log.warning("DOWNLOAD_FILE SSRF blocked url=%s", url[:200])
        raise ToolError(
            CODE_BLOCKED,
            "URL targets a private/localhost address (or redirects to one) "
            "and is not allowed.",
            details={"url": url[:200]},
        )

    # Use the validated canonical path for all FS operations. Create the
    # parent dir if needed. Download to a sibling ``.part`` file so an
    # interrupted or over-cap download never leaves a truncated file at
    # the caller's target — audit M-tools-3.
    parent = os.path.dirname(validated)
    if parent and not os.path.exists(parent):
        try:
            os.makedirs(parent, exist_ok=True)
        except Exception as e:
            raise ToolError(
                CODE_HANDLER,
                f"Error creating directory {parent}: {e}",
                details={"parent": parent, "exception_type": type(e).__name__},
            ) from e
    part_path = validated + ".part"

    success = False
    try:
        with _dl_resp_cm as resp:
            with open(part_path, "wb") as f:
                total = 0
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    # Audit M-tools-3 (2026-04-20): enforce the byte
                    # cap BEFORE writing this chunk, not after. The
                    # previous ordering (``write`` then ``total > cap``
                    # after) let each download overshoot by up to one
                    # chunk (~64 KiB) past the declared limit.
                    if total + len(chunk) > max_bytes:
                        # B-52 (audit 2026-04-26): the previous code
                        # returned a "Download aborted: ..." STRING,
                        # which automation classifies as success unless
                        # it explicitly inspects the body. Raise a
                        # ToolError so the dispatcher reports a real
                        # failure (and the partial file gets cleaned
                        # via the ``finally`` block).
                        raise ToolError(
                            CODE_BLOCKED,
                            (f"Download aborted: would exceed "
                             f"{max_bytes:,} byte limit "
                             f"(had {total:,}, chunk is "
                             f"{len(chunk):,})"),
                            details={"url": url, "max_bytes": max_bytes,
                                     "had_bytes": total,
                                     "chunk_bytes": len(chunk)},
                        )
                    f.write(chunk)
                    total += len(chunk)

        # Atomic rename: partial file is replaced with the final target
        # only after a successful write loop. If the process dies or the
        # stream errors, the caller's ``validated`` path doesn't exist
        # (they can detect failure via the absence) rather than seeing
        # a truncated body.
        os.replace(part_path, validated)
        size = os.path.getsize(validated)
        success = True
        return f"Downloaded {size:,} bytes to {validated}"
    except urllib.error.HTTPError as e:
        raise ToolError(
            CODE_UPSTREAM,
            f"HTTP {e.code}: {e.reason} — {url}",
            details={"http_status": e.code, "url": url},
            retryable=(e.code >= 500),
        ) from e
    except ToolError:
        raise
    except Exception as e:
        raise ToolError(
            CODE_UPSTREAM,
            f"Download failed: {e}",
            details={"url": url, "exception_type": type(e).__name__},
            retryable=True,
        ) from e
    finally:
        # Clean the partial file on ANY failure path, including the
        # byte-cap abort above (which returns before ``success`` is set).
        # Always operate on the validated canonical path.
        if not success:
            for path_to_clean in (part_path, validated):
                try:
                    os.unlink(path_to_clean)
                except OSError:
                    pass


class _HTMLTextExtractor(html_parser.HTMLParser):
    """HTMLParser subclass that extracts visible text, stripping scripts,
    styles, and decoding entities properly."""
    _SKIP_TAGS = frozenset(("script", "style", "noscript"))

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._pieces: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag.lower() in self._SKIP_TAGS:
            self._skip_depth += 1
        elif tag.lower() in ("br", "p", "div", "li", "tr", "h1", "h2",
                              "h3", "h4", "h5", "h6"):
            self._pieces.append("\n")

    def handle_endtag(self, tag):
        if tag.lower() in self._SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)

    def handle_data(self, data):
        if self._skip_depth == 0:
            self._pieces.append(data)

    def get_text(self) -> str:
        import re
        text = "".join(self._pieces)
        text = re.sub(r'[ \t]+', ' ', text)
        text = re.sub(r'\n{3,}', '\n\n', text)
        return text.strip()


def _strip_html(html):
    """Extract visible text from HTML using html.parser."""
    extractor = _HTMLTextExtractor()
    extractor.feed(html)
    return extractor.get_text()
