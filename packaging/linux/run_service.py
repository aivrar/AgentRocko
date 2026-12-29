"""Enable retained fatal traces before importing the application service."""

from __future__ import annotations

import atexit
import faulthandler
import os
import sys
from pathlib import Path

from agent_rocko.runtime_fault_log import RuntimeFaultLog
from agent_rocko.runtime_limits import raise_nofile_limit


def main() -> int:
    raise_nofile_limit()
    faults = RuntimeFaultLog(Path(os.environ.get("AR_LOG_ROOT", "/var/log/agent-rocko")))
    try:
        faulthandler.enable(file=faults.stream, all_threads=True)
    except BaseException:
        faults.close()
        raise

    def close_faults() -> None:
        # Restore the interpreter's stderr destination before releasing our FD.
        # Registered before application imports, this runs after their atexit hooks.
        try:
            faulthandler.enable(file=sys.stderr, all_threads=True)
        finally:
            faults.close()

    atexit.register(close_faults)
    from agent_rocko.cli import main as service_main

    return service_main()


if __name__ == "__main__":
    raise SystemExit(main())
