"""Split CMake outputs are bounded and self-contained before probing."""
import os
import time
import pytest
from agent_rocko import native_release_preparation as module


def stage(root):
    return module.stage_build_runtime_libraries(root,root/'bin',cancelled=lambda:False,deadline=time.monotonic()+5)


def test_split_libraries_are_copied_and_identical_names_coalesce(tmp_path):
    root=tmp_path/'build';(root/'bin').mkdir(parents=True)
    for name in ('src','examples/mtmd'):
        directory=root/name;directory.mkdir(parents=True)
        (directory/'libmtmd.so').write_bytes(b'library')
    (root/'src/libunrecognised.so').write_bytes(b'not a runtime payload')
    assert stage(root)==['libmtmd.so']
    assert (root/'bin/libmtmd.so').read_bytes()==b'library'
    assert not(root/'bin/libmtmd.so').is_symlink()
    assert not(root/'bin/libunrecognised.so').exists()
    assert stage(root)==[]


@pytest.mark.skipif(os.name!='posix',reason='CMake source builds run in the portable Linux runtime')
def test_each_soname_alias_is_materialised_from_its_in_tree_target(tmp_path):
    root=tmp_path/'build';(root/'bin').mkdir(parents=True);library=root/'examples/mtmd'
    library.mkdir(parents=True);(library/'libmtmd.so.1.2').write_bytes(b'library')
    (library/'libmtmd.so.1').symlink_to('libmtmd.so.1.2')
    (library/'libmtmd.so').symlink_to('libmtmd.so.1')
    assert stage(root)==['libmtmd.so','libmtmd.so.1','libmtmd.so.1.2']
    assert all(p.is_file()and not p.is_symlink()and p.read_bytes()==b'library'for p in (root/'bin').iterdir())


def test_conflicting_names_refuse_before_any_library_is_staged(tmp_path):
    root=tmp_path/'build';(root/'bin').mkdir(parents=True)
    for name,payload in [('first',b'one'),('second',b'two')]:
        directory=root/name;directory.mkdir();(directory/'libmtmd.so').write_bytes(payload)
    with pytest.raises(ValueError,match='conflicting'):
        stage(root)
    assert not list((root/'bin').iterdir())


@pytest.mark.skipif(os.name!='posix',reason='CMake source builds run in the portable Linux runtime')
def test_library_alias_cannot_escape_the_owned_build_tree(tmp_path):
    root=tmp_path/'build';(root/'bin').mkdir(parents=True)
    outside=tmp_path/'outside';outside.write_bytes(b'outside')
    (root/'libmtmd.so').symlink_to(outside)
    with pytest.raises(ValueError,match='bounded output tree'):
        stage(root)
    assert not list((root/'bin').iterdir())


@pytest.mark.parametrize('bound',['library-count','expanded-bytes','tree-count'])
def test_staging_bounds_refuse_before_copy(tmp_path,monkeypatch,bound):
    root=tmp_path/'build';(root/'bin').mkdir(parents=True)
    for n in range(61 if bound=='library-count'else 2):
        (root/f'libggml.so.{n}').write_bytes(b'1234')
    if bound=='expanded-bytes':monkeypatch.setattr(module,'_MAX_EXPANDED',7)
    if bound=='tree-count':monkeypatch.setattr(module,'_MAX_BUILD_ENTRIES',1)
    with pytest.raises(ValueError):stage(root)
    assert not list((root/'bin').iterdir())


def test_runtime_destination_must_be_inside_the_build_tree(tmp_path):
    root=tmp_path/'build';root.mkdir();outside=tmp_path/'outside';outside.mkdir()
    with pytest.raises(ValueError,match='owned build directories'):
        module.stage_build_runtime_libraries(root,outside,cancelled=lambda:False,deadline=time.monotonic()+5)
