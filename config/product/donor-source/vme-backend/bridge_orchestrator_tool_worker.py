"""Killable worker for stateless orchestrator tool calls.

The parent bridge owns the process and enforces its deadline.  Keeping this
entry point deliberately tiny makes a timeout mean the work really stopped;
it never turns an uninterruptible Python thread into hidden background work.
"""
from __future__ import annotations

import json
import os
import sys
import time

import bridge_orchestrator_tools


def main() -> int:
    try:
        request = json.load(sys.stdin)
        tool = str(request.get("tool") or "")
        args = request.get("args") if isinstance(request.get("args"), dict) else {}
        # A deterministic never-returning branch exists solely for the
        # remediation stress test and is inaccessible unless the test process
        # explicitly enables it in its private environment.
        if os.environ.get("VME_PHASE4_TEST_MODE") == "1" and args.pop("_phase04_never_return", False):
            while True:
                time.sleep(1.0)
        result = bridge_orchestrator_tools.execute_tool(tool, args)
        sys.stdout.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        sys.stdout.write("\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({
            "ok": False,
            "mutated_project": False,
            "errors": [f"isolated tool worker failed: {type(exc).__name__}: {exc}"],
        }, ensure_ascii=False, separators=(",", ":")))
        sys.stdout.write("\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
