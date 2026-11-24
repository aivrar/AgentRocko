#!/usr/local/bin/python3.14
"""Translate AR's bounded NInfer controls to the v0.16 host-context API."""
import os
from pathlib import Path
import sys


def current_arguments(arguments):
    result = []
    index = 0
    removed = {"--max-prefill-lanes": "1", "--output-reservation-tokens": "0"}
    while index < len(arguments):
        value = arguments[index]
        if value in removed or value in {"--host-state-slots", "--device-state-slots", "--host-kv-mib"}:
            if index + 1 >= len(arguments):
                raise ValueError("Missing NInfer launch value: " + value)
            following = arguments[index + 1]
            if value in removed and following != removed[value]:
                raise ValueError("NInfer v0.16 cannot preserve this legacy control: " + value)
            if value == "--host-kv-mib":
                result.extend(("--host-context-mib", following))
            elif value == "--device-state-slots":
                # v0.16 counts these in addition to max-concurrency. AR already
                # reserves the active lanes; do not double their state memory.
                result.extend((value, "0"))
            index += 2
        else:
            result.append(value)
            index += 1
    return result


def main():
    root = Path(__file__).resolve().parent
    environment = dict(os.environ)
    environment["LD_LIBRARY_PATH"] = str(root) + (":" + environment["LD_LIBRARY_PATH"] if environment.get("LD_LIBRARY_PATH") else "")
    executable = str(root / "ninfer.real")
    os.execve(executable, [executable, *current_arguments(sys.argv[1:])], environment)


if __name__ == "__main__":
    main()
