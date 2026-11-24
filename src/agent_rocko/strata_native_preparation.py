"""One reviewed native rebuild for Strata's hybrid-cgroup memory detection.

The control bundle is not C++ source. Build only the pinned engine revision,
using the control's matching ggml source and AR's owned CUDA toolchain.
"""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import time

from .bounded_json import read_bounded_bytes
from .native_release_preparation import _check, _digest_file, cuda_architectures, unpack_release_source
from .optional_native_build_tools import identity, prepare, probe_arguments

REVISION = '6f8800aefe27819ac89545c86f7686c094f099a4'
ENGINE_SHA256 = '3e11a82e325cf4968a1734446e8945d7918a5657e964c6c5d2c262aa59258f57'
SOURCE_SHA256 = '17bc84f1fc3ac11616a1f73100551c00d08e6dc6761545bc38180a81d3176ef4'
CMAKE_SHA256 = 'd2e25cbc915e3ae9ce200180b7274bdc1437a688f05f38c557e0d46004531928'
RECIPE = 'strata-hybrid-cgroup-native-v1'
PATCH = '''--- a/src/core/expert_source.cpp
+++ b/src/core/expert_source.cpp
@@ -382,6 +382,14 @@
     std::ifstream groups(self_cgroup);
     if (!groups) return false;
     const std::filesystem::path root(cgroup_root);
+    auto v2_root = root;
+    if (!std::filesystem::exists(root / "cgroup.controllers")) {
+        std::ifstream controllers(root / "unified" / "cgroup.controllers");
+        std::string controller;
+        while (controllers >> controller) if (controller == "memory") {
+            v2_root = root / "unified"; break;
+        }
+    }
     bool v2 = false;
     std::string v1_path;   // the memory controller's group (cgroup v1), when there is no v2 line
     while (std::getline(groups, line)) {
@@ -394,16 +402,20 @@
                 if (c == "memory") v1_path = line.substr(c2 + 1);
             continue;
         }
-        auto path = (root / line.substr(4)).lexically_normal();
-        if (path.string().rfind(root.string(), 0) != 0 || !std::filesystem::is_directory(path)) return false;
+        auto path = (v2_root / line.substr(4)).lexically_normal();
+        if (path.string().rfind(v2_root.string(), 0) != 0) return false;
+        if (!std::filesystem::exists(v2_root / "cgroup.controllers") &&
+            !std::filesystem::exists(path / "memory.max") &&
+            !std::filesystem::exists(path / "memory.current")) continue;
+        if (!std::filesystem::is_directory(path)) return false;
         v2 = true;
-        while (path.string().rfind(root.string(), 0) == 0) {
+        while (path.string().rfind(v2_root.string(), 0) == 0) {
             std::ifstream limit_file(path / "memory.max"), current_file(path / "memory.current");
             std::string limit;
             uint64_t current = 0;
             const bool readable = bool(limit_file >> limit) && bool(current_file >> current);
             // The host's root cgroup has no memory.max; ordinary child groups must expose their limits.
-            if (!readable && !(path == root && !std::filesystem::exists(path / "memory.max") &&
+            if (!readable && !(path == v2_root && !std::filesystem::exists(path / "memory.max") &&
                                std::filesystem::exists(path / "cgroup.controllers"))) return false;
             if (readable && limit != "max") {
                 try {
@@ -418,7 +430,7 @@
                     m.cgroup_limit = std::min(m.cgroup_limit, cap);
                 } catch (...) { return false; }
             }
-            if (path == root) break;
+            if (path == v2_root) break;
             path = path.parent_path();
         }
     }
'''.encode()


def detected_architectures():
    smi = shutil.which('nvidia-smi') or '/usr/lib/wsl/lib/nvidia-smi'
    try:
        return cuda_architectures(subprocess.check_output(
            [smi, '--query-gpu=compute_cap', '--format=csv,noheader'], timeout=5))
    except (OSError,subprocess.SubprocessError,ValueError) as error:
        raise RuntimeError('Reviewing this Strata native build needs a detected NVIDIA GPU and its capability query') from error


def descriptor(architectures):
    if (not isinstance(architectures, str) or
            re.fullmatch(r'[1-9][0-9]{1,2}(?:;[1-9][0-9]{1,2})*', architectures) is None or
            architectures != ';'.join(str(n) for n in sorted(set(map(int, architectures.split(';')))))):
        raise ValueError('Strata native build needs explicit detected CUDA architectures')
    return {'recipe': RECIPE, 'revision': REVISION,
        'source_url': 'https://github.com/Niko1221/Strata/archive/' + REVISION + '.tar.gz',
        'builder_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'patch_sha256': hashlib.sha256(PATCH).hexdigest(), 'preimage_sha256': SOURCE_SHA256,
        'cmake_source_sha256':CMAKE_SHA256,
        'toolchain_sha256': identity(), 'cuda_architectures': architectures}


def validate(value):
    if not isinstance(value, dict) or value != descriptor(value.get('cuda_architectures')):
        raise ValueError('Strata native rebuild differs from its exact reviewed inputs')
    return value


def patch_source(tree, *, deadline, cancelled):
    """Exact preimage plus a zero-fuzz, one-file patch; never run install scripts."""
    target = tree/'src/core/expert_source.cpp'
    if target.is_symlink() or _digest_file(target) != SOURCE_SHA256:
        raise ValueError('Strata memory patch requires its exact reviewed native source')
    patch = tree.parent/'ar-strata-hybrid-cgroup.patch'
    patch.write_bytes(PATCH)
    _check(cancelled, deadline)
    result = subprocess.run(['/usr/bin/patch', '-p1', '--forward', '--fuzz', '0',
        '--no-backup-if-mismatch', '--batch', '--directory', str(tree), '--input', str(patch)],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        timeout=max(1, min(30, int(deadline-time.monotonic()))))
    return {'patch_sha256': hashlib.sha256(PATCH).hexdigest(), 'before_sha256': SOURCE_SHA256,
        'after_sha256': _digest_file(target), 'log_sha256': hashlib.sha256(result.stdout).hexdigest()}


def validate_linkage(dynamic, loader, bundled_names):
    """Reject staging paths, missing libraries or unavailable symbol versions."""
    paths=re.findall(r'\((?:RUNPATH|RPATH)\).*?\[([^]]*)\]',dynamic)
    needed=re.findall(r'\(NEEDED\).*?\[([^]]*)\]',dynamic)
    system={'libcuda.so.1','libc.so.6','libm.so.6','libstdc++.so.6','libgcc_s.so.1',
        'libpthread.so.0','libdl.so.2','librt.so.1','libgomp.so.1','ld-linux-x86-64.so.2'}
    if paths!=['$ORIGIN/lib:$ORIGIN'] or not needed or set(needed)-set(bundled_names)-system:
        raise ValueError('Strata built output has an unsupported runtime search path or dependency')
    if not loader.strip() or 'not found' in loader.lower() or 'not a dynamic executable' in loader.lower():
        raise ValueError('Strata built output needs unavailable runtime libraries or GLIBC/GLIBCXX versions')
    return {'needed':needed,'runtime_path':paths[0],
        'loader_version_check_sha256':hashlib.sha256(loader.encode()).hexdigest()}


def memory_probe_source(tree):
    """Compile the patched detector verbatim, without the model or CUDA code."""
    cpp=read_bounded_bytes(tree/'src/core/expert_source.cpp',max_bytes=2*1024**2).decode()
    header=read_bounded_bytes(tree/'include/strata/core/expert_source.hpp',max_bytes=1024**2).decode()
    def function(signature):
        start=cpp.index(signature);return cpp[start:cpp.index('\n}\n',start)+3]
    def structure(name):
        start=header.index('struct '+name+' {');return header[start:header.index('\n};',start)+3]
    return ('#include <algorithm>\n#include <cstdint>\n#include <filesystem>\n#include <fstream>\n'
        '#include <iostream>\n#include <limits>\n#include <sstream>\n#include <string>\n'
        'namespace detail {\n'+structure('CgroupMemoryStat')+'\n'+structure('HostMemory')+'\n'+
        function('bool cgroup_available_bytes(')+'\n}\nnamespace {\n'+
        function('bool read_cgroup_memory_stat(')+'\n}\nnamespace detail {\n'+
        function('bool host_available_memory(')+'\n}\n'+r'''
void hex(const std::string& text){const char* digits="0123456789abcdef";for(unsigned char c:text)std::cout<<digits[c>>4]<<digits[c&15];}
std::string contents(const char* path){std::ifstream file(path);std::stringstream text;text<<file.rdbuf();return text.str();}
int main(){
 detail::HostMemory memory;
 bool ok=detail::host_available_memory(memory,"/proc/meminfo","/proc/self/cgroup","/sys/fs/cgroup");
 std::cout<<"AR_STRATA_MEMORY_PROBE "<<ok<<" "<<memory.available<<" "<<memory.cgroup_limit<<"\n";
 std::cout<<"AR_STRATA_CGROUP_HEX ";hex(contents("/proc/self/cgroup"));std::cout<<"\n";
 std::cout<<"AR_STRATA_UNIFIED_CONTROLLERS_HEX ";hex(contents("/sys/fs/cgroup/unified/cgroup.controllers"));std::cout<<"\n";
}
''')


def memory_probe_result(text):
    memory=re.findall(r'^AR_STRATA_MEMORY_PROBE ([01]) ([0-9]{1,20}) ([0-9]{1,20})$',text,re.MULTILINE)
    groups=re.findall(r'^AR_STRATA_CGROUP_HEX ([0-9a-f]{2,8192})$',text,re.MULTILINE)
    controllers=re.findall(r'^AR_STRATA_UNIFIED_CONTROLLERS_HEX ([0-9a-f]{0,8192})$',text,re.MULTILINE)
    if len(memory)!=1 or len(groups)!=1 or len(controllers)!=1:
        raise ValueError('Strata resident-memory preflight returned an incomplete result; no CUDA engine build started')
    group=bytes.fromhex(groups[0]).decode('utf-8')
    if (memory[0][0]!='1' or not 0<int(memory[0][1])<2**63
            or not re.search(r'^0::/agent-rocko/launch-[^/\n]+/workloads(?:/[^\n]*)?$',group,re.MULTILINE)):
        raise ValueError('Strata resident-memory preflight failed in AR’s workload cgroup; no CUDA engine build started')
    return {'available_bytes':int(memory[0][1]),'cgroup_limit_bytes':memory[0][2],
        'cgroup':group,'unified_controllers':bytes.fromhex(controllers[0]).decode('utf-8'),
        'detector':'verbatim patched expert_source.cpp::host_available_memory',
        'scope':'Actual AR contained command in the inference worker cgroup placement; not a model inference check.'}


def rebuild(value, directory, *, engine, gguf_root, gguf_revision, downloader,
            cancelled, deadline, progress, runner, request_factory, cancellation, max_build_jobs):
    validate(value)
    if runner is None or request_factory is None:
        raise ValueError('Strata native rebuilding requires AR contained build execution')
    if detected_architectures() != value['cuda_architectures']:
        raise ValueError('Detected GPUs changed; review the Strata build again')
    archive = directory/'native-source.tar.gz'
    downloader(value['source_url'], archive, maximum_bytes=128*1024**2,
        cancelled=cancelled, deadline=deadline, progress=progress)
    tree = directory/'native-source'
    unpack_release_source(archive, tree, cancelled=cancelled, deadline=deadline)
    cmake_bytes=read_bounded_bytes(tree/'CMakeLists.txt', max_bytes=256*1024)
    if hashlib.sha256(cmake_bytes).hexdigest()!=CMAKE_SHA256:
        raise ValueError('Strata CMake input differs from its exact reviewed engine source')
    cmake = cmake_bytes.decode('utf-8-sig')
    pins = re.findall(r'GIT_TAG\s+([0-9a-f]{40})\b', cmake)
    if pins != [gguf_revision] or not (gguf_root/'ggml/CMakeLists.txt').is_file():
        raise ValueError('Strata native ggml revision differs from its control helper; no network fetch was substituted')
    from .native_release_preparation import source_runtime_notices
    source_notices = source_runtime_notices(tree, cuda=False, build_tools=None)
    source_notices.update({'ggml-LICENSE.txt':read_bounded_bytes(gguf_root/'LICENSE', max_bytes=256*1024)})
    patch = patch_source(tree, deadline=deadline, cancelled=cancelled)
    tools = prepare(directory/'native-tools', downloader=downloader, cancelled=cancelled,
        deadline=deadline, progress=progress, cuda=True)
    logs = []
    def command(phase, argv, *, environment=None, capture=False):
        _check(cancelled, deadline)
        timeout = max(1, int(deadline-time.monotonic()))
        result = runner.run(request_factory(phase, timeout), argv, cwd=directory,
            timeout_seconds=timeout, cancellation=cancellation,
            environment_overrides=tools['environment'] if environment is None else environment)
        logs.append(result.as_dict())
        if result.status != 'completed' or result.returncode != 0:
            raise RuntimeError('Strata native '+phase+' failed; inspect its preparation log. The working runtime was retained.')
        return read_bounded_bytes(Path(result.log_path),max_bytes=1024**2).decode('utf-8',errors='replace') if capture else ''
    progress(phase='configuring', message='Checking Strata’s matched CUDA compiler before the native build')
    command('configure', probe_arguments(tools, directory, value['cuda_architectures']))
    probe=directory/'native-memory-probe.cpp';probe.write_text(memory_probe_source(tree))
    executable=directory/'native-memory-probe'
    command('configure',[tools['cxx'],'-std=c++17','-O0',str(probe),'-o',str(executable)])
    memory=memory_probe_result(command('configure',[str(executable)],capture=True))
    build = directory/'native-build'
    options = [tools['cmake'], '-S', str(tree), '-B', str(build), '-DCMAKE_BUILD_TYPE=Release',
        '-DSTRATA_ENABLE_CUDA=ON', '-DSTRATA_BUILD_TESTS=OFF', '-DSTRATA_PORTABLE=ON',
        '-DSTRATA_GGML_DIR='+str(gguf_root), '-DFETCHCONTENT_FULLY_DISCONNECTED=ON',
        '-DCMAKE_CXX_COMPILER='+tools['cxx'], '-DCMAKE_CUDA_COMPILER='+tools['cuda'],
        '-DCMAKE_CUDA_HOST_COMPILER='+tools['cxx'], '-DCUDAToolkit_ROOT='+tools['toolkit'],
        '-DCMAKE_CUDA_ARCHITECTURES='+value['cuda_architectures'],
        '-DCMAKE_BUILD_RPATH_USE_ORIGIN=ON', '-DCMAKE_BUILD_WITH_INSTALL_RPATH=ON',
        '-DCMAKE_INSTALL_RPATH=$ORIGIN/lib;$ORIGIN', *tools['cuda_options']]
    command('configure', options)
    progress(phase='building', message='Building Strata with its memory-detection fix. CUDA compilation may take about an hour; progress and cancellation remain available.')
    command('build', [tools['cmake'], '--build', str(build), '--target', 'strata', 'strata_kq',
        '--parallel', str(max_build_jobs)])
    outputs = {};linkage={}
    for name in ('strata', 'libstrata_kq.so'):
        choices = [p for p in build.rglob(name) if p.is_file() and not p.is_symlink()]
        if len(choices) != 1:
            raise ValueError('Strata native build is missing one unambiguous '+name)
        environment={'LD_LIBRARY_PATH':str(engine),'PATH':'/usr/local/bin:/usr/bin:/bin'}
        dynamic=command('configure',['/usr/bin/readelf','-d',str(choices[0])],environment=environment,capture=True)
        loader=command('configure',['/usr/bin/ldd','-v',str(choices[0])],environment=environment,capture=True)
        linkage[name]=validate_linkage(dynamic,loader,{p.name for p in engine.iterdir() if p.is_file()})
        old = engine/name
        old_digest = _digest_file(old)
        shutil.copyfile(choices[0], old)
        old.chmod(0o755)
        outputs[name] = {'publisher_sha256': old_digest, 'sha256': _digest_file(old), 'bytes': old.stat().st_size}
    proof = {'review': value, 'source_sha256': _digest_file(archive), 'ggml_revision': gguf_revision,
        'patch': patch, 'outputs': outputs, 'retained_publisher_vision': True,
        'compiler_inputs': {k: tools[k] for k in ('support_sha256', 'cmake_sha256', 'cuda_inputs')},
        'memory_probe':memory,'linkage':linkage,'process_evidence': logs}
    (engine/'ar-native-build.json').write_text(json.dumps(proof, sort_keys=True))
    original_manifest = read_bounded_bytes(engine/'engine-component.json', max_bytes=1024**2)
    (engine/'publisher-engine-component.json').write_bytes(original_manifest)
    if (engine/'BUILD.json').is_file():
        (engine/'publisher-BUILD.json').write_bytes((engine/'BUILD.json').read_bytes())
        metadata=json.loads((engine/'BUILD.json').read_text())
        metadata.update(archs=[int(n) for n in value['cuda_architectures'].split(';')],
            ar_native_build={'source_revision':REVISION,'proof':'ar-native-build.json',
                'retained_publisher_vision':True})
        (engine/'BUILD.json').write_text(json.dumps(metadata,sort_keys=True))
    manifest = json.loads(original_manifest)
    for row in manifest['files']:
        if row['path'] in outputs or row['path']=='BUILD.json':
            path=engine/row['path']
            row.update(sha256=_digest_file(path), bytes=path.stat().st_size)
    manifest['build_id'] = manifest['build_id']+'+ar-hc-'+value['patch_sha256'][:12]
    (engine/'engine-component.json').write_text(json.dumps(manifest, sort_keys=True))
    return {'proof': proof, 'download_bytes': archive.stat().st_size+tools['download_bytes'],
        'notices': tools['notices']+b''.join(label.encode()+b'\n'+data+b'\n' for label,data in source_notices.items())}
