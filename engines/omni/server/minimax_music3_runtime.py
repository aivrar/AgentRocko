"""AR-owned MiniMax Music 3 load, generation, and unload runtime."""

from __future__ import annotations

from contextlib import contextmanager
import gc
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from agent_rocko.minimax_content import minimax_content_ready


_JOB_ID = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
_MAX_TEXT_CHARS = 20_000
_MAX_TEXT_TOKENS = 5_000
_MAX_DURATION_SECONDS = 360.0


class MiniMaxMusic3Runtime:
    """One model instance owned by one dedicated worker process."""

    def __init__(self, *, device: str, model_path: Path, output_root: Path) -> None:
        self.device = device
        self.model_path = model_path.resolve(strict=False)
        self.output_root = output_root.resolve(strict=False)
        self._lock = threading.RLock()
        self._pipeline: Any = None
        self._components_manager: Any = None
        self._load_options: dict[str, bool] | None = None
        self._sample_rate = 44_100
        self._stopping = False

    def request_stop(self) -> None:
        # Signal handlers must never wait for the generation lock.
        # A stopped private worker is retired, never reused for another job.
        self._stopping = True

    def _check_stopping(self, *_args: Any) -> None:
        if self._stopping:
            raise RuntimeError("MiniMax generation cancelled: worker is stopping")

    @contextmanager
    def _cancellation_boundaries(self, pipeline: Any):
        handles = []
        try:
            # Diffusers calls the LM backbone directly, bypassing its root
            # forward; check it as well as the diffusion/vocoder boundaries.
            modules = [getattr(pipeline, name) for name in (
                "language_model", "rvq_depth_decoder", "condition_encoder",
                "transformer", "vocoder",
            )]
            modules.append(pipeline.language_model.model)
            for module in modules:
                handles.append(module.register_forward_pre_hook(self._check_stopping))
            self._check_stopping()
            yield
            self._check_stopping()
        finally:
            for handle in reversed(handles):
                handle.remove()

    @staticmethod
    def _clear_cuda() -> None:
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                torch.cuda.ipc_collect()
        except (ImportError, RuntimeError):
            pass

    def state(self) -> dict[str, Any]:
        import torch

        cuda: dict[str, Any] = {"available": torch.cuda.is_available()}
        if torch.cuda.is_available():
            free, total = torch.cuda.mem_get_info(0)
            properties = torch.cuda.get_device_properties(0)
            cuda.update(
                {
                    "logical_device": "cuda:0",
                    "uuid": f"GPU-{properties.uuid}",
                    "name": properties.name,
                    "free_mb": free // (1024 * 1024),
                    "total_mb": total // (1024 * 1024),
                }
            )
        return {
            "model_loaded": self._pipeline is not None,
            "device": self.device,
            "load_options": self._load_options,
            "sample_rate": self._sample_rate,
            "cuda": cuda,
        }

    def load(self, *, bf16: bool = True, cpu_offload: bool = True) -> dict[str, Any]:
        if not minimax_content_ready(self.model_path):
            raise FileNotFoundError("managed MiniMax Music 3 content is incomplete")

        self._check_stopping()
        requested = {"bf16": bool(bf16), "cpu_offload": bool(cpu_offload)}
        with self._lock:
            if self._pipeline is not None and self._load_options == requested:
                return {**self.state(), "unchanged": True}
            self.unload()

            import torch
            from diffusers import ComponentsManager, ModularPipeline
            from transformers import AutoTokenizer

            if not torch.cuda.is_available() or not self.device.startswith("cuda"):
                raise RuntimeError("MiniMax Music 3 requires a CUDA worker")
            manager = None
            if cpu_offload:
                manager = ComponentsManager()
                manager.enable_auto_cpu_offload(device=self.device)
            pipeline = ModularPipeline.from_pretrained(
                str(self.model_path), components_manager=manager
            )
            tokenizer = AutoTokenizer.from_pretrained(
                str(self.model_path / "tokenizer"),
                use_fast=True,
                local_files_only=True,
            )
            pipeline.update_components(tokenizer=tokenizer)
            pipeline.load_components(
                dtype=torch.bfloat16 if bf16 else torch.float32,
                pretrained_model_name_or_path=str(self.model_path),
            )
            required_components = (
                "language_model",
                "rvq_depth_decoder",
                "condition_encoder",
                "transformer",
                "scheduler",
                "vocoder",
                "tokenizer",
            )
            missing_components = [
                name
                for name in required_components
                if getattr(pipeline, name, None) is None
            ]
            if missing_components:
                raise RuntimeError(
                    "MiniMax component load was incomplete: "
                    + ", ".join(missing_components)
                )
            if not cpu_offload:
                pipeline.to(self.device)

            self._check_stopping()
            self._pipeline = pipeline
            self._components_manager = manager
            self._load_options = requested
            self._sample_rate = int(getattr(pipeline, "sampling_rate", 44_100))
            return self.state()

    def unload(self) -> dict[str, Any]:
        with self._lock:
            self._pipeline = None
            self._components_manager = None
            self._load_options = None
            self._clear_cuda()
            return self.state()

    def generate(self, request: dict[str, Any]) -> dict[str, Any]:
        self._check_stopping()
        pipeline = self._pipeline
        if pipeline is None:
            raise RuntimeError("MiniMax Music 3 is not loaded")
        prompt = str(request.get("prompt") or "").strip()
        lyrics = str(request.get("lyrics") or "").strip()
        if not prompt or not lyrics:
            raise ValueError("prompt and lyrics are required")
        if len(prompt) + len(lyrics) > _MAX_TEXT_CHARS:
            raise ValueError("combined prompt and lyrics exceed the character limit")
        duration = float(request.get("duration_s", 60.0))
        if not 1.0 <= duration <= _MAX_DURATION_SECONDS:
            raise ValueError("duration_s must be between 1 and 360")
        seed = int(request.get("seed", 0))
        if seed < 0 or seed > 2**63 - 1:
            raise ValueError("seed is outside the supported range")
        job_id = str(request.get("job_id") or "")
        if not _JOB_ID.fullmatch(job_id):
            raise ValueError("job_id is invalid")

        tokenized = pipeline.tokenizer(
            prompt + "\n" + lyrics,
            add_special_tokens=False,
            truncation=False,
        )
        token_ids = tokenized.get("input_ids") if isinstance(tokenized, dict) else None
        if token_ids is not None and len(token_ids) > _MAX_TEXT_TOKENS:
            raise ValueError("combined prompt and lyrics exceed 5000 tokens")

        import soundfile as soundfile
        import torch

        job_dir = self.output_root / job_id
        if job_dir.resolve(strict=False).parent != self.output_root:
            raise ValueError("job output escapes the managed root")
        job_dir.mkdir(parents=True, exist_ok=False)
        output_path = job_dir / "01.wav"
        started = time.monotonic()
        try:
            with self._lock:
                if self._pipeline is not pipeline:
                    raise RuntimeError("MiniMax pipeline was unloaded before generation started")
                with self._cancellation_boundaries(pipeline):
                    audio = pipeline(
                        prompt=prompt,
                        lyrics=lyrics,
                        audio_duration=duration,
                        generator=torch.Generator().manual_seed(seed),
                        output="audios",
                    )[0]
                if hasattr(audio, "detach"):
                    audio = audio.detach().float().cpu().numpy()
                if getattr(audio, "ndim", 0) == 2 and audio.shape[0] <= 8:
                    audio = audio.T
                self._check_stopping()
                soundfile.write(
                    str(output_path), audio, self._sample_rate, subtype="PCM_24"
                )
                self._check_stopping()
        except BaseException:
            shutil.rmtree(job_dir, ignore_errors=True)
            raise
        finally:
            self._clear_cuda()
        return {
            "job_id": job_id,
            "output_path": str(output_path),
            "sample_rate": self._sample_rate,
            "duration_s": round(len(audio) / self._sample_rate, 3),
            "seed": seed,
            "elapsed_s": round(time.monotonic() - started, 3),
        }


__all__ = ["MiniMaxMusic3Runtime"]
