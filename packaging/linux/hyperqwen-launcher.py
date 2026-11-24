"""Prepare a private, verified HyperQwen view before owned vLLM startup.

The component owns this bridge and the pinned preparation scripts. Model Hub
files are never edited. A completion manifest is published only after all three
steps finish, and reuse checks every derived file and source link.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile


def digest(path):
    with path.open("rb") as stream:
        value = hashlib.sha256()
        offset = 0
        while chunk := stream.read(8 * 1024**2):
            value.update(chunk)
            if hasattr(os, "posix_fadvise"):
                os.posix_fadvise(stream.fileno(), offset, len(chunk), os.POSIX_FADV_DONTNEED)
            offset += len(chunk)
        return value.hexdigest()


def source_files(source):
    rows = {}
    for path in sorted(source.iterdir()):
        if path.is_dir():
            continue
        if path.name.endswith('.agent-rocko-model.json') or path.suffix not in {".json", ".safetensors", ".txt", ".model", ".jinja"}:
            continue
        metadata = path.stat()
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError("HyperQwen input is not a regular model file")
        rows[path.name] = [metadata.st_dev, metadata.st_ino, metadata.st_size,
                           metadata.st_mtime_ns, metadata.st_ctime_ns]
    if not rows or len(rows) > 8192:
        raise ValueError("HyperQwen snapshot file count is outside its bound")
    return rows


def prepared_manifest(root, source, inputs):
    rows = {}
    for path in sorted(root.iterdir()):
        if path.name in {"prepared.json", ".preparation-owner.json"}:
            continue
        if path.is_symlink():
            if path.name not in inputs or path.resolve(strict=True) != (source / path.name).resolve(strict=True):
                raise ValueError("HyperQwen prepared link does not match its source")
            rows[path.name] = {"source": path.name}
        elif path.is_file() and not path.name.endswith((".bak", ".tmp")):
            rows[path.name] = {"bytes": path.stat().st_size, "sha256": digest(path)}
        else:
            raise ValueError("HyperQwen prepared view contains an unexpected file")
    return rows


def reclaim_stages(cache, key, source_identity):
    # The caller holds the key lock. Preparation children inherit that lock,
    # so a killed parent cannot make a still-writing child look abandoned.
    for index, stage in enumerate(cache.glob("*.preparing-*")):
        if index >= 128:
            raise ValueError("Too many interrupted HyperQwen stages; manual review required")
        stage_key = stage.name.split(".preparing-", 1)[0]
        if re.fullmatch(r"[0-9a-f]{64}", stage_key) is None:
            continue
        other_lock = None
        if stage_key != key:
            other_lock = (cache / (stage_key + ".lock")).open("a+b")
            try:
                fcntl.flock(other_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                other_lock.close()
                continue
        try:
            reclaim_stage(cache, stage, stage_key, source_identity if stage_key == key else None)
        finally:
            if other_lock is not None:
                other_lock.close()


def reclaim_stage(cache, stage, key, source_identity):
    marker = stage / ".preparation-owner.json"
    if (stage.is_symlink() or stage.parent.resolve() != cache.resolve()
            or not stage.is_dir() or marker.is_symlink() or not marker.is_file()
            or marker.stat().st_size > 2048):
        raise ValueError("Interrupted HyperQwen preparation has no valid ownership record; manual review required")
    owner = json.loads(marker.read_bytes())
    if (not isinstance(owner, dict) or set(owner) != {"key", "source_identity", "stage"}
            or owner["key"] != key or owner["stage"] != stage.name
            or not isinstance(owner["source_identity"], str)
            or re.fullmatch(r"[0-9a-f]{64}", owner["source_identity"]) is None
            or (source_identity is not None and owner["source_identity"] != source_identity)):
        raise ValueError("Interrupted HyperQwen preparation ownership does not match; manual review required")
    shutil.rmtree(stage)


def prepare(source, cache, source_identity, scripts, *, run=subprocess.run):
    source = source.resolve(strict=True)
    inputs = source_files(source)
    script_names = ("atomic_publish.py", "quant_lm_head.py", "quant_embed.py", "quant_mtp.py")
    implementation = {name: digest(scripts / name) for name in script_names}
    identity = {"source_identity": source_identity, "source": str(source),
                "source_files": inputs, "implementation": implementation}
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / key
    # Never wait behind a second load while consuming a GPU resource lease.
    lock_path = cache / (key + ".lock")
    with lock_path.open("a+b") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("This HyperQwen model is being prepared by another load; retry when it finishes") from error
        reclaim_stages(cache, key, source_identity)
        if target.exists():
            manifest = target / "prepared.json"
            if target.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 4 * 1024**2:
                raise ValueError("HyperQwen prepared cache is incomplete; remove this owned cache before retrying")
            saved = json.loads(manifest.read_bytes())
            if saved != {"identity": identity, "files": prepared_manifest(target, source, inputs)}:
                raise ValueError("HyperQwen prepared cache failed verification; remove this owned cache before retrying")
            if source_files(source) != inputs:
                raise ValueError("Source snapshot changed during HyperQwen cache verification")
            return target
        total = sum(row[2] for row in inputs.values())
        if shutil.disk_usage(cache).free < total * 3 + 1024**3:
            raise ValueError("HyperQwen preparation requires free disk space for three model copies plus 1 GiB")
        stage = Path(tempfile.mkdtemp(prefix=key + ".preparing-", dir=cache))
        try:
            (stage / ".preparation-owner.json").write_text(json.dumps({
                "key": key, "source_identity": source_identity, "stage": stage.name}), encoding="utf-8")
            for name in inputs:
                original = source / name
                if name.endswith(".safetensors"):
                    (stage / name).symlink_to(os.path.relpath(original, stage))
                else:
                    shutil.copyfile(original, stage / name)
            for name in script_names[1:]:
                print("AR HyperQwen preparation: " + name, flush=True)
                run([sys.executable, "-B", str(scripts / name), str(stage)],
                    check=True, timeout=600, pass_fds=(lock.fileno(),),
                    env=dict(os.environ, CUDA_VISIBLE_DEVICES=""))
            if source_files(source) != inputs:
                raise ValueError("Source snapshot changed during HyperQwen preparation")
            # Upstream backup files are private copies, never source inputs.
            for path in stage.iterdir():
                base = re.sub(r"\.bak(?:[-_][a-z]+)?$", "", path.name)
                if base in inputs and base != path.name and path.is_file() and not path.is_symlink():
                    path.unlink()
            files = prepared_manifest(stage, source, inputs)
            if not any(name.endswith(".safetensors") and "sha256" in row for name, row in files.items()):
                raise ValueError("HyperQwen preparation produced no derived weights")
            (stage / "prepared.json").write_text(json.dumps({"identity": identity, "files": files}, sort_keys=True), encoding="utf-8")
            os.replace(stage, target)
            return target
        finally:
            if stage.exists():
                if stage.parent.resolve() != cache.resolve() or stage.is_symlink():
                    raise ValueError("Refusing cleanup outside the owned preparation directory")
                shutil.rmtree(stage)


def main():
    if sys.argv[1:] == ["--version"] or "--help" in sys.argv[1:] or "--help=all" in sys.argv[1:]:
        os.execv(sys.executable, [sys.executable, "-I", "-B", "-m", "vllm.entrypoints.cli.main", *sys.argv[1:]])
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--prepared-cache", required=True)
    parser.add_argument("--source-identity", required=True)
    known, arguments = parser.parse_known_args()
    if len(arguments) < 2 or arguments[0] != "serve":
        raise ValueError("HyperQwen launch requires an exact source model")
    def interrupted(signum, frame):
        raise InterruptedError("HyperQwen preparation cancelled")
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    scripts = Path(__file__).resolve().parent / "hyperqwen" / "prepare"
    arguments[1] = str(prepare(Path(arguments[1]), Path(known.prepared_cache), known.source_identity, scripts))
    os.execv(sys.executable, [sys.executable, "-I", "-B", "-m", "vllm.entrypoints.cli.main", *arguments])


if __name__ == "__main__":
    main()
