"""Road line 4 (step 4a): the stdio side of AR's job tools, run by a CLI inside its job sandbox.

A CLI starts tool servers as child processes that speak MCP over stdin and stdout, one JSON message per line. This
bridge only carries those lines, both ways, to AR's job tool server over the one socket bound into the job
(/run/ar-job/tools.sock). It reads nothing else and decides nothing: every rule is on AR's side of the socket. Stdlib
only, since it runs on whatever Python the job's /usr has.

Usage: python3 -I job_tool_bridge.py [socket path]
"""
import socket
import sys
import threading

SOCKET = "/run/ar-job/tools.sock"
MAX_LINE = 1 << 20  # One MCP message; AR's server holds the same bound.
LIST_DELIVERY_PREFIX = b'{"ar_confirm_tool_list":"'  # Private socket frame; never passed to the CLI.


def _to_server(connection, stdin, send_lock):
    try:
        while True:
            line = stdin.readline(MAX_LINE + 1)
            if not line:
                break
            if len(line) > MAX_LINE or not line.endswith(b"\n"):
                sys.stderr.write("AR job tools: a message is too long or unfinished; it was not sent\n")
                break
            if not line.startswith(LIST_DELIVERY_PREFIX):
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
    with connection.makefile("rb") as incoming:
        while chunk := incoming.readline(65536):
            if at_start and chunk.startswith(LIST_DELIVERY_PREFIX):
                with send_lock:
                    connection.sendall(chunk)
            else:
                stdout.write(chunk)
                stdout.flush()
            at_start = chunk.endswith(b"\n")


def main(argv):
    path = argv[1] if len(argv) > 1 else SOCKET
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.connect(path)
    except OSError as error:
        sys.stderr.write(f"AR job tools are not available in this job ({type(error).__name__})\n")
        return 1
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
