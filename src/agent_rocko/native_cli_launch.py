"""Exec a CLI only after its parent acknowledges durable process ownership.

Run inside the dedicated Bubblewrap PID namespace. EOF is refusal, including
parent death before Bubblewrap has installed its parent-death signal handler.
The single control byte is consumed with an unbuffered read; CLI stdin is intact.

Source291: a CLI job runs in its own network namespace. With `--proxy SOCKET PORT --`, a forked forwarder
listens on 127.0.0.1:PORT inside the namespace and joins each connection to AR's proxy socket, before the
CLI starts. It dies with the namespace when the CLI ends.
"""
import errno
import os
import socket
import sys
import threading
import time


_TRANSIENT_ACCEPT_ERRNOS = frozenset(
    code
    for code in (
        getattr(errno, "EINTR", None),
        getattr(errno, "EAGAIN", None),
        getattr(errno, "EWOULDBLOCK", None),
        getattr(errno, "ECONNABORTED", None),
        getattr(errno, "EPROTO", None),
    )
    if code is not None
)
_RESOURCE_ACCEPT_ERRNOS = frozenset(
    code
    for code in (
        getattr(errno, "EMFILE", None),
        getattr(errno, "ENFILE", None),
        getattr(errno, "ENOBUFS", None),
        getattr(errno, "ENOMEM", None),
    )
    if code is not None
)
_FATAL_LISTENER_ERRNOS = frozenset(
    code
    for code in (
        getattr(errno, "EBADF", None),
        getattr(errno, "EINVAL", None),
        getattr(errno, "ENOTSOCK", None),
    )
    if code is not None
)


def _join(client, socket_path):
    upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        upstream.connect(socket_path)
    except OSError:
        client.close()
        upstream.close()
        return

    def copy(source, target):
        try:
            while True:
                chunk = source.recv(65536)
                if not chunk:
                    break
                target.sendall(chunk)
        except OSError:
            pass
        try:
            target.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    other = threading.Thread(target=copy, args=(upstream, client), daemon=True)
    try:
        other.start()
    except (RuntimeError, OSError):
        client.close()
        upstream.close()
        return
    copy(client, upstream)
    other.join()
    client.close()
    upstream.close()


def _forward(socket_path, port, ready):
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen(64)
        os.write(ready, b"1")
        os.close(ready)
        ready = -1
        while True:
            try:
                client, _ = listener.accept()
            except OSError as exc:
                if exc.errno in _FATAL_LISTENER_ERRNOS:
                    break
                if exc.errno in _RESOURCE_ACCEPT_ERRNOS:
                    time.sleep(0.05)
                elif exc.errno not in _TRANSIENT_ACCEPT_ERRNOS:
                    time.sleep(0.01)
                continue
            try:
                threading.Thread(target=_join, args=(client, socket_path), daemon=True).start()
            except (RuntimeError, OSError):
                try:
                    client.close()
                except OSError:
                    pass
                time.sleep(0.05)
    finally:
        if ready >= 0:
            try:
                os.close(ready)
            except OSError:
                pass
        try:
            listener.close()
        except OSError:
            pass


def _start_forwarder(socket_path, port):
    read_end, write_end = os.pipe()
    child = os.fork()
    if child == 0:
        try:
            os.close(read_end)
            # Double-fork so Bubblewrap PID 1 adopts the forwarder instead of leaving
            # PID 3 as an unexpected direct child of the exec'd vendor CLI (PID 2).
            grandchild = os.fork()
            if grandchild > 0:
                os._exit(0)
            null = os.open(os.devnull, os.O_RDWR)
            try:
                for fd in (0, 1, 2):
                    os.dup2(null, fd)
            finally:
                if null > 2:
                    os.close(null)
            _forward(socket_path, port, write_end)
        finally:
            os._exit(0)
    os.close(write_end)
    try:
        os.waitpid(child, 0)
    except ChildProcessError:
        pass
    ready = os.read(read_end, 1)
    os.close(read_end)
    return ready == b"1"


def main() -> int:
    if len(sys.argv) < 2 or os.read(0, 1) != b"\x01":
        return 125
    command = sys.argv[1:]
    if command[:1] == ["--tool-socket"]:
        if len(command) < 3:
            return 125
        # A ping checks both directions inside this namespace without invoking a tool
        # or opening the model proxy's post-discovery gate.
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(3)
                probe.connect(command[1])
                probe.sendall(b'{"jsonrpc":"2.0","id":0,"method":"ping"}\n')
                import json
                reply = json.loads(probe.makefile("rb").readline(4096))
                if not isinstance(reply, dict) or reply.get("id") != 0 or reply.get("result") != {}:
                    raise ValueError("invalid ping reply")
        except (OSError, ValueError):
            print("AR tool server socket is unreachable inside the sandbox.", file=sys.stderr)
            return 125
        command = command[2:]
    if command[0] == "--proxy":
        if len(command) < 5 or command[3] != "--" or not command[2].isdigit():
            print("Native CLI gate arguments are invalid.", file=sys.stderr)
            return 125
        if not _start_forwarder(command[1], int(command[2])):
            print("Native CLI network forwarder could not start.", file=sys.stderr)
            return 126
        command = command[4:]
    try:
        if "AR_WORKER_STATUS" in os.environ:
            os.environ["AR_WORKER_EXEC_NS"] = str(time.monotonic_ns())
        if path := os.environ.pop("AR_VENDOR_STATUS", None):
            try:
                with os.fdopen(os.open(path, os.O_WRONLY | os.O_APPEND), "wb", buffering=0) as status:
                    status.write(f"worker vendor_started @{time.monotonic_ns()}\n".encode("ascii"))
            except OSError:
                pass
        os.execvpe(command[0], command, os.environ)
    except OSError:
        print("Native CLI executable could not be started.", file=sys.stderr)
        return 126


if __name__ == "__main__":
    raise SystemExit(main())
