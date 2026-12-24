"""On-demand, bounded sampling observations from an exact Comfy client session.

No permanent subscriber, upstream command forwarding, artifact or event writes.
The caller supplies the durable operation's prompt/client/process identities.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
import io
import json
import math
import struct
import threading
import time
import urllib.parse
import warnings

from .comfy_api import ComfyApiRequestError, ComfyPrivateInstance

MAX_PREVIEW_BYTES = 1024 * 1024
MAX_PREVIEW_PIXELS = 1024 * 1024
MAX_PREVIEW_READERS = 4
_LOCK = threading.Lock()
_READERS = set()


@contextmanager
def _reader(key):
    with _LOCK:
        available = key not in _READERS and len(_READERS) < MAX_PREVIEW_READERS
        if available:
            _READERS.add(key)
    try:
        yield available
    finally:
        if available:
            with _LOCK:
                _READERS.remove(key)


def _image(frame: bytes) -> dict | None:
    if len(frame) < 9 or len(frame) > MAX_PREVIEW_BYTES + 8:
        return None
    event, encoding = struct.unpack('>II', frame[:8])
    media = {1: ('JPEG', 'image/jpeg'), 2: ('PNG', 'image/png')}.get(encoding)
    if event != 1 or media is None:
        return None
    from PIL import Image
    content = frame[8:]
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(content)) as opened:
                if (opened.format != media[0] or opened.width * opened.height > MAX_PREVIEW_PIXELS or max(opened.size) > 2048
                        or getattr(opened, 'n_frames', 1) != 1):
                    return None
                width, height = opened.size
                opened.verify()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        return None
    return {'media_type': media[1], 'base64': base64.b64encode(content).decode('ascii'),
            'sha256': hashlib.sha256(content).hexdigest(), 'width': width, 'height': height}


def observe_preview(instance: ComfyPrivateInstance, *, prompt_id: str, client_id: str,
                    check_active, timeout_seconds: float = 5) -> dict:
    """Read one fresh frame or progress observation; always close its socket."""
    if not isinstance(instance, ComfyPrivateInstance):
        raise TypeError('preview requires an owned Comfy instance')
    if (type(timeout_seconds) not in (int, float) or not 0 < timeout_seconds <= 5
            or not isinstance(prompt_id, str) or not prompt_id
            or not isinstance(client_id, str) or not client_id):
        raise ValueError('invalid preview identity or timeout')
    result = {'reason': 'no_frame', 'node_id': None, 'progress_fraction': None, 'image': None}
    try:
        from websockets.sync.client import connect
        from websockets.exceptions import ConnectionClosed, WebSocketException
    except ImportError:
        check_active()
        return result
    key = (instance.worker_id, instance.generation, client_id)
    with _reader(key) as available:
        if not available:
            return {**result, 'reason': 'busy'}
        check_active()
        deadline = time.monotonic() + timeout_seconds
        url = instance.endpoint.replace('http://', 'ws://', 1) + '/ws?' + urllib.parse.urlencode({'clientId': client_id})
        try:
            with connect(url, proxy=None, compression=None, open_timeout=min(1, timeout_seconds),
                         close_timeout=0.2, ping_interval=None,
                         max_size=MAX_PREVIEW_BYTES + 8, max_queue=1) as websocket:
                matching_prompt = False
                for _ in range(256):
                    check_active()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    try:
                        message = websocket.recv(timeout=min(0.2, remaining))
                    except TimeoutError:
                        continue
                    except ConnectionClosed:
                        result['reason'] = 'disconnected'
                        break
                    if isinstance(message, bytes):
                        if matching_prompt:
                            image = _image(message)
                            if image is not None:
                                result.update(reason='frame', image=image)
                                break
                        continue
                    if len(message) > 64 * 1024:
                        continue
                    try:
                        envelope = json.loads(message)
                    except (ValueError, RecursionError):
                        continue
                    if not isinstance(envelope, dict) or not isinstance(envelope.get('data'), dict):
                        continue
                    data, kind = envelope['data'], envelope.get('type')
                    if kind == 'progress_state':
                        if data.get('prompt_id') != prompt_id:
                            matching_prompt = False
                            continue
                        nodes = data.get('nodes')
                        if not isinstance(nodes, dict):
                            continue
                        running = [(node, state) for node, state in nodes.items()
                                   if isinstance(state, dict) and state.get('state') == 'running']
                        if len(running) == 0:
                            result['node_id'] = None
                            result['progress_fraction'] = None
                            continue
                        if len(running) != 1:
                            continue
                        node, state = running[0]
                        data = {'node': node, 'value': state.get('value'), 'max': state.get('max')}
                        kind = 'progress'
                    elif kind in {'progress', 'executing', 'execution_start', 'execution_success', 'execution_error', 'execution_interrupted'}:
                        # Only the legacy events establish context for binary previews.
                        matching_prompt = data.get('prompt_id') == prompt_id
                        if not matching_prompt:
                            continue
                    else:
                        continue
                    if kind in {'execution_success', 'execution_error', 'execution_interrupted'} or (kind == 'executing' and data.get('node') is None):
                        result['reason'] = 'finished'
                        break
                    node = data.get('node')
                    if isinstance(node, str) and len(node) <= 128:
                        result['node_id'] = node
                    value, maximum = data.get('value'), data.get('max')
                    if (kind == 'progress' and type(value) in (int, float) and type(maximum) in (int, float)
                            and math.isfinite(value) and math.isfinite(maximum) and 0 <= value <= maximum <= 1_000_000 and maximum > 0):
                        result['progress_fraction'] = value / maximum
        except InterruptedError:
            raise
        except (OSError, TimeoutError, WebSocketException) as error:
            raise ComfyApiRequestError('Comfy preview connection is unavailable') from error
        check_active()
        return result
