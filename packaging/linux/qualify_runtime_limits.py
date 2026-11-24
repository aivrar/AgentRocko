"""Record the transferred Omni workload-limit behavior on AR Linux."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from agent_rocko.runtime_limits import (
    WORKER_NOFILE_MINIMUM,
    place_process_in_workload_cgroup,
    raise_nofile_limit,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence", required=True, type=Path)
    args = parser.parse_args()
    nofile = raise_nofile_limit()
    placement = place_process_in_workload_cgroup(os.getpid())
    if nofile["soft"] and int(nofile["soft"]) < min(
        WORKER_NOFILE_MINIMUM, int(nofile["hard"])
    ):
        raise RuntimeError("AR worker nofile floor was not applied")
    if placement["reason"] not in (None, "workload-cgroup-unavailable"):
        raise RuntimeError(f"unexpected workload placement result: {placement}")
    evidence = {
        "schema_version": "1.0.0",
        "qualification": "omni-workload-limits-transferred-to-agent-rocko",
        "status": "passed",
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "venv": sys.prefix != sys.base_prefix,
        "nofile": nofile,
        "workload_cgroup": placement,
        "degraded_mode_supported": placement["reason"]
        == "workload-cgroup-unavailable",
    }
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(evidence, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
