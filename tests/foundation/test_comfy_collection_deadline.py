"""An active trickle cannot evade the collection deadline or shutdown signal."""
import io
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent_rocko.comfy_api import ComfyOutputDescriptor, ComfyPrivateApiClient, ComfyPrivateInstance
from agent_rocko.model_http_control import HTTPExecutionControl, HTTPExecutionStopped


@pytest.mark.parametrize('endpoint', ['history', 'output'])
@pytest.mark.parametrize('reason', ['timeout', 'cancelled'])
def test_slow_active_body_stops_inside_the_owned_deadline(endpoint, reason):
    cancellation, finished = threading.Event(), threading.Event()
    progress = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_GET(self):
            body = (b'{"value":"' + b'x' * 8192 + b'"}' if endpoint == 'history'
                    else b'\x89PNG\r\n\x1a\n' + b'x' * 8192)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json' if endpoint == 'history' else 'image/png')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            try:
                for offset in range(0, len(body), 64):
                    if finished.wait(.01):
                        break
                    self.wfile.write(body[offset:offset+64])
                    self.wfile.flush()
                    progress.append(offset)
                    if reason == 'cancelled' and offset >= 256:
                        cancellation.set()
            except (OSError, BrokenPipeError):
                pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        instance = ComfyPrivateInstance('comfyui.fixture', 'comfyui.fixture', '127.0.0.1',
                                       server.server_address[1], 1, True)
        with pytest.raises(HTTPExecutionStopped) as stopped:
            with HTTPExecutionControl(.2 if reason == 'timeout' else 2, cancellation) as control:
                client = ComfyPrivateApiClient(instance, timeout_seconds=.1, execution_control=control)
                if endpoint == 'history':
                    client.history('prompt-runtime')
                else:
                    client.stream_output(ComfyOutputDescriptor('result.png', '', 'output', '2', 'image'),
                                         io.BytesIO())
        assert stopped.value.reason == reason
        assert progress and progress[-1] < 8192 - 64
    finally:
        finished.set()
        server.shutdown()
        server.server_close()
        thread.join(2)
        assert not thread.is_alive()
