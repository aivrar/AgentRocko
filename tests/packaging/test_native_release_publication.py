"""An elevated or stale UI result cannot mark a delivery ready."""
import importlib.util
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('finalize_release',ROOT/'packaging/finalize_portable_release.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)


@pytest.mark.parametrize('failure',[None,'elevated','stale'])
def test_only_exact_fresh_non_elevated_evidence_clears_preparing(tmp_path,failure):
    master,copy=tmp_path/'master',tmp_path/'copy'
    for root in (master,copy):
        (root/'release-info').mkdir(parents=True)
        (root/'PREPARING.txt').write_text('not ready')
        for name in ('AgentRocko.exe','AgentRockoRuntime.exe','artifact-manifest.json','rootfs-component-first-use.json'):
            (root/name).write_bytes(name.encode())
    (copy/'instance.ini').write_text('tester-profile')
    evidence={key:True for key in ('passed','native_webview2','successful_fresh_import',
        'import_completeness_passed','empty_accounts_and_routes')}
    evidence.update(inherited_administrator_context=False,shutdown_http=200,exit_code=0,page_errors=[],
        publication_files={name:module.digest(master/name) for name in ('AgentRocko.exe','AgentRockoRuntime.exe','artifact-manifest.json','rootfs-component-first-use.json')},
        qualified_copy_profile_sha256=module.digest(copy/'instance.ini'))
    if failure=='elevated':evidence['inherited_administrator_context']=True
    if failure=='stale':(copy/'AgentRockoRuntime.exe').write_bytes(b'changed since test')
    if failure:
        with pytest.raises(ValueError):module.finalize_native_release(master,copy,evidence)
        assert all((root/'PREPARING.txt').exists() for root in (master,copy))
    else:
        module.finalize_native_release(master,copy,evidence)
        assert all(not (root/'PREPARING.txt').exists() for root in (master,copy))
