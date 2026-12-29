"""Source-aligned HyperQwen dependencies and exact, offline vLLM patches."""
import hashlib
import json
from pathlib import PurePosixPath
import re
import shutil
import subprocess
import tarfile
import time

from packaging.requirements import Requirement

from .bounded_json import read_bounded_bytes
from .native_release_preparation import _check, _digest_file, unpack_release_source
from .product_source import resolve_product_source_root
from .tabby_release_preparation import local_input

RECIPE = 'hyperqwen-vllm-patches-v1'
KVARN = ('kvarn-0.31.0.patch', 'kvarn-v2-runner-0.31.0.patch',
    'kvarn-recycled-pages-0.31.0.patch', 'kvarn-fp16-dequant-0.31.0.patch')


def support_lock():
    from .component_packs import validate_component_pack_lock
    return validate_component_pack_lock(json.loads(read_bounded_bytes(
        resolve_product_source_root()/'config/product/component-packs/inference.hyperqwen-linux-x86_64.json',
        max_bytes=4*1024**2)))


def source_identity():
    base = support_lock()
    return {name:next(row['sha256'] for row in base['files'] if row['relative_path']==name)
        for name in (base['isolated_runtime']['support_archive'], 'bin/vllm')}


def prepare_support(review, directory, *, downloader, cancelled, deadline, progress):
    from .python_release_preparation import registry_requirements
    base = support_lock()
    compiler_row = next(row for row in base['files'] if row['relative_path']==base['isolated_runtime']['support_archive'])
    compiler = local_input(compiler_row)
    archive = directory/'hyperqwen-source.tar.gz'
    downloader(review['release']['source_url'], archive, maximum_bytes=128*1024**2,
        cancelled=cancelled, deadline=deadline, progress=progress)
    source = directory/'hyperqwen-source'
    unpack_release_source(archive, source, cancelled=cancelled, deadline=deadline)
    requirements = registry_requirements(read_bounded_bytes(source/'docker/requirements.txt', max_bytes=65536).decode())
    required = {}
    for line in requirements.splitlines():
        requirement = Requirement(line)
        pins = list(requirement.specifier)
        if len(pins)!=1 or pins[0].operator!='==':
            raise ValueError('HyperQwen dependencies must retain their source-declared exact pairing')
        required[requirement.name.replace('_','-').lower()] = pins[0].version
    if required.get('vllm')!='0.31.0':
        raise ValueError('This HyperQwen patch recipe needs its reviewed vLLM 0.31.0 ABI')
    patch_inputs(source)  # Refuse an unknown/unsafe series before wheel downloads.
    output = directory/'inputs/source-support.tar.gz'
    with tarfile.open(output, 'w:gz', compresslevel=1) as target:
        with tarfile.open(compiler, 'r:gz') as original:
            for member in original:
                _check(cancelled, deadline)
                if not member.name.startswith('support/') or member.isdir():
                    continue
                if not member.isfile() and not member.issym() and not member.islnk():
                    raise ValueError('HyperQwen compiler support contains a special file')
                # The source archive and exact existing support are validated
                # again by extract_owned_archive at the assembly boundary.
                if member.isfile():
                    with original.extractfile(member) as stream:
                        target.addfile(member, stream)
                else:
                    target.addfile(member)
        for path in sorted(source.rglob('*')):
            _check(cancelled, deadline)
            if path.is_file():
                target.add(path, arcname='hyperqwen/'+path.relative_to(source).as_posix(), recursive=False)
        with tarfile.open(compiler, 'r:gz') as original:
            member = original.getmember('hyperqwen-launcher.py')
            with original.extractfile(member) as stream:
                target.addfile(member, stream)
    launcher = local_input(next(row for row in base['files'] if row['relative_path']=='bin/vllm')).read_bytes()
    # The current core patch/KVarN stack works without these separately built
    # opt-in extensions. Do not auto-enable kernels that were never compiled.
    marker = b'exec '
    position = launcher.find(marker)
    if position<0:
        raise ValueError('HyperQwen launcher has no supported exec boundary')
    launcher = launcher[:position]+b'export PTH_FA=0 FA2_FP8KV=0\n'+launcher[position:]
    notice = read_bounded_bytes(source/'LICENSE', max_bytes=128*1024)
    licenses = {row['notice_sha256'] for row in base['licenses'] if row['id']=='gcc-and-system-library-notices'}
    for row in base['files']:
        if row['sha256'] in licenses:
            notice += b'\nPortable compiler support:\n'+read_bounded_bytes(local_input(row), max_bytes=128*1024)
    return {'support':output, 'requirements':requirements, 'required':required, 'launcher':launcher, 'notice':notice,
        'derivation':{'source_uri':review['release']['source_url'], 'source_sha256':_digest_file(archive),
            'support_inputs':source_identity(), 'post_install':RECIPE}}


_HUNK_HEADER_RE = re.compile(r'^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@')
_FORBIDDEN_PATCH_PREFIXES = (
    'Index:',
    '*** ',
    'rename from ',
    'rename to ',
    'copy from ',
    'copy to ',
    'GIT binary patch',
    'Binary files ',
)
_ALLOWED_GIT_MODES = frozenset({'100644', '100755'})


def _validate_patch_path(raw_name):
    name = raw_name.split('\t', 1)[0].split(' ', 1)[0]
    if not name or '"' in raw_name or "'" in name:
        raise ValueError('HyperQwen patch targets an unsupported package path')
    if name == '/dev/null':
        return
    parts = PurePosixPath(name).parts
    if (len(parts) < 2 or parts[0] not in {'a', 'b'} or '..' in parts or '\\' in name
            or not name.endswith('.py')):
        raise ValueError('HyperQwen patch targets an unsupported package path')


def patch_inputs(source):
    lines = read_bounded_bytes(source/'patches/series', max_bytes=65536).decode().splitlines()
    names = [line.partition('#')[0].strip() for line in lines if line.partition('#')[0].strip()]
    if not 1<=len(names)<=128 or len(set(names))!=len(names):
        raise ValueError('HyperQwen patch series is repeated or outside its bound')
    if any(re.fullmatch(r'[a-zA-Z0-9_.-]+\.patch', name) is None for name in names):
        raise ValueError('HyperQwen patch series contains a path')
    if set(names)!={p.name for p in (source/'patches').glob('*.patch')} or set(KVARN)!={p.name for p in (source/'kvarn').glob('*.patch')}:
        raise ValueError('HyperQwen patch files disagree with the reviewed series')
    paths = [source/'patches'/name for name in names]+[source/'kvarn'/name for name in KVARN]
    for path in paths:
        text = read_bounded_bytes(path, max_bytes=4*1024**2).decode()
        patch_lines = text.splitlines()
        headers = []
        old_rem = 0
        new_rem = 0
        idx = 0
        while idx < len(patch_lines):
            line = patch_lines[idx]
            if old_rem > 0 or new_rem > 0:
                if line.startswith(' ') or line == '':
                    old_rem = max(0, old_rem - 1)
                    new_rem = max(0, new_rem - 1)
                elif line.startswith('-'):
                    old_rem = max(0, old_rem - 1)
                elif line.startswith('+'):
                    new_rem = max(0, new_rem - 1)
                elif line.startswith('\\'):
                    pass
                else:
                    old_rem = 0
                    new_rem = 0
                    continue
                idx += 1
                continue

            hunk = _HUNK_HEADER_RE.match(line)
            if hunk:
                old_rem = int(hunk.group(2)) if hunk.group(2) is not None else 1
                new_rem = int(hunk.group(4)) if hunk.group(4) is not None else 1
                idx += 1
                continue

            if line.startswith(_FORBIDDEN_PATCH_PREFIXES):
                raise ValueError(f'HyperQwen patch contains forbidden directive: {line[:64]}')

            for mode_prefix in ('new file mode ', 'deleted file mode ', 'old mode ', 'new mode '):
                if line.startswith(mode_prefix):
                    mode = line[len(mode_prefix):].strip()
                    if mode not in _ALLOWED_GIT_MODES:
                        raise ValueError(f'HyperQwen patch contains unsupported file mode: {mode}')
                    break

            if line.startswith('diff --git '):
                rest = line[len('diff --git '):].strip()
                parts = rest.split(' ')
                if len(parts) != 2:
                    raise ValueError('HyperQwen patch contains unsupported diff --git header')
                _validate_patch_path(parts[0])
                _validate_patch_path(parts[1])
                idx += 1
                continue

            if line.startswith('--- '):
                if idx + 1 >= len(patch_lines) or not patch_lines[idx + 1].startswith('+++ '):
                    raise ValueError('HyperQwen patch has unpaired --- header')
                _validate_patch_path(line[4:])
                _validate_patch_path(patch_lines[idx + 1][4:])
                headers.append(line)
                headers.append(patch_lines[idx + 1])
                idx += 2
                continue

            if line.startswith('+++ '):
                raise ValueError('HyperQwen patch has unpaired +++ header')

            idx += 1

        if not headers:
            raise ValueError('HyperQwen patch has no supported unified file header')
    return paths


def apply_patches(root, *, timeout_seconds):
    """Run only the ordered zero-fuzz patch operation; no upstream install.sh."""
    source = root/'hyperqwen'
    package = root/'python/lib/python3.12/site-packages/vllm'
    if not package.is_dir() or package.is_symlink() or not package.resolve().is_relative_to(root.resolve()):
        raise ValueError('HyperQwen patches need the owned vLLM package')
    paths = patch_inputs(source)
    deadline = time.monotonic()+timeout_seconds
    additions = source/'kvarn/files/vllm'
    for path in sorted(additions.rglob('*')):
        if path.is_symlink():
            raise ValueError('KVarN source contains an unexpected link')
        if path.is_file():
            if path.suffix!='.py' or path.stat().st_size>4*1024**2:
                raise ValueError('KVarN source contains an unsupported module')
            target = package/path.relative_to(additions)
            if target.exists():
                raise ValueError('KVarN addition would replace an existing vLLM module')
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
    proof = []
    for path in paths:
        remaining = max(1, int(deadline-time.monotonic()))
        if time.monotonic()>=deadline:
            raise TimeoutError('HyperQwen patch preparation exceeded its deadline')
        # No fuzzy anchors, shell expansion, network, plugin activation or GPU.
        completed = subprocess.run(['/usr/bin/patch','-p1','--forward','--fuzz','0','--no-backup-if-mismatch',
            '--batch','--directory',str(package),'--input',str(path)], check=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=remaining)
        if len(completed.stdout)>1024**2:
            raise ValueError('HyperQwen patch output exceeded its bound')
        proof.append({'name':path.name, 'sha256':_digest_file(path),
            'log_sha256':hashlib.sha256(completed.stdout).hexdigest()})
    (root/'hyperqwen-installed-patches.json').write_text(json.dumps({'recipe':RECIPE,'patches':proof},sort_keys=True))
    return proof
