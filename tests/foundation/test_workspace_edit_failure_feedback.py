"""Concrete no-effect editing failures must tell constrained models how to recover."""
import pytest

from agent_rocko import workspace_file_edits as edits
from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
from .test_workspace_file_edits import fixture, read, write


@pytest.mark.parametrize('find', ['one\ntwo', 'one\\r\ntwo'])
@pytest.mark.parametrize('body', ['one\r\ntwo\r\n', 'one\r\ntwo\n'])
def test_unmatched_lf_search_reports_crlf_without_rewriting(tmp_path, body, find):
    fabric, authority = fixture(tmp_path)
    before = write(fabric, authority, 'example.py', None, body)
    with pytest.raises(ValueError, match=r'no matches.*CRLF') as error:
        edits.replace_text(authority, fabric, 'project-copy', 'example.py',
                           principal_id='user', expected_sha256=before['sha256'],
                           find=find, replacement='changed')
    assert read(fabric, authority, 'example.py')['content'] == body
    assert 'unique single-line search anchor' in str(error.value)
    assert 'literal backslash-r/backslash-n' in str(error.value)
    edits.replace_text(authority, fabric, 'project-copy', 'example.py',
                       principal_id='user', expected_sha256=before['sha256'],
                       find='one', replacement='changed')
    assert read(fabric, authority, 'example.py')['content'] == body.replace('one', 'changed', 1)


def test_ambiguous_search_reports_actual_count_without_rewriting(tmp_path):
    fabric, authority = fixture(tmp_path)
    before = write(fabric, authority, 'example.py', None, 'same\nsame\n')
    with pytest.raises(ValueError, match='2 matches'):
        edits.replace_text(authority, fabric, 'project-copy', 'example.py',
                           principal_id='user', expected_sha256=before['sha256'],
                           find='same', replacement='changed')
    assert read(fabric, authority, 'example.py')['content'] == 'same\nsame\n'


def test_absent_file_with_empty_file_hash_explains_creation(tmp_path):
    import hashlib
    fabric, authority = fixture(tmp_path)
    with pytest.raises(WorkspaceExperimentConflict, match='create_file'):
        write(fabric, authority, 'absent.py', hashlib.sha256(b'').hexdigest(), 'value=1\n')
    assert not read(fabric, authority, 'absent.py')['exists']
    created = write(fabric, authority, 'absent.py', None, 'value=1\n')
    with pytest.raises(WorkspaceExperimentConflict, match='File changed'):
        write(fabric, authority, 'absent.py', '0' * 64, 'value=2\n')
    assert read(fabric, authority, 'absent.py')['sha256'] == created['sha256']
