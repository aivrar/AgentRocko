"""Small, offline Qwen3.6 launcher over a verified installed Strata component.

Executed by that component's Python3.12 from an owned, hash-bound run copy.
No weights, dependencies, downloads, or installed runtime files are changed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import signal
import stat
import subprocess
import sys
import tempfile

OFFLINE_ENVIRONMENT = {
    'PYTHONPATH': '', 'PYTHONNOUSERSITE': '1', 'PYTHONDONTWRITEBYTECODE': '1',
    'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1', 'STRATA_KEEP_LEFTOVERS': '1',
}
MAX_PREPARED_BYTES = 64 * 1024**2
MAX_PREPARED_FILES = 64


def required_process_ram_bytes(model_bytes):
    """Conservative mapped-file plus resident-arena planning for this family.

    The measured Q4 load retained 21.5 GiB of file pages beside a 20 GiB
    anonymous arena. Windows cannot spend Linux's reclaimable-page estimate.
    Keep both copies and working headroom in the initial unqualified profile.
    """
    if type(model_bytes) is not int or model_bytes <= 0:
        raise ValueError('Qwen36 model size must be positive bytes')
    return 2 * model_bytes + 4 * 1024**3


def expert_budget_mib(vram_mib, total_mib, reserve_mib, context, parallel):
    """Keep dense tensors, CUDA buffers and sessions outside the expert cache.

    The measured 3090 single-file load used 4.40 GiB for dense tensors alone;
    a 3 GiB deduction overcommitted its reviewed GPU budget. Leave at least
    6 GiB, increasing with context, without consuming the user's free reserve.
    """
    session_mib = (45056*context*parallel + (75*1024**2)*parallel + 1024**2-1)//1024**2
    fixed_mib = max(6144, 5120+session_mib)
    experts = min(vram_mib, total_mib-reserve_mib)-fixed_mib
    if experts < 2048:
        raise ValueError('Qwen36 reservation leaves insufficient expert working memory')
    return experts


def pool_workers(cpu_budget, *, affinity=None, topology=Path('/sys/devices/system/cpu')):
    """Leave the native host thread in budget and avoid SMT oversubscription."""
    affinity = os.sched_getaffinity(0) if affinity is None else affinity
    try:
        cores = {(str((topology/f'cpu{cpu}/topology/physical_package_id').read_text()).strip(),
                  str((topology/f'cpu{cpu}/topology/core_id').read_text()).strip()) for cpu in affinity}
        physical = len(cores)
    except OSError:
        physical = 1
    return max(1, min(max(1, cpu_budget-1), max(1, physical-1)))


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while chunk := stream.read(1024**2):
            value.update(chunk)
    return value.hexdigest()


def support_snapshot():
    path = Path(__file__).resolve(strict=True)
    if path.stat().st_size > 128*1024:
        raise ValueError('Qwen36 launcher source exceeds its bound')
    data = path.read_bytes()
    return data, hashlib.sha256(data).hexdigest()


def publish_support(directory, payload, expected_sha256):
    """Actual-load step only. Publish immutable bytes, never execute a source path."""
    if (not isinstance(payload, bytes) or len(payload) > 128*1024
            or hashlib.sha256(payload).hexdigest() != expected_sha256
            or re.fullmatch('[0-9a-f]{64}', expected_sha256) is None):
        raise ValueError('Qwen36 launcher bytes differ from the reviewed identity')
    directory = Path(directory)
    for parent in (directory, *directory.parents):
        if parent.is_symlink():
            raise ValueError('Qwen36 run support directory traverses a link')
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = directory/(expected_sha256+'.py')
    if target.exists() or target.is_symlink():
        if (target.is_symlink() or not target.is_file() or digest(target) != expected_sha256
                or target.stat().st_mode & 0o222):
            raise ValueError('Qwen36 run support copy failed verification')
        return target
    descriptor, temporary_name = tempfile.mkstemp(prefix=expected_sha256+'.', suffix='.writing', dir=directory)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(0o444)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    if digest(target) != expected_sha256:
        raise ValueError('Qwen36 published launcher identity differs')
    return target


def prepared_manifest(directory):
    rows = []
    total = 0
    for path in sorted(Path(directory).rglob('*')):
        if path.is_symlink():
            raise ValueError('Qwen36 tokenizer output contains a link')
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError('Qwen36 tokenizer output is not a regular file')
        if path.name in {'.owner.json', 'prepared.json'}:
            continue
        total += path.stat().st_size
        if total > MAX_PREPARED_BYTES or len(rows) >= MAX_PREPARED_FILES:
            raise ValueError('Qwen36 tokenizer output exceeds its bound')
        rows.append({'path': path.relative_to(directory).as_posix(),
                     'bytes': path.stat().st_size, 'sha256': digest(path)})
    return rows


def prepare_tokenizer(native, cache, source, source_identity, helper_sha256, *, run=subprocess.run):
    import fcntl
    native, cache, source = Path(native).resolve(strict=True), Path(cache), Path(source)
    if (re.fullmatch('[0-9a-f]{64}', source_identity) is None
            or re.fullmatch('[0-9a-f]{64}', helper_sha256) is None):
        raise ValueError('Qwen36 preparation identity is invalid')
    info = native.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('Qwen36 model must resolve to a regular verified file')
    ownership = {'source_identity': source_identity, 'helper_sha256': helper_sha256,
                 'source_metadata': [str(native), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns],
                 'tokenizer_source_sha256': digest(source/'tools/strata_tokenizer.py')}
    key = hashlib.sha256(json.dumps(ownership, sort_keys=True).encode()).hexdigest()
    for parent in (cache, *cache.parents):
        if parent.is_symlink():
            raise ValueError('Qwen36 prepared cache traverses a link')
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    target, stage = cache/key, cache/(key+'.preparing')
    lock_descriptor = os.open(cache/(key+'.lock'), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock_descriptor, 'a+b') as lock:
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
            raise ValueError('Qwen36 tokenizer lock must be a regular file')
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        if target.exists() or target.is_symlink():
            marker = target/'prepared.json'
            if (target.is_symlink() or not marker.is_file() or marker.is_symlink()
                    or marker.stat().st_size > 128*1024):
                raise ValueError('Qwen36 prepared cache has no valid completion record')
            saved = json.loads(marker.read_bytes())
            if saved != {'identity': ownership, 'files': prepared_manifest(target)}:
                raise ValueError('Qwen36 prepared cache differs from its completion record')
            return target
        if stage.exists() or stage.is_symlink():
            marker = stage/'.owner.json'
            if (stage.is_symlink() or stage.resolve().parent != cache.resolve()
                    or marker.is_symlink() or not marker.is_file() or marker.stat().st_size > 4096
                    or json.loads(marker.read_bytes()) != {'key': key}):
                raise ValueError('Qwen36 interrupted stage is not owned by this preparation')
            shutil.rmtree(stage)
        if shutil.disk_usage(cache).free < MAX_PREPARED_BYTES + 1024**3:
            raise ValueError('Qwen36 tokenizer preparation needs its bounded space and disk reserve')
        cleanup_stage = False
        try:
            try:
                stage.mkdir(mode=0o700)
                cleanup_stage = True
            except InterruptedError:
                # The signal handler can run just after mkdir succeeds.
                cleanup_stage = True
                raise
            owner_tmp = stage/'.owner.json.tmp'
            owner_tmp.write_text(json.dumps({'key': key}))
            os.replace(owner_tmp, stage/'.owner.json')
            print('AR Strata Qwen36: preparing tokenizer only; weights stay in the model store', flush=True)
            run([sys.executable, '-I', '-B', str(source/'tools/strata_tokenizer.py'),
                 '--gguf', str(native), '--out', str(stage)], check=True, timeout=120,
                env={**os.environ, **OFFLINE_ENVIRONMENT}, pass_fds=(lock.fileno(),))
            if not (stage/'tokenizer/vocab.json').is_file():
                raise ValueError('Qwen36 preparation did not produce its tokenizer')
            after = native.stat()
            if ownership['source_metadata'] != [str(native), after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns]:
                raise ValueError('Qwen36 source changed during tokenizer preparation')
            (stage/'prepared.json').write_text(json.dumps({'identity': ownership,
                'files': prepared_manifest(stage)}, sort_keys=True))
            os.replace(stage, target)
            return target
        finally:
            if cleanup_stage and stage.exists():
                if stage.is_symlink() or stage.resolve().parent != cache.resolve():
                    raise ValueError('Qwen36 stage cleanup escaped its owned directory')
                shutil.rmtree(stage)


def _compiled_cuda_archs(root: Path | None) -> set[int]:
    if root is None:
        return set()
    archs: set[int] = set()
    build_json = root / 'native/BUILD.json'
    if build_json.is_file() and not build_json.is_symlink():
        try:
            meta = json.loads(build_json.read_text(encoding='utf-8'))
            for val in meta.get('archs', ()):
                if isinstance(val, int):
                    archs.add(val)
                elif isinstance(val, str) and val.isdigit():
                    archs.add(int(val))
        except (OSError, ValueError):
            pass
    ar_build = root / 'native/ar-native-build.json'
    if ar_build.is_file() and not ar_build.is_symlink():
        try:
            proof = json.loads(ar_build.read_text(encoding='utf-8'))
            raw = str((proof.get('review') or {}).get('cuda_architectures') or '')
            for part in raw.split(';'):
                part = part.strip()
                if part.isdigit():
                    archs.add(int(part))
        except (OSError, ValueError):
            pass
    return archs


def hardware(gpu, *, root: Path | None = None):
    if not gpu or ',' in gpu:
        raise ValueError("Strata requires one AR-selected physical NVIDIA GPU UUID")
    r = subprocess.run(['nvidia-smi', '-i', gpu, '--query-gpu=uuid,compute_cap,memory.total,driver_version',
                        '--format=csv,noheader,nounits'], check=True, capture_output=True, text=True, timeout=15)
    rows = [s.split(',') for s in r.stdout.splitlines() if s.strip()]
    if len(rows) != 1 or len(rows[0]) != 4:
        raise ValueError("Cannot verify the selected Strata GPU")
    uuid, cap, memory, driver = (v.strip() for v in rows[0])
    cap_match = re.fullmatch(r'(\d+)\.(\d+)', cap)
    if cap_match is None:
        raise ValueError("Cannot verify compute capability of the selected Strata GPU")
    major, minor = int(cap_match.group(1)), int(cap_match.group(2))
    arch_code = int(f"{major}{minor}")
    compiled_archs = _compiled_cuda_archs(None if root is None else Path(root))
    compatible_gpu = (arch_code in compiled_archs) or ((major, minor) >= (8, 0))
    if uuid != gpu or not compatible_gpu or int(driver.split('.')[0]) < 580:
        raise ValueError("This Strata package requires an NVIDIA sm80+ (or natively rebuilt) GPU and driver 580 or newer")
    if 'avx2' not in Path('/proc/cpuinfo').read_text():
        raise ValueError("This Strata package requires an AVX2-capable CPU")
    return int(float(memory))


def main():
    import fcntl
    parser = argparse.ArgumentParser()
    for name in ('runtime-root', 'native', 'source-identity', 'helper-sha256', 'prepared-cache', 'state', 'host', 'model-id'):
        parser.add_argument('--'+name, required=True)
    for name in ('port', 'context', 'parallel', 'threads', 'ram-budget-bytes', 'vram-budget-mib',
                 'gpu-reserve-mib', 'prefill', 'mtp', 'reasoning-budget'):
        parser.add_argument('--'+name, required=True, type=int)
    parser.add_argument('--reasoning-effort', required=True, choices=('none','low','medium','high'))
    args = parser.parse_args()
    if digest(Path(__file__)) != args.helper_sha256:
        raise ValueError('Qwen36 executed launcher differs from its bound copy')
    if (args.host != '127.0.0.1' or not 18500 <= args.port <= 18563
            or not 512 <= args.context <= 131072 or not 1 <= args.parallel <= 8
            or not 1 <= args.threads <= 4096 or not 0 <= args.mtp <= 4
            or not 0 <= args.reasoning_budget <= 32768
            or args.vram_budget_mib < 8192 or not 512 <= args.gpu_reserve_mib <= 131072
            or not 0 <= args.prefill <= 4096 or args.prefill % 128):
        raise ValueError('Qwen36 launch arguments are outside the reviewed contract')
    if args.ram_budget_bytes < required_process_ram_bytes(Path(args.native).stat().st_size):
        raise ValueError('Qwen36 reservation must cover mapped weights, the resident arena and working headroom')
    root = Path(args.runtime_root).resolve(strict=True)/'runtime/strata'
    source = root/'source'
    launcher_path = root/'launcher.py'
    if not launcher_path.is_file() or launcher_path.is_symlink():
        raise ValueError('Qwen36 requires a verified installed Strata runtime launcher')
    total = hardware(os.environ.get('CUDA_VISIBLE_DEVICES',''), root=root)
    if args.vram_budget_mib > total or total - args.gpu_reserve_mib < 8192:
        raise ValueError('Qwen36 GPU reservation cannot fit on the selected device')
    expert_mib = expert_budget_mib(args.vram_budget_mib, total, args.gpu_reserve_mib,
                                   args.context, args.parallel)
    os.environ.update(OFFLINE_ENVIRONMENT)
    def interrupted(_signal, _frame):
        raise InterruptedError('Qwen36 preparation cancelled')
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    prepared = prepare_tokenizer(args.native, args.prepared_cache, source, args.source_identity, args.helper_sha256)
    state = Path(args.state)
    state.mkdir(parents=True, exist_ok=True)
    if state.is_symlink():
        raise ValueError('Qwen36 state must not be a link')
    if not stat.S_ISREG(os.fstat(2).st_mode) or not fcntl.fcntl(2,fcntl.F_GETFL)&os.O_APPEND:
        raise ValueError('Qwen36 diagnostics require the AR-owned append log')
    arguments = ['--native', args.native, '--max-context', str(args.context), '--prefill',
                 str(args.prefill) if args.prefill else 'auto', '--mtp', str(args.mtp),
                 '--expert-vram', format(expert_mib/1024,'.6f'), '--pool-workers', str(pool_workers(args.threads)),
                 '--batch', str(args.parallel)]
    config = {'exe': str(root/'native/strata'), 'args': arguments, 'cwd': str(source),
              'arch': 'qwen35moe', 'tokenizer': str(prepared/'tokenizer'), 'parallel': args.parallel,
              'model_name': args.model_id, 'log': '/proc/self/fd/2', 'host': '127.0.0.1',
              'open_browser': False, 'reasoning_effort': args.reasoning_effort,
              'reasoning_budget_tokens': args.reasoning_budget, 'engine_silence_s': 90, 'engine_ready_s': 600}
    temporary, destination = state/'strata-qwen36-config.writing', state/'strata-qwen36-config.json'
    temporary.write_text(json.dumps(config))
    os.replace(temporary, destination)
    os.environ.update(LD_LIBRARY_PATH=str(root/'native/lib'), STRATA_RESIDENT_PIN='0',
                      STRATA_ENGINE_READY_S='600', VLLM_PLUGINS='')
    sys.path.insert(0, str(source))
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    sys.argv = [str(source/'serve/server.py'), '--engine', 'strata', '--config', str(destination),
                '--host', '127.0.0.1', '--port', str(args.port), '--offline']
    print('AR Strata Qwen36: starting the single-file model under admitted RAM/GPU limits', flush=True)
    runpy.run_path(str(source/'serve/server.py'), run_name='__main__')


if __name__ == '__main__':
    main()
