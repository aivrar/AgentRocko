"""Small, owned build staging; no apt, global pip or application mutation."""
import hashlib
import os
from pathlib import Path,PurePosixPath
import shutil
import shlex
import sysconfig
import zipfile

from .native_release_preparation import _check
from .tabby_release_preparation import support_lock,local_input

CMAKE={'url':'https://files.pythonhosted.org/packages/f4/2e/cefc60143950ca1a8dda26d4c8484e6fc406db16e7ca098ebae549de35f9/cmake-3.31.10-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl',
    'bytes':27808794,'sha256':'2f766bb46367e5e0559fa33184653754bce044583a06014dcaebf8e6dff8a1f1'}


PROFILER={'relative_path':'inputs/wheels/nvidia_cuda_profiler_api-13.0.85-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl',
    'source_uri':'https://files.pythonhosted.org/packages/98/f8/c59269f2f0f083d1401b65b9e4930f41d1da7aeeec94bd65a4c98c1c56f8/nvidia_cuda_profiler_api-13.0.85-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl',
    'size_bytes':20887,'sha256':'73d2671deac833db6686d6fbde4753fa3a3a497d87540fc246f081f375243f66'}

# Pinned CUDA 13 math wheels staged into temporary build toolkits on lean base images
# that intentionally omit nvidia/cu13 from the app's base Python environment.
CUDA_MATH_WHEELS=(
    {'relative_path':'inputs/wheels/nvidia_cublas-13.8.1.7-py3-none-manylinux_2_27_x86_64.whl',
     'source_uri':'https://files.pythonhosted.org/packages/eb/1b/adc70acf3fde509b1f0ca29d1c0e8d9b00aaecd871f8cf877257c8b68d9c/nvidia_cublas-13.8.1.7-py3-none-manylinux_2_27_x86_64.whl',
     'size_bytes':439315821,'sha256':'c11a27fd4379510e5b1f84b367a2514d1e52fe5cc13442117a0e0a1addee3cf2'},
    {'relative_path':'inputs/wheels/nvidia_cusolver-12.3.5.3-py3-none-manylinux_2_27_x86_64.whl',
     'source_uri':'https://files.pythonhosted.org/packages/a4/84/8dd51f4d5f702dad6fde8d49732d95b53a2744abbd2baa98399d4b792533/nvidia_cusolver-12.3.5.3-py3-none-manylinux_2_27_x86_64.whl',
     'size_bytes':246439201,'sha256':'01f13254cfe9f99cf8d141fa4d00fbe55b235fd1509854017d766fd84442f46a'},
    {'relative_path':'inputs/wheels/nvidia_cusparse-12.8.6.72-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl',
     'source_uri':'https://files.pythonhosted.org/packages/80/cb/409df72613bf1c6cd9b545a257ab5489ecfd98c88cdf7ee9d7fc434e94a1/nvidia_cusparse-12.8.6.72-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl',
     'size_bytes':170468146,'sha256':'a739f6ff51ea2a8a2990b267b9b4d3063a5d94890efb8ccf393bfcab9dd487aa'},
    {'relative_path':'inputs/wheels/nvidia_nvjitlink-13.4.92-py3-none-manylinux2010_x86_64.manylinux_2_12_x86_64.whl',
     'source_uri':'https://files.pythonhosted.org/packages/1d/6b/eef7a9e32872b8f41e145bf10cddc9af26e153c338852811fe9a9baddf9e/nvidia_nvjitlink-13.4.92-py3-none-manylinux2010_x86_64.manylinux_2_12_x86_64.whl',
     'size_bytes':42452378,'sha256':'e0391f24ed94ec879b84e3da4d4ec320c879aff681f2c7a638462f7199284323'},
    {'relative_path':'inputs/wheels/nvidia_cuda_nvrtc-13.4.92-py3-none-manylinux2010_x86_64.manylinux_2_12_x86_64.whl',
     'source_uri':'https://files.pythonhosted.org/packages/56/9c/1342ebb460ce2afd014ec5a002adc99108e3c53a6b70f399cf64dd1f267d/nvidia_cuda_nvrtc-13.4.92-py3-none-manylinux2010_x86_64.manylinux_2_12_x86_64.whl',
     'size_bytes':53301733,'sha256':'5ce8c97b00b232c4f50c8c4b5a3b68cafee08bdb82ea86f2052ff01d03194f4a'},
)


def _cached_pack_blob(sha256, expected_bytes):
    cache_root = Path(os.environ.get('AR_CACHE_ROOT') or '/var/cache/agent-rocko')
    candidate = cache_root / 'component-pack-artifacts' / 'sha256' / sha256
    if not candidate.is_file() or candidate.is_symlink():
        return None
    try:
        if candidate.stat().st_size != expected_bytes:
            return None
        with candidate.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() == sha256:
                return candidate
    except OSError:
        return None
    return None

def combine_notices(items):
    """Keep every attribution and distinct notice, without repeated license text."""
    groups={}
    for label,data in items:
        groups.setdefault(data,[]).append(label)
    return b''.join(('\n'+', '.join(dict.fromkeys(labels))+'\n').encode()+data+b'\n'
        for data,labels in groups.items())

def compiler_input():
    lock=support_lock()
    return next(row for row in lock['files'] if row['relative_path']==lock['isolated_runtime']['support_archive'])


def cuda_inputs():
    prefixes=('nvidia_cuda_nvcc-','nvidia_cuda_crt-','nvidia_cuda_cccl-','nvidia_nvvm-','nvidia_cuda_runtime-')
    rows=[row for row in support_lock()['files'] if row['relative_path'].startswith('inputs/wheels/')
        and Path(row['relative_path']).name.startswith(prefixes)]
    if len(rows)!=5:raise ValueError('The matched portable CUDA compiler closure is incomplete')
    return [*rows,dict(PROFILER)]


LINK_SUPPORT_POLICY = 'cuda-transitive-link-search-v3-lean-math-wheels'


def cuda_link_options(toolkit):
    # Runtime RPATH stays $ORIGIN. The executable's link step also needs to
    # resolve CUDA SONAMEs referenced indirectly by the ggml CUDA library.
    # -Xlinker preserves spaces/commas in the owned toolkit path.
    search = shlex.quote(str(Path(toolkit)/'lib'))
    return ['-DCMAKE_EXE_LINKER_FLAGS:STRING=-Xlinker -rpath-link -Xlinker '+search]


def identity():
    return hashlib.sha256((compiler_input()['sha256']+CMAKE['sha256']+
        ''.join(sorted(row['sha256'] for row in (*cuda_inputs(), *CUDA_MATH_WHEELS)))+LINK_SUPPORT_POLICY).encode()).hexdigest()


def preflight(*,cuda):
    toolkit=Path(sysconfig.get_paths()['purelib'])/'nvidia/cu13'
    if cuda and not list((toolkit/'lib').glob('libcublas.so.[0-9]*')):
        return None  # Lean base image: prepare() stages pinned CUDA_MATH_WHEELS into temporary build staging.
    return toolkit


def probe_arguments(tools,directory,architectures):
    """Compile a tiny CUDA/CCCL input before a long engine compilation."""
    source=directory/'ar-cuda-toolchain-check.cu'
    source.write_text('#include <cuda_runtime.h>\n#include <cuda_profiler_api.h>\n#include <cub/device/device_radix_sort.cuh>\n'
        '__global__ void ar_check(int* p) { *p=1; }\n')
    return [tools['cuda'],'-std=c++17','--compiler-bindir',tools['cxx'],
        '-I'+str(Path(tools['toolkit'])/'include/cccl'),'-arch=sm_'+architectures.split(';')[0],
        '-c',str(source),'-o',str(directory/'ar-cuda-toolchain-check.o')]


def prepare(directory,*,downloader,cancelled,deadline,progress,cuda=True):
    from .isolated_python_runtime import extract_owned_archive
    row=compiler_input()
    archive=local_input(row)  # Verify the shipped compiler before downloading.
    image_toolkit=preflight(cuda=cuda)
    directory.mkdir(mode=0o700)
    wheel=directory/'cmake.whl'
    downloader(CMAKE['url'],wheel,maximum_bytes=CMAKE['bytes'],expected_bytes=CMAKE['bytes'],
        expected_sha256=CMAKE['sha256'],deadline=deadline,cancelled=cancelled,progress=progress,
        allowed_hosts=frozenset({'files.pythonhosted.org'}))
    extract_owned_archive(archive,directory/'compiler',max_files=16384,max_bytes=1024**3)
    count=total=0;notice_items=[]
    with zipfile.ZipFile(wheel) as package:
        for member in package.infolist():
            _check(cancelled,deadline)
            if member.is_dir():continue
            if any(word in member.filename.rsplit('/',1)[-1].lower() for word in ('license','copying','copyright')) and 'CPack.GenericLicense' not in member.filename:
                if member.file_size>256*1024:raise ValueError('CMake notice exceeds its bound')
                notice_items.append(('CMake '+member.filename,package.read(member)))
            if not member.filename.startswith('cmake/data/'):continue
            relative=PurePosixPath(member.filename).relative_to('cmake/data')
            if relative.is_absolute() or '..' in relative.parts or '\\' in member.filename:
                raise ValueError('CMake wheel contains an unsafe path')
            count+=1;total+=member.file_size
            if count>8192 or total>256*1024**2:raise ValueError('CMake wheel exceeds its bounded build-tool expansion')
            target=directory/'cmake'/relative;target.parent.mkdir(parents=True,exist_ok=True)
            with package.open(member) as source,target.open('xb') as output:shutil.copyfileobj(source,output,length=1024**2)
            target.chmod(0o755 if relative.parts[0]=='bin' else 0o644)
    compiler=directory/'compiler/support/gcc13/usr/bin/x86_64-linux-gnu-g++-13'
    if not compiler.is_file():raise ValueError('The exact portable C++ compiler is missing')
    toolkit=directory/'cuda';download_bytes=CMAKE['bytes'];staged_math_libs=False
    if cuda:
        toolkit.mkdir()
        wheels = list(cuda_inputs())
        if image_toolkit is None:
            wheels.extend(dict(row) for row in CUDA_MATH_WHEELS)
            staged_math_libs = True
        for row in wheels:
            cached = _cached_pack_blob(row['sha256'], row['size_bytes'])
            if cached is not None:
                path = cached
            else:
                path=directory/Path(row['relative_path']).name
                downloader(row['source_uri'],path,maximum_bytes=row['size_bytes'],expected_bytes=row['size_bytes'],
                    expected_sha256=row['sha256'],deadline=deadline,cancelled=cancelled,progress=progress,
                    allowed_hosts=frozenset({'files.pythonhosted.org'}))
                download_bytes+=row['size_bytes']
            with zipfile.ZipFile(path) as package:
                total=count=0
                for member in package.infolist():
                    _check(cancelled,deadline)
                    if member.is_dir():continue
                    if any(word in member.filename.rsplit('/',1)[-1].lower() for word in ('license','copying','copyright')) and member.file_size<=256*1024:
                        notice_items.append((row['relative_path'],package.read(member)))
                    if not member.filename.startswith('nvidia/cu13/'):continue
                    relative=PurePosixPath(member.filename).relative_to('nvidia/cu13')
                    if relative.is_absolute() or '..' in relative.parts or '\\' in member.filename:
                        raise ValueError('CUDA compiler wheel has an unsafe member')
                    total+=member.file_size;count+=1
                    if total>1536*1024**2 or count>16384:raise ValueError('CUDA compiler wheel exceeds its expansion bound')
                    target=toolkit/relative;target.parent.mkdir(parents=True,exist_ok=True)
                    if target.exists():
                        if hashlib.sha256(target.read_bytes()).digest()!=hashlib.sha256(package.read(member)).digest():
                            raise ValueError('Matched CUDA compiler wheels conflict')
                    else:
                        with package.open(member) as source,target.open('xb') as output:shutil.copyfileobj(source,output,length=1024**2)
                        target.chmod(0o755 if (member.external_attr>>16)&0o111 else 0o644)
        if image_toolkit is not None:
            # Borrow only the image-owned math libraries and their public headers.
            # Never borrow its compiler/CRT/CCCL headers: their minor versions may
            # differ even when the installed runtime is perfectly usable.
            for path in (image_toolkit/'include').iterdir():
                if path.is_file() and path.name.startswith(('cublas','cusolver','cusparse','nvJitLink','nvrtc')):
                    target=toolkit/'include'/path.name
                    if not target.exists():target.symlink_to(path)
            for path in (image_toolkit/'lib').glob('lib*.so*'):
                if path.is_file() and path.name.startswith(('libcublas','libcusolver','libcusparse','libnvJitLink','libnvrtc')):
                    target=toolkit/'lib'/path.name
                    if not target.exists():target.symlink_to(path)
        # The wheel layout is lib/, while nvcc.profile uses the conventional
        # toolkit lib64/ link directories (including static device runtime).
        (toolkit/'lib64').symlink_to('lib',target_is_directory=True)
    # The baseline C compiler, linker and libc headers belong to AR's image.
    # All downloaded tools stay in this request's temporary staging directory.
    environment={'LD_LIBRARY_PATH':str(directory/'compiler/support/lib'),
        'PATH':str(directory/'cmake/bin')+':'+str(toolkit/'bin')+':/usr/local/bin:/usr/bin:/bin'}
    cuda_options=[]
    if cuda:
        cuda_options.extend(cuda_link_options(toolkit))
        # NVIDIA wheels intentionally ship SONAMEs without development aliases.
        # Give CMake exact library paths without editing the shared toolkit.
        for stem in ('cudart','cublas','cublasLt','cusolver','cusparse','nvJitLink','nvrtc'):
            choices=list((toolkit/'lib').glob('lib'+stem+'.so.[0-9]*'))
            if choices:
                library=str(min(choices,key=lambda path:len(path.name)))
                cuda_options.append('-DCUDA_'+stem+'_LIBRARY='+library)
                if stem=='cudart':
                    cuda_options.append('-DCUDA_CUDART='+library)
        for location in ('/usr/lib/wsl/lib','/usr/lib/x86_64-linux-gnu','/usr/lib64','/lib/x86_64-linux-gnu'):
            driver=Path(location)/'libcuda.so.1'
            if driver.is_file():
                cuda_options.append('-DCUDA_cuda_driver_LIBRARY='+str(driver))
                break
    return {'cmake':str(directory/'cmake/bin/cmake'),'cxx':str(compiler),'cuda':str(toolkit/'bin/nvcc'),
        'toolkit':str(toolkit),'environment':environment,'cuda_options':cuda_options,
        'staged_math_libs':staged_math_libs,
        'support_sha256':compiler_input()['sha256'],'cmake_sha256':CMAKE['sha256'],
        'cuda_inputs':cuda_inputs() if cuda else [],'download_bytes':download_bytes,'notices':combine_notices(notice_items),'notice_items':notice_items}
