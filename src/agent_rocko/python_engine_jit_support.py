"""Reuse the qualified portable JIT support for managed vLLM and SGLang."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import posixpath
import tarfile

from .bounded_json import read_bounded_bytes
from .native_release_preparation import _check
from .product_source import resolve_product_source_root
from .tabby_release_preparation import local_input

COMPONENTS = frozenset({'inference.vllm', 'inference.vllm-isolated', 'inference.sglang'})
COMPILER_PACKAGES = ('nvidia-cuda-nvcc', 'nvidia-cuda-crt', 'nvidia-cuda-cccl', 'nvidia-nvvm')
CUDA_TILE_URL = 'https://pypi.nvidia.com/cuda-tile/cuda_tile-1.6.0rc5-cp312-cp312-manylinux2014_x86_64.whl'
CUDA_TILE_SHA256 = 'b74c20348210d2182cd998a0ecb60c518989a79b28592d72eb8294b38ddb93d7'
CUDA_TILE_BYTES = 353300


def support_lock(component):
    from .component_packs import validate_component_pack_lock
    if component not in COMPONENTS:
        raise ValueError('Portable JIT support requires a known Python inference engine')
    name = 'inference.sglang' if component == 'inference.sglang' else 'inference.vllm-isolated'
    path = resolve_product_source_root()/f'config/product/component-packs/{name}-linux-x86_64.json'
    lock = validate_component_pack_lock(json.loads(read_bounded_bytes(path, max_bytes=4*1024**2)))
    engine = 'sglang' if component == 'inference.sglang' else 'vllm'
    if lock['entry_id'] != name or lock['isolated_runtime']['engine'] != engine or lock['python']['version'] != '3.12.14':
        raise ValueError('Portable JIT support differs from its qualified engine and Python ABI')
    packages = lock['isolated_runtime']['packages']
    if any(not packages.get(name, '').startswith('13.0.') for name in COMPILER_PACKAGES):
        raise ValueError('Portable JIT support requires its matched CUDA 13.0 compiler packages')
    return lock


def source_identity(component):
    base = support_lock(component)
    paths = (base['isolated_runtime']['support_archive'], 'bin/'+base['isolated_runtime']['engine'])
    return {name:next(row['sha256'] for row in base['files'] if row['relative_path'] == name) for name in paths} | {
        'normalizer_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'compiler_packages':{name:base['isolated_runtime']['packages'][name] for name in COMPILER_PACKAGES},
        'cuda_tile_sha256':CUDA_TILE_SHA256 if component == 'inference.sglang' else None}


def prepare_support(component, directory, *, cancelled, deadline):
    base = support_lock(component)
    spec = base['isolated_runtime']
    row = next(row for row in base['files'] if row['relative_path'] == spec['support_archive'])
    compiler = local_input(row)
    launcher = read_bounded_bytes(local_input(next(row for row in base['files'] if row['relative_path'] == 'bin/'+spec['engine'])), max_bytes=8192)
    module = 'sglang.launch_server' if spec['engine'] == 'sglang' else 'vllm.entrypoints.cli.main'
    target=('exec "$runtime/python/bin/python3.12" -I -B -m '+module+' "$@"\n').encode()
    old=b'exec "$runtime/python/bin/sglang" "$@"\n' if spec['engine']=='sglang' else target
    if launcher.endswith(target):
        pass
    elif launcher.endswith(old):
        launcher=launcher[:-len(old)]+target
    else:
        raise ValueError('Portable JIT launcher differs from its known entry point')
    output = directory/'inputs/source-support.tar.gz'
    total = count = 0
    names = set()
    with tarfile.open(compiler, 'r:gz') as original, tarfile.open(output, 'w:gz', compresslevel=1) as target:
        for member in original:
            _check(cancelled, deadline)
            if not member.name.startswith('support/') or member.isdir():
                continue
            total += member.size; count += 1
            if total > 1024**3 or count > 8192 or member.name in names or '..' in PurePosixPath(member.name).parts or '\\' in member.name:
                raise ValueError('Portable JIT support exceeds its owned archive bounds')
            names.add(member.name)
            if member.issym() or member.islnk():
                link = member.linkname if member.islnk() else posixpath.join(posixpath.dirname(member.name), member.linkname)
                if member.linkname.startswith('/') or '\\' in member.linkname or posixpath.normpath(link).split('/')[0] not in {'support', 'python'}:
                    raise ValueError('Portable JIT support link escapes its owned runtime')
                target.addfile(member)
            elif member.isfile():
                with original.extractfile(member) as stream:
                    target.addfile(member, stream)
            else:
                raise ValueError('Portable JIT support contains a special file')
    if not {'support/bin/ar-g++', 'support/cuda/bin'} <= names:
        raise ValueError('Portable JIT support is missing its compiler entry points')
    required = {name:spec['packages'][name] for name in COMPILER_PACKAGES}
    requirements = ''.join(name+'=='+version+'\n' for name,version in required.items())
    direct = frozenset()
    if component == 'inference.sglang':
        # The closed wheel reader checks the code-owned hash and byte count;
        # keep uv's archive URL identical to the bare allowlisted URL.
        requirements += 'cuda-tile @ '+CUDA_TILE_URL+'\n'
        required['cuda-tile'] = '1.6.0rc5'
        direct = frozenset({CUDA_TILE_URL})
    license_sha = next(row['notice_sha256'] for row in base['licenses'] if row['id'] == 'gcc-and-system-library-notices')
    notices = read_bounded_bytes(local_input(next(row for row in base['files'] if row['sha256'] == license_sha and row['role'] == 'license')), max_bytes=128*1024)
    return {'support':output, 'launcher':launcher, 'requirements':requirements, 'required':required, 'direct':direct,
        'notice':notices, 'derivation':source_identity(component)}
