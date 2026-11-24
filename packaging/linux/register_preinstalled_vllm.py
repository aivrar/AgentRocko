"""Review/confirm registration of an already-present qualified vLLM wheel.

Run with AR's direct Python inside its distro. No package writes or downloads.
First run without --confirm-sha256; inspect its proof, then confirm that digest.
This maintenance registration is cleared by normal startup reconciliation when
the active immutable build did not select vLLM. It does not activate a new build.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.preinstalled_vllm import register_preinstalled_vllm, review_preinstalled_vllm


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-root", default="/var/lib/agent-rocko")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--confirm-sha256")
    arguments = parser.parse_args()
    # Reserve a new evidence file before any state mutation; never overwrite one.
    with arguments.output.open("x", encoding="utf-8") as stream:
        authority = OptionalComponentStateAuthority(arguments.state_root)
        before = authority.load()
        try:
            result = (register_preinstalled_vllm(authority, arguments.confirm_sha256)
                      if arguments.confirm_sha256 else review_preinstalled_vllm(authority))
        except Exception as error:
            json.dump({"failed": True, "type": type(error).__name__, "error": str(error)}, stream)
            stream.write("\n")
            raise
        json.dump({"before": before, "result": result}, stream, indent=2)
        stream.write("\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
