"""The guardian qualifier qualifies the exe its own cargo commands built, wherever CARGO_TARGET_DIR points."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('qualify_guardian', ROOT / 'packaging/windows/qualify_guardian.py')
qualify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qualify)


def test_default_target_is_the_crate_folder():
    assert qualify.guardian_target_dir({}) == ROOT / 'native/windows_guardian/target'


def test_cargo_target_dir_is_honoured_absolute_and_relative(tmp_path):
    assert qualify.guardian_target_dir({'CARGO_TARGET_DIR': str(tmp_path)}) == tmp_path.resolve()
    assert qualify.guardian_target_dir({'CARGO_TARGET_DIR': 'build/g'}) == (ROOT / 'build/g').resolve()


def test_empty_cargo_target_dir_refuses():
    with pytest.raises(RuntimeError, match='must not be empty'):
        qualify.guardian_target_dir({'CARGO_TARGET_DIR': ' '})


def test_every_cargo_command_builds_where_the_exe_is_taken_from():
    text = (ROOT / 'packaging/windows/qualify_guardian.py').read_text('utf-8')
    assert text.count('"--target-dir",\n            str(TARGET_DIR),') == 3
    assert qualify.GUARDIAN == qualify.TARGET_DIR / 'release/agent-rocko-guardian.exe'


def test_an_earlier_exe_is_removed_before_the_build_and_a_target_triple_refuses(tmp_path):
    earlier = tmp_path / 'release/agent-rocko-guardian.exe'
    earlier.parent.mkdir()
    earlier.write_bytes(b'older guardian')
    with pytest.raises(RuntimeError, match='CARGO_BUILD_TARGET'):
        qualify.clear_guardian_output(earlier, {'CARGO_BUILD_TARGET': 'x86_64-pc-windows-msvc'})
    assert earlier.exists()
    qualify.clear_guardian_output(earlier, {})
    assert not earlier.exists()
    qualify.clear_guardian_output(earlier, {})  # nothing there is fine
    text = (ROOT / 'packaging/windows/qualify_guardian.py').read_text('utf-8')
    assert text.index('clear_guardian_output()') < text.index('cargo_test = _run(') < text.index('if not GUARDIAN.is_file()')
