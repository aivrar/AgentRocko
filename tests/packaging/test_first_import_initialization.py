"""A fresh image initializes safely; existing foreign identities never change."""
import importlib.util
import csv
import io
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('initialize_import',ROOT/'native/windows_guardian/src/initialize_import.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
checks_spec=importlib.util.spec_from_file_location('import_completeness',ROOT/'packaging/linux/import_completeness.py')
checks=importlib.util.module_from_spec(checks_spec);checks_spec.loader.exec_module(checks)
module.check_import=checks.check_import


def complete_image(root):
    (root/'etc').mkdir();(root/'usr/lib64').mkdir(parents=True)
    binary=root/'usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2'
    binary.parent.mkdir(parents=True);binary.write_bytes(b'\x7fELFfixture')
    link=root/'usr/lib64/ld-linux-x86-64.so.2'
    link.symlink_to('../lib/x86_64-linux-gnu/ld-linux-x86-64.so.2')
    site=root/'usr/local/lib/python3.14/site-packages'
    package=site/'agent_rocko/data.py';package.parent.mkdir(parents=True);package.write_bytes(b'payload')
    record=site/'agent_rocko-0.1.0.dist-info/RECORD';record.parent.mkdir()
    out=io.StringIO();writer=csv.writer(out)
    writer.writerow(['agent_rocko/data.py','sha256='+'a'*43,'7'])
    writer.writerow(['agent_rocko-0.1.0.dist-info/RECORD','',''])
    record.write_text(out.getvalue(),newline='')
    tail=[{'path':'usr/lib64/ld-linux-x86-64.so.2','type':'2','size':0,'link':'../lib/x86_64-linux-gnu/ld-linux-x86-64.so.2'}]
    return link,package,tail

@pytest.mark.parametrize('conflict',[None,'marker','loader'])
def test_new_import_initialization_is_idempotent_and_refuses_conflicts(tmp_path,conflict):
    link,package,tail=complete_image(tmp_path)
    marker=tmp_path/'etc/agent-rocko-build-id';link=tmp_path/'usr/lib64/ld-linux-x86-64.so.2'
    if conflict=='marker':marker.write_text('another-image\n')
    if conflict=='loader':link.unlink();link.write_bytes(b'foreign loader')
    if conflict:
        before=(marker.read_bytes() if marker.exists() else None,link.read_bytes() if link.is_file() else None)
        with pytest.raises(ValueError):module.initialize(tmp_path,'build-'+'a'*64,tail)
        assert (marker.read_bytes() if marker.exists() else None,link.read_bytes() if link.is_file() else None)==before
    else:
        module.initialize(tmp_path,'build-'+'a'*64,tail);module.initialize(tmp_path,'build-'+'a'*64,tail)
        assert marker.read_text()=='build-'+'a'*64+'\n' and link.is_symlink()


@pytest.mark.parametrize('incomplete',['loader','package','size','tail'])
def test_partial_import_never_receives_an_identity_or_repaired_link(tmp_path,incomplete):
    link,package,tail=complete_image(tmp_path)
    if incomplete=='loader':link.unlink()
    if incomplete=='package':package.unlink()
    if incomplete=='size':package.write_bytes(b'short')
    if incomplete=='tail':tail.append({'path':'usr/local/last.json','type':'0','size':2,'link':''})
    with pytest.raises(ValueError,match='incomplete'):
        module.initialize(tmp_path,'build-'+'a'*64,tail)
    assert not (tmp_path/'etc/agent-rocko-build-id').exists()
    assert link.is_symlink() == (incomplete!='loader')


def test_recovery_completeness_preserves_existing_marker(tmp_path):
    link,package,tail=complete_image(tmp_path)
    marker=tmp_path/'etc/agent-rocko-build-id';marker.write_bytes(b'previous-build\n')
    assert module.initialize(tmp_path,'',tail)['tail_members']==1
    assert marker.read_bytes()==b'previous-build\n'
    package.unlink()
    with pytest.raises(ValueError,match='incomplete'):module.initialize(tmp_path,'',tail)


def test_recovery_without_tail_still_checks_packages_and_never_weakens_fresh_import(tmp_path):
    link,package,tail=complete_image(tmp_path)
    marker=tmp_path/'etc/agent-rocko-build-id';marker.write_bytes(b'previous-build\n')
    result=module.initialize(tmp_path,'',None)
    assert result['tail_members']==0 and result['checked_files']>0
    assert marker.read_bytes()==b'previous-build\n'
    with pytest.raises(ValueError,match='import-tail'):
        module.initialize(tmp_path,'build-'+'a'*64,None)
    package.unlink()
    with pytest.raises(ValueError,match='incomplete'):module.initialize(tmp_path,'',None)
