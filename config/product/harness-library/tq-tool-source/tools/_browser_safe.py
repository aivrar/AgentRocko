"""Safe-navigation wrapper for Playwright ``page.goto`` calls.

Browser tools must not navigate directly to caller-supplied URLs. The
wrapper rejects private/internal targets and serves the navigation through
the shared pinned URL opener so the browser does not re-resolve DNS after
the safety check.
"""
from __future__ import annotations

import logging
import os
import urllib.error
from urllib.parse import urlparse

from shared.url_safety import build_ssrf_safe_request, check_url_safety

log = logging.getLogger("bridge.browser_safe")

_ROUTE_PATTERN = "**/*"
_PINNED_ROUTE_TIMEOUT = float(os.environ.get("TQ_BROWSER_PINNED_ROUTE_TIMEOUT", "30"))
_PINNED_ROUTE_MAX_BYTES = int(
    os.environ.get("TQ_BROWSER_PINNED_ROUTE_MAX_BYTES", str(25 * 1024 * 1024))
)

_HOP_BY_HOP_REQ_HEADERS = {
    "accept-encoding",
    "connection",
    "content-length",
    "host",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}
_HOP_BY_HOP_RESP_HEADERS = {
    "connection",
    "content-length",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}


class UnsafeBrowserTarget(Exception):
    """Raised when a browser-tool navigation target fails the SSRF check."""

    def __init__(self, url: str, reason: str = "rejected by url_safety"):
        super().__init__(f"browser target refused: {url!r} ({reason})")
        self.url = url
        self.reason = reason


def _filtered_request_headers(headers):
    return {
        str(k): str(v)
        for k, v in dict(headers or {}).items()
        if str(k).lower() not in _HOP_BY_HOP_REQ_HEADERS
    }


def _filtered_response_headers(headers):
    return {
        str(k): str(v)
        for k, v in dict(headers or {}).items()
        if str(k).lower() not in _HOP_BY_HOP_RESP_HEADERS
    }


def _request_body(request):
    try:
        body = request.post_data_buffer
    except Exception:  # noqa: BLE001 - Playwright request objects vary by version.
        body = None
    if body is not None:
        return body
    try:
        text = request.post_data
    except Exception:  # noqa: BLE001
        text = None
    if text is None:
        return None
    return text.encode("utf-8")


def _read_capped(resp, cap):
    chunks = []
    total = 0
    while True:
        chunk = resp.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > cap:
            raise UnsafeBrowserTarget(
                getattr(resp, "url", ""),
                f"browser route response exceeded {cap} bytes",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _abort_route(route, reason="failed"):
    try:
        route.abort(reason)
    except Exception:  # noqa: BLE001
        try:
            route.abort()
        except Exception:  # noqa: BLE001
            pass


def _fulfill_response(route, resp, *, status=None):
    body = _read_capped(resp, _PINNED_ROUTE_MAX_BYTES)
    headers = _filtered_response_headers(getattr(resp, "headers", {}) or {})
    code = status if status is not None else getattr(resp, "code", None)
    if code is None:
        try:
            code = resp.getcode()
        except Exception:  # noqa: BLE001
            code = 200
    route.fulfill(status=int(code), headers=headers, body=body)


def _pinned_route_handler(route):
    """Serve a Playwright request via the pinned urllib opener.

    Playwright itself cannot be told to connect to a pre-resolved IP while
    keeping the original Host/SNI. Document navigations are therefore fetched
    through ``build_ssrf_safe_request``. Subresources are safety-checked and
    then continued through the browser so a normal page can load its scripts,
    styles, and images concurrently instead of serially proxying every asset
    through Python. This keeps the user-controlled navigation pinned while
    still rejecting explicit private/internal subresource targets.
    """
    request = route.request
    url = request.url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        try:
            route.continue_()
        except Exception:  # noqa: BLE001
            _abort_route(route)
        return

    # A synchronous Playwright route handler serializes intercepted requests.
    # Proxying every image, stylesheet, and script through urllib made modern
    # news pages take tens of seconds and could outlive page.goto's own budget.
    # Keep the stronger pinned opener for documents (top-level navigations and
    # frames); let public subresources use Chromium's concurrent loader after
    # a bounded safety check. Older/fake Playwright request objects without the
    # navigation predicate fail closed onto the pinned document path.
    nav_probe = getattr(request, "is_navigation_request", None)
    try:
        is_navigation = bool(nav_probe()) if callable(nav_probe) else (
            True if nav_probe is None else bool(nav_probe)
        )
    except Exception:  # noqa: BLE001 - browser bindings can vary by version.
        is_navigation = True
    if not is_navigation:
        try:
            safe, _ip, _host = check_url_safety(url)
        except Exception as e:  # noqa: BLE001
            log.warning("safe_goto subresource safety check failed for %r: %s",
                        url[:200], e)
            _abort_route(route, "blockedbyclient")
            return
        if not safe:
            log.warning("safe_goto blocked unsafe subresource %r", url[:200])
            _abort_route(route, "blockedbyclient")
            return
        try:
            route.continue_()
        except Exception as e:  # noqa: BLE001
            log.warning("safe_goto subresource continue failed for %r: %s",
                        url[:200], e)
            _abort_route(route)
        return

    method = getattr(request, "method", "GET") or "GET"
    headers = _filtered_request_headers(getattr(request, "headers", {}) or {})
    data = _request_body(request)
    try:
        req, opener = build_ssrf_safe_request(
            url,
            headers=headers,
            method=method,
            data=data,
            follow_redirects=False,
        )
        resp = opener.open(req, timeout=_PINNED_ROUTE_TIMEOUT)
        try:
            _fulfill_response(route, resp)
        finally:
            try:
                resp.close()
            except Exception:  # noqa: BLE001
                pass
    except urllib.error.HTTPError as e:
        # HTTP status errors are still valid browser responses.  Aborting the
        # route turns a normal 401/403/404 page into a synthetic network
        # failure (and makes Playwright wait until its navigation timeout),
        # which hides useful block/challenge evidence from Canvas.  Preserve
        # the pinned, size-capped response exactly as a browser would receive
        # it.  Transport, DNS, SSRF, and unsafe-target failures still abort in
        # the exception branches below.
        if 300 <= e.code < 600:
            try:
                _fulfill_response(route, e, status=e.code)
            finally:
                try:
                    e.close()
                except Exception:  # noqa: BLE001
                    pass
            return
        log.warning("safe_goto route invalid HTTP error for %r: %s", url[:200], e)
        _abort_route(route)
    except ValueError as e:
        log.warning("safe_goto route refused unsafe URL %r: %s", url[:200], e)
        _abort_route(route, "blockedbyclient")
    except Exception as e:  # noqa: BLE001
        log.warning("safe_goto route failed for %r: %s", url[:200], e)
        _abort_route(route)


def _install_pinned_route(page):
    try:
        page.route(_ROUTE_PATTERN, _pinned_route_handler)
    except Exception as e:  # noqa: BLE001
        raise UnsafeBrowserTarget(
            "<route-install>",
            f"failed to install pinned browser route: {e}",
        ) from e


def _remove_pinned_route(page):
    try:
        page.unroute(_ROUTE_PATTERN, _pinned_route_handler)
    except Exception as e:  # noqa: BLE001
        log.debug("safe_goto route cleanup failed: %s", e)


def safe_goto(page, url, *, wait_until=None, timeout=None, allow_private=False):
    """``page.goto(url, ...)`` with SSRF protection."""
    route_installed = False
    if not allow_private:
        safe, _ip, _host = check_url_safety(url)
        if not safe:
            log.warning(
                "safe_goto: refusing unsafe URL %r - rejected by url_safety",
                url[:200],
            )
            raise UnsafeBrowserTarget(url, "check_url_safety rejected")
        _install_pinned_route(page)
        route_installed = True

    kwargs = {}
    if wait_until is not None:
        kwargs["wait_until"] = wait_until
    if timeout is not None:
        kwargs["timeout"] = timeout
    try:
        return page.goto(url, **kwargs)
    finally:
        if route_installed:
            _remove_pinned_route(page)
