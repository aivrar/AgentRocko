import base64
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import io
import json
import struct
import threading

import pytest
from PIL import Image
from websockets.sync.server import serve
from websockets.exceptions import ConnectionClosed

import agent_rocko.comfy_preview as previews
from agent_rocko.comfy_api import ComfyPrivateInstance
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from .test_comfy_workflow_runtime import _runtime, _server, WORKFLOW


def image_frame(color='blue', size=(8, 8)):
    stream = io.BytesIO()
    with Image.new('RGB', size, color) as image:
        image.save(stream, format='PNG')
    return struct.pack('>II', 1, 2) + stream.getvalue()


def progress(prompt, value=1, maximum=2):
    return json.dumps({'type': 'progress', 'data': {'prompt_id': prompt, 'node': '3', 'value': value, 'max': maximum}})


@contextmanager
def upstream(messages):
    closed = threading.Event()
    observed = []
    def handler(connection):
        observed.append(connection.request.path)
        try:
            for message in messages:
                connection.send(message)
            connection.recv(timeout=2)
        except (ConnectionClosed, TimeoutError):
            pass
        finally:
            closed.set()
    with serve(handler, '127.0.0.1', 0, compression=None) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield ComfyPrivateInstance('comfy.test', 'comfy.test', '127.0.0.1', server.socket.getsockname()[1], 1), closed, observed
        finally:
            server.shutdown()
            thread.join(2)
            assert not thread.is_alive()


def test_preview_uses_exact_prompt_and_closes_socket_without_storing_frames():
    frame = image_frame()
    with upstream([image_frame('red'), progress('foreign'), image_frame('red'), progress('owned'), frame]) as (instance, closed, paths):
        result = previews.observe_preview(instance, prompt_id='owned', client_id='ar-owned', check_active=lambda: None)
        assert result['reason'] == 'frame' and result['progress_fraction'] == 0.5
        assert result['image']['sha256'] == hashlib.sha256(frame[8:]).hexdigest()
        assert base64.b64decode(result['image']['base64']) == frame[8:]
        assert paths == ['/ws?clientId=ar-owned']
        assert closed.wait(1)
    assert not previews._READERS


@pytest.mark.parametrize('cancelled', [False, True])
def test_preview_timeout_or_cancellation_closes_owned_connection(cancelled):
    count = 0
    def check():
        nonlocal count
        count += 1
        if cancelled and count > 2:
            raise InterruptedError('cancelled')
    with upstream([]) as (instance, closed, _):
        if cancelled:
            with pytest.raises(InterruptedError):
                previews.observe_preview(instance, prompt_id='owned', client_id='ar-owned', check_active=check, timeout_seconds=0.4)
        else:
            assert previews.observe_preview(instance, prompt_id='owned', client_id='ar-owned', check_active=check, timeout_seconds=0.25)['reason'] == 'no_frame'
        assert closed.wait(1)
    assert not previews._READERS


def test_invalid_oversized_and_huge_pixel_frames_are_not_forwarded():
    for value in [b'bad', b'\0' * (previews.MAX_PREVIEW_BYTES + 9), image_frame(size=(2049, 1)), image_frame(size=(1025, 1024))]:
        assert previews._image(value) is None


def test_duplicate_viewer_does_not_replace_existing_upstream_session():
    instance = ComfyPrivateInstance('comfy.test', 'comfy.test', '127.0.0.1', 1, 1)
    with previews._reader(('comfy.test', 1, 'ar-owned')) as acquired:
        assert acquired
        assert previews.observe_preview(instance, prompt_id='owned', client_id='ar-owned', check_active=lambda: None)['reason'] == 'busy'
    assert not previews._READERS


def test_application_preview_fences_principal_and_process_identity_without_durable_writes(tmp_path, monkeypatch):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        submitted = runtime.submit(WORKFLOW, operation_id='preview-one', owner_id='operator-one', idempotency_key='preview-one')
        before = runtime.operation_store.load('preview-one')
        artifacts = runtime.artifact_store.enumerate_manifests()
        calls = []
        def observe(instance, **kwargs):
            calls.append(kwargs)
            kwargs['check_active']()
            return {'reason': 'no_frame', 'node_id': '3', 'progress_fraction': 0.5, 'image': None}
        monkeypatch.setattr(previews, 'observe_preview', observe)
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        def read(owner):
            return registry.invoke('comfy.workflows', ApplicationServiceContext('preview-request',
                ApplicationPrincipal.internal(owner, ('comfy:invoke',))),
                {'action': 'preview', 'operation_id': 'preview-one', 'generation': submitted.generation})
        assert not read('other-owner').ok and not calls
        result = read('operator-one')
        assert result.ok, result.as_dict()
        assert result.result['progress_fraction'] == 0.5 and len(calls) == 1
        assert calls[0]['prompt_id'] == 'prompt-runtime'
        assert runtime.operation_store.load('preview-one') == before
        assert runtime.artifact_store.enumerate_manifests() == artifacts
        assert state.prompt_count == 1
        original = runtime.instances.instance
        def changed(*args, **kwargs):
            runtime.instances.instance = replace(original, generation=original.generation + 1)
            return {'reason': 'frame', 'image': previews._image(image_frame())}
        monkeypatch.setattr(previews, 'observe_preview', changed)
        result = read('operator-one')
        assert not result.ok and result.error_code == 'comfy.conflict'
