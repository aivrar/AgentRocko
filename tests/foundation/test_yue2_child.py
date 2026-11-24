"""Exercise real child cancellation and IPC; no native model or GPU needed."""
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko.yue2_worker import NativeChild, receive


def test_oversized_child_frame_is_rejected_before_reading_body():
    left, right = socket.socketpair()
    try:
        right.sendall(struct.pack('!Q', 1 << 40))
        with pytest.raises(ValueError, match='exceeds'):
            receive(left)
    finally:
        left.close()
        right.close()


FAKE = '''import json,socket,struct,sys,time
channel=socket.socket(fileno=int(sys.argv[1]))
raw=json.dumps({'ok':True,'loaded':True},separators=(',',':')).encode()
channel.sendall(struct.pack('!Q',len(raw))+raw)
while True: time.sleep(.1)
'''


@pytest.mark.skipif(os.name != 'posix', reason='Managed native children run only in Linux')
@pytest.mark.parametrize('early', [False, True])
def test_cancel_reaps_exact_child_and_does_not_lose_an_early_request(monkeypatch, early, tmp_path):
    import agent_rocko.yue2_budget as budget
    real_popen = subprocess.Popen
    monkeypatch.setenv('AR_OMNI_RESULT_ROOT', str(tmp_path / 'private'))
    monkeypatch.setenv('AR_OMNI_WORKER_ID', 'test-worker')
    monkeypatch.setattr(budget, 'Yue2Budget', lambda _root: lambda _request: {})

    def launch(command, **kwargs):
        fd = command[command.index('--child-fd') + 1]
        return real_popen([sys.executable, '-c', FAKE, fd], **kwargs)

    monkeypatch.setattr(subprocess, 'Popen', launch)
    child = NativeChild(SimpleNamespace(weights='not-loaded', variant='q8', device='cuda:0'))
    child.load()
    process = child.process
    errors = []

    def infer():
        try:
            child.infer({'job_id': 'test-job', 'prompt': 'Piano'}, plan_only=False)
        except Exception as error:
            errors.append(str(error))

    thread = None
    try:
        if not early:
            thread = threading.Thread(target=infer)
            thread.start()
            deadline = time.monotonic() + 2
            while child.snapshot()['model_state'] != 'running' and time.monotonic() < deadline:
                time.sleep(.01)
            assert child.snapshot()['loaded']
            with pytest.raises(ValueError, match='does not name'):
                child.stop(job='wrong-job')
            assert process.poll() is None
        result = child.stop(job='test-job')
        assert result['child_exited'] is True
        assert process.poll() is not None
        assert child.snapshot() == {'loaded': False, 'model_state': 'idle', 'native_child_pid': None}
        if early:
            infer()
        else:
            thread.join(timeout=2)
            assert not thread.is_alive()
        assert len(errors) == 1 and 'cancelled_model_unloaded' in errors[0]
    finally:
        child.stop()
        if thread is not None:
            thread.join(timeout=2)


def test_ipc_requires_an_object():
    left, right = socket.socketpair()
    try:
        raw = json.dumps([1]).encode()
        right.sendall(struct.pack('!Q', len(raw)) + raw)
        with pytest.raises(ValueError, match='object'):
            receive(left)
    finally:
        left.close()
        right.close()
