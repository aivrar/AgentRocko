import hashlib
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import socket
import subprocess
import sys
import threading
import urllib.request

from agent_rocko.windows_loopback_relay import LoopbackRelay
from .test_model_provider import RunningServer


def test_relay_drains_large_response_before_forwarding_eof():
    payload = bytes(range(256)) * 8192

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with RunningServer(Handler) as server:
        relay = LoopbackRelay('127.0.0.1', '127.0.0.1', server.server_port)
        address = relay.address
        thread = threading.Thread(target=relay.run)
        thread.start()
        try:
            with urllib.request.urlopen(f'http://{address[0]}:{address[1]}/', timeout=5) as response:
                actual = response.read()
            assert hashlib.sha256(actual).digest() == hashlib.sha256(payload).digest()
        finally:
            relay.stop_requested.set()
            thread.join(2)
        assert not thread.is_alive()
        assert relay.connections == {}


def test_parent_pipe_eof_closes_real_helper_and_listener():
    script = Path(__file__).resolve().parents[2] / 'src/agent_rocko/windows_loopback_relay.py'
    process = subprocess.Popen([sys.executable, str(script), '--listen', '127.0.0.1',
        '--peer', '127.0.0.1', '--target-port', '1234'],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        line = process.stdout.readline()
        address = json.loads(line)
        process.stdin.close()
        assert process.wait(timeout=4) == 0
        probe = socket.socket()
        probe.settimeout(0.5)
        try:
            assert probe.connect_ex((address['host'], address['port'])) != 0
        finally:
            probe.close()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=4)
