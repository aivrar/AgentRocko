"""Isolated Codex SDK call worker owned by :mod:`bridge_codex_provider`."""
from __future__ import annotations

import json
import os
import sys
import time

os.environ["VME_CODEX_ISOLATED_WORKER"] = "1"

import bridge_codex_provider


def main() -> int:
    try:
        request = json.load(sys.stdin)
        if os.environ.get("VME_PHASE4_TEST_MODE") == "1" and request.get("kind") == "never_return":
            while True:
                time.sleep(1.0)
        result = bridge_codex_provider._execute_isolated_request(request)
        sys.stdout.write(json.dumps(result, ensure_ascii=False, separators=(",", ":"), default=str))
        sys.stdout.write("\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({
            "ok": False,
            "worker_error": f"{type(exc).__name__}: {exc}",
        }, ensure_ascii=False, separators=(",", ":")))
        sys.stdout.write("\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
