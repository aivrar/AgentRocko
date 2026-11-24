"""Deliver qualified first-use proof before the guarded normal service launch."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from agent_rocko.first_use_qualification import bootstrap_first_use_qualification


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--envelope-root", required=True, type=Path)
    parser.add_argument("--expected-build-id", required=True)
    args = parser.parse_args()
    if os.environ.get("AGENT_ROCKO_EXPECTED_BUILD_ID") != args.expected_build_id:
        raise RuntimeError("first-use bootstrap requires the exact guarded launch identity")
    # These roots are deliberately fixed. This is production bootstrap, never a
    # way to import an old retained-state approval into an arbitrary test profile.
    if any(os.environ.get(name) for name in ("AR_FRESH_CORE_PROFILE", "AR_FRESH_CORE_PROFILE_SHA256")):
        raise RuntimeError("first-use bootstrap refuses an isolated qualification profile")
    result = bootstrap_first_use_qualification(
        envelope_root=args.envelope_root, expected_build_id=args.expected_build_id,
    )
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
