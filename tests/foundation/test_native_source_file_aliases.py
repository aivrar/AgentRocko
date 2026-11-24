"""Reviewed source aliases become bounded regular-file copies, never links."""
import io
import tarfile
import time
import pytest
from agent_rocko import native_release_preparation as module


def archive_at(path,rows):
    with tarfile.open(path,'w:gz')as archive:
        for name,kind,value in rows:
            member=tarfile.TarInfo(name);member.mode=0o644
            if kind=='file':
                member.size=len(value);archive.addfile(member,io.BytesIO(value));continue
            member.type={'symlink':tarfile.SYMTYPE,'hardlink':tarfile.LNKTYPE,'directory':tarfile.DIRTYPE,'fifo':tarfile.FIFOTYPE}[kind]
            if kind in {'symlink','hardlink'}:member.linkname=value
            archive.addfile(member)


@pytest.mark.parametrize('kind,target',[('symlink','../include/a.h'),('hardlink','source/include/a.h')])
def test_internal_forward_header_alias_becomes_a_regular_file(tmp_path,kind,target):
    source=tmp_path/'input.tar.gz'
    archive_at(source,[('source/spm-headers/a.h',kind,target),('source/include/a.h','file',b'header')])
    with pytest.raises(ValueError,match='links or special'):
        module.unpack_release_source(source,tmp_path/'strict',cancelled=lambda:False,deadline=time.monotonic()+5)
    tree=tmp_path/'allowed'
    assert module.unpack_release_source(source,tree,cancelled=lambda:False,deadline=time.monotonic()+5,allow_file_links=True)==12
    assert (tree/'spm-headers/a.h').read_bytes()==(tree/'include/a.h').read_bytes()==b'header'
    assert not any(path.is_symlink()for path in tree.rglob('*'))


@pytest.mark.parametrize('rows',[
    [('source/a','symlink','/outside')],
    [('source/a','symlink','missing')],
    [('source/a','symlink','directory'),('source/directory','directory',None)],
    [('source/a','hardlink','source/../../outside')],
    [('source/special','fifo',None)],
])
def test_materialization_still_refuses_unsafe_targets_and_special_files(tmp_path,rows):
    source=tmp_path/'input.tar.gz';archive_at(source,rows)
    with pytest.raises(ValueError):
        module.unpack_release_source(source,tmp_path/'tree',cancelled=lambda:False,deadline=time.monotonic()+5,allow_file_links=True)
    assert not(tmp_path/'outside').exists()


def test_alias_copy_counts_against_expansion_bound(tmp_path,monkeypatch):
    source=tmp_path/'input.tar.gz'
    archive_at(source,[('source/a','file',b'1234'),('source/b','symlink','a')])
    monkeypatch.setattr(module,'_MAX_EXPANDED',7)
    with pytest.raises(ValueError,match='alias expansion'):
        module.unpack_release_source(source,tmp_path/'tree',cancelled=lambda:False,deadline=time.monotonic()+5,allow_file_links=True)


def test_alias_chain_depth_remains_bounded(tmp_path):
    source=tmp_path/'input.tar.gz'
    archive_at(source,[(f'source/{n}','symlink',str(n+1))for n in range(17)]+[('source/17','file',b'x')])
    with pytest.raises(ValueError,match='cyclic, too deep or incomplete'):
        module.unpack_release_source(source,tmp_path/'tree',cancelled=lambda:False,deadline=time.monotonic()+5,allow_file_links=True)
