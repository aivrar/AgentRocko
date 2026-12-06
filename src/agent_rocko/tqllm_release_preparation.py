"""Build the reviewed tqLLM source in owned, resource-bounded staging."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import tarfile
import time

from .bounded_json import read_bounded_bytes
from .component_packs import validate_component_pack_lock
from .native_install_limits import native_preparation_timeout_limit
from .native_release_preparation import _check,_digest_file,_HashingReader,download_release_input,unpack_release_source,cuda_architectures
from .native_pack_release_preparation import adapter
from .upstream_component_releases import validate_resolved_release
from .optional_native_build_tools import identity as tools_identity,prepare as prepare_tools,combine_notices
from .tqllm_tool_ids import PATCH_SHA256, apply_tool_id_patch

RECIPE='tqllm-cmake'
MAX_DOWNLOAD=2*1024**3
MAX_EXPANDED=8*1024**3
REQUIRED_LAUNCH_FLAGS=(b'--model',b'--host',b'--port',b'--name',b'--context',b'--np',b'--kv',
    b'-fitl',b'-fitt',b'-ub',b'--gemm-rows',b'--graph-cache',b'--prompt-cache',b'--max-tokens',
    b'--reasoning',b'--reasoning-budget',b'--reasoning-answer-reserve',b'-md',b'--draft-vocab')


def review(source,*,architecture):
    validate_resolved_release(source)
    if source['component_id']!='inference.tqllm' or architecture!='x86_64':
        raise ValueError('The current tqLLM source recipe requires Linux x86_64')
    return {'schema_version':1,'release':source,'architecture':architecture,'recipe':RECIPE,'cuda':True,'asset':None,
        'adapter_sha256':hashlib.sha256(adapter()).hexdigest(),'runtime_support_sha256':tools_identity(),
        'tool_id_patch_sha256':PATCH_SHA256,
        'download_bytes_upper_bound':MAX_DOWNLOAD,'expanded_bytes_upper_bound':MAX_EXPANDED,'may_compile':True,
        'working_runtime_unchanged_during_preparation':True}


def validate_review(value):
    if not isinstance(value,dict) or value!=review(value.get('release'),architecture=value.get('architecture')):
        raise ValueError('Current tqLLM preparation differs from its known source/build recipe')
    return value


def source_identity(value):
    source=value['release']
    return json.dumps({key:source[key] for key in ('component_id','version','revision','source_url')}
        | {key:value[key] for key in ('architecture','adapter_sha256','runtime_support_sha256','tool_id_patch_sha256')},
        sort_keys=True,separators=(',',':')).encode()


class TqllmReleasePreparer:
    def __init__(self,*,runner,request_factory,downloader=None):
        self.runner,self.request_factory,self.downloader=runner,request_factory,downloader or download_release_input

    def prepare(self,value,directory,*,architecture,cancellation,timeout_seconds=1800,max_build_jobs=1,progress=lambda **_:None):
        validate_review(value)
        if architecture!='x86_64' or type(timeout_seconds) is not int or not 1<=timeout_seconds<=native_preparation_timeout_limit(value) or type(max_build_jobs) is not int or not 1<=max_build_jobs<=128:
            raise ValueError('tqLLM preparation resource or architecture bounds differ')
        directory=Path(directory).absolute()
        if directory.exists() or directory.is_symlink() or any(p.is_symlink() for p in directory.parents):
            raise ValueError('tqLLM source preparation requires fresh owned staging')
        if shutil.disk_usage(next(p for p in directory.parents if p.exists())).free<3*MAX_EXPANDED:
            raise RuntimeError('Insufficient disk headroom for the reviewed tqLLM build; nothing was downloaded')
        directory.mkdir(parents=True,mode=0o700)
        deadline=time.monotonic()+timeout_seconds;cancelled=cancellation.is_set
        tools=prepare_tools(directory/'tools',downloader=self.downloader,cancelled=cancelled,deadline=deadline,progress=progress)
        archive=directory/'source.tar.gz';source=value['release']
        self.downloader(source['source_url'],archive,maximum_bytes=MAX_DOWNLOAD-tools['download_bytes'],
            deadline=deadline,cancelled=cancelled,progress=progress)
        tree=directory/'source';unpack_release_source(archive,tree,deadline=deadline,cancelled=cancelled)
        patch_evidence = apply_tool_id_patch(tree)
        license_path=next((tree/name for name in ('LICENSE','LICENSE.txt','LICENSE.md') if (tree/name).is_file()),None)
        if license_path is None:raise ValueError('Current tqLLM source is missing its license notice')
        notice_items=[('tqLLM',read_bounded_bytes(license_path,max_bytes=128*1024)),
            *tools.get('notice_items',[('Portable build tools',tools['notices'])])]
        if not tools.get('staged_math_libs'):
            import importlib.metadata
            for name in ('nvidia-cuda-runtime','nvidia-cublas','nvidia-cusolver','nvidia-cusparse','nvidia-nvjitlink'):
                distribution=importlib.metadata.distribution(name)
                for entry in distribution.files or ():
                    if re.search(r'(?i)(license|copying|copyright)',str(entry).rsplit('/',1)[-1]):
                        notice_items.append((name,read_bounded_bytes(Path(distribution.locate_file(entry)),max_bytes=256*1024)))
        notices=combine_notices(notice_items)
        logs=[]
        def command(phase,argv,environment=None,allowed=(0,)):
            _check(cancelled,deadline)
            timeout=min(7200 if phase=='build' else 1800,max(1,int(deadline-time.monotonic())))
            result=self.runner.run(self.request_factory(phase,timeout),argv,cwd=directory,timeout_seconds=timeout,
                cancellation=cancellation,environment_overrides=environment)
            logs.append(result.as_dict())
            if (result.status!='completed' and not (phase=='help-probe' and result.status=='failed')) or result.returncode not in allowed:
                raise RuntimeError('Current tqLLM '+phase+' failed; inspect its preparation log. The working runtime was retained.')
            # Build/configure output is evidence, not a small parsed response.
            return read_bounded_bytes(Path(result.log_path),max_bytes=1024**2) if phase in {'help-probe','hardware-probe'} else b''
        smi=shutil.which('nvidia-smi') or '/usr/lib/wsl/lib/nvidia-smi'
        architectures=cuda_architectures(command('hardware-probe',[smi,'--query-gpu=compute_cap','--format=csv,noheader']))
        from .optional_native_build_tools import probe_arguments
        progress(phase='configuring',message='Checking the matched CUDA compiler and headers before the engine build')
        command('configure',probe_arguments(tools,directory,architectures),tools['environment'])
        build=directory/'build'
        options=[tools['cmake'],'-S',str(tree),'-B',str(build),'-DCMAKE_BUILD_TYPE=Release','-DTQLLM_CUDA=ON',
            '-DCMAKE_CXX_COMPILER='+tools['cxx'],'-DCMAKE_CUDA_COMPILER='+tools['cuda'],
            '-DCMAKE_CUDA_HOST_COMPILER='+tools['cxx'],'-DCUDAToolkit_ROOT='+tools['toolkit'],
            '-DCMAKE_CUDA_ARCHITECTURES='+architectures,'-DCMAKE_BUILD_RPATH_USE_ORIGIN=ON',
            '-DCMAKE_BUILD_WITH_INSTALL_RPATH=ON','-DCMAKE_INSTALL_RPATH=$ORIGIN/../lib']
        options.extend(tools['cuda_options'])
        progress(phase='configuring',message='Configuring the current tqLLM source with the owned compiler')
        command('configure',options,tools['environment'])
        progress(phase='building',message='Compiling optional tqLLM; large CUDA builds can take about an hour on a six-core PC. Progress and cancellation remain available.')
        command('build',[tools['cmake'],'--build',str(build),'--target','tqserve','--parallel',str(max_build_jobs)],tools['environment'])
        server=build/'tqserve'
        environment={'LD_LIBRARY_PATH':str(Path(tools['toolkit'])/'lib')+':'+tools['environment']['LD_LIBRARY_PATH']}
        help_output=command('help-probe',[str(server),'--help'],environment,allowed=(0,1,2))
        for flag in REQUIRED_LAUNCH_FLAGS:
            if flag not in help_output:raise ValueError('Current tqLLM lacks AR required launch control '+flag.decode())
        payload=directory/'runtime';(payload/'bin').mkdir(parents=True);(payload/'lib').mkdir()
        shutil.copyfile(server,payload/'bin/tqserve')
        # CUDA libraries are from the already installed, image-owned toolkit;
        # record every selected byte in the resulting ordinary native pack.
        libraries=Path(tools['toolkit'])/'lib'
        for stem in ('cudart','cublas','cublasLt','cusolver','cusparse','nvJitLink'):
            choices=list(libraries.glob('lib'+stem+'.so.[0-9]*'))
            if not choices:raise ValueError('AR CUDA build toolkit is missing '+stem)
            library=min(choices,key=lambda path:len(path.name))
            shutil.copyfile(library,payload/'lib'/library.name)
        runtime=directory/'runtime.tar.gz';members=[]
        with tarfile.open(runtime,'w:gz',compresslevel=1) as out:
            for path in sorted(payload.rglob('*')):
                if not path.is_file():continue
                _check(cancelled,deadline)
                name=path.relative_to(payload).as_posix();info=tarfile.TarInfo(name);info.size=path.stat().st_size
                info.mode=0o500 if name=='bin/tqserve' else 0o400
                with path.open('rb') as stream:
                    reader=_HashingReader(stream,cancelled,deadline);out.addfile(info,reader)
                members.append({'source':name,'path':name,'sha256':reader.digest.hexdigest(),'bytes':info.size,'mode':info.mode})
        files=[];paths={}
        def add(path,name,role='content',executable=False):
            digest=_digest_file(path);paths[digest]=str(path)
            row={'relative_path':name,'source_uri':'ar-derived:sha256:'+digest,'size_bytes':path.stat().st_size,
                'sha256':digest,'role':role,'executable':executable,'media_type':'application/octet-stream','license_id':'tqllm-runtime-notices'}
            files.append(row);return row
        def generated(name,data,role='content',executable=False):
            path=directory/('generated-'+str(len(files)));path.write_bytes(data);return add(path,name,role,executable)
        add(runtime,'inputs/tqllm-native.tar.gz')
        generated('bin/tqllm',adapter(),'content',True)
        generated('preparation/source-release.json',source_identity(value))
        generated('preparation/build-inputs.json',json.dumps({'source_sha256':_digest_file(archive),
            'tool_id_patch':patch_evidence,
            'compiler_inputs':{key:tools[key] for key in ('support_sha256','cmake_sha256','cuda_inputs')},'cuda_architectures':architectures,
            'process_evidence':logs},sort_keys=True).encode())
        license_row=generated('licenses/runtime-notices.txt',notices,'license')
        sbom=generated('sbom.json',json.dumps({'bomFormat':'CycloneDX','specVersion':'1.5','version':1,
            'components':[{'type':'library','name':'tqllm','version':source['version']}]},sort_keys=True).encode(),'sbom')
        total=sum(row['bytes'] for row in members)
        lock={'schema_version':1,'entry_category':'component','entry_id':'inference.tqllm','version':source['version'],'ref':source['revision'],
            'activation':'native_inference_runtime','python':{'version':'3.14.7','installation_mode':'direct','virtual_environment':False},
            'files':files,'licenses':[{'id':'tqllm-runtime-notices','spdx_expression':'LicenseRef-Upstream-Runtime-Notices',
                'acceptance_required':True,'notice_sha256':license_row['sha256']}],
            'sbom':{'file':'sbom.json','format':'cyclonedx-json','sha256':sbom['sha256']},
            'qualification_evidence_sha256':hashlib.sha256(json.dumps(logs,sort_keys=True).encode()).hexdigest(),'gpu_execution_required':True,
            'isolated_runtime':{'engine':'tqllm','archives':[{'file':'inputs/tqllm-native.tar.gz','format':'tar.gz','members':members}],
                'copies':[],'probe':{'path':'bin/tqserve','arguments':['--help'],'contains':'usage: tqserve','returncodes':[0,1,2]},
                'max_expanded_files':128,'max_expanded_bytes':total+1024**2,'timeout_seconds':min(timeout_seconds,1800)}}
        return {'lock':validate_component_pack_lock(lock),'paths_by_sha256':paths,'process_evidence':logs}
