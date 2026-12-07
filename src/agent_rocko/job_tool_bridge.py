"""Road line 4 (step 4a): the stdio side of AR's job tools, run by a CLI inside its job sandbox.

A CLI starts tool servers as child processes that speak MCP over stdin and stdout, one JSON message per line. This
bridge only carries those lines, both ways, to AR's job tool server over the one socket bound into the job
(/run/ar-job/tools.sock). A chat bridge appends startup stages to its bound status file. AR enforces the tool rules. Stdlib
only, since it runs on whatever Python the job's /usr has.

Usage: python3 -I job_tool_bridge.py [socket path]
"""
import sys
import time

_status = None
_seen = set()
_initialize_id = object()


def _stage(name):
    if _status is not None and name not in _seen:
        try:
            _status.write(f"{name} @{time.monotonic_ns()}\n".encode("ascii"))
        except OSError:
            pass  # Tracing must not interrupt the MCP exchange.
        _seen.add(name)


if __name__ == "__main__" and not any(arg.startswith("--") for arg in sys.argv[1:]):
    try:
        # Only use the existing bound file. Append one write per stage beside the launcher records.
        import os
        _status = os.fdopen(os.open("/run/ar-job/bridge.status", os.O_WRONLY | os.O_APPEND), "wb", buffering=0)
    except OSError:
        pass
    _stage("started")

# Imported after the "started" stage on purpose: the stages time these imports.
import json  # noqa: E402
import socket  # noqa: E402
import threading  # noqa: E402

_stage("imports_done")

SOCKET = "/run/ar-job/tools.sock"
MAX_LINE = 1 << 20  # One MCP message; AR's server holds the same bound.
LIST_DELIVERY_PREFIX = b'{"ar_confirm_tool_list":"'  # Private socket frame; never passed to the CLI.
GUARD_PREFIX = b"AR-CATALOG "


def catalog_permits(action, *, path=SOCKET, at_ns=None):
    """Ask the host about this worker-clock instant, before inference or tool execution."""
    if action == "prompt":
        # The caller still owns the unsent prompt. Give asynchronous MCP startup a bounded head start.
        catalog_permits("wait", path=path)
    started = time.monotonic_ns() if at_ns is None else at_ns
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(3)
            connection.connect(path)
            if action == "wait":
                connection.settimeout(305)  # The host owns the configured discovery timer (up to 300 s).
            connection.sendall(GUARD_PREFIX + f"{action} {started}\n".encode("ascii"))
            with connection.makefile("rb") as reply:
                return reply.readline(64) == b'{"permit":true}\n'
    except OSError:
        return False


def _to_server(connection, stdin, send_lock):
    global _initialize_id
    try:
        while True:
            line = stdin.readline(MAX_LINE + 1)
            if not line:
                break
            if len(line) > MAX_LINE or not line.endswith(b"\n"):
                sys.stderr.write("AR job tools: a message is too long or unfinished; it was not sent\n")
                break
            if not line.startswith((LIST_DELIVERY_PREFIX, GUARD_PREFIX)):
                if _status is not None and "list_requested" not in _seen:
                    try:
                        message = json.loads(line)
                        if isinstance(message, dict) and message.get("method") == "initialize":
                            _initialize_id = message.get("id")
                            _stage("initialize_received")
                        if isinstance(message, dict) and message.get("method") == "tools/list":
                            _stage("list_requested")
                    except (ValueError, RecursionError):
                        pass
                with send_lock:
                    connection.sendall(line)
    except OSError:
        pass
    finally:
        try:
            connection.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def _to_cli(connection, stdout, send_lock):
    # Preserve streaming for large tool results. A confirmation comes immediately after
    # the list response, so all its bytes have reached the CLI pipe before we answer it.
    at_start = True
    flushed_ns = None
    with connection.makefile("rb") as incoming:
        while chunk := incoming.readline(65536):
            if at_start and chunk.startswith(LIST_DELIVERY_PREFIX):
                _stage("list_delivered")
                with send_lock:
                    connection.sendall(chunk.rstrip() + b" " + str(flushed_ns).encode("ascii") + b"\n")
            else:
                stdout.write(chunk)
                stdout.flush()
                if (_status is not None and at_start and "initialize_received" in _seen
                        and "initialize_answered" not in _seen and chunk.endswith(b"\n")):
                    try:
                        reply = json.loads(chunk)
                        if isinstance(reply, dict) and reply.get("id") == _initialize_id and "result" in reply:
                            _stage("initialize_answered")
                    except (ValueError, RecursionError):
                        pass
                if chunk.endswith(b"\n"):
                    flushed_ns = time.monotonic_ns()
            at_start = chunk.endswith(b"\n")


def main(argv):
    if argv[1:] in (["--hooks"], ["--prompt"], ["--tool"]):
        return 0 if catalog_permits(argv[1][2:]) else 2
    path = argv[1] if len(argv) > 1 else SOCKET
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.connect(path)
    except OSError as error:
        sys.stderr.write(f"AR job tools are not available in this job ({type(error).__name__})\n")
        return 1
    _stage("socket_connected")
    send_lock = threading.Lock()
    sender = threading.Thread(target=_to_server, args=(connection, sys.stdin.buffer, send_lock), daemon=True)
    sender.start()
    stdout = sys.stdout.buffer
    try:
        _to_cli(connection, stdout, send_lock)
    except OSError:
        pass
    finally:
        connection.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
