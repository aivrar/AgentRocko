"""Exercise the real Windows HTTP status probe against a controlled loopback server."""
import json
from pathlib import Path
import socketserver
import subprocess
import sys
import threading

assert sys.platform == 'win32'
executable = Path(sys.argv[1]).resolve(strict=True)
release = threading.Event()
requests = []
requests_lock = threading.Lock()


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(5)
        try:
            raw = self.request.recv(8192)
            path = raw.split(b' ')[1].decode('ascii')
            with requests_lock:
                requests.append(path)
            if path == '/headers-stall':
                self.request.sendall(b'HTTP/1.1 200 OK\r\n')
                release.wait(8)
            elif path == '/headers-drip':
                self.request.sendall(b'HTTP/1.1 200 OK\r\nX-Probe: ')
                for _ in range(60):
                    if release.wait(.1):
                        break
                    self.request.sendall(b'a')
            elif path == '/redirect':
                address = f'http://127.0.0.1:{self.server.server_address[1]}/must-not-follow'
                self.request.sendall(('HTTP/1.1 302 Found\r\nLocation: ' + address +
                    '\r\nContent-Length: 0\r\n\r\n').encode('ascii'))
            else:
                status = b'503 Unavailable' if path == '/loading' else b'200 OK'
                self.request.sendall(b'HTTP/1.1 ' + status + b'\r\nContent-Length: 1048576\r\n\r\n')
                # Headers establish readiness; this body deliberately never arrives.
                release.wait(8)
        except (OSError, IndexError, UnicodeError):
            pass


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True


with Server(('127.0.0.1', 0), Handler) as server:
    thread = threading.Thread(target=server.serve_forever, name='health-probe-fixture')
    thread.start()
    try:
        port = server.server_address[1]
        cases = [('/body-stall', 200), ('/loading', 503), ('/redirect', 302),
                 ('/headers-stall', None), ('/body-stall', 200),
                 ('/headers-drip', None), ('/body-stall', 200)]
        # One process exercises late cancellation callbacks while subsequent
        # probes run; exiting after each URL could hide lifetime mistakes.
        child = subprocess.run([str(executable), *[
            f'http://127.0.0.1:{port}{path}' for path, _ in cases]],
            capture_output=True, text=True, timeout=12, check=True)
        results = [json.loads(line) for line in child.stdout.splitlines()]
        assert len(results) == len(cases)
        for (path, status), result in zip(cases, results, strict=True):
            print(json.dumps({'case': path, **result}), flush=True)
            assert result['body_bytes'] == 0
            if status is None:
                assert result['result'] != 0 and result['status'] == 0
                assert result['elapsed_ms'] < 3000
            else:
                assert result['result'] == 0 and result['status'] == status
                assert result['elapsed_ms'] < 3000
        assert '/must-not-follow' not in requests
    finally:
        release.set()
        server.shutdown()
        thread.join(timeout=5)
        assert not thread.is_alive()
