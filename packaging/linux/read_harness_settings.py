"""Emit allowlisted NUL-delimited environment data for the normal launcher."""

import argparse
import os
import sys

from agent_rocko.harness_settings import HarnessSettingsStore, startup_environment
from agent_rocko.endpoint_configuration import EndpointConfigurationStore


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-root", required=True)
    args = parser.parse_args()
    snapshot = HarnessSettingsStore(args.state_root).snapshot()
    routes = (EndpointConfigurationStore(args.state_root).snapshot()["routes"]
              if snapshot["settings"].get("primary_route_ref") is not None else [])
    changes = startup_environment(snapshot, os.environ, endpoint_routes=routes)
    data = b"".join(key.encode() + b"\0" + value.encode() + b"\0" for key, value in changes.items())
    sys.stdout.buffer.write(data)


if __name__ == "__main__":
    main()
