"""Create the first durable AR checkpoint without advancing any operation."""

from __future__ import annotations

import argparse
from pathlib import Path

from agent_rocko.contract_spine.session import (
    SESSION_IDENTITY_SCHEMA_VERSION,
    SessionIdentity,
)
from agent_rocko.repository_vertical_slice import RepositoryVerticalSliceOperation


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkpoint", required=True, type=Path)
    args = parser.parse_args()
    checkpoint = args.checkpoint
    if checkpoint.exists():
        RepositoryVerticalSliceOperation.reconstruct(checkpoint)
        return 0
    RepositoryVerticalSliceOperation.create(
        checkpoint,
        SessionIdentity(
            SESSION_IDENTITY_SCHEMA_VERSION,
            "agent_rocko",
            "0.1.0",
            "portable",
            "primary",
        ),
        repository_root="/usr/local/share/agent-rocko/source",
        workspace_id="agent-rocko-primary",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
