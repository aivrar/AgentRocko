"""Name of the Linux instance hosting this process, with its provenance."""
import os


def runtime_distro():
    for key in ("WSL_DISTRO_NAME", "AGENT_ROCKO_COPY_DISTRO"):
        name = os.environ.get(key, "").strip()
        if name and len(name) <= 128 and name.isprintable():
            return {"name": name, "source": key, "state": "live"}
    return {"name": None, "source": None, "state": "unknown"}
