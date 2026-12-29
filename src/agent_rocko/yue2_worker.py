"""Private YuE2 worker with a contained, replaceable native child.

The parent never imports CUDA/native code. Synchronous native inference runs in
a fresh child in the parent's managed process group. Exact cancellation reaps
that child; it never claims an opaque native thread was interrupted safely.
"""
from __future__ import annotations

import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import signal
import socket
import struct
import subprocess
import sys
import threading

MAX_IPC_BYTES = 63 * 1024 * 1024
MAX_REQUEST_BYTES = 512 * 1024
_JOB = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,95}\Z')


def receive(channel):
    def exact(size):
        chunks = []
        while size:
            block = channel.recv(min(size, 1024 * 1024))
            if not block:
                raise ConnectionError('YuE2 native child connection closed')
            chunks.append(block)
            size -= len(block)
        return b''.join(chunks)
    size, = struct.unpack('!Q', exact(8))
    if not 0 < size <= MAX_IPC_BYTES:
        raise ValueError('YuE2 private message exceeds its limit')
    value = json.loads(exact(size))
    if not isinstance(value, dict):
        raise ValueError('YuE2 private message must be an object')
    return value


def send(channel, value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    if len(raw) > MAX_IPC_BYTES:
        raise ValueError('YuE2 private response exceeds its limit')
    channel.sendall(struct.pack('!Q', len(raw)) + raw)


def child_main(args):
    from agent_rocko.yue2_native import Yue2Session
    channel = socket.socket(fileno=args.child_fd)
    session = None
    try:
        session = Yue2Session(args.weights, args.variant, args.device, threads=1,
                              load_options=json.loads(args.load_options))
        send(channel, {'ok': True, 'loaded': True})
        while True:
            value = receive(channel)
            if value.get('action') == 'close':
                return
            try:
                from agent_rocko.yue2_result_files import result_path
                path = result_path(os.environ['AR_OMNI_RESULT_ROOT'], os.environ['AR_OMNI_WORKER_ID'],
                                   value['job_id'], create=True)
                result = session.run(value['request'], plan_only=value['action'] == 'plan', output_path=path)
                if 'semantic_tokens' in result:
                    result['semantic_tokens_json'] = json.dumps(result.pop('semantic_tokens'), separators=(',', ':'))
                from agent_rocko.yue2_result_files import save_result
                save_result(os.environ['AR_OMNI_RESULT_ROOT'], os.environ['AR_OMNI_WORKER_ID'], value['job_id'], result)
                send(channel, {'ok': True, 'result': result})
            except Exception as error:
                send(channel, {'ok': False, 'error': type(error).__name__ + ': ' + str(error)[:2048]})
    finally:
        if session is not None:
            session.close()
        channel.close()


class NativeChild:
    def __init__(self, args):
        self.args = args
        self.lock = threading.RLock()
        self.io_lock = threading.Lock()
        self.stop_lock = threading.Lock()
        self.process = None
        self.channel = None
        self.state = 'idle'
        self.job = None
        self.pending_cancels = set()
        from agent_rocko.yue2_budget import Yue2Budget
        self.budget = Yue2Budget(Path(args.weights))

    def snapshot(self):
        with self.lock:
            process = self.process
            return {'loaded': self.loaded, 'model_state': self.state,
                    'native_child_pid': process.pid if process is not None else None}

    def prepare(self, value, *, plan_only):
        from agent_rocko.yue2_native import validate_request
        value = dict(value)
        job = value.pop('job_id', None)
        if not isinstance(job, str) or not _JOB.fullmatch(job):
            raise ValueError('YuE2 generation needs its exact invocation ID')
        if 'semantic_prefix_json' in value:
            value['semantic_prefix'] = json.loads(value.pop('semantic_prefix_json'))
        request = validate_request(value)
        if plan_only and (request['abc'].strip() or request['planning'] == 'off'):
            raise ValueError('Plan first requires melody/full planning without a supplied score')
        return job, request, self.budget(request)

    @property
    def loaded(self):
        with self.lock:
            return self.process is not None and self.process.poll() is None and self.state in {'ready', 'running'}

    def load(self, options=None):
        from agent_rocko.yue2_native import validate_load_options, adapter_paths
        options = validate_load_options(options or {})
        adapter_paths(Path(os.environ.get('AR_STATE_ROOT', '/var/lib/agent-rocko')), options)
        with self.io_lock:
            with self.lock:
                if self.process is not None:
                    raise ValueError('Unload YuE2 before loading another session')
                parent, child = socket.socketpair()
                parent.settimeout(600)
                self.state = 'loading'
                try:
                    # No setsid, start_new_session or PDEATHSIG: group containment
                    # and the owning supervisor must cover both processes.
                    self.process = subprocess.Popen([sys.executable, '-P', str(Path(__file__).resolve()),
                        '--child-fd', str(child.fileno()), '--weights', self.args.weights,
                        '--variant', self.args.variant, '--device', self.args.device,
                        '--load-options', json.dumps(options, separators=(',', ':'))],
                        pass_fds=(child.fileno(),), stdin=subprocess.DEVNULL,
                        cwd=Path(__file__).parent, close_fds=True)
                    self.channel = parent
                except BaseException:
                    parent.close()
                    self.state = 'idle'
                    raise
                finally:
                    child.close()
            try:
                reply = receive(parent)
                if reply != {'ok': True, 'loaded': True}:
                    raise RuntimeError('YuE2 native child did not become ready')
                with self.lock:
                    if self.process is None or self.process.poll() is not None:
                        raise RuntimeError('YuE2 load was cancelled')
                    self.state = 'ready'
                return {'loaded': True}
            except BaseException:
                self.stop()
                raise

    def stop(self, *, job=None):
        with self.stop_lock:
            return self._stop(job=job)

    def unload(self):
        with self.io_lock:
            return self.stop()

    def _stop(self, *, job=None):
        with self.lock:
            if job is not None:
                if not isinstance(job, str) or not _JOB.fullmatch(job):
                    raise ValueError('YuE2 cancellation needs a valid invocation ID')
                if self.job is not None and self.job != job:
                    raise ValueError('YuE2 cancellation does not name the active job')
                if len(self.pending_cancels) >= 128:
                    raise ValueError('YuE2 cancellation backlog is full')
                self.pending_cancels.add(job)
            process, channel, stopped_job = self.process, self.channel, self.job or job
            self.state = 'cancelling'
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    return {'child_exited': False, 'loaded': False}
        if channel is not None:
            try:
                channel.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            channel.close()
        with self.lock:
            if self.process is process:
                self.process = self.channel = None
                self.state = 'idle'
                if self.job == stopped_job:
                    self.job = None
        if stopped_job is not None:
            result_root = os.environ.get('AR_OMNI_RESULT_ROOT')
            worker_id = os.environ.get('AR_OMNI_WORKER_ID')
            if result_root and worker_id:
                from agent_rocko.yue2_result_files import discard_partials
                discard_partials(result_root, worker_id, stopped_job)
        return {'child_exited': True, 'loaded': False}

    def infer(self, value, *, plan_only):
        job, request, _budget = self.prepare(value, plan_only=plan_only)
        with self.io_lock:
            with self.lock:
                if job in self.pending_cancels:
                    self.pending_cancels.remove(job)
                    raise RuntimeError('cancelled_model_unloaded: YuE2 was cancelled before starting')
                if not self.loaded or self.state != 'ready':
                    raise ValueError('Load YuE2 before generating')
                self.state, self.job = 'running', job
                channel, process = self.channel, self.process
                channel.settimeout(7200)
            try:
                send(channel, {'action': 'plan' if plan_only else 'generate', 'request': request, 'job_id': job})
                reply = receive(channel)
                if reply.get('ok') is not True:
                    with self.lock:
                        child_alive = self.process is process and process.poll() is None
                        if child_alive and self.state == 'running' and self.job == job:
                            self.state = 'ready'
                    if not child_alive:
                        self.stop()
                    raise RuntimeError(reply.get('error', 'YuE2 generation failed'))
                with self.lock:
                    if self.process is not process or process.poll() is not None or self.state != 'running' or self.job != job:
                        was_cancelled = (job in self.pending_cancels) or (self.state == 'cancelling')
                    else:
                        was_cancelled = None
                        self.state = 'ready'
                if was_cancelled is not None:
                    self.stop()
                    if was_cancelled:
                        raise RuntimeError('cancelled_model_unloaded')
                    raise RuntimeError('yue2_child_crashed: YuE2 native child exited unexpectedly')
                return reply['result']
            except (ConnectionError, OSError):
                with self.lock:
                    was_cancelled = (job in self.pending_cancels) or (self.state == 'cancelling')
                self.stop()
                if was_cancelled:
                    raise RuntimeError('cancelled_model_unloaded: YuE2 stopped; unload and reload before another job') from None
                raise RuntimeError('yue2_child_crashed: YuE2 native child crashed or ran out of memory; reload before another job') from None
            finally:
                with self.lock:
                    if self.job == job:
                        self.job = None
                    if self.state == 'running' and (self.process is None or self.process.poll() is not None):
                        self.state = 'idle'
                    self.pending_cancels.discard(job)


def serve(args):
    token = os.environ.get('AR_OMNI_WORKER_TOKEN', '')
    if os.name != 'posix' or len(token) < 32:
        raise RuntimeError('YuE2 requires its managed Linux worker session')
    controller = NativeChild(args)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def answer(self, status, value):
            raw = json.dumps(value, allow_nan=False, separators=(',', ':')).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Connection', 'close')
            self.end_headers()
            self.wfile.write(raw)

        def authorized(self):
            return (self.client_address[0] == '127.0.0.1'
                    and hmac.compare_digest(self.headers.get('X-AR-Worker-Token', ''), token))

        def do_GET(self):
            if not self.authorized():
                return self.answer(401, {'detail': 'unauthorized'})
            if self.path != '/health':
                return self.answer(404, {'detail': 'Unknown YuE2 worker route'})
            # Heartbeat readiness stays ok while native inference is busy.
            return self.answer(200, {'model': 'yue2', 'variant': args.variant, 'status': 'ok',
                **controller.snapshot(), 'device': args.device})

        def do_POST(self):
            if not self.authorized():
                return self.answer(401, {'detail': 'unauthorized'})
            try:
                if self.headers.get('Transfer-Encoding'):
                    raise ValueError('Chunked YuE2 requests are not supported')
                count = int(self.headers.get('Content-Length', '-1'))
                if not 0 <= count <= MAX_REQUEST_BYTES:
                    raise ValueError('YuE2 request exceeds its size limit')
                raw = self.rfile.read(count)
                if len(raw) != count:
                    raise ValueError('Incomplete YuE2 request')
                value = json.loads(raw)
                if not isinstance(value, dict):
                    raise ValueError('YuE2 request must be an object')
                if self.path == '/yue2/validate':
                    plan_only = value.pop('_plan_only', False)
                    _job, _request, budget = controller.prepare(value, plan_only=plan_only)
                    result = {'valid': True, 'duration_budget': budget}
                elif self.path == '/load':
                    result = controller.load(value)
                elif self.path == '/unload':
                    if value:
                        raise ValueError('YuE2 unload takes no options')
                    result = controller.unload()
                elif self.path == '/yue2/cancel':
                    if set(value) != {'job_id'}:
                        raise ValueError('YuE2 cancellation needs its exact invocation ID')
                    result = controller.stop(job=value['job_id'])
                elif self.path in {'/infer/yue2', '/infer/yue2_plan'}:
                    result = controller.infer(value, plan_only=self.path.endswith('_plan'))
                else:
                    return self.answer(404, {'detail': 'Unknown YuE2 worker route'})
                return self.answer(200, result)
            except (ValueError, TypeError, json.JSONDecodeError) as error:
                return self.answer(400, {'detail': str(error)[:2048]})
            except Exception as error:
                return self.answer(409 if 'cancelled_model_unloaded' in str(error) else 500,
                                   {'detail': str(error)[:2048]})

        def log_message(self, message, *values):
            print('YuE2 worker: ' + message % values, file=sys.stderr, flush=True)

    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    server.daemon_threads = True
    def terminate(_signal, _frame):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, terminate)
    try:
        server.serve_forever(poll_interval=.2)
    finally:
        server.server_close()
        controller.stop()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', default='yue2', choices=['yue2'])
    parser.add_argument('--port', type=int)
    parser.add_argument('--device', default='cuda:0')
    parser.add_argument('--variant', choices=['q8','q4','bf16'], default='q8')
    parser.add_argument('--variant-weights-dir')
    parser.add_argument('--precision', default='auto', choices=['auto'])
    parser.add_argument('--child-fd', type=int)
    parser.add_argument('--weights')
    parser.add_argument('--load-options', default='{}')
    args = parser.parse_args()
    if args.child_fd is not None:
        child_main(args)
    else:
        directory = args.variant_weights_dir or 'yue2'
        if directory != 'yue2':
            raise ValueError('YuE2 weights must use the managed model directory')
        from agent_rocko.yue2_native import model_root
        args.weights = str(model_root(Path(os.environ.get('AR_STATE_ROOT', '/var/lib/agent-rocko')), args.variant))
        if args.port is None or not 1024 <= args.port <= 65535:
            raise ValueError('YuE2 needs its reserved private port')
        serve(args)


if __name__ == '__main__':
    main()
