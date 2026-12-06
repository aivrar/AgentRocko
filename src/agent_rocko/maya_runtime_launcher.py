#!/usr/bin/env python3
"""AR-owned Project Maya loopback launcher; standard library only."""

import argparse
import json
import os
from pathlib import Path
import sys


def _runtime_root() -> Path:
    return Path(__file__).resolve().parent.parent / "runtime"


def _environment(root: Path) -> dict[str, str]:
    env = dict(os.environ)
    lib_dir = str(root / "lib")
    existing = env.get("LD_LIBRARY_PATH", "")
    env["LD_LIBRARY_PATH"] = f"{lib_dir}:{existing}" if existing else lib_dir
    env.setdefault("HF_HUB_OFFLINE", "1")
    env.setdefault("TRANSFORMERS_OFFLINE", "1")
    return env


def main() -> int:
    root = _runtime_root()
    if sys.argv[1:] == ["--version"]:
        info_path = root / "release.json"
        if info_path.is_file():
            info = json.loads(info_path.read_text(encoding="utf-8"))
            print(f"AR Project Maya {info.get('version', 'unknown')} ({info.get('target', 'maya-ik2')})")
        else:
            print("AR Project Maya")
        return 0
    parser = argparse.ArgumentParser(prog="maya", description="AR-owned Project Maya loopback launcher")
    parser.add_argument("--binary", choices=("maya-ik2", "maya-ling", "maya"), default="maya-ik2")
    parser.add_argument("--config", help="Optional Maya server config JSON to launch via serve/server.py")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18540)
    args, extra = parser.parse_known_args()
    if args.host != "127.0.0.1":
        raise ValueError("Project Maya launcher binds loopback 127.0.0.1 only")
    env = _environment(root)
    if args.config:
        server_py = root / "source/serve/server.py"
        if not server_py.is_file():
            raise FileNotFoundError(f"Maya serve/server.py missing at {server_py}")
        cmd = [sys.executable, "-B", str(server_py), "--config", args.config, "--host", "127.0.0.1", "--port", str(args.port), *extra]
        os.execve(cmd[0], cmd, env)
    binary = root / "bin" / args.binary
    if not binary.is_file():
        raise FileNotFoundError(f"Maya binary missing at {binary}")
    cmd = [str(binary), *extra]
    os.execve(cmd[0], cmd, env)


if __name__ == "__main__":
    raise SystemExit(main())
