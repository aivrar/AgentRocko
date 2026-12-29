"""AR-owned Strata preparation and loopback serving; never downloads or builds."""
from __future__ import annotations

import argparse
try:
    import fcntl
except ImportError:  # pragma: no cover - Windows unit-test import guard
    fcntl = None  # type: ignore[assignment]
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

VERSION = "0.1.44.1.ar2"
MAX_PREPARED_BYTES = 32 * 1024**3
MAX_PREPARED_FILES = 256
ENGINE_READY_SECONDS = 1500


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        while chunk := stream.read(8 * 1024**2):
            value.update(chunk)
    return value.hexdigest()


def identity(path):
    metadata = path.stat()
    if not stat.S_ISREG(metadata.st_mode):
        raise ValueError("Strata input must be a regular verified model file")
    return [str(path), metadata.st_dev, metadata.st_ino, metadata.st_size,
            metadata.st_mtime_ns, metadata.st_ctime_ns]


def manifest(root, inputs):
    rows = {}; total = 0
    for directory, dirs, files in os.walk(root, followlinks=False):
        for name in dirs:
            if (Path(directory)/name).is_symlink():
                raise ValueError("Strata prepared directories must not be links")
        for name in files:
            path = Path(directory)/name; relative = path.relative_to(root).as_posix()
            if relative in {'prepared.json', '.owner.json'}:
                continue
            if len(rows) >= MAX_PREPARED_FILES:
                raise ValueError("Strata prepared cache has too many files")
            if path.is_symlink():
                key = relative.removeprefix('inputs/')
                if relative != 'inputs/'+key or key not in inputs or path.resolve(strict=True) != Path(inputs[key][0]):
                    raise ValueError("Strata prepared source link differs")
                rows[relative] = {'input': key}
                continue
            metadata = path.lstat()
            if not stat.S_ISREG(metadata.st_mode):
                raise ValueError("Strata prepared cache contains a special file")
            total += metadata.st_size
            if total > MAX_PREPARED_BYTES:
                raise ValueError("Strata prepared cache exceeds its disk bound")
            rows[relative] = {'bytes': metadata.st_size, 'sha256': digest(path)}
    return rows


def prepare(native, companion, draft, native_name, cache, source_identity, draft_identity,
            source, *, run=subprocess.run):
    if re.fullmatch(r'[0-9a-f]{64}', source_identity) is None:
        raise ValueError("Strata source identity is invalid")
    if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]*-00001-of-00002\.gguf', native_name) is None:
        raise ValueError("Strata first shard filename is invalid")
    second_name = native_name.replace('-00001-of-00002.gguf', '-00002-of-00002.gguf')
    sources = {native_name: native.resolve(strict=True), second_name: companion.resolve(strict=True)}
    if draft is not None:
        if re.fullmatch(r'[0-9a-f]{64}', draft_identity or '') is None:
            raise ValueError("Strata draft identity is invalid")
        sources['draft.gguf'] = draft.resolve(strict=True)
    if len(set(sources.values())) != len(sources):
        raise ValueError("Strata source files must not alias")
    inputs = {key: identity(path) for key,path in sources.items()}
    implementation = {str(p.relative_to(source)): digest(p) for p in
        (source/'tools/iq_pack.py', source/'tools/mtp_rt.py', source/'data/draft_vocab.bin')}
    release_path = source.parent/'release.json'
    version = json.loads(release_path.read_bytes())['component_version'] if release_path.is_file() else VERSION
    ownership = {'version': version, 'target': source_identity, 'draft': draft_identity,
                 'inputs': inputs, 'implementation': implementation}
    key = hashlib.sha256(json.dumps(ownership,sort_keys=True).encode()).hexdigest()
    cache.mkdir(parents=True,exist_ok=True)
    if cache.is_symlink():
        raise ValueError("Strata prepared cache root must not be a link")
    target = cache/key; stage = cache/(key+'.preparing')
    with (cache/(key+'.lock')).open('a+b') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("This Strata model is already being prepared; retry when that load finishes") from error
        if target.exists():
            marker = target/'prepared.json'
            if target.is_symlink() or marker.is_symlink() or not marker.is_file() or marker.stat().st_size > 1024**2:
                raise ValueError("Strata prepared cache has no valid completion record")
            saved = json.loads(marker.read_bytes())
            if saved != {'identity': ownership, 'files': manifest(target,inputs)}:
                raise ValueError("Strata prepared cache failed verification; release its owned cache before retrying")
            if {key:identity(path) for key,path in sources.items()} != inputs:
                raise ValueError("Strata source changed during cache verification")
            print('AR Strata: verified prepared model reused',flush=True)
            return target
        if stage.exists() or stage.is_symlink():
            marker = stage/'.owner.json'
            if (stage.is_symlink() or stage.parent.resolve()!=cache.resolve()
                    or marker.is_symlink() or not marker.is_file() or marker.stat().st_size>4096
                    or json.loads(marker.read_bytes()) != {'key':key,'source_identity':source_identity}):
                raise ValueError("Interrupted Strata preparation has no matching ownership record")
            # The child inherits this key's lock, so it cannot still be writing.
            shutil.rmtree(stage)
        # Publication is a rename on this filesystem, not a second copy.
        if shutil.disk_usage(cache).free < MAX_PREPARED_BYTES + 1024**3:
            raise ValueError("Strata preparation needs 7 GiB free for its bounded staging files and disk reserve")
        stage.mkdir(mode=0o700)
        (stage/'.owner.json').write_text(json.dumps({'key':key,'source_identity':source_identity}))
        try:
            (stage/'inputs').mkdir()
            for name,path in sources.items():
                (stage/'inputs'/name).symlink_to(os.path.relpath(path,stage/'inputs'))
            env=dict(os.environ,CUDA_VISIBLE_DEVICES='',STRATA_GGUF_PY=str(source/'third_party/llama.cpp/gguf-py'))
            pack_source = stage/'inputs'/native_name
            split_tool = source/'tools/qwen4_split_gguf.py'
            iq_pack_extra = []
            if 'qwen4' in native_name.lower() and split_tool.is_file():
                print('AR Strata: splitting merged Qwen4 GGUF trunk view',flush=True)
                (stage/'trunk').mkdir()
                trunk_path = stage/'trunk/model-trunk40.gguf'
                run([sys.executable,'-B',str(split_tool),'--gguf',str(pack_source),
                     '--out',str(trunk_path)],check=True,timeout=900,pass_fds=(lock.fileno(),),env=env)
                pack_source = trunk_path
                iq_pack_extra = ['--compat-bf16']
            print('AR Strata: preparing native model pack (sources stay unchanged)',flush=True)
            run([sys.executable,'-B',str(source/'tools/iq_pack.py'),'--gguf',str(pack_source),
                 '--out',str(stage/'pack'),*iq_pack_extra],check=True,timeout=600,pass_fds=(lock.fileno(),),env=env)
            if draft is not None:
                print('AR Strata: preparing MTP draft',flush=True)
                run([sys.executable,'-B',str(source/'tools/mtp_rt.py'),'--gguf',str(stage/'inputs/draft.gguf'),
                     '--out',str(stage/'mtp')],check=True,timeout=120,pass_fds=(lock.fileno(),),env=env)
                shutil.copyfile(source/'data/draft_vocab.bin',stage/'mtp/draft_vocab.bin')
            required=['pack/dense.bin','pack/index.txt','pack/native_experts.txt','pack/tokenizer/vocab.json']
            if draft is not None:required+=['mtp/dense.bin','mtp/experts.bin','mtp/draft_vocab.bin']
            if any(not (stage/name).is_file() for name in required):
                raise ValueError("Strata preparation did not produce the complete runtime layout")
            if {key:identity(path) for key,path in sources.items()} != inputs:
                raise ValueError("Strata source changed during preparation")
            files=manifest(stage,inputs)
            encoded=json.dumps({'identity':ownership,'files':files},sort_keys=True).encode()
            with (stage/'prepared.json').open('xb') as stream:
                stream.write(encoded);stream.flush();os.fsync(stream.fileno())
            os.replace(stage,target)
            print('AR Strata: model preparation complete',flush=True)
            return target
        finally:
            if stage.exists():
                if stage.is_symlink() or stage.parent.resolve()!=cache.resolve():
                    raise ValueError("Refusing Strata cleanup outside its owned stage")
                # Remove children before .owner.json so a hard kill mid-cleanup keeps ownership verifiable.
                for child in list(stage.iterdir()):
                    if child.name == '.owner.json':
                        continue
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child)
                    else:
                        child.unlink(missing_ok=True)
                (stage/'.owner.json').unlink(missing_ok=True)
                shutil.rmtree(stage, ignore_errors=True)


def _has_q4_lite_runtime(root):
    if (root / 'native/strata-q4-lite').is_file():
        return True
    manifest_path = root / 'native/engine-component.json'
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            if manifest.get('id') == 'strata-q4-lite' or manifest.get('shape') == 'q4_lite':
                return True
        except (OSError, ValueError):
            pass
    return False


def _use_q4_lite(args, prepared, root):
    shape = getattr(args, 'engine_shape', 'auto')
    if shape == 'engine':
        return False
    has_q4 = _has_q4_lite_runtime(root)
    if shape == 'q4_lite':
        if not has_q4:
            raise ValueError("Strata q4_lite shape engine is not installed in this runtime")
        return True
    if not has_q4:
        return False
    if 'qwen4' in args.native_name.lower() or (prepared / 'trunk/model-trunk40.gguf').is_file():
        return True
    index_path = prepared / 'pack/index.txt'
    if index_path.is_file():
        try:
            if 'qwen4' in index_path.read_text(encoding='utf-8', errors='ignore')[:4096].lower():
                return True
        except OSError:
            pass
    return False


def _ensure_neutral_expert_profile(pack_dir, *, n_layer=40, n_expert=256):
    """Write a neutral STRP expert profile for non-48x512 shapes (e.g. Qwen4 40x256)."""
    import struct
    out = Path(pack_dir) / f'expert-profile-{n_layer}x{n_expert}.bin'
    if not out.is_file():
        out.parent.mkdir(parents=True, exist_ok=True)
        ranked = [(layer, e) for e in range(n_expert) for layer in range(n_layer)]
        table = [[-1] * n_expert for _ in range(n_layer)]
        for slot, (layer, e) in enumerate(ranked):
            table[layer][e] = slot
        with out.open('wb') as handle:
            handle.write(b'STRP' + struct.pack('<5I', 1, n_layer, n_expert, len(ranked), len(ranked)))
            for layer, e in ranked:
                handle.write(struct.pack('<HH', layer, e))
            for layer in range(n_layer):
                handle.write(struct.pack('<%di' % n_expert, *table[layer]))
    return out


def _find_ple_gguf(primary_gguf):
    """Locate the GGUF shard whose header carries per_layer_token_embd.weight."""
    primary = Path(primary_gguf)
    candidates = []
    if primary.parent.is_dir():
        for sibling in sorted(primary.parent.glob('*.gguf')):
            candidates.append(sibling)
    for candidate in candidates:
        try:
            with candidate.open('rb') as handle:
                if b'per_layer_token_embd.weight' in handle.read(16 * 1024 * 1024):
                    return candidate
        except OSError:
            continue
    shard2 = primary.parent / primary.name.replace('-00001-of-00002.gguf', '-00002-of-00002.gguf')
    return shard2 if shard2.is_file() else primary


def engine_arguments(args, prepared, source, *, total_vram_mib, q4_lite=False, state: Path | None = None):
    # Strata sizes its expert cache from the whole visible GPU. Leave at least
    # the unreserved portion, rather than silently consuming other allocations.
    reserve=max(args.gpu_reserve_mib,total_vram_mib-args.vram_budget_mib)
    if args.vram_budget_mib < 6144 or total_vram_mib <= reserve+2048 or args.ram_budget_mib < 8192:
        raise ValueError("Strata has insufficient admitted working GPU/RAM memory")
    resident_gib=max(1,(args.ram_budget_mib-6144)//1024)
    native=prepared/'inputs'/args.native_name
    trunk_native=prepared/'trunk/model-trunk40.gguf'
    is_qwen4_trunk=trunk_native.is_file()
    active_native=trunk_native if is_qwen4_trunk else native
    ple_gguf=_find_ple_gguf(native)
    if q4_lite or is_qwen4_trunk:
        ranks_profile = source/'data/qwen4_strp_ranks.bin'
        candidate_profile = source/'data/expert-profile-40x256.bin'
        if ranks_profile.is_file():
            expert_profile = ranks_profile
        elif candidate_profile.is_file():
            expert_profile = candidate_profile
        elif state is None:
            expert_profile = _ensure_neutral_expert_profile(prepared/'pack', n_layer=40, n_expert=256)
        else:
            expert_profile = state/candidate_profile.name
            if not expert_profile.is_file():
                state.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(dir=state) as profile_stage:
                    generated_profile = _ensure_neutral_expert_profile(profile_stage, n_layer=40, n_expert=256)
                    os.replace(generated_profile, expert_profile)
    else:
        expert_profile = source/'data/expert-profile.bin'
    values=['--pack',str(prepared/'pack'),'--native',str(active_native)]
    is_qwen4 = q4_lite or is_qwen4_trunk
    if is_qwen4:
        values+=['--native-dense-gguf',str(active_native)]
    spec_tokens=max(2,int(args.speculation)) if is_qwen4 else int(args.speculation)
    prefill_value=str(args.prefill) if args.prefill else ('4096' if is_qwen4 else 'auto')
    values+=[
        '--ple-gguf',str(ple_gguf),
        '--ple-io',getattr(args,'ple_io','mmap' if is_qwen4 else 'direct'),'--resident-experts','--resident-budget-gib',str(resident_gib),
        '--expert-cache','auto','--vram-reserve-mib',str(reserve),'--prefill',prefill_value,
        '--spec',str(spec_tokens),'--kv','int8','--max-context',str(args.context),'--prompt-cache','1',
        '--conversation-cache-mib','512','--pool-workers',str(max(0,args.threads-1))]
    if expert_profile is not None:
        values+=['--expert-profile',str(expert_profile)]
    if is_qwen4 and args.context > 32768 and getattr(args, 'parallel', 1) == 1:
        values+=['--kv-resident',str(min(32768,args.context))]
    if args.draft:values+=['--mtp',str(prepared/'mtp'),'--spec-min-p','0.5']
    return values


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
    r=subprocess.run(['nvidia-smi','-i',gpu,'--query-gpu=uuid,compute_cap,memory.total,driver_version',
                      '--format=csv,noheader,nounits'],check=True,capture_output=True,text=True,timeout=15)
    rows=[s.split(',') for s in r.stdout.splitlines() if s.strip()]
    if len(rows)!=1 or len(rows[0])!=4:
        raise ValueError("Cannot verify the selected Strata GPU")
    uuid,cap,memory,driver=(v.strip() for v in rows[0])
    cap_match = re.fullmatch(r'(\d+)\.(\d+)', cap)
    if cap_match is None:
        raise ValueError("Cannot verify compute capability of the selected Strata GPU")
    major, minor = int(cap_match.group(1)), int(cap_match.group(2))
    arch_code = int(f"{major}{minor}")
    resolved_root = Path(__file__).resolve().parent if root is None else Path(root)
    compiled_archs = _compiled_cuda_archs(resolved_root)
    compatible_gpu = (arch_code in compiled_archs) or ((major, minor) >= (8, 0))
    if uuid!=gpu or not compatible_gpu or int(driver.split('.')[0])<580:
        raise ValueError("This Strata package requires an NVIDIA sm80+ (or natively rebuilt) GPU and driver 580 or newer")
    if 'avx2' not in Path('/proc/cpuinfo').read_text():
        raise ValueError("This Strata package requires an AVX2-capable CPU")
    return int(float(memory))


def main():
    if sys.argv[1:]==['--version']:
        release_file=Path(__file__).resolve().parent/'release.json'
        if release_file.is_symlink() or not release_file.is_file() or release_file.stat().st_size>4096:
            raise ValueError('Strata adapter has no verified release metadata')
        release=json.loads(release_file.read_bytes())
        fields={'schema_version','release_version','component_version'}
        if (not isinstance(release,dict) or set(release) not in (fields,fields|{'control_version'})
                or release['schema_version']!=1 or any(not isinstance(release[k],str) or not 1<=len(release[k])<=256
                    for k in set(release)-{'schema_version'})):
            raise ValueError('Strata adapter release metadata differs')
        control=', control '+release['control_version'] if 'control_version' in release else ''
        print('AR Strata '+release['release_version']+' (engine '+release['component_version']+control+')');return
    parser=argparse.ArgumentParser()
    for name in ('native','companion','native-name','source-identity','prepared-cache','state','host','model-id'):
        parser.add_argument('--'+name,required=True)
    for name in ('port','context','ram-budget-mib','vram-budget-mib','threads','gpu-reserve-mib','prefill','speculation','reasoning-budget'):
        parser.add_argument('--'+name,required=True,type=int)
    parser.add_argument('--reasoning-effort',choices=('none','low','medium','high'),required=True)
    parser.add_argument('--ple-io',choices=('direct','mmap','ram'),default='direct')
    parser.add_argument('--engine-shape',choices=('auto','engine','q4_lite'),default='auto')
    parser.add_argument('--parallel',type=int,default=1)
    parser.add_argument('--draft');parser.add_argument('--draft-identity')
    args=parser.parse_args()
    if (args.host!='127.0.0.1' or not 18500<=args.port<=18563 or not 512<=args.context<=262144
            or not 1<=args.threads<=4096 or bool(args.draft)!=bool(args.speculation)
            or not 0<=args.speculation<=4 or not 0<=args.reasoning_budget<=32768
            or not 1<=args.parallel<=8
            or not 512<=args.gpu_reserve_mib<=131072
            or not 0<=args.prefill<=8192 or args.prefill%128
            or args.ram_budget_mib<8192 or args.vram_budget_mib<6144):
        raise ValueError("Strata launch arguments are outside the reviewed contract")
    def interrupted(_signal,_frame):raise InterruptedError('Strata preparation cancelled')
    signal.signal(signal.SIGTERM,interrupted);signal.signal(signal.SIGINT,interrupted)
    root=Path(__file__).resolve().parent;source=root/'source'
    total=hardware(os.environ.get('CUDA_VISIBLE_DEVICES',''), root=root)
    prepared=prepare(Path(args.native),Path(args.companion),Path(args.draft) if args.draft else None,
        args.native_name,Path(args.prepared_cache),args.source_identity,args.draft_identity,source)
    q4_lite=_use_q4_lite(args,prepared,root)
    state=Path(args.state);state.mkdir(parents=True,exist_ok=True)
    if state.is_symlink():raise ValueError('Strata state must not be a symlink')
    arguments=engine_arguments(args,prepared,source,total_vram_mib=total,q4_lite=q4_lite,state=state)
    # Reopen our inherited AR log, not an independent unbounded native log.
    # The worker owns this append-only regular file and its existing rotation.
    # Upstream also reads its startup tail through this same proc descriptor.
    if not stat.S_ISREG(os.fstat(2).st_mode) or not fcntl.fcntl(2,fcntl.F_GETFL)&os.O_APPEND:
        raise ValueError('Strata native diagnostics require the AR-owned append log')
    native_log='/proc/self/fd/2'
    native_exe = 'native/strata-q4-lite' if (q4_lite and (root/'native/strata-q4-lite').is_file()) else 'native/strata'
    config={'exe':str(root/native_exe),'args':arguments,'cwd':str(source),
        'tokenizer':str(prepared/'pack/tokenizer'),'parallel':args.parallel,'model_name':args.model_id,
        'log':native_log,'host':'127.0.0.1','open_browser':False,'reasoning_effort':args.reasoning_effort,
        'reasoning_budget_tokens':args.reasoning_budget,'engine_silence_s':300,'engine_ready_s':ENGINE_READY_SECONDS}
    if q4_lite and native_exe.endswith('strata-q4-lite'):
        config['arch']='qwen4exp_q4_lite'
    temporary=state/'strata-config.writing';destination=state/'strata-config.json'
    temporary.write_text(json.dumps(config),encoding='utf-8');os.replace(temporary,destination)
    os.environ.update(LD_LIBRARY_PATH=str(root/'native/lib'),STRATA_ROUTE_TAIL_SKIP='0',
        STRATA_UNBUFFERED_LOAD='0' if args.ple_io in ('mmap','ram') else '1',
        STRATA_EVICT_VRAM_PAGE_CACHE='1',
        STRATA_RESIDENT_PIN='0',STRATA_DROP_CACHE_ON_EXIT='1',STRATA_ENGINE_READY_S=str(ENGINE_READY_SECONDS),VLLM_PLUGINS='')
    sys.path.insert(0,str(source))
    # AR owns cancellation and the whole process group once preparation ends.
    signal.signal(signal.SIGTERM,signal.SIG_DFL);signal.signal(signal.SIGINT,signal.default_int_handler)
    sys.argv=[str(source/'serve/server.py'),'--engine','strata','--config',str(destination),
              '--host','127.0.0.1','--port',str(args.port)]
    print('AR Strata: starting verified model on the admitted GPU',flush=True)
    runpy.run_path(str(source/'serve/server.py'),run_name='__main__')


if __name__=='__main__':main()
