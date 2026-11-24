"""Phase 3 wrap-up: composite web-workflow tools.

These are higher-level building blocks composed from the proven primitives
in `tools/browser_tools.py`. The motivation is small-LLM reliability: a
weak model can struggle to chain 5-7 primitive calls correctly (typos in
tool names, fumbled JSON, missed steps). The composite tools collapse
common multi-step flows into a single atomic action that's much easier
for the model to express.

Each composite tool:
  - Opens a session if one isn't supplied
  - Runs the multi-step flow inside that session
  - Closes the session it created (only if the caller didn't supply one)
  - Returns a flat result dict the agent can read directly

The primitives stay registered for the 20% of cases where these don't fit.

Tool category: `web_workflow` — separate from `browser` so profiles can
opt into the high-level abstraction without granting access to the
low-level primitives.
"""
from __future__ import annotations

import json
import logging
import concurrent.futures
import re
import time
from urllib.parse import urlsplit, urlunsplit
from typing import Dict

from agent.agent_tools import register_tool
from tools.browser_tools import (
    browser_browse, browser_click, browser_fill_form,
    browser_session_open, browser_session_close,
    clean_session_id, run_in_session,
)
from tools import web

log = logging.getLogger("bridge.tools.web_workflow")


def _ensure_session(session_id: str) -> tuple[str, bool]:
    """Return (session_id, owned) where owned=True means we created the
    session and are responsible for closing it on exit."""
    session_id = clean_session_id(session_id)
    if session_id:
        return session_id, False
    open_resp = browser_session_open()
    try:
        sid = json.loads(open_resp).get("session_id", "")
    except (json.JSONDecodeError, AttributeError):
        sid = ""
    if not sid:
        raise RuntimeError(f"failed to open session: {open_resp}")
    return sid, True


def _close_if_owned(session_id: str, owned: bool):
    if owned:
        try:
            browser_session_close(session_id)
        except Exception as e:
            log.warning("auto-close of owned session %s failed: %s", session_id, e)


def _normalize_news_url(raw_url: str) -> str:
    """Normalize a candidate article URL for deterministic evidence.

    - keep only http/https links
    - lowercase host/scheme
    - drop URL fragments
    - keep query/path as returned by search
    """
    value = str(raw_url or "").strip()
    if not value:
        return ""
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname or ""
        port = parsed.port
    except (TypeError, ValueError):
        return ""
    if not parsed.scheme or not parsed.netloc:
        return ""
    if parsed.scheme.lower() not in {"http", "https"}:
        return ""
    if not hostname:
        return ""
    # urlsplit().hostname removes IPv6 brackets. Put them back when rebuilding
    # the authority while still dropping credentials from untrusted results.
    netloc = hostname.lower()
    if ":" in netloc:
        netloc = f"[{netloc}]"
    if port:
        netloc = f"{netloc}:{port}"
    path = parsed.path or "/"
    query = parsed.query
    return urlunsplit((parsed.scheme.lower(), netloc, path, query, ""))


_NEWS_INDEX_LEAVES = {
    "", "archive", "archives", "category", "home", "index", "latest",
    "latest-news", "news", "search", "stories", "topics",
}

_MULTI_SOURCE_MAX_ARTICLES = 3
_MULTI_SOURCE_MAX_BROWSE_ATTEMPTS = 5
_MULTI_SOURCE_MAX_BATCHES = 2
_NEWS_PROVIDER_MAX_ATTEMPTS = 3


def _normalize_news_title(title: object) -> str:
    """Return an exact, case-insensitive title key for deduplication."""
    return " ".join(str(title or "").casefold().split())


def _is_probable_news_article(url: str) -> bool:
    """Distinguish likely articles from news home/index pages.

    This is intentionally small and explainable. It recognizes common dated,
    explicitly article-shaped, and descriptive-slug paths; it does not score
    publishers, retry URLs, or invent a destination that search did not return.
    """
    normalized = _normalize_news_url(url)
    if not normalized:
        return False
    parsed = urlsplit(normalized)
    path = parsed.path or "/"
    segments = [segment for segment in path.split("/") if segment]
    if not segments:
        return False
    leaf = segments[-1].lower().removesuffix(".html").removesuffix(".htm")
    if leaf in _NEWS_INDEX_LEAVES:
        return False
    if leaf in {"article", "story"} and parsed.query:
        return True
    lowered = [segment.lower() for segment in segments]
    if any(segment in {"article", "articles", "story"} for segment in lowered[:-1]):
        return True
    if re.search(r"/(?:19|20)\d{2}/(?:0?[1-9]|1[0-2])(?:/|$)", path):
        return True
    # Search result article slugs are normally descriptive and multi-word.
    # Requiring both length and separators avoids treating `/technology/` or
    # another single category as an article.
    separators = leaf.count("-") + leaf.count("_")
    return len(leaf) >= 20 and separators >= 2


def _coerce_news_state(page_evidence: object) -> str:
    if not isinstance(page_evidence, dict):
        return "failure"
    state = str(page_evidence.get("state", "complete")).lower()
    return state if state in {
        "complete", "empty", "challenge", "blocked", "failure"
    } else "failure"


def _split_news_providers(provider: str) -> list[str]:
    """Split a provider string into ordered unique source IDs."""
    providers = []
    for raw in str(provider or "").split(","):
        value = raw.strip()
        if not value:
            continue
        if value not in providers:
            providers.append(value)
    return providers or [""]


# ── Tool 1: web_login ─────────────────────────────────────────────


@register_tool(
    "web_login",
    "Log into a website in a single atomic action. Opens a session, "
    "navigates to the URL, fills the login form fields, submits, and "
    "verifies success. Returns JSON with the session_id (kept open for "
    "subsequent tool calls) and the post-login URL/title/text snippet. "
    "fields is a {selector_or_label: value} dict — typically "
    "{'#username': '...', '#password': '...'}. success_marker (optional) "
    "is a substring to look for on the post-submit page; if not provided, "
    "we assume success when the URL changes after submit (redirect). On "
    "failure the auto-opened session is closed. Pass session_id to reuse "
    "an existing session instead of opening a new one.",
    category="web_workflow",
)
def web_login(url: str, fields: Dict[str, str] | str,
              success_marker: str = "", session_id: str = "") -> str:
    if not url:
        return "ERROR: web_login requires url"
    if isinstance(fields, str):
        try:
            fields = json.loads(fields)
        except json.JSONDecodeError:
            return "ERROR: web_login 'fields' must be a dict or JSON object"
    if not isinstance(fields, dict) or not fields:
        return "ERROR: web_login requires a non-empty fields dict"
    log.info("WEB_LOGIN url=%s fields=%d session=%s",
             url[:200], len(fields), session_id or "(new)")
    sid, owned = _ensure_session(session_id)
    try:
        # Step 1: navigate (captures cookies + CSRF)
        nav_resp = browser_browse(url=url, session_id=sid, wait_ms=2000)
        nav = json.loads(nav_resp)
        login_url = nav.get("url", url)

        # Step 2: fill + submit
        fill_resp = browser_fill_form(fields=fields, submit=True, session_id=sid)
        fill = json.loads(fill_resp)
        if isinstance(fill, str) or "error" in (fill if isinstance(fill, dict) else {}):
            _close_if_owned(sid, owned)
            return json.dumps({"ok": False, "error": fill_resp,
                               "session_id": None})

        post_url = fill.get("url", "")
        post_title = fill.get("title", "")
        post_text = fill.get("text", "") or ""

        # Step 3: success check
        if success_marker:
            ok = success_marker.lower() in post_text.lower()
        else:
            # Heuristic: redirect to a different URL counts as success
            ok = post_url and post_url != login_url
        if not ok:
            _close_if_owned(sid, owned)
            return json.dumps({
                "ok": False,
                "error": "login failed: did not detect redirect or success marker",
                "url": post_url,
                "title": post_title,
                "text_snippet": post_text[:300],
                "session_id": None,
            })

        return json.dumps({
            "ok": True,
            "session_id": sid,
            "url": post_url,
            "title": post_title,
            "text_snippet": post_text[:500],
            "links_count": len(fill.get("links", []) or []),
        })
    except Exception as e:
        _close_if_owned(sid, owned)
        log.error("WEB_LOGIN failed: %s", e, exc_info=True)
        return f"ERROR: web_login failed: {e}"


# ── Tool 2: web_register ──────────────────────────────────────────


# Fallback text markers — used only if the DOM query below fails. The
# primary detection path queries the page for real altcha elements so we
# don't miss iframe-loaded widgets or non-English pages.
_ALTCHA_MARKERS = ("<altcha-widget", "altcha_checkbox", "I'm not a robot",
                   "I am not a robot")
# Selectors recognizing a real ALTCHA widget. A hit on ANY of these means
# the page has an ALTCHA — we don't rely on the exact ID/class.
_ALTCHA_ELEMENT_SELECTORS = (
    "altcha-widget, #altcha_checkbox, [data-altcha], "
    "input[name=altcha], input[name='altcha-verify']"
)
# Selectors for the clickable verification checkbox. First match wins.
_ALTCHA_CHECKBOX_SELECTORS = (
    "#altcha_checkbox, altcha-widget input[type=checkbox], "
    "[data-altcha-checkbox], input[name='altcha-check']"
)


@register_tool(
    "web_register",
    "Register a new account on a website in a single atomic action. "
    "Opens a session, navigates to the registration URL, fills the form, "
    "automatically handles ALTCHA proof-of-work captchas if detected, "
    "submits, and verifies success. Returns JSON with the session_id "
    "(kept open if the login is already established) and the post-registration "
    "URL/title. fields is a {selector_or_label: value} dict — typically "
    "{'#username':'...', '#email':'...', '#password':'...', '#password_confirm':'...'}. "
    "captcha controls captcha handling: 'auto' (default — detect ALTCHA and "
    "click+wait), 'none' (skip). DO NOT use this to solve human-solver "
    "captchas (reCAPTCHA, hCaptcha) — those are explicitly forbidden by "
    "the agent profile.",
    category="web_workflow",
)
def web_register(url: str, fields: Dict[str, str] | str,
                 captcha: str = "auto", session_id: str = "") -> str:
    if not url:
        return "ERROR: web_register requires url"
    if isinstance(fields, str):
        try:
            fields = json.loads(fields)
        except json.JSONDecodeError:
            return "ERROR: web_register 'fields' must be a dict or JSON object"
    if not isinstance(fields, dict) or not fields:
        return "ERROR: web_register requires a non-empty fields dict"
    log.info("WEB_REGISTER url=%s fields=%d captcha=%s session=%s",
             url[:200], len(fields), captcha, session_id or "(new)")
    sid, owned = _ensure_session(session_id)
    try:
        # Navigate to the registration page
        nav_resp = browser_browse(url=url, session_id=sid, wait_ms=2500)
        nav = json.loads(nav_resp)
        reg_url = nav.get("url", url)
        has_altcha = False
        if captcha == "auto":
            # Primary: DOM query — catches iframe-mounted and non-English widgets
            try:
                def _check_altcha(page):
                    return page.locator(_ALTCHA_ELEMENT_SELECTORS).count() > 0
                has_altcha = run_in_session(sid, _check_altcha, timeout=5)
            except Exception as e:
                log.debug("ALTCHA DOM query failed: %s — falling back to text", e)
                has_altcha = False
            # Fallback: text-marker sweep if DOM query turned up nothing
            if not has_altcha:
                page_text = (nav.get("text") or "").lower()
                has_altcha = any(m.lower() in page_text for m in _ALTCHA_MARKERS)
        if has_altcha:
            log.info("WEB_REGISTER detected ALTCHA on %s", reg_url)

        # Two paths depending on captcha presence:
        # - No captcha: just fill_form with submit=true (one-shot)
        # - ALTCHA present: fill fields without submitting, click the
        #   altcha checkbox, wait for the data-state to flip to 'verified',
        #   then click submit. All on the worker thread of the session.
        if not has_altcha:
            fill_resp = browser_fill_form(
                fields=fields, submit=True, session_id=sid)
            fill = json.loads(fill_resp)
        else:
            fill_resp = browser_fill_form(
                fields=fields, submit=False, session_id=sid)
            fill = json.loads(fill_resp)

            # ALTCHA flow inside one closure on the worker thread.
            # Capture selector constants at closure-build time so worker
            # thread isn't dependent on module-level names.
            _cb_sel = _ALTCHA_CHECKBOX_SELECTORS

            def _altcha_and_submit(page):
                # Focus + click the checkbox to start the PoW. The selector
                # is a comma-separated list; .first picks whichever is in
                # the DOM first so we don't have to know the exact ID.
                try:
                    page.locator(_cb_sel).first.focus()
                    time.sleep(0.3)
                    page.locator(_cb_sel).first.check(timeout=8000)
                except Exception as e:
                    log.warning("altcha checkbox interact failed: %s", e)
                    return {"ok": False, "error":
                            f"altcha checkbox not found: {e}"}

                # Poll the data-state attribute for up to 30s
                deadline = time.time() + 30
                state = "unknown"
                while time.time() < deadline:
                    try:
                        state = page.locator(
                            "altcha-widget .altcha"
                        ).get_attribute("data-state") or "unknown"
                    except Exception:
                        state = "err"
                    if state in ("verified", "error"):
                        break
                    time.sleep(0.5)
                if state != "verified":
                    return {"ok": False, "error":
                            f"altcha did not verify (state={state})"}

                # Now click submit
                page.locator(
                    "button[type=submit], input[type=submit]"
                ).first.click(timeout=15000)
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=15000)
                except Exception:
                    pass
                try:
                    page.wait_for_timeout(1500)
                except Exception:
                    pass
                body = page.evaluate(
                    "() => { const r = document.body || document.documentElement; "
                    "return r ? (r.innerText || '') : ''; }"
                ) or ""
                return {
                    "ok": True,
                    "url": page.url,
                    "title": page.title() or "",
                    "text": body[:3000],
                }

            altcha_result = run_in_session(
                sid, _altcha_and_submit, timeout=60)
            if not altcha_result.get("ok"):
                _close_if_owned(sid, owned)
                return json.dumps({
                    "ok": False,
                    "error": altcha_result.get("error", "altcha flow failed"),
                    "session_id": None,
                })
            fill = altcha_result  # use the post-altcha state

        post_url = fill.get("url", "")
        post_title = fill.get("title", "")
        post_text = fill.get("text", "") or ""
        ok = post_url and post_url != reg_url

        if not ok:
            _close_if_owned(sid, owned)
            return json.dumps({
                "ok": False,
                "error": "registration may have failed: no redirect",
                "url": post_url,
                "title": post_title,
                "text_snippet": post_text[:400],
                "session_id": None,
            })

        return json.dumps({
            "ok": True,
            "session_id": sid,
            "url": post_url,
            "title": post_title,
            "text_snippet": post_text[:400],
            "altcha_handled": has_altcha,
        })
    except Exception as e:
        _close_if_owned(sid, owned)
        log.error("WEB_REGISTER failed: %s", e, exc_info=True)
        return f"ERROR: web_register failed: {e}"


# ── Tool 3: web_navigate_and_act ──────────────────────────────────


@register_tool(
    "web_navigate_and_act",
    "Find a link on a page by its visible text and follow it. Resolves "
    "ambiguity automatically: prefers exact match, then shortest match, "
    "then first match. If no link contains the action_text, falls back "
    "to a text-based click. Returns JSON {ok, matched_link, destination}. "
    "session_id is required (this tool only makes sense in a stateful "
    "session) — open one with web_session or browser_session_open first. "
    "Use this instead of fabricating URLs from text — picks REAL hrefs "
    "from the page's links array.",
    category="web_workflow",
)
def web_navigate_and_act(action_text: str, session_id: str,
                         start_url: str = "") -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: web_navigate_and_act requires session_id (open with web_session first)"
    if not action_text:
        return "ERROR: web_navigate_and_act requires action_text"
    log.info("WEB_NAVIGATE_AND_ACT text=%r start=%s session=%s",
             action_text[:80], start_url[:200], session_id)
    try:
        # Step 1: load the start page (or use current if start_url empty)
        nav_resp = browser_browse(
            url=start_url or "", session_id=session_id, wait_ms=1500)
        nav = json.loads(nav_resp)
        links = nav.get("links") or []

        # Step 2: find a matching link
        target_low = action_text.lower()
        matches = [l for l in links
                   if target_low in (l.get("text") or "").lower()]
        if matches:
            # Prefer exact, then shortest, then first
            exact = [l for l in matches
                     if (l.get("text") or "").lower() == target_low]
            if exact:
                chosen = exact[0]
            else:
                chosen = min(matches, key=lambda l: len(l.get("text") or ""))

            dest_resp = browser_browse(
                url=chosen.get("href", ""), session_id=session_id, wait_ms=1500)
            dest = json.loads(dest_resp)
            return json.dumps({
                "ok": True,
                "matched_link": chosen,
                "destination": {
                    "url": dest.get("url"),
                    "title": dest.get("title"),
                    "text_snippet": (dest.get("text") or "")[:400],
                    "links_count": len(dest.get("links") or []),
                },
            })

        # Step 3: fallback to text-click
        click_resp = browser_click(
            target=action_text, session_id=session_id, timeout_ms=15000)
        try:
            click = json.loads(click_resp)
            return json.dumps({
                "ok": True,
                "matched_link": None,
                "fallback": "text_click",
                "destination": {
                    "url": click.get("url"),
                    "title": click.get("title"),
                },
            })
        except (json.JSONDecodeError, AttributeError):
            # click_resp was an error string
            available = [l.get("text", "") for l in links[:10]]
            return json.dumps({
                "ok": False,
                "error": f"no link matched {action_text!r} and text-click failed",
                "available_link_texts": available,
            })
    except Exception as e:
        log.error("WEB_NAVIGATE_AND_ACT failed: %s", e, exc_info=True)
        return f"ERROR: web_navigate_and_act failed: {e}"


# ── Tool 4: web_session lifecycle (intuitive aliases) ─────────────


@register_tool(
    "web_session",
    "Start a stateful browser session for multi-step web workflows. "
    "Returns JSON {session_id}. Pass the id to web_login, web_register, "
    "web_navigate_and_act, or any browser_* tool to reuse the same "
    "browser, cookie jar, and CSRF state across multiple tool calls. "
    "Idle sessions auto-expire after 5 minutes. Always call web_session_end "
    "when done to free resources. (This is a friendlier alias for "
    "browser_session_open — small models recognize 'web_session' more "
    "reliably.)",
    category="web_workflow",
)
def web_session() -> str:
    return browser_session_open()


@register_tool(
    "web_session_end",
    "Close a web workflow session opened with web_session. Returns JSON "
    "{closed: bool}. Safe to call on an unknown session id (returns "
    "closed=false without erroring).",
    category="web_workflow",
)
def web_session_end(session_id: str) -> str:
    return browser_session_close(session_id)


# ── Tool 5: web_news_research ───────────────────────────────────────


@register_tool(
    "web_news_research",
    "Search news up to three providers (in order) and return a bounded "
    "sources list, then open either the best first result or up to three "
    "distinct outlets in parallel when multi_source is enabled. Multi-source "
    "mode deduplicates exact URLs/titles and uses at most two batches and five "
    "page opens to backfill empty or blocked results. `provider` "
    "accepts a comma-separated list to try multiple search providers in "
    "order (empty keeps the default). When the user asks for current, recent, "
    "or latest news without naming a narrower window, pass freshness=year; "
    "do not silently search the all-time index. Reports explicit state: "
    "complete/empty/challenge/blocked/failure.",
    category="web_workflow",
)
def web_news_research(query: str, max_results: int = 8, domains: str = "",
                      freshness: str = "", strategy: str = "auto",
                      timeout: int = 20, provider: str = "",
                      session_id: str = "",
                      page_timeout_ms: int = 25000, multi_source: bool = False) -> str:
    if not str(query or "").strip():
        return json.dumps({"ok": False, "state": "failure", "error": "web_news_research requires non-empty query"})

    try:
        max_results = max(1, min(12, int(max_results)))
    except (TypeError, ValueError):
        max_results = 8
    if multi_source:
        # Three requested outlets need a small candidate reserve so one
        # blocked or empty page can be replaced without a second search.
        max_results = max(5, max_results)
    try:
        page_timeout_ms = max(5000, min(30000, int(page_timeout_ms)))
    except (TypeError, ValueError):
        page_timeout_ms = 25000

    sid = clean_session_id(session_id)
    owned = False
    try:
        search_payload = None
        search_errors = []
        had_empty_results = False
        providers = _split_news_providers(provider)[:_NEWS_PROVIDER_MAX_ATTEMPTS]
        for source_provider in providers:
            search_raw = web.web_search(
                query=query,
                max_results=max_results,
                domains=domains,
                freshness=freshness,
                strategy=strategy,
                timeout=timeout,
                provider=source_provider,
            )
            if not isinstance(search_raw, str) or search_raw.startswith("ERROR:"):
                search_errors.append(f"provider {source_provider or 'default'} failed: {search_raw}")
                continue
            try:
                search_candidate = json.loads(search_raw)
            except json.JSONDecodeError:
                search_errors.append(
                    f"provider {source_provider or 'default'} returned malformed JSON"
                )
                continue
            if not isinstance(search_candidate, dict):
                search_errors.append("search returned invalid payload")
                continue

            results = search_candidate.get("results")
            if not isinstance(results, list):
                search_errors.append("search returned invalid payload")
                continue
            if results:
                search_payload = search_candidate
                break
            search_errors.append("search returned no results")
            had_empty_results = True

        if search_payload is None:
            if had_empty_results:
                message = "search returned no usable links"
            else:
                message = (search_errors[-1] if search_errors
                           else "search returned no usable links")
            return json.dumps({
                "ok": False,
                "state": "failure",
                "error": message,
                "session_id": sid or None,
            })

        results = search_payload.get("results") or []
        candidate_sources = []
        selected_url = ""
        selected_title = ""
        selected_source_index = None
        first_usable = None
        sources = []
        seen_candidate_urls = set()
        seen_candidate_titles = set()
        for row in results:
            if not isinstance(row, dict):
                continue
            candidate = _normalize_news_url(row.get("url", ""))
            if not candidate:
                continue
            title = str(row.get("title", "")).strip()
            title_key = _normalize_news_title(title)
            # Exact URL/title dedup catches search-engine duplicates and wire
            # copies without fuzzy scoring or publisher-specific heuristics.
            if candidate in seen_candidate_urls:
                continue
            if title_key and title_key in seen_candidate_titles:
                continue
            seen_candidate_urls.add(candidate)
            if title_key:
                seen_candidate_titles.add(title_key)
            host = (urlsplit(candidate).hostname or "").lower()
            outlet = (
                str(row.get("source", "")).strip()
                or str(row.get("publisher", "")).strip()
                or host
            )
            sources.append({
                "title": title,
                "url": candidate,
                "snippet": str(row.get("snippet", "")).strip()[:600],
            })
            candidate_sources.append({
                "title": title,
                "url": candidate,
                "snippet": str(row.get("snippet", "")).strip()[:600],
                "host": host,
                "source": outlet,
                "probable_article": _is_probable_news_article(candidate),
            })
            source_index = len(sources) - 1
            if first_usable is None:
                first_usable = (source_index, candidate, title)
            if (selected_url == ""
                    and _is_probable_news_article(candidate)):
                selected_source_index = source_index
                selected_url = candidate
                selected_title = title

        selection_basis = "probable_article"
        if not selected_url and first_usable is not None:
            selected_source_index, selected_url, selected_title = first_usable
            selection_basis = "first_usable_fallback"

        if not selected_url:
            return json.dumps({
                "ok": False,
                "state": "failure",
                "error": "search returned no usable links",
                "session_id": sid or None,
            })

        selected_indices = []
        distinct_host_indexes = set()
        if selected_source_index is not None:
            selected_indices.append(selected_source_index)
            selected_host = candidate_sources[selected_source_index]["host"]
            if selected_host:
                distinct_host_indexes.add(selected_host)

        # Prefer article-shaped URLs before category/index fallbacks. Keep the
        # search order within each group and one candidate per outlet.
        ranked_source_indices = [
            index for index, row in enumerate(candidate_sources)
            if index != selected_source_index and row.get("probable_article")
        ] + [
            index for index, row in enumerate(candidate_sources)
            if index != selected_source_index and not row.get("probable_article")
        ]
        for source_index in ranked_source_indices:
            candidate = candidate_sources[source_index]
            if source_index == selected_source_index:
                continue
            if len(selected_indices) >= _MULTI_SOURCE_MAX_ARTICLES:
                break
            candidate_host = candidate.get("host") or ""
            if candidate_host and candidate_host in distinct_host_indexes:
                continue
            selected_indices.append(source_index)
            if candidate_host:
                distinct_host_indexes.add(candidate_host)

        if not multi_source:
            sid, owned = _ensure_session(sid)
            selected_row = sources[selected_source_index]
            selected_url = selected_row["url"]

            article_raw = browser_browse(
                url=selected_url,
                session_id=sid,
                wait_ms=250,
                timeout_ms=page_timeout_ms,
                full_page=False,
            )
            if not isinstance(article_raw, str) or article_raw.startswith("ERROR:"):
                return json.dumps({
                    "ok": False,
                    "state": "failure",
                    "error": f"failed to open article: {article_raw}",
                    "url": selected_url,
                    "sources": sources,
                    "selected_source_index": selected_source_index,
                    "selection_basis": selection_basis,
                    "search_provider": search_payload.get("provider"),
                    "search_strategy": search_payload.get("strategy"),
                    "search_attempts": search_payload.get("attempts"),
                    "session_id": None if owned else sid,
                })

            article_payload = json.loads(article_raw)
            evidence = article_payload.get("page_evidence") or {}
            state = _coerce_news_state(evidence)
            normalized_url = _normalize_news_url(article_payload.get("url", selected_url))
            excerpt = (article_payload.get("text") or "")[:900]
            return json.dumps({
                "ok": state == "complete",
                "state": state,
                "query": query,
                "url": normalized_url or selected_url,
                "title": str(article_payload.get("title") or selected_title or ""),
                "excerpt": excerpt,
                "search_title": str(selected_title),
                "canvas_path": article_payload.get("screenshot_path"),
                "page_evidence": evidence,
                "sources": sources,
                "selected_source_index": selected_source_index,
                "selection_basis": selection_basis,
                "search_provider": search_payload.get("provider"),
                "search_strategy": search_payload.get("strategy"),
                "search_attempts": search_payload.get("attempts"),
                "session_id": None if owned else sid,
            })

        def _browse_one(index: int, row: dict) -> dict:
            article_sid = ""
            try:
                opened_raw = browser_session_open()
                opened = json.loads(opened_raw)
                article_sid = str(opened.get("session_id", ""))
                if not article_sid:
                    return {
                        "source_index": index,
                        "title": row.get("title", ""),
                        "url": row.get("url", ""),
                        "excerpt": "",
                        "source": row.get("source", ""),
                        "host": row.get("host", ""),
                        "canvas_path": None,
                        "page_evidence": {},
                        "state": "failure",
                        "error": f"failed to open session: {opened_raw}",
                    }

                article_raw = browser_browse(
                    url=row.get("url", ""),
                    session_id=article_sid,
                    wait_ms=250,
                    timeout_ms=page_timeout_ms,
                    full_page=False,
                )
                if not isinstance(article_raw, str) or article_raw.startswith("ERROR:"):
                    return {
                        "source_index": index,
                        "title": row.get("title", ""),
                        "url": row.get("url", ""),
                        "excerpt": "",
                        "source": row.get("source", ""),
                        "host": row.get("host", ""),
                        "canvas_path": None,
                        "page_evidence": {},
                        "state": "failure",
                        "error": article_raw,
                    }
                article_payload = json.loads(article_raw)
                if not isinstance(article_payload, dict):
                    return {
                        "source_index": index,
                        "title": row.get("title", ""),
                        "url": row.get("url", ""),
                        "excerpt": "",
                        "source": row.get("source", ""),
                        "host": row.get("host", ""),
                        "canvas_path": None,
                        "page_evidence": {},
                        "state": "failure",
                        "error": "invalid article payload",
                    }

                evidence = article_payload.get("page_evidence") or {}
                state = _coerce_news_state(evidence)
                normalized_url = _normalize_news_url(article_payload.get("url", row.get("url", "")))
                excerpt = (article_payload.get("text") or "")[:900]
                result = {
                    "source_index": index,
                    "title": str(article_payload.get("title") or row.get("title", "")),
                    "url": normalized_url or row.get("url", ""),
                    "excerpt": excerpt,
                    "source": row.get("source", ""),
                    "host": row.get("host", ""),
                    "canvas_path": article_payload.get("screenshot_path"),
                    "page_evidence": evidence,
                    "state": state,
                }
                if state == "complete" and not excerpt.strip():
                    result["state"] = "empty"
                    result["error"] = "rendered page returned no readable article text"
                return result
            except Exception as exc:
                return {
                    "source_index": index,
                    "title": row.get("title", ""),
                    "url": row.get("url", ""),
                    "excerpt": "",
                    "source": row.get("source", ""),
                    "host": row.get("host", ""),
                    "canvas_path": None,
                    "page_evidence": {},
                    "state": "failure",
                    "error": f"news browse failed: {exc}",
                }
            finally:
                if article_sid:
                    try:
                        browser_session_close(article_sid)
                    except Exception:
                        pass

        def _browse_indices(indices: list[int]) -> list[dict]:
            if not indices:
                return []
            article_results = {}
            with concurrent.futures.ThreadPoolExecutor(
                max_workers=min(_MULTI_SOURCE_MAX_ARTICLES, len(indices))
            ) as executor:
                future_to_index = {
                    executor.submit(
                        _browse_one, index, candidate_sources[index]
                    ): index
                    for index in indices
                }
                for future in concurrent.futures.as_completed(future_to_index):
                    index = future_to_index[future]
                    article_results[index] = future.result()
            return [
                article_results[index]
                for index in indices
                if index in article_results
            ]

        seen_final_urls = {}
        seen_final_titles = {}
        useful_articles = []

        def _classify_useful(rows: list[dict]) -> None:
            for row in rows:
                row["usable"] = False
                if row.get("state") != "complete":
                    continue
                if not str(row.get("excerpt", "")).strip():
                    row["state"] = "empty"
                    row["error"] = "rendered page returned no readable article text"
                    continue
                url_key = _normalize_news_url(row.get("url", ""))
                title_key = _normalize_news_title(row.get("title", ""))
                duplicate_index = None
                if url_key and url_key in seen_final_urls:
                    duplicate_index = seen_final_urls[url_key]
                elif title_key and title_key in seen_final_titles:
                    duplicate_index = seen_final_titles[title_key]
                if duplicate_index is not None:
                    row["duplicate_of_source_index"] = duplicate_index
                    row["error"] = "duplicate article evidence"
                    continue
                if url_key:
                    seen_final_urls[url_key] = row["source_index"]
                if title_key:
                    seen_final_titles[title_key] = row["source_index"]
                row["usable"] = True
                useful_articles.append(row)

        articles = []
        attempted_indices = []
        attempted_hosts = set()
        browse_batches = 0

        initial_indices = selected_indices[:_MULTI_SOURCE_MAX_ARTICLES]
        if initial_indices:
            first_batch = _browse_indices(initial_indices)
            browse_batches = 1
            articles.extend(first_batch)
            attempted_indices.extend(initial_indices)
            attempted_hosts.update(
                candidate_sources[index].get("host", "")
                for index in initial_indices
                if candidate_sources[index].get("host", "")
            )
            _classify_useful(first_batch)

        if (len(useful_articles) < _MULTI_SOURCE_MAX_ARTICLES
                and browse_batches < _MULTI_SOURCE_MAX_BATCHES
                and len(attempted_indices) < _MULTI_SOURCE_MAX_BROWSE_ATTEMPTS):
            remaining_capacity = min(
                _MULTI_SOURCE_MAX_ARTICLES - len(useful_articles),
                _MULTI_SOURCE_MAX_BROWSE_ATTEMPTS - len(attempted_indices),
            )
            backfill_indices = []
            ranked_all = ([selected_source_index]
                          if selected_source_index is not None else [])
            ranked_all.extend(ranked_source_indices)
            for index in ranked_all:
                if index in attempted_indices:
                    continue
                host = candidate_sources[index].get("host", "")
                if host and host in attempted_hosts:
                    continue
                backfill_indices.append(index)
                if host:
                    attempted_hosts.add(host)
                if len(backfill_indices) >= remaining_capacity:
                    break
            if backfill_indices:
                second_batch = _browse_indices(backfill_indices)
                browse_batches += 1
                articles.extend(second_batch)
                attempted_indices.extend(backfill_indices)
                _classify_useful(second_batch)

        if not articles:
            return json.dumps({
                "ok": False,
                "state": "failure",
                "error": "search returned no usable links",
                "sources": sources,
                "selected_source_index": selected_source_index,
                "selection_basis": selection_basis,
                "search_provider": search_payload.get("provider"),
                "search_strategy": search_payload.get("strategy"),
                "search_attempts": search_payload.get("attempts"),
                "session_id": sid or None,
                "articles": [],
                "browse_batches": browse_batches,
                "browse_attempts": len(attempted_indices),
                "usable_articles": 0,
            })

        best_source = useful_articles[0] if useful_articles else None
        for state in ("complete", "challenge", "blocked", "empty", "failure"):
            if best_source is not None:
                break
            best_match = next((row for row in articles if row["state"] == state), None)
            if best_match is not None:
                best_source = best_match
                break
        if best_source is None:
            best_source = articles[0]

        return json.dumps({
            "ok": best_source["state"] == "complete",
            "state": best_source["state"],
            "query": query,
            "url": best_source["url"],
            "title": best_source["title"],
            "excerpt": best_source.get("excerpt", ""),
            "search_title": str(best_source.get("title", "")),
            "canvas_path": best_source.get("canvas_path"),
            "page_evidence": best_source.get("page_evidence", {}),
            "sources": sources,
            "selected_source_index": best_source["source_index"],
            "selection_basis": selection_basis,
            "search_provider": search_payload.get("provider"),
            "search_strategy": search_payload.get("strategy"),
            "search_attempts": search_payload.get("attempts"),
            "session_id": sid or None,
            "articles": articles,
            "browse_batches": browse_batches,
            "browse_attempts": len(attempted_indices),
            "usable_articles": len(useful_articles),
        })
    except Exception as e:
        log.error("WEB_NEWS_RESEARCH failed: %s", e, exc_info=True)
        return json.dumps({
            "ok": False,
            "state": "failure",
            "error": f"web_news_research failed: {e}",
            "session_id": None if owned else sid,
        })
    finally:
        _close_if_owned(sid, owned)
