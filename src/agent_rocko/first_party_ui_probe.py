"""Qualification-only client for the local first-party UI session boundary."""

from __future__ import annotations

import http.cookiejar
import ipaddress
import json
import math
import secrets
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from .application_service_http import MAX_APPLICATION_SERVICE_QUERY_BYTES


class FirstPartyUiProbe:
    """Exercise browser-session routes without scraping credentials from HTML."""

    def __init__(self, endpoint: str) -> None:
        parsed = urlsplit(endpoint)
        try:
            loopback = bool(parsed.hostname) and ipaddress.ip_address(
                parsed.hostname or ""
            ).is_loopback
        except ValueError:
            loopback = False
        if (
            parsed.scheme != "http"
            or not loopback
            or parsed.port is None
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("endpoint must be one exact loopback HTTP origin")
        self.endpoint = endpoint.rstrip("/")
        self._cookies = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self._cookies)
        )
        self._csrf_token: str | None = None
        self._request_sequence = 0

    def open_session(self) -> Mapping[str, Any]:
        status, payload = self._request("GET", "/api/ui/session", include_csrf=False)
        csrf_token = payload.get("csrf_token")
        if (
            status != 200
            or payload.get("schema_version") != 1
            or payload.get("api_prefix") != "/api/ui/v1"
            or not isinstance(csrf_token, str)
            or len(csrf_token) != 43
        ):
            raise RuntimeError(f"first-party UI session bootstrap failed: {status}")
        self._csrf_token = csrf_token
        return payload

    def invoke(
        self,
        method: str,
        path: str,
        payload: Mapping[str, Any] | None = None,
        *,
        timeout_seconds: float = 30,
    ) -> tuple[int, Mapping[str, Any]]:
        method = str(method or "").upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ValueError("first-party UI probe method is invalid")
        if method == "GET" and payload is not None:
            raise ValueError("GET first-party UI probe calls cannot contain a body")
        if (
            not isinstance(path, str)
            or not path.startswith("/")
            or path.startswith("//")
            or len(("/api/ui/v1" + path.partition("?")[0]).encode("utf-8")) > 4096
            or len(path.partition("?")[2].encode("utf-8")) > MAX_APPLICATION_SERVICE_QUERY_BYTES
        ):
            raise ValueError("first-party UI probe path is invalid")
        if self._csrf_token is None:
            self.open_session()
        return self._request(
            method,
            f"/api/ui/v1{path}",
            payload,
            include_csrf=True,
            timeout_seconds=timeout_seconds,
        )

    def shutdown(self, *, timeout_seconds: float = 60) -> Mapping[str, Any]:
        status, response = self.invoke(
            "POST",
            "/system/shutdown",
            {"confirmation": "shutdown-agent-rocko"},
            timeout_seconds=timeout_seconds,
        )
        result = response.get("result")
        if status != 200 or response.get("ok") is not True or not isinstance(result, Mapping):
            raise RuntimeError(f"first-party UI shutdown failed: {status} {response}")
        return dict(result)

    def _request(
        self,
        method: str,
        path: str,
        payload: Mapping[str, Any] | None = None,
        *,
        include_csrf: bool,
        timeout_seconds: float = 30,
    ) -> tuple[int, Mapping[str, Any]]:
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds)
            or timeout_seconds < 0.001
            or timeout_seconds > 900
        ):
            raise ValueError("first-party UI probe timeout is outside policy")
        timeout_ms = int(timeout_seconds * 1000)
        self._request_sequence += 1
        request_id = (
            f"qualification-ui-{self._request_sequence}-{secrets.token_hex(8)}"
        )
        headers = {
            "Accept": "application/json",
            "Sec-Fetch-Site": "same-origin",
            "X-Agent-Rocko-Request-Id": request_id,
            "X-Agent-Rocko-Timeout-Ms": str(timeout_ms),
            "X-Agent-Rocko-UI-Request": "1",
        }
        if include_csrf:
            if self._csrf_token is None:
                raise RuntimeError("first-party UI probe session is unavailable")
            headers["X-Agent-Rocko-CSRF"] = self._csrf_token
        if method not in {"GET"}:
            headers["Origin"] = self.endpoint
        body = None
        if payload is not None:
            try:
                body = json.dumps(
                    payload,
                    separators=(",", ":"),
                    ensure_ascii=True,
                ).encode("utf-8")
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    "first-party UI probe payload is not JSON serializable"
                ) from exc
            if len(body) > 8 * 1024 * 1024:
                raise ValueError("first-party UI probe payload exceeded its bound")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self.endpoint + path,
            data=body,
            headers=headers,
            method=method,
        )
        try:
            with self._opener.open(request, timeout=timeout_seconds) as response:
                status = response.status
                raw = response.read(8 * 1024 * 1024 + 1)
        except urllib.error.HTTPError as exc:
            status = exc.code
            raw = exc.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise RuntimeError("first-party UI probe response exceeded its bound")
        try:
            decoded = json.loads(raw)
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("first-party UI probe received invalid JSON") from exc
        if not isinstance(decoded, Mapping):
            raise RuntimeError("first-party UI probe received a non-object response")
        return status, decoded


__all__ = ["FirstPartyUiProbe"]
