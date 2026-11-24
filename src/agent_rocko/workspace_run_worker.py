"""Standalone trusted worker under the shared native-process resource owner."""

from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import signal


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--timeout", required=True, type=int)
    parser.add_argument("--cpu-millicores", required=True, type=int)
    parser.add_argument("--memory-bytes", required=True, type=int)
    parser.add_argument("--copied-marker", required=True)
    parser.add_argument("--command", required=True)
    parser.add_argument("--keep")  # Source258: a host generate step's keep paths, as JSON.
    args = parser.parse_args()
    source = (
        Path(__file__).resolve().with_name("self_build_behavioral_qualification.py")
    )
    spec = importlib.util.spec_from_file_location("owned_workspace_sandbox", source)
    sandbox = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sandbox)
    cancelled = False

    def stop(_signal, _frame):
        nonlocal cancelled
        cancelled = True

    signal.signal(signal.SIGTERM, stop)
    try:
        result = sandbox.qualify(
            args.workspace,
            workspace_command=json.loads(args.command),
            workspace_timeout_seconds=args.timeout,
            workspace_box=sandbox.workspace_limits(args.cpu_millicores, args.memory_bytes),
            copied_marker=args.copied_marker,
            cancellation=lambda: cancelled,
            **({} if args.keep is None else {"workspace_keep": json.loads(args.keep)}),
        )
    except Exception as exc:
        result = {"schema_version": 1, "outcome": "failed", "reason": str(exc)[:2000]}
    print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    return 0 if result["outcome"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
