# job_manager.py
"""Job tracking, recovery, retry, and cancellation for TTS inference."""

import json
import hashlib
import os
import re
import shutil
import stat
import tempfile
import time
import uuid
import threading
import logging
from datetime import datetime, timezone
from pathlib import Path

from pathsafe import is_within

logger = logging.getLogger(__name__)

_MAX_RESOURCE_WORKER_BINDINGS = 512


class JobManager:
    """Manages TTS job lifecycle: creation, progress tracking, cancellation, and recovery.

    Job directory structure:
        {jobs_dir}/{job_id}/
            job.json
            chunk_000.wav, chunk_001.wav, ...
            {stem}_final.{format}
    """

    def __init__(self, jobs_dir: Path):
        self.jobs_dir = Path(jobs_dir)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self._cancel_flags: dict[str, threading.Event] = {}
        self._lock = threading.Lock()
        self._job_locks: dict[str, threading.Lock] = {}  # per-job write lock
        self._job_index: dict[str, Path] = {}  # job_id -> job_file path cache
        self._index_built = False
        self._index_lock = threading.Lock()  # protects _job_index dict
        # job_id -> ((path, inode, mtime_ns, size), summary); reused while job.json is unchanged
        self._summary_cache: dict[str, tuple[tuple[str, int, int, int], dict]] = {}
        self._summary_lock = threading.Lock()
        self._cleanup_stop = threading.Event()
        self._cleanup_thread: threading.Thread | None = None
        self._cleanup_lock = threading.Lock()

    def _job_lock(self, job_id: str) -> threading.Lock:
        """Get or create a per-job write lock for thread-safe job.json updates."""
        with self._lock:
            if job_id not in self._job_locks:
                self._job_locks[job_id] = threading.Lock()
            return self._job_locks[job_id]

    def create_job(self, model: str, text: str, chunks: list[str],
                   params: dict, output_format: str = "wav",
                   sample_rate: int = 24000, stem: str | None = None,
                   job_dir: Path | None = None,
                   persisted_params: dict | None = None) -> dict:
        """Create a new job with tracking metadata.

        Args:
            model: Model identifier (xtts, fish, kokoro).
            text: Full original input text.
            chunks: List of text chunks after splitting.
            params: Request parameters dict (saved for recovery).
            output_format: Target audio format.
            sample_rate: Audio sample rate.
            stem: Base name for the final output file.
            job_dir: Override job directory (for save_path jobs).
            persisted_params: Recovery-safe parameters when live-only values
                such as job-owned paths must not enter ``job.json``.

        Returns:
            The job payload dict.
        """
        job_id = str(uuid.uuid4())

        if job_dir is None:
            job_dir = self.jobs_dir / job_id

        durable_params = params if persisted_params is None else persisted_params
        if not isinstance(durable_params, dict):
            raise TypeError("persisted TTS parameters must be a dictionary")
        durable_params = dict(durable_params)
        if durable_params.get("reference_artifacts") is not None and set(
            durable_params
        ) & {
            "_reference_job_dir",
            "_reference_job_id",
            "reference_audio",
            "reference_audios",
            "voice",
        }:
            raise ValueError(
                "job-owned reference descriptors cannot persist private reference paths"
            )

        job_dir.mkdir(parents=True, exist_ok=True)

        if stem is None:
            stem = f"{model}_{int(datetime.now(timezone.utc).timestamp())}"

        job_payload = {
            "job_id": job_id,
            "model": model,
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": "running",
            "progress": {
                "stage": "queued",
                "message": "Job queued",
                "current": 0,
                "total": len(chunks),
            },
            "input_text": text,
            "total_chunks": len(chunks),
            "chunks_completed": 0,
            "total_duration_sec": None,
            "sample_rate": sample_rate,
            "output_format": output_format,
            "final_file": None,
            "expected_files": [f"chunk_{i:03d}.wav" for i in range(len(chunks))]
                              + [f"{stem}_final.{output_format}"],
            "missing_files": [f"chunk_{i:03d}.wav" for i in range(len(chunks))]
                             + [f"{stem}_final.{output_format}"],
            "chunks": [
                {
                    "index": i,
                    "text": c,
                    "char_length": len(c),
                    "duration_sec": None,
                    "file": f"chunk_{i:03d}.wav",
                    "verification_passed": None,
                    "whisper_transcript": None,
                    "whisper_similarity": None,
                    "processing_error": None,
                }
                for i, c in enumerate(chunks)
            ],
            "parameters": durable_params,
            "stem": stem,
            "failure_reason": None,
            "job_dir": str(job_dir),
            # Exact reusable-worker assignment history.  A submitted job owns
            # an AR broker activity lease; it observes these PID incarnations
            # while assigned but never falsely owns the long-lived process.
            "resource_worker_bindings": [],
        }

        job_file = job_dir / "job.json"
        self._write_job(job_file, job_payload)
        with self._index_lock:
            self._job_index[job_id] = job_file

        # Set up cancellation flag
        with self._lock:
            self._cancel_flags[job_id] = threading.Event()

        logger.info("Created job %s (%s, %d chunks)", job_id, model, len(chunks))
        return job_payload

    def record_worker_assignment(
        self,
        job_id: str,
        *,
        worker_id: str,
        pid: int,
        process_start_token: str,
    ) -> None:
        """Persist the exact PID incarnation selected for one job chunk."""
        if not worker_id or not process_start_token or pid < 1:
            raise ValueError("worker assignment requires an exact process identity")
        job_file = self._find_job_file(job_id)
        if not job_file:
            raise KeyError(f"TTS job is missing: {job_id}")
        observed_at_ns = max(time.time_ns(), 1)
        with self._job_lock(job_id):
            job = self._read_job(job_file)
            bindings = list(job.get("resource_worker_bindings") or [])
            binding = next(
                (
                    item
                    for item in bindings
                    if item.get("worker_id") == worker_id
                    and item.get("pid") == pid
                    and item.get("process_start_token") == process_start_token
                ),
                None,
            )
            if binding is None:
                if len(bindings) >= _MAX_RESOURCE_WORKER_BINDINGS:
                    raise RuntimeError("TTS worker binding history exceeds its limit")
                binding = {
                    "worker_id": worker_id,
                    "pid": pid,
                    "process_start_token": process_start_token,
                    "first_assigned_at_ns": observed_at_ns,
                    "last_assigned_at_ns": observed_at_ns,
                    "released_at_ns": None,
                    "assignment_count": 1,
                    "status": "active",
                }
                bindings.append(binding)
            else:
                binding["last_assigned_at_ns"] = observed_at_ns
                binding["released_at_ns"] = None
                binding["assignment_count"] = int(
                    binding.get("assignment_count") or 0
                ) + 1
                binding["status"] = "active"
            job["resource_worker_bindings"] = bindings
            self._write_job(job_file, job)
        logger.info(
            "Recorded exact worker assignment job=%s worker=%s pid=%d token=%s",
            job_id,
            worker_id,
            pid,
            process_start_token,
        )

    def record_worker_release(
        self,
        job_id: str,
        *,
        worker_id: str,
        pid: int,
        process_start_token: str,
    ) -> None:
        """Close one exact assignment while leaving the reusable worker alive."""
        job_file = self._find_job_file(job_id)
        if not job_file:
            raise KeyError(f"TTS job is missing: {job_id}")
        observed_at_ns = max(time.time_ns(), 1)
        with self._job_lock(job_id):
            job = self._read_job(job_file)
            bindings = list(job.get("resource_worker_bindings") or [])
            binding = next(
                (
                    item
                    for item in bindings
                    if item.get("worker_id") == worker_id
                    and item.get("pid") == pid
                    and item.get("process_start_token") == process_start_token
                ),
                None,
            )
            if binding is None:
                raise RuntimeError("TTS worker release has no matching assignment")
            binding["released_at_ns"] = max(
                observed_at_ns, int(binding["last_assigned_at_ns"])
            )
            binding["status"] = "released"
            job["resource_worker_bindings"] = bindings
            self._write_job(job_file, job)
        logger.info(
            "Released exact worker assignment job=%s worker=%s pid=%d token=%s",
            job_id,
            worker_id,
            pid,
            process_start_token,
        )

    def update_progress(
        self,
        job_id: str,
        stage: str,
        message: str | None = None,
        current: int | float | None = None,
        total: int | float | None = None,
    ) -> None:
        """Update coarse job progress for long non-chunk stages."""
        job_file = self._find_job_file(job_id)
        if not job_file:
            return

        with self._job_lock(job_id):
            try:
                job = self._read_job(job_file)
                progress = dict(job.get("progress") or {})
                progress["stage"] = stage
                if message is not None:
                    progress["message"] = message
                if current is not None:
                    progress["current"] = current
                if total is not None:
                    progress["total"] = total
                progress["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                job["progress"] = progress
                self._write_job(job_file, job)
            except Exception as e:
                logger.warning("Failed to update progress for job %s: %s", job_id, e)

    def update_chunk(self, job_id: str, chunk_idx: int, status: str = "success",
                     duration: float | None = None, audio_file: str | None = None,
                     error: str | None = None,
                     whisper_transcript: str | None = None,
                     whisper_similarity: float | None = None,
                     verification_passed: bool | None = None) -> None:
        """Update a single chunk's status in job.json.

        Args:
            job_id: The job UUID.
            chunk_idx: Zero-based chunk index.
            status: 'success' or 'failed'.
            duration: Audio duration in seconds.
            audio_file: Filename of the chunk WAV.
            error: Error message if failed.
            whisper_transcript: Whisper transcription result.
            whisper_similarity: Similarity ratio.
            verification_passed: Whether Whisper verification passed.
        """
        job_file = self._find_job_file(job_id)
        if not job_file:
            return

        with self._job_lock(job_id):
            try:
                job = self._read_job(job_file)
                chunk = job["chunks"][chunk_idx]

                if status == "success":
                    chunk["duration_sec"] = round(duration, 3) if duration else None
                    if verification_passed is not None or chunk.get("whisper_transcript") is None:
                        chunk["verification_passed"] = verification_passed
                    chunk["processing_error"] = None
                    # Store the completed prefix, not merely a success count.
                    # Parallel workers can finish out of order; recovery resumes
                    # from this prefix and must not skip earlier failed chunks.
                    job["chunks_completed"] = self._completed_prefix(job["chunks"])
                    chunk_file_name = f"chunk_{chunk_idx:03d}.wav"
                    if chunk_file_name in job["missing_files"]:
                        job["missing_files"].remove(chunk_file_name)
                    job["progress"] = {
                        "stage": "synthesizing",
                        "message": f"Synthesized chunk {chunk_idx + 1} of {len(job['chunks'])}",
                        "current": job["chunks_completed"],
                        "total": len(job["chunks"]),
                        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    }
                else:
                    chunk["processing_error"] = error
                    if verification_passed is not None or chunk.get("whisper_transcript") is None:
                        chunk["verification_passed"] = verification_passed
                    job["chunks_completed"] = self._completed_prefix(job["chunks"])

                if whisper_transcript is not None:
                    chunk["whisper_transcript"] = whisper_transcript
                if whisper_similarity is not None:
                    chunk["whisper_similarity"] = round(whisper_similarity, 4)

                self._write_job(job_file, job)
            except Exception as e:
                logger.warning("Failed to update chunk %d of job %s: %s", chunk_idx, job_id, e)

    def complete_job(
        self,
        job_id: str,
        output_file: str,
        total_duration: float,
        srt_info: dict | None = None,
    ) -> bool:
        """Mark a job as completed."""
        job_file = self._find_job_file(job_id)
        if not job_file:
            return False
        output_file = Path(output_file).name
        with self._job_lock(job_id):
            try:
                job = self._read_job(job_file)
                if self.is_cancelled(job_id):
                    self.invalidate_output(job)
                    job["status"] = "cancelled"
                    job["failure_reason"] = "Cancelled by user"
                    self._write_job(job_file, job)
                    return False
                job["status"] = "completed"
                job["progress"] = {
                    "stage": "completed",
                    "message": "Job completed",
                    "current": job.get("total_chunks"),
                    "total": job.get("total_chunks"),
                    "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
                job["final_file"] = output_file
                job["output_format"] = Path(output_file).suffix.lstrip(".")
                job["expected_files"] = [c["file"] for c in job["chunks"]] + [output_file]
                job["total_duration_sec"] = round(total_duration, 3)
                if srt_info is not None:
                    job["srt"] = srt_info
                    if srt_info.get("srt_path"):
                        job["srt_path"] = srt_info.get("srt_path")
                    if srt_info.get("timing_path"):
                        job["srt_timing_path"] = srt_info.get("timing_path")
                job["missing_files"] = []
                self._write_job(job_file, job)
                logger.info("Job %s completed: %s (%.1fs)", job_id, output_file, total_duration)
                return True
            except Exception as e:
                logger.warning("Failed to complete job %s: %s", job_id, e)

        return False

    def record_caption_result(self, job_id: str, expected: dict,
                              audio_identity: tuple, srt_info: dict) -> bool:
        """Publish captions only for the completed audio revision we recognized."""
        with self._job_lock(job_id):
            job_file = self._find_job_file(job_id)
            if job_file is None:
                return False
            job = self._read_job(job_file)
            fields = ('final_file', 'input_text', 'chunks', 'parameters', 'total_duration_sec')
            if (job.get('status') != 'completed' or self.is_cancelled(job_id)
                    or any(job.get(key) != expected.get(key) for key in fields)):
                return False
            audio = job_file.parent / Path(job['final_file']).name
            try:
                info = audio.stat()
            except OSError:
                return False
            if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns) != audio_identity:
                return False
            job['srt'] = dict(srt_info)
            job['srt_path'] = srt_info['srt_path']
            job['srt_timing_path'] = srt_info['timing_path']
            self._write_job(job_file, job)
            return True

    def fail_job(self, job_id: str, reason: str) -> None:
        """Mark a job as failed."""
        job_file = self._find_job_file(job_id)
        if not job_file:
            return
        with self._job_lock(job_id):
            try:
                job = self._read_job(job_file)
                job["status"] = "failed"
                job["progress"] = {
                    "stage": "failed",
                    "message": reason,
                    "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
                job["failure_reason"] = reason
                self._write_job(job_file, job)
                logger.warning("Job %s failed: %s", job_id, reason)
            except Exception as e:
                logger.warning("Failed to mark job %s as failed: %s", job_id, e)

    def cancel_job(self, job_id: str, reason: str = "Cancelled by user") -> None:
        """Mark a job as cancelled."""
        job_file = self._find_job_file(job_id)
        if not job_file:
            return
        with self._job_lock(job_id):
            try:
                job = self._read_job(job_file)
                job["status"] = "cancelled"
                job["failure_reason"] = reason
                self._write_job(job_file, job)
                logger.info("Job %s cancelled: %s", job_id, reason)
            except Exception as e:
                logger.warning("Failed to mark job %s as cancelled: %s", job_id, e)

    def recover_job(self, job_dir: str | Path) -> dict | None:
        """Load a failed/incomplete job for re-processing.

        Args:
            job_dir: Path to the job directory containing job.json.

        Returns:
            The job dict with status reset to 'running', or None if not recoverable.
        """
        job_dir = self._validate_job_dir(job_dir)
        if job_dir is None:
            return None
        job_file = job_dir / "job.json"
        if not job_file.exists():
            logger.warning("No job.json found in %s", job_dir)
            return None

        try:
            job = self._read_job(job_file)
        except Exception as e:
            logger.error("job.json corrupted in %s: %s", job_dir, e)
            return None

        start_from = self._first_recovery_chunk(job, job_dir)
        final_file = self._safe_file_name(job.get("final_file"))
        if job.get("final_file") and not final_file:
            logger.warning("Rejected unsafe final_file in %s", job_file)
            job["final_file"] = None
        final_exists = bool(final_file and (job_dir / final_file).exists())
        if start_from >= job.get("total_chunks", 0) and final_exists:
            logger.info("Job in %s is already finished", job_dir)
            return None

        # Reset status for re-processing
        job["status"] = "running"
        job["failure_reason"] = None
        self.invalidate_output(job)
        job["status"] = "running"
        job["chunks_completed"] = start_from

        # Reset every chunk that will be regenerated. This keeps progress and
        # UI state consistent even when parallel jobs completed later chunks
        # before an earlier chunk failed.
        expected_missing = []
        for chunk in job["chunks"][start_from:]:
            chunk["duration_sec"] = None
            chunk["processing_error"] = None
            chunk["verification_passed"] = None
            chunk["whisper_transcript"] = None
            chunk["whisper_similarity"] = None
            safe_chunk_file = self._safe_file_name(chunk.get("file"))
            if safe_chunk_file:
                expected_missing.append(safe_chunk_file)

        stem = job.get("stem") or job_dir.name
        output_format = job.get("output_format", "wav")
        expected_missing.append(f"{stem}_final.{output_format}")
        job["missing_files"] = expected_missing

        self._write_job(job_file, job)

        # Set up cancellation flag
        job_id = job["job_id"]
        with self._lock:
            self._cancel_flags[job_id] = threading.Event()

        logger.info("Recovering job %s from chunk %d/%d",
                    job_id, start_from, job["total_chunks"])
        return job

    def is_cancelled(self, job_id: str) -> bool:
        """Thread-safe check if a job has been cancelled."""
        with self._lock:
            event = self._cancel_flags.get(job_id)
        if event is None:
            return False
        return event.is_set()

    def request_cancel(self, job_id: str) -> bool:
        """Set the cancel flag for a running job.

        Returns:
            True if the job was found and cancel was set, False otherwise.
        """
        with self._job_lock(job_id):
            job = self.get_job(job_id)
            if job is None or job.get("status") != "running":
                return False
            with self._lock:
                event = self._cancel_flags.get(job_id)
            if event is None:
                return False
            event.set()
        logger.info("Cancel requested for job %s", job_id)
        return True

    def get_job(self, job_id: str) -> dict | None:
        """Load job data by ID."""
        job_file = self._find_job_file(job_id)
        if job_file:
            return self._read_job(job_file)
        return None

    def acknowledge_output(self, job_id: str, artifact_id: str) -> bool:
        """Record AR's durable import of this exact completed audio revision.

        Keep the private job for the normal retention window so captions and
        chunk editing remain available. A later edit clears this acknowledgment.
        """
        if not isinstance(artifact_id, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", artifact_id):
            raise ValueError("invalid imported audio identity")
        with self._job_lock(job_id):
            job_file = self._find_job_file(job_id)
            if job_file is None:
                return False
            job = self._read_job(job_file)
            name = self._safe_file_name(job.get("final_file"))
            if job.get("status") != "completed" or not name:
                raise ValueError("only completed audio can be acknowledged")
            output = job_file.parent / name
            if output.is_symlink() or not output.is_file():
                raise ValueError("completed audio is unavailable")
            with output.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if artifact_id != "sha256:" + digest:
                raise ValueError("imported audio does not match the current output")
            prior = job.get("ar_output_import")
            if isinstance(prior, dict) and prior.get("artifact_id") == artifact_id:
                return True
            job["ar_output_import"] = {"artifact_id": artifact_id, "acknowledged_at": time.time()}
            self._write_job(job_file, job)
            return True

    def get_resource_lifecycle(self, job_id: str) -> dict | None:
        """Return a consistent content-free resource lifecycle projection."""

        job_file = self._find_job_file(job_id)
        if not job_file:
            return None
        with self._job_lock(job_id):
            job = self._read_job(job_file)
            status = job.get("status")
            bindings = job.get("resource_worker_bindings")
            if not isinstance(status, str) or not status:
                raise RuntimeError("TTS job lifecycle status is invalid")
            if bindings is None:
                bindings = []
            if not isinstance(bindings, list) or len(bindings) > (
                _MAX_RESOURCE_WORKER_BINDINGS
            ):
                raise RuntimeError("TTS job resource worker history is invalid")
            if any(not isinstance(binding, dict) for binding in bindings):
                raise RuntimeError("TTS job resource worker binding is invalid")
            return {
                "job_id": job_id,
                "status": status,
                "resource_worker_bindings": [dict(binding) for binding in bindings],
            }

    def get_job_dir(self, job_id: str) -> Path | None:
        """Return the validated directory containing a job's job.json."""
        job_file = self._find_job_file(job_id)
        if not job_file:
            return None
        return self._validate_job_dir(job_file.parent)

    def list_jobs(self, limit: int | None = 50) -> list[dict]:
        """List recent jobs with summary info.

        Uses the in-memory index cache to avoid full directory scans on every
        poll (frontend polls every 6s).  Falls back to scanning only for the
        first call or after cache invalidation.
        """
        # Rebuild index if empty (first call or after cleanup)
        with self._index_lock:
            if not self._index_built:
                self._rebuild_index()
            # Snapshot the index under lock to avoid iteration-during-mutation
            index_snapshot = list(self._job_index.items())

        # Build summaries from the snapshot (no lock held during I/O). A job's
        # summary is re-read only when its job.json identity changed; writes
        # replace the file atomically, so every update gets a new inode.
        jobs = []
        stale = []
        with self._summary_lock:
            cached = dict(self._summary_cache)
        fresh: dict[str, tuple[tuple[str, int, int, int], dict]] = {}
        for job_id, job_file in index_snapshot:
            try:
                info = job_file.stat()
            except OSError:
                stale.append(job_id)
                continue
            identity = (str(job_file), info.st_ino, info.st_mtime_ns, info.st_size)
            hit = cached.get(job_id)
            if hit is not None and hit[0] == identity:
                summary = hit[1]
            else:
                try:
                    job = self._read_job(job_file)
                    summary = self._job_summary(job, str(job_file.parent))
                except Exception:
                    stale.append(job_id)
                    continue
            fresh[job_id] = (identity, summary)
            jobs.append(dict(summary))
        with self._summary_lock:
            self._summary_cache = fresh
        if stale:
            with self._index_lock:
                for jid in stale:
                    self._job_index.pop(jid, None)

        # Sort by timestamp descending, limit
        jobs.sort(key=lambda j: j.get("timestamp", ""), reverse=True)
        return jobs[:limit]

    def _rebuild_index(self):
        """Scan job directories once and populate the in-memory index."""
        self._index_built = True
        roots = [self.jobs_dir]
        # Saved project jobs are first-class jobs and must remain addressable
        # by job_id after a gateway restart. Large installations can opt out,
        # but recovery-safe behavior is the default for this local app.
        if os.environ.get("TTS_INDEX_PROJECT_JOBS", "1") == "1":
            try:
                from config import PROJECTS_OUTPUT
                if PROJECTS_OUTPUT.exists():
                    roots.append(PROJECTS_OUTPUT)
            except ImportError:
                pass

        for root in roots:
            if not root.exists():
                continue
            for jf in root.rglob("job.json"):
                if not jf.is_file():
                    continue
                try:
                    data = self._read_job(jf)
                    jid = data.get("job_id")
                    if jid:
                        self._job_index[jid] = jf
                except Exception:
                    pass

    @staticmethod
    def _job_summary(job: dict, job_dir: str = "") -> dict:
        """Extract a summary dict from a full job payload."""
        text = job.get("input_text", "")
        return {
            "job_id": job.get("job_id"),
            "model": job.get("model"),
            "status": job.get("status"),
            "total_chunks": job.get("total_chunks"),
            "chunks_completed": job.get("chunks_completed"),
            "timestamp": job.get("timestamp"),
            "failure_reason": job.get("failure_reason"),
            "text_preview": text[:120] + ("..." if len(text) > 120 else ""),
            "duration_sec": job.get("total_duration_sec"),
            "final_file": job.get("final_file"),
            "output_format": job.get("output_format", "wav"),
            "sample_rate": job.get("sample_rate"),
            "job_dir": job_dir or job.get("job_dir", ""),
        }

    def delete_job(self, job_id: str, force: bool = False) -> bool:
        """Delete a job directory and all its files. Returns True if found and deleted.

        Refuses to delete running jobs unless force=True.
        """
        job_file = self._find_job_file(job_id)
        if not job_file:
            return False
        # Refuse to delete active jobs — cancellation should be used instead
        if not force:
            try:
                job = self._read_job(job_file)
                if job.get("status") == "running":
                    logger.warning("Refusing to delete running job %s — cancel it first", job_id)
                    return False
            except Exception:
                return False
        job_dir = job_file.parent
        if not self._remove_job_directory(job_dir):
            logger.warning("Failed to delete job %s", job_id)
            return False
        with self._index_lock:
            self._job_index.pop(job_id, None)
        with self._lock:
            self._cancel_flags.pop(job_id, None)
            self._job_locks.pop(job_id, None)
        logger.info("Deleted job %s", job_id)
        return True

    def _remove_job_directory(self, job_dir: Path) -> bool:
        """Remove one validated real job directory and prove exact absence."""

        candidate = Path(job_dir)
        try:
            observed = candidate.lstat()
            resolved = self._validate_job_dir(candidate)
        except (OSError, RuntimeError, ValueError):
            return False
        if (
            resolved is None
            or stat.S_ISLNK(observed.st_mode)
            or not stat.S_ISDIR(observed.st_mode)
            or candidate.resolve(strict=True) != resolved
            or resolved == self.jobs_dir.resolve()
        ):
            return False
        try:
            shutil.rmtree(resolved)
        except OSError:
            return False
        return not os.path.lexists(resolved)

    def cleanup_cancel_flag(self, job_id: str) -> None:
        """Remove the cancel flag and per-job lock for a completed/failed job."""
        with self._lock:
            self._cancel_flags.pop(job_id, None)
        with self._index_lock:
            # Keep the index entry (it's just a Path, cheap to hold)
            pass

    def _evict_stale_index_entries(self) -> None:
        """Remove index/lock entries for jobs whose directories no longer exist."""
        with self._index_lock:
            stale = [jid for jid, jf in self._job_index.items() if not jf.exists()]
            for jid in stale:
                del self._job_index[jid]
        with self._lock:
            for jid in stale:
                self._cancel_flags.pop(jid, None)
                self._job_locks.pop(jid, None)

    # --- Internal helpers ---

    # Delegate to the shared path-containment primitive.
    _path_is_relative_to = staticmethod(is_within)

    @staticmethod
    def _safe_file_name(value: str | None) -> str | None:
        if not value or "\x00" in value:
            return None
        p = Path(value)
        if p.name != value or p.is_absolute() or "/" in value or "\\" in value:
            return None
        return value

    def _validate_job_dir(self, job_dir: str | Path) -> Path | None:
        try:
            resolved = Path(job_dir).expanduser().resolve()
        except (OSError, ValueError):
            return None
        roots = [self.jobs_dir.resolve()]
        try:
            from config import OUTPUT_DIR, PROJECTS_OUTPUT
            roots.extend([OUTPUT_DIR.resolve(), PROJECTS_OUTPUT.resolve()])
        except ImportError:
            pass
        # A job directory must be a strict descendant.  Treating a storage
        # root itself as a job could let delete_job remove the whole jobs or
        # project-output tree if a stray job.json appeared at that root.
        if any(
            resolved != root and self._path_is_relative_to(resolved, root)
            for root in roots
        ):
            return resolved
        logger.warning("Rejected job directory outside allowed roots: %s", job_dir)
        return None

    @staticmethod
    def _chunk_succeeded(chunk: dict) -> bool:
        return (
            chunk.get("duration_sec") is not None
            and chunk.get("processing_error") is None
            and chunk.get("verification_passed") is not False
        )

    @classmethod
    def _completed_prefix(cls, chunks: list[dict]) -> int:
        completed = 0
        for chunk in chunks:
            if not cls._chunk_succeeded(chunk):
                break
            completed += 1
        return completed

    @classmethod
    def _first_recovery_chunk(cls, job: dict, job_dir: Path) -> int:
        chunks = job.get("chunks", [])
        for i, chunk in enumerate(chunks):
            chunk_name = cls._safe_file_name(chunk.get("file")) or f"chunk_{i:03d}.wav"
            chunk_file = job_dir / chunk_name
            if not cls._chunk_succeeded(chunk) or not chunk_file.exists():
                return i
        return len(chunks)

    # Job IDs are server-generated tokens (timestamp + uuid hex / slug). Reject
    # anything outside this character set so a crafted job_id (e.g. containing
    # '..', a path separator, or NUL) cannot escape jobs_dir or poison the index.
    _JOB_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")

    def _find_job_file(self, job_id: str) -> Path | None:
        """Find job.json by job_id, using index cache then searching directories."""
        # Validate the job_id format up front (defense-in-depth path confinement).
        if not job_id or not self._JOB_ID_RE.match(job_id) or job_id in (".", ".."):
            logger.warning("Rejected malformed job_id: %r", job_id)
            return None

        # Check index cache first
        with self._index_lock:
            cached = self._job_index.get(job_id)
        if cached and cached.exists():
            return cached

        # Direct path by ID. Confine to jobs_dir before trusting it, so even a
        # job_id that slipped past validation cannot resolve outside the root.
        direct = self.jobs_dir / job_id / "job.json"
        if direct.exists() and self._path_is_relative_to(direct, self.jobs_dir):
            with self._index_lock:
                self._job_index[job_id] = direct
            return direct

        with self._index_lock:
            if not self._index_built:
                self._rebuild_index()
            return self._job_index.get(job_id)

    @staticmethod
    def invalidate_output(job: dict) -> None:
        """Stop exposing outputs and captions that describe an earlier revision."""
        for key in ("final_file", "srt", "srt_path", "srt_timing_path", "total_duration_sec", "ar_output_import"):
            job.pop(key, None)
        job["status"] = "incomplete"


    @staticmethod
    def _read_job(job_file: Path) -> dict:
        with open(job_file, "r", encoding="utf-8") as f:
            return json.load(f)

    @staticmethod
    def _write_job(job_file: Path, data: dict) -> None:
        """Write job data atomically via temp file + rename."""
        tmp_fd, tmp_path = tempfile.mkstemp(
            dir=str(job_file.parent), suffix=".tmp"
        )
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                # Force the temp file's bytes to disk before the rename so a
                # crash/power loss cannot leave job.json pointing at a
                # zero-length or partially-flushed file.
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, str(job_file))
            # On POSIX, also fsync the parent directory so the rename itself is
            # durable. Guarded for platforms (e.g. Windows) that cannot open or
            # fsync a directory.
            try:
                dir_fd = os.open(str(job_file.parent), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except (OSError, AttributeError):
                pass
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

    def recover_stale_running_jobs(self) -> int:
        """Mark any jobs stuck in 'running' as 'failed'.

        Called on gateway startup — if a job is still 'running', the previous
        gateway process died mid-pipeline and the job will never complete.
        Scans both temporary and saved project jobs by default. Deep project
        recovery can be disabled for unusually large libraries with
        ``TTS_RECOVER_PROJECT_JOBS_ON_STARTUP=0``.
        """
        roots = [self.jobs_dir]
        if os.environ.get("TTS_RECOVER_PROJECT_JOBS_ON_STARTUP", "1") == "1":
            try:
                from config import PROJECTS_OUTPUT
                if PROJECTS_OUTPUT.exists():
                    roots.append(PROJECTS_OUTPUT)
            except ImportError:
                pass

        recovered = 0
        released_assignments = 0
        for root in roots:
            if not root.exists():
                continue
            for jf in root.rglob("job.json"):
                if not jf.is_file():
                    continue
                try:
                    job = self._read_job(jf)
                    changed = False
                    if job.get("status") == "running":
                        job["status"] = "failed"
                        job["failure_reason"] = "Gateway restarted — job was interrupted"
                        logger.warning("Marked stale job %s as failed (was running at shutdown)",
                                       job.get("job_id", jf.parent.name))
                        recovered += 1
                        changed = True
                    bindings = job.get("resource_worker_bindings") or []
                    if not isinstance(bindings, list):
                        raise RuntimeError("TTS worker assignment history is invalid")
                    observed_at_ns = max(time.time_ns(), 1)
                    for binding in bindings:
                        if not isinstance(binding, dict):
                            raise RuntimeError("TTS worker assignment entry is invalid")
                        if binding.get("status") != "active":
                            continue
                        last_assigned_at_ns = int(
                            binding.get("last_assigned_at_ns") or observed_at_ns
                        )
                        binding["released_at_ns"] = max(
                            observed_at_ns, last_assigned_at_ns
                        )
                        binding["status"] = "released"
                        released_assignments += 1
                        changed = True
                    if changed:
                        job["resource_worker_bindings"] = bindings
                        self._write_job(jf, job)
                except Exception as exc:
                    logger.error(
                        "Failed to reconcile stale TTS job lifecycle file=%s error=%s",
                        jf,
                        type(exc).__name__,
                    )
        if recovered:
            logger.info("Recovered %d stale running job(s) on startup", recovered)
        if released_assignments:
            logger.info(
                "Released %d stale exact TTS worker assignment(s) on startup",
                released_assignments,
            )
        return recovered

    def start_periodic_cleanup(self, max_age_hours: int, interval_seconds: float = 6 * 3600) -> None:
        """Repeat the startup temp-job sweep while the gateway runs."""
        with self._cleanup_lock:
            if self._cleanup_thread is not None and self._cleanup_thread.is_alive():
                return
            # A stopped generation keeps its own event even if a later start
            # follows it. Never clear the stop request for a surviving sweep.
            stop = threading.Event()

            def sweep() -> None:
                while not stop.wait(interval_seconds):
                    try:
                        self.cleanup_old_jobs(max_age_hours)
                    except Exception as exc:
                        logger.warning("Periodic TTS job cleanup failed: %s", exc)

            thread = threading.Thread(target=sweep, name="tts-job-cleanup", daemon=True)
            # Failed start must not leave shutdown with an unjoinable thread.
            thread.start()
            self._cleanup_stop = stop
            self._cleanup_thread = thread

    def stop_periodic_cleanup(self, timeout: float = 5.0) -> bool:
        """Request stop; retain ownership until the exact thread has exited."""
        with self._cleanup_lock:
            self._cleanup_stop.set()
            thread = self._cleanup_thread
        if thread is None:
            return True
        if thread is not threading.current_thread():
            thread.join(timeout)
        with self._cleanup_lock:
            if thread.is_alive():
                logger.warning("TTS job cleanup is still stopping")
                return False
            if self._cleanup_thread is thread:
                self._cleanup_thread = None
        return True

    def cleanup_old_jobs(self, max_age_hours: int = 72) -> int:
        """Remove aged orphan staging or completed jobs acknowledged by AR.

        Unimported, failed, edited and unreadable records always retain recovery
        data. Imported jobs age from acknowledgment, not synthesis start time.
        """
        cutoff = time.time() - (max_age_hours * 3600)
        removed = 0
        removed_directories: set[str] = set()
        if not self.jobs_dir.exists():
            return removed
        for d in list(self.jobs_dir.iterdir()):
            if not d.is_dir() or not d.name.startswith("temp_"):
                continue  # Only clean up auto-generated temp jobs
            try:
                job_file = d / "job.json"
                if self._has_job_record(job_file):
                    job = self._read_job(job_file)
                    job_id = job.get("job_id") if isinstance(job, dict) else None
                    if not isinstance(job_id, str) or not job_id:
                        continue
                    with self._job_lock(job_id):
                        job = self._read_job(job_file)
                        ack = job.get("ar_output_import")
                        if (job.get("status") != "completed" or not isinstance(ack, dict)
                                or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(ack.get("artifact_id", "")))
                                or type(ack.get("acknowledged_at")) not in (int, float)
                                or not 0 < ack["acknowledged_at"] < cutoff):
                            continue
                        if self._remove_job_directory(d):
                            removed += 1
                            removed_directories.add(str(d.absolute()))
                    continue
                if d.stat().st_mtime < cutoff:
                    if self._remove_job_directory(d):
                        removed += 1
                        removed_directories.add(str(d.absolute()))
            except (OSError, RuntimeError, ValueError):
                logger.warning(
                    "Failed to inspect old TTS job directory name=%s", d.name
                )
        if removed:
            logger.info("Cleaned up %d old temp jobs (>%dh)", removed, max_age_hours)
        # Evict only entries whose exact owning directory this pass proved
        # absent. A partial failed rmtree must not make its job disappear from
        # the in-memory lifecycle view merely because job.json was removed.
        with self._index_lock:
            removed_job_ids = tuple(
                job_id
                for job_id, job_file in self._job_index.items()
                if str(job_file.parent.absolute()) in removed_directories
                and not os.path.lexists(job_file.parent)
            )
            for job_id in removed_job_ids:
                self._job_index.pop(job_id, None)
        with self._lock:
            for job_id in removed_job_ids:
                self._cancel_flags.pop(job_id, None)
                self._job_locks.pop(job_id, None)
        return removed

    @staticmethod
    def _has_job_record(job_file: Path) -> bool:
        try:
            job_file.lstat()
        except FileNotFoundError:
            return False
        # Other inspection failures propagate to the sweep's error handler;
        # an unreadable record is never treated as an absent one.
        return True

    def cleanup_orphan_job_directories(self, *, limit: int = 256) -> int:
        """Remove bounded crash leftovers that never committed a valid job."""

        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 4096:
            raise ValueError("orphan cleanup limit is invalid")
        removed = 0
        if not self.jobs_dir.exists():
            return 0
        for directory in sorted(self.jobs_dir.iterdir(), key=lambda item: item.name):
            if removed >= limit:
                break
            if not directory.name.startswith("temp_"):
                continue
            try:
                mode = directory.lstat().st_mode
                if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
                    continue
                job_file = directory / "job.json"
                # Malformed metadata is not proof that a job never committed.
                # Preserve it and its audio for recovery rather than discarding
                # a job whose record can no longer be parsed.
                if self._has_job_record(job_file):
                    continue
                if self._remove_job_directory(directory):
                    removed += 1
            except OSError:
                logger.warning(
                    "Failed to clean one orphan TTS job directory name=%s",
                    directory.name,
                )
        if removed:
            logger.info("Cleaned up %d uncommitted TTS job directorie(s)", removed)
        self._evict_stale_index_entries()
        return removed
