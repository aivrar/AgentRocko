"""Isolated streaming worker for the portable Codex ChatGPT login flow."""
from __future__ import annotations

import json
import os
import sys
from typing import Any

os.environ["VME_CODEX_ISOLATED_WORKER"] = "1"

import bridge_codex_provider as codex
import bridge_llm_settings


def _emit(event: str, **payload: Any) -> None:
    sys.stdout.write(json.dumps({"event": event, **payload}, ensure_ascii=False, separators=(",", ":")))
    sys.stdout.write("\n")
    sys.stdout.flush()


def main() -> int:
    client = None
    try:
        request = json.load(sys.stdin)
        method = str(request.get("method") or "device").strip().lower()
        if method not in {"browser", "device"}:
            raise ValueError("login method must be browser or device")
        profile = bridge_llm_settings.normalize_profile(
            dict(request.get("profile") or {}, provider=codex.PROVIDER_ID)
        )
        module = codex._sdk_module_or_error()
        client = codex._open_client(module, profile)
        if method == "browser":
            start = getattr(client, "login_chatgpt", None)
            if not callable(start):
                raise RuntimeError("installed Codex SDK does not expose browser ChatGPT login")
            handle = start()
            _emit(
                "authorization",
                method=method,
                login_id=str(getattr(handle, "login_id", ""))[:200],
                auth_url=str(getattr(handle, "auth_url", ""))[:4000],
            )
        else:
            start = getattr(client, "login_chatgpt_device_code", None)
            if not callable(start):
                raise RuntimeError("installed Codex SDK does not expose device-code ChatGPT login")
            handle = start()
            _emit(
                "authorization",
                method=method,
                login_id=str(getattr(handle, "login_id", ""))[:200],
                verification_url=str(getattr(handle, "verification_url", ""))[:4000],
                user_code=str(getattr(handle, "user_code", ""))[:200],
            )
        wait = getattr(handle, "wait", None)
        if not callable(wait):
            raise RuntimeError("Codex login handle does not expose wait()")
        wait()
        _emit("completed", method=method)
        return 0
    except Exception as exc:
        _emit("error", error=f"{type(exc).__name__}: {exc}"[:2000])
        return 1
    finally:
        close = getattr(client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
