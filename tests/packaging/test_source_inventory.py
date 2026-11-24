"""Full-hash startup inventory stays deterministic and refuses unsafe inputs."""
import hashlib
import importlib.util
from pathlib import Path
import threading

import pytest

spec = importlib.util.spec_from_file_location('inventory_update',
    Path(__file__).resolve().parents[2] / 'packaging/linux/update_application_source.py')
update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update)


def test_parallel_and_serial_inventory_are_identical_and_hash_full_contents(tmp_path):
    source = tmp_path / 'src'
    source.mkdir()
    for index in range(39):
        member = source / str(index % 3) / f'{index}.py'
        member.parent.mkdir(exist_ok=True)
        member.write_bytes((str(index) * 1000).encode())
    (source / '__pycache__').mkdir()
    (source / '__pycache__/ignore.py').write_bytes(b'ignored')
    (source / 'ignore.pyc').write_bytes(b'ignored')
    expected = {p.relative_to(tmp_path).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in source.rglob('*.py') if '__pycache__' not in p.parts}
    serial = update.inventory(tmp_path, 'src', workers=1)
    assert serial == update.inventory(tmp_path, 'src', workers=4) == expected
    assert list(serial) == sorted(expected)
    (source / '0/0.py').write_bytes(b'changed contents')
    assert update.inventory(tmp_path, 'src', workers=4)['src/0/0.py'] != serial['src/0/0.py']


@pytest.mark.parametrize('directory', [False, True])
def test_parallel_inventory_refuses_links_even_in_ignored_directories(tmp_path, directory):
    source = tmp_path / 'src'
    source.mkdir()
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'file.py').write_bytes(b'outside')
    try:
        (source / ('__pycache__' if directory else 'file.py')).symlink_to(
            outside if directory else outside / 'file.py', target_is_directory=directory)
    except OSError:
        pytest.skip('Symbolic links require platform permission')
    with pytest.raises(ValueError, match='Link/reparse'):
        update.inventory(tmp_path, 'src', workers=4)


def test_inventory_bounds_concurrency_and_propagates_read_failure(tmp_path, monkeypatch):
    source = tmp_path / 'src'
    source.mkdir()
    for index in range(24):
        (source / str(index)).write_bytes(b'content')
    lock = threading.Lock()
    active = peak = 0
    digest = update.digest

    def checked(path):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            if path.name == '20':
                raise PermissionError('Unreadable test member')
            return digest(path)
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(update, 'digest', checked)
    with pytest.raises(PermissionError, match='Unreadable test member'):
        update.inventory(tmp_path, 'src', workers=3)
    assert 1 <= peak <= 3 and active == 0
    monkeypatch.setattr(update, 'MAX_FILES', 5)
    with pytest.raises(ValueError, match='Too many application files'):
        update.inventory(tmp_path, 'src', workers=2)


def test_startup_metrics_are_stderr_only_and_opt_in(tmp_path, monkeypatch, capsys):
    (tmp_path / 'src').mkdir()
    (tmp_path / 'src/app.py').write_bytes(b'app')
    update.inventory(tmp_path, 'src', workers=1)
    assert capsys.readouterr() == ('', '')
    monkeypatch.setattr(update, '_TRACE_STARTUP', True)
    update.inventory(tmp_path, 'src', workers=2)
    output = capsys.readouterr()
    assert output.out == '' and '"stage": "inventory"' in output.err
