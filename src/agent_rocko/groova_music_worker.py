"""Private GroovaMusic worker with a contained, replaceable child process.

The parent never imports PyTorch, CUDA, or GroovaMusic runtime code. Synchronous
48 kHz stereo song generation runs in a fresh child inside the parent's managed
process group. Exact cancellation reaps that child and discards partial files;
it never claims an opaque GPU thread was interrupted safely.

Note: inclusionAI/GroovaMusic weights are licensed strictly for non-commercial
academic research and remain opt-in external content (acceptance_required=true).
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
import wave

MAX_IPC_BYTES = 63 * 1024 * 1024
MAX_REQUEST_BYTES = 512 * 1024
MAX_PROMPT_CHARS = 8192
MAX_LYRICS_CHARS = 24000
MAX_TEXT_UTF8_BYTES = 512 * 1024
SAMPLE_RATE_HZ = 48_000
CHANNELS = 2
SAMPLE_WIDTH_BYTES = 2

_JOB = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,95}\Z")
_RESERVED_TOKENS = re.compile(r"<\|[^>]*\|>|<extra_\d+>")

VARIANTS = {"producer-48k": "groova/model.safetensors"}
REQUIRED_FILES = (
    "LICENSE.txt",
    "config.json",
    "groova/config.json",
    "groova/model.safetensors",
    "groova/tokenizer.json",
    "groova/tokenizer_config.json",
    "msvae/bigvgan_v2_48khz_25hz_base_vae64.json",
    "msvae/model.safetensors",
)


def validate_load_options(value):
    """Validate closed offline load options honored by upstream groova.GroovaMusic."""
    if value is None:
        value = {}
    if not isinstance(value, dict) or set(value) - {"backend"}:
        raise ValueError("GroovaMusic load options are invalid")
    output = {"backend": "native", **value}
    if output["backend"] != "native":
        raise ValueError("GroovaMusic managed offline worker currently supports only backend='native'")
    return output


def model_root(state_root, variant):
    """Resolve the atomically published managed GroovaMusic content view."""
    if variant not in VARIANTS:
        raise ValueError("Unknown GroovaMusic model variant")
    component = "omni.groova-music"
    view = Path(state_root) / "component-pack-views" / "components" / component
    from agent_rocko.bounded_json import read_bounded_json

    manifest_path = view / "pack-manifest.json"
    if manifest_path.is_symlink():
        raise ValueError("GroovaMusic pack manifest must be a regular file")
    manifest = read_bounded_json(manifest_path, max_bytes=524_288)
    if not isinstance(manifest, dict) or manifest.get("entry_id") != component:
        raise ValueError("Install the managed GroovaMusic model pack first")
    root = view / "groova-music"
    if root.is_symlink() or not root.resolve(strict=False).is_relative_to(view.resolve(strict=False)):
        raise ValueError("GroovaMusic content root is redirected")
    return root


def verify_model_files(root: Path) -> bool:
    """Confirm every required pinned GroovaMusic checkpoint & config file exists safely."""
    root_path = Path(root)
    if root_path.is_symlink() or not root_path.is_dir():
        return False
    resolved_root = root_path.resolve(strict=True)
    for rel in REQUIRED_FILES:
        candidate = root_path / rel
        if (
            candidate.is_symlink()
            or not candidate.is_file()
            or not candidate.resolve(strict=False).is_relative_to(resolved_root)
        ):
            return False
    return True


def validate_request(value):
    """Validate bounded GroovaMusic inputs matching upstream groova.GroovaMusic.generate()."""
    if not isinstance(value, dict):
        raise ValueError("GroovaMusic request must be an object")
    defaults = {
        "prompt": "",
        "lyrics": "",
        "cot": True,
    }
    if set(value) - set(defaults):
        raise ValueError("GroovaMusic request contains an unsupported setting")
    request = {**defaults, **value}
    for name, char_limit in (("prompt", MAX_PROMPT_CHARS), ("lyrics", MAX_LYRICS_CHARS)):
        text = request[name]
        if not isinstance(text, str) or "\0" in text:
            raise ValueError(f"GroovaMusic {name} is invalid")
        try:
            encoded = text.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError(f"GroovaMusic {name} is not valid Unicode") from exc
        if len(text) > char_limit or len(encoded) > MAX_TEXT_UTF8_BYTES:
            raise ValueError(f"GroovaMusic {name} exceeds its length limit")
        if _RESERVED_TOKENS.search(text):
            raise ValueError(f"GroovaMusic {name} contains reserved model control tokens")
    if not request["prompt"].strip():
        raise ValueError("Describe the music style prompt before generating")
    if type(request["cot"]) is not bool:
        raise ValueError("GroovaMusic cot flag must be boolean")
    return request


def receive(channel):
    def exact(size):
        chunks = []
        while size:
            block = channel.recv(min(size, 1024 * 1024))
            if not block:
                raise ConnectionError("GroovaMusic child connection closed")
            chunks.append(block)
            size -= len(block)
        return b"".join(chunks)

    (size,) = struct.unpack("!Q", exact(8))
    if not 0 < size <= MAX_IPC_BYTES:
        raise ValueError("GroovaMusic private message exceeds its limit")
    value = json.loads(exact(size))
    if not isinstance(value, dict):
        raise ValueError("GroovaMusic private message must be an object")
    return value


def send(channel, value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(raw) > MAX_IPC_BYTES:
        raise ValueError("GroovaMusic private response exceeds its limit")
    channel.sendall(struct.pack("!Q", len(raw)) + raw)


def _write_stereo_48k_pcm16_wav(audio_samples, output_path: Path) -> dict:
    """Atomically write stereo 48 kHz PCM16 RIFF/WAVE and return an owned file receipt."""
    import numpy as np
    from agent_rocko.yue2_result_files import open_partial, receipt, sync_directory

    arr = np.asarray(audio_samples, dtype=np.float32)
    if arr.ndim == 3:
        if arr.shape[0] != 1:
            raise ValueError("GroovaMusic audio batch dimension must be 1")
        arr = arr[0]
    if arr.ndim == 1:
        arr = np.stack([arr, arr], axis=-1)
    elif arr.ndim == 2:
        # Upstream GroovaMusic / MSVAE returns [1, 2, N], [2, N], or [N, 2]
        if arr.shape[0] in (1, 2) and arr.shape[1] > arr.shape[0]:
            arr = arr.T
        if arr.shape[1] == 1:
            arr = np.repeat(arr, 2, axis=1)
        elif arr.shape[1] != 2:
            raise ValueError("GroovaMusic audio output must be mono or stereo")
    else:
        raise ValueError("GroovaMusic audio output has unsupported tensor rank")
    if arr.shape[0] <= 0:
        raise ValueError("GroovaMusic generated zero audio frames")
    pcm = np.clip(np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=-1.0), -1.0, 1.0)
    pcm16 = (pcm * 32767.0).astype("<i2")
    partial_path = output_path.with_suffix(".partial")
    with open_partial(output_path) as stream:
        with wave.open(stream, "wb") as wav:
            wav.setnchannels(CHANNELS)
            wav.setsampwidth(SAMPLE_WIDTH_BYTES)
            wav.setframerate(SAMPLE_RATE_HZ)
            wav.writeframes(pcm16.tobytes())
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(partial_path, output_path)
    sync_directory(output_path.parent)
    return receipt(output_path)


class GroovaMusicSession:
    """In-child offline GroovaMusic session; imported only inside the replaceable child."""

    def __init__(self, weights_root: str | Path, variant: str, device: str, load_options=None):
        self.root = Path(weights_root).resolve(strict=True)
        self.variant = variant
        self.device = device
        if variant not in VARIANTS or not re.fullmatch(r"cuda:\d{1,2}", device):
            raise ValueError("GroovaMusic model variant or CUDA device is invalid")
        if not verify_model_files(self.root):
            raise ValueError("Install the managed omni.groova-music weights pack first")
        self.load_options = validate_load_options(load_options)
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        try:
            from groova import GroovaMusic  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "Upstream GroovaMusic Python package ('groova' from inclusionAI/GroovaMusic) is not installed "
                "in this environment; install the optional GroovaMusic runtime before loading weights."
            ) from exc
        self._model = GroovaMusic(str(self.root), backend=self.load_options["backend"])

    def close(self):
        self._model = None
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def run(self, value: dict, *, output_path: Path) -> dict:
        request = validate_request(value)
        audio = self._model.generate(
            style_prompt=request["prompt"],
            lyrics=request["lyrics"],
            cot=request["cot"],
        )
        if isinstance(audio, tuple):
            audio = audio[0]
        file_receipt = _write_stereo_48k_pcm16_wav(audio, output_path)
        return {
            "audio_file_receipt": file_receipt,
            "sample_rate_hz": SAMPLE_RATE_HZ,
            "channels": CHANNELS,
            "variant": self.variant,
            "cot": request["cot"],
            "license_notice": "inclusionAI/GroovaMusic non-commercial academic research license",
        }


def child_main(args):
    channel = socket.socket(fileno=args.child_fd)
    session = None
    try:
        session = GroovaMusicSession(
            args.weights,
            args.variant,
            args.device,
            load_options=json.loads(args.load_options),
        )
        send(channel, {"ok": True, "loaded": True})
        while True:
            value = receive(channel)
            if value.get("action") == "close":
                return
            try:
                from agent_rocko.yue2_result_files import result_path, save_result

                path = result_path(
                    os.environ["AR_OMNI_RESULT_ROOT"],
                    os.environ["AR_OMNI_WORKER_ID"],
                    value["job_id"],
                    create=True,
                )
                result = session.run(value["request"], output_path=path)
                save_result(
                    os.environ["AR_OMNI_RESULT_ROOT"],
                    os.environ["AR_OMNI_WORKER_ID"],
                    value["job_id"],
                    result,
                )
                send(channel, {"ok": True, "result": result})
            except Exception as error:
                send(channel, {"ok": False, "error": type(error).__name__ + ": " + str(error)[:2048]})
    except Exception as error:
        try:
            send(channel, {"ok": False, "error": type(error).__name__ + ": " + str(error)[:2048]})
        except OSError:
            pass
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
        self.state = "idle"
        self.job = None
        self.pending_cancels: set[str] = set()

    def snapshot(self):
        with self.lock:
            process = self.process
            return {
                "loaded": self.loaded,
                "model_state": self.state,
                "native_child_pid": process.pid if process is not None else None,
            }

    def prepare(self, value):
        value = dict(value)
        job = value.pop("job_id", None)
        if not isinstance(job, str) or not _JOB.fullmatch(job):
            raise ValueError("GroovaMusic generation needs its exact invocation ID")
        request = validate_request(value)
        return job, request

    @property
    def loaded(self):
        with self.lock:
            return (
                self.process is not None
                and self.process.poll() is None
                and self.state in {"ready", "running"}
            )

    def load(self, options=None):
        options = validate_load_options(options or {})
        with self.io_lock:
            with self.lock:
                if self.process is not None:
                    raise ValueError("Unload GroovaMusic before loading another session")
                parent, child = socket.socketpair()
                parent.settimeout(600)
                self.state = "loading"
                try:
                    # Keep child in the owning process group so supervisor containment covers both.
                    self.process = subprocess.Popen(
                        [
                            sys.executable,
                            "-P",
                            str(Path(__file__).resolve()),
                            "--child-fd",
                            str(child.fileno()),
                            "--weights",
                            self.args.weights,
                            "--variant",
                            self.args.variant,
                            "--device",
                            self.args.device,
                            "--load-options",
                            json.dumps(options, separators=(",", ":")),
                        ],
                        pass_fds=(child.fileno(),),
                        stdin=subprocess.DEVNULL,
                        cwd=Path(__file__).parent,
                        close_fds=True,
                    )
                    self.channel = parent
                except BaseException:
                    parent.close()
                    self.state = "idle"
                    raise
                finally:
                    child.close()
            try:
                reply = receive(parent)
                if reply != {"ok": True, "loaded": True}:
                    detail = reply.get("error") if isinstance(reply, dict) else None
                    raise RuntimeError(detail or "GroovaMusic child did not become ready")
                with self.lock:
                    if self.process is None or self.process.poll() is not None:
                        raise RuntimeError("GroovaMusic load was cancelled")
                    self.state = "ready"
                return {"loaded": True}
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
                    raise ValueError("GroovaMusic cancellation needs a valid invocation ID")
                if self.job is not None and self.job != job:
                    raise ValueError("GroovaMusic cancellation does not name the active job")
                if len(self.pending_cancels) >= 128:
                    raise ValueError("GroovaMusic cancellation backlog is full")
                self.pending_cancels.add(job)
            process, channel, stopped_job = self.process, self.channel, self.job or job
            self.state = "cancelling"
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    return {"child_exited": False, "loaded": False}
        if channel is not None:
            try:
                channel.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            channel.close()
        with self.lock:
            if self.process is process:
                self.process = self.channel = None
                self.state = "idle"
                if self.job == stopped_job:
                    self.job = None
        if stopped_job is not None:
            result_root = os.environ.get("AR_OMNI_RESULT_ROOT")
            worker_id = os.environ.get("AR_OMNI_WORKER_ID")
            if result_root and worker_id:
                from agent_rocko.yue2_result_files import discard_partials

                discard_partials(result_root, worker_id, stopped_job)
        return {"child_exited": True, "loaded": False}

    def infer(self, value):
        job, request = self.prepare(value)
        with self.io_lock:
            with self.lock:
                if job in self.pending_cancels:
                    self.pending_cancels.remove(job)
                    raise RuntimeError("cancelled_model_unloaded: GroovaMusic was cancelled before starting")
                if not self.loaded or self.state != "ready":
                    raise ValueError("Load GroovaMusic before generating")
                self.state, self.job = "running", job
                channel, process = self.channel, self.process
                channel.settimeout(7200)
            try:
                send(channel, {"action": "generate", "request": request, "job_id": job})
                reply = receive(channel)
                if reply.get("ok") is not True:
                    with self.lock:
                        child_alive = self.process is process and process.poll() is None
                        if child_alive and self.state == "running" and self.job == job:
                            self.state = "ready"
                    if not child_alive:
                        self.stop()
                    raise RuntimeError(reply.get("error", "GroovaMusic generation failed"))
                with self.lock:
                    if (
                        self.process is not process
                        or process.poll() is not None
                        or self.state != "running"
                        or self.job != job
                    ):
                        was_cancelled = (job in self.pending_cancels) or (self.state == "cancelling")
                    else:
                        was_cancelled = None
                        self.state = "ready"
                if was_cancelled is not None:
                    self.stop()
                    if was_cancelled:
                        raise RuntimeError("cancelled_model_unloaded")
                    raise RuntimeError("groova_music_child_crashed: GroovaMusic child exited unexpectedly")
                return reply["result"]
            except (ConnectionError, OSError):
                with self.lock:
                    was_cancelled = (job in self.pending_cancels) or (self.state == "cancelling")
                self.stop()
                if was_cancelled:
                    raise RuntimeError(
                        "cancelled_model_unloaded: GroovaMusic stopped; unload and reload before another job"
                    ) from None
                raise RuntimeError(
                    "groova_music_child_crashed: GroovaMusic child crashed or ran out of memory; reload before another job"
                ) from None
            finally:
                with self.lock:
                    if self.job == job:
                        self.job = None
                    if self.state == "running" and (self.process is None or self.process.poll() is not None):
                        self.state = "idle"
                    self.pending_cancels.discard(job)


def serve(args):
    token = os.environ.get("AR_OMNI_WORKER_TOKEN", "")
    if os.name != "posix" or len(token) < 32:
        raise RuntimeError("GroovaMusic requires its managed Linux worker session")
    controller = NativeChild(args)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def answer(self, status, value):
            raw = json.dumps(value, allow_nan=False, separators=(",", ":")).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def authorized(self):
            return (
                self.client_address[0] == "127.0.0.1"
                and hmac.compare_digest(self.headers.get("X-AR-Worker-Token", ""), token)
            )

        def do_GET(self):
            if not self.authorized():
                return self.answer(401, {"detail": "unauthorized"})
            if self.path != "/health":
                return self.answer(404, {"detail": "Unknown GroovaMusic worker route"})
            return self.answer(
                200,
                {
                    "model": "groova_music",
                    "variant": args.variant,
                    "status": "ok",
                    **controller.snapshot(),
                    "device": args.device,
                },
            )

        def do_POST(self):
            if not self.authorized():
                return self.answer(401, {"detail": "unauthorized"})
            try:
                if self.headers.get("Transfer-Encoding"):
                    raise ValueError("Chunked GroovaMusic requests are not supported")
                count = int(self.headers.get("Content-Length", "-1"))
                if not 0 <= count <= MAX_REQUEST_BYTES:
                    raise ValueError("GroovaMusic request exceeds its size limit")
                raw = self.rfile.read(count)
                if len(raw) != count:
                    raise ValueError("Incomplete GroovaMusic request")
                value = json.loads(raw)
                if not isinstance(value, dict):
                    raise ValueError("GroovaMusic request must be an object")
                if self.path == "/groova_music/validate":
                    controller.prepare(value)
                    result = {"valid": True}
                elif self.path == "/load":
                    result = controller.load(value)
                elif self.path == "/unload":
                    if value:
                        raise ValueError("GroovaMusic unload takes no options")
                    result = controller.unload()
                elif self.path == "/groova_music/cancel":
                    if set(value) != {"job_id"}:
                        raise ValueError("GroovaMusic cancellation needs its exact invocation ID")
                    result = controller.stop(job=value["job_id"])
                elif self.path == "/infer/groova_music":
                    result = controller.infer(value)
                else:
                    return self.answer(404, {"detail": "Unknown GroovaMusic worker route"})
                return self.answer(200, result)
            except (ValueError, TypeError, json.JSONDecodeError) as error:
                return self.answer(400, {"detail": str(error)[:2048]})
            except Exception as error:
                return self.answer(
                    409 if "cancelled_model_unloaded" in str(error) else 500,
                    {"detail": str(error)[:2048]},
                )

        def log_message(self, message, *values):
            print("GroovaMusic worker: " + message % values, file=sys.stderr, flush=True)

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.daemon_threads = True

    def terminate(_signal, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, terminate)
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        server.server_close()
        controller.stop()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="groova_music", choices=["groova_music"])
    parser.add_argument("--port", type=int)
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--variant", choices=["producer-48k"], default="producer-48k")
    parser.add_argument("--variant-weights-dir")
    parser.add_argument("--precision", default="auto", choices=["auto"])
    parser.add_argument("--child-fd", type=int)
    parser.add_argument("--weights")
    parser.add_argument("--load-options", default="{}")
    args = parser.parse_args()
    if args.child_fd is not None:
        child_main(args)
    else:
        directory = args.variant_weights_dir or "groova-music"
        if directory != "groova-music":
            raise ValueError("GroovaMusic weights must use the managed model directory")
        args.weights = str(
            model_root(Path(os.environ.get("AR_STATE_ROOT", "/var/lib/agent-rocko")), args.variant)
        )
        if args.port is None or not 1024 <= args.port <= 65535:
            raise ValueError("GroovaMusic needs its reserved private port")
        serve(args)


if __name__ == "__main__":
    main()
