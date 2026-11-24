from copy import deepcopy

import pytest

from agent_rocko.tqllm_release_preparation import review,validate_review,source_identity
from agent_rocko.upstream_component_releases import _digest
from agent_rocko.python_release_preparation import OptionalRuntimePreparer


def source():
    value={'schema_version':1,'component_id':'inference.tqllm','channel':'default_branch',
        'version':'a'*40,'revision':'a'*40,'upstream_ref':'a'*40,
        'source_url':'https://github.com/turbo-tan/tqllm/archive/'+'a'*40+'.tar.gz',
        'checked_at_ns':1,'metadata_sha256':'b'*64}
    value['resolution_sha256']=_digest(value)
    return value


def test_current_source_review_uses_owned_build_tools_and_refuses_input_drift():
    value=OptionalRuntimePreparer().review(source(),architecture='x86_64')
    assert value['recipe']=='tqllm-cmake' and value['may_compile'] and value['asset'] is None
    assert validate_review(value)==value
    changed=deepcopy(value);changed['runtime_support_sha256']='f'*64
    with pytest.raises(ValueError):validate_review(changed)


def test_new_review_of_same_source_can_reuse_the_existing_verified_build():
    value=review(source(),architecture='x86_64')
    identity=source_identity(value)
    value['release']['checked_at_ns']=100
    value['release']['resolution_sha256']=_digest({key:val for key,val in value['release'].items() if key!='resolution_sha256'})
    assert validate_review(value)==value
    assert source_identity(value)==identity
    changed=deepcopy(value);changed['adapter_sha256']='f'*64
    assert source_identity(changed)!=identity
    changed=deepcopy(value);changed['tool_id_patch_sha256']='f'*64
    assert source_identity(changed)!=identity
    with pytest.raises(ValueError):validate_review(changed)
    unpatched=deepcopy(value);unpatched.pop('tool_id_patch_sha256')
    with pytest.raises(ValueError):validate_review(unpatched)


@pytest.mark.parametrize('help_code', [1, 137])
def test_large_successful_build_log_and_known_nonzero_help_exit(tmp_path, monkeypatch, help_code):
    import hashlib
    from types import SimpleNamespace
    from agent_rocko import tqllm_release_preparation as module

    def tools(directory, **kwargs):
        directory.mkdir()
        lib = directory/'lib'; lib.mkdir()
        for stem in ('cudart','cublas','cublasLt','cusolver','cusparse','nvJitLink'):
            (lib/('lib'+stem+'.so.13')).write_bytes(b'fixture library')
        return dict(cmake='cmake', cxx='g++', cuda='nvcc', toolkit=str(directory),
            environment={'LD_LIBRARY_PATH':''}, cuda_options=[], download_bytes=0,
            notices=b'compiler notices', support_sha256='a'*64, cmake_sha256='b'*64, cuda_inputs=[])

    def unpack(archive, target, **kwargs):
        target.mkdir(); (target/'LICENSE').write_text('fixture upstream license')
        serve=target/'tools/serve';serve.mkdir(parents=True)
        (serve/'session.hpp').write_text('#include <vector>\n' + 'jstr(out, "call_" + std::to_string(i));\n' * 2)
        (serve/'api_adapters.hpp').write_text('std::string unique_call(std::string value);\n')

    command_timeouts = []
    def run(phase, arguments, **kwargs):
        command_timeouts.append((phase, kwargs['timeout_seconds']))
        if phase == 'build':
            build = tmp_path/'stage/build'; build.mkdir()
            (build/'tqserve').write_bytes(b'compiled fixture')
            output, code = b'compiler warning\n' * 70000, 0
        elif phase == 'hardware-probe':
            output, code = b'8.6\n', 0
        elif phase == 'help-probe':
            output, code = b'usage: tqserve '+b' '.join(module.REQUIRED_LAUNCH_FLAGS), help_code
        else:
            output, code = b'', 0
        log = tmp_path/(phase+'.log'); log.write_bytes(output)
        record = dict(status='completed' if code == 0 else 'failed', returncode=code,
            log_path=str(log), log_sha256=hashlib.sha256(output).hexdigest())
        return SimpleNamespace(**record, as_dict=lambda: record)

    monkeypatch.setattr(module, 'prepare_tools', tools)
    monkeypatch.setattr(module, 'unpack_release_source', unpack)
    monkeypatch.setattr(module.shutil, 'disk_usage', lambda _: SimpleNamespace(free=1024**4))
    import importlib.metadata
    monkeypatch.setattr(importlib.metadata, 'distribution', lambda _: SimpleNamespace(files=[]))
    preparer = module.TqllmReleasePreparer(runner=SimpleNamespace(run=run),
        request_factory=lambda phase, _: phase,
        downloader=lambda url, target, **kwargs: target.write_bytes(b'exact source fixture'))
    arguments = dict(architecture='x86_64', cancellation=__import__('threading').Event(), timeout_seconds=7200)
    if help_code == 1:
        result = preparer.prepare(review(source(), architecture='x86_64'), tmp_path/'stage', **arguments)
        assert 1 in result['lock']['isolated_runtime']['probe']['returncodes']
        assert result['lock']['isolated_runtime']['probe']['contains'] == 'usage: tqserve'
        assert next(timeout for phase, timeout in command_timeouts if phase == 'build') > 1800
        assert all(timeout <= 1800 for phase, timeout in command_timeouts if phase != 'build')
    else:
        with pytest.raises(RuntimeError, match='help-probe failed'):
            preparer.prepare(review(source(), architecture='x86_64'), tmp_path/'stage', **arguments)


def test_common_license_text_is_shown_once_without_losing_attributions():
    from agent_rocko.optional_native_build_tools import combine_notices
    text=combine_notices([('Compiler',b'shared license'),('Runtime',b'shared license'),('Engine',b'another license')])
    assert text.count(b'shared license') == 1
    assert all(name in text for name in (b'Compiler',b'Runtime',b'Engine',b'another license'))
