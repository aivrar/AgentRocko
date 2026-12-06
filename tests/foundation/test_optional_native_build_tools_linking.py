"""The portable CUDA plugin's indirect SONAMEs must resolve at final link."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess

import pytest

from agent_rocko.optional_native_build_tools import cuda_link_options


@pytest.mark.parametrize('linker',['direct','cmake'])
def test_cuda_link_search_resolves_indirect_library_without_runtime_rpath(tmp_path,linker):
    cc = shutil.which('cc') or shutil.which('gcc')
    if os.name != 'posix' or cc is None or shutil.which('readelf') is None:
        pytest.skip('Requires the Linux native C linker and ELF inspector')
    cmake=os.environ.get('AR_TEST_CMAKE')or shutil.which('cmake')
    if linker=='cmake'and not cmake:
        pytest.skip('Requires CMake to check the real Make generator')
    toolkit = tmp_path/'owned toolkit, CUDA'
    libraries = toolkit/'lib'; libraries.mkdir(parents=True)
    plugin = tmp_path/'plugin'; plugin.mkdir()
    (tmp_path/'dependency.c').write_text('int cuda_fixture(void) { return 42; }\n')
    (tmp_path/'plugin.c').write_text('extern int cuda_fixture(void); int engine_fixture(void) { return cuda_fixture(); }\n')
    (tmp_path/'main.c').write_text('extern int engine_fixture(void); int main(void) { return engine_fixture() != 42; }\n')
    environment = {k:v for k,v in os.environ.items()if k not in {'LD_LIBRARY_PATH','LIBRARY_PATH','LD_RUN_PATH'}}
    def run(*arguments):
        return subprocess.run([cc,*map(str,arguments)],env=environment,capture_output=True,text=True,timeout=15)
    dependency=run('-fPIC','-shared','-Wl,-soname,libar-cuda-fixture.so',tmp_path/'dependency.c','-o',libraries/'libar-cuda-fixture.so')
    assert dependency.returncode==0,dependency.stderr
    shared=run('-fPIC','-shared','-Wl,-soname,libar-engine-fixture.so',tmp_path/'plugin.c','-L'+str(libraries),'-lar-cuda-fixture','-o',plugin/'libar-engine-fixture.so')
    assert shared.returncode==0,shared.stderr
    arguments=[str(tmp_path/'main.c'),'-L'+str(plugin),'-lar-engine-fixture','-o',str(tmp_path/'application')]
    option,=cuda_link_options(toolkit)
    key,flags=option.split('=',1)
    assert key=='-DCMAKE_EXE_LINKER_FLAGS:STRING'
    application=tmp_path/'application'
    if linker=='direct':
        broken=run(*arguments)
        assert broken.returncode!=0 and 'libar-cuda-fixture.so'in broken.stderr,broken.stderr
        fixed=run(*shlex.split(flags),*arguments)
        assert fixed.returncode==0,fixed.stderr
    else:
        # Match the release builder's Make + install-RPATH behavior. Exercise
        # CMake's real raw flag handling rather than only shlex string parsing.
        (tmp_path/'CMakeLists.txt').write_text('cmake_minimum_required(VERSION 3.20)\nproject(ar_link_check C)\n'
            'add_executable(application main.c)\n'
            'target_link_libraries(application PRIVATE "'+str(plugin/'libar-engine-fixture.so')+'")\n'
            'set_target_properties(application PROPERTIES BUILD_WITH_INSTALL_RPATH TRUE INSTALL_RPATH "$ORIGIN")\n')
        build=tmp_path/'cmake-build'
        configure=[str(cmake),'-S',str(tmp_path),'-B',str(build),'-G','Unix Makefiles','-DCMAKE_C_COMPILER='+cc]
        def cmake_run(command):
            return subprocess.run(command,env=environment,capture_output=True,text=True,timeout=30)
        configured=cmake_run(configure);assert configured.returncode==0,configured.stderr
        broken=cmake_run([str(cmake),'--build',str(build),'--parallel','1'])
        assert broken.returncode!=0 and 'libar-cuda-fixture.so'in broken.stderr,broken.stderr
        configured=cmake_run([*configure,option]);assert configured.returncode==0,configured.stderr
        fixed=cmake_run([str(cmake),'--build',str(build),'--parallel','1'])
        assert fixed.returncode==0,fixed.stderr
        application=build/'application'
    dynamic=subprocess.run(['readelf','-d',str(application)],capture_output=True,text=True,check=True,timeout=5).stdout
    if linker=='direct':assert 'RPATH'not in dynamic and 'RUNPATH'not in dynamic
    else:
        rpaths=[line for line in dynamic.splitlines()if 'RPATH'in line or 'RUNPATH'in line]
        assert len(rpaths)==1 and '[$ORIGIN]'in rpaths[0]
        assert str(toolkit)not in dynamic and str(plugin)not in dynamic
    executed=subprocess.run([str(application)],env={**environment,'LD_LIBRARY_PATH':str(plugin)+':'+str(libraries)},timeout=5)
    assert executed.returncode==0


def test_lean_image_preflight_allows_staged_math_wheels_and_notices(tmp_path, monkeypatch):
    from agent_rocko import optional_native_build_tools as tools
    from agent_rocko.native_release_preparation import source_runtime_notices

    empty_purelib = tmp_path / 'purelib'
    empty_purelib.mkdir()
    monkeypatch.setattr(tools.sysconfig, 'get_paths', lambda: {'purelib': str(empty_purelib)})
    assert tools.preflight(cuda=True) is None

    tree = tmp_path / 'src'
    tree.mkdir()
    (tree / 'LICENSE').write_text('MIT License\n')
    toolkit = tmp_path / 'toolkit'
    (toolkit / 'lib').mkdir(parents=True)
    (toolkit / 'lib/libcublas.so.13').write_bytes(b'cublas')
    (toolkit / 'lib/libcublasLt.so.13').write_bytes(b'cublasLt')
    notices = source_runtime_notices(
        tree,
        cuda=True,
        build_tools={
            'toolkit': str(toolkit),
            'staged_math_libs': True,
            'notice_items': [
                ('inputs/wheels/nvidia_cuda_runtime-13.0.96.whl', b'NVIDIA CUDA Runtime Notice'),
                ('inputs/wheels/nvidia_cublas-13.8.1.7.whl', b'NVIDIA cuBLAS Notice'),
            ],
        },
    )
    assert b'NVIDIA cuBLAS Notice' in notices['NVIDIA-License.txt']
    assert b'NVIDIA CUDA Runtime Notice' in notices['NVIDIA-License.txt']

