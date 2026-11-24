import hashlib

import pytest

from agent_rocko.shared_dependency_graph import (
    MAX_REQUIREMENTS_LOCK_PINS, SharedPythonGraphError, _parse_lock,
)


def test_full_optional_constraint_closure_can_exceed_old_metadata_array_limit(tmp_path):
    path = tmp_path / 'shared.lock'
    data = ''.join(f'package-{index}==1.0\n' for index in range(513)).encode()
    path.write_bytes(data)
    assert len(_parse_lock(path, hashlib.sha256(data).hexdigest())) == 513


def test_constraint_closure_remains_bounded_and_hash_checked(tmp_path):
    path = tmp_path / 'shared.lock'
    data = ''.join(f'package-{index}==1.0\n' for index in range(MAX_REQUIREMENTS_LOCK_PINS + 1)).encode()
    path.write_bytes(data)
    with pytest.raises(SharedPythonGraphError, match='too many roots'):
        _parse_lock(path, hashlib.sha256(data).hexdigest())
    with pytest.raises(SharedPythonGraphError, match='hash differs'):
        _parse_lock(path, '0' * 64)
