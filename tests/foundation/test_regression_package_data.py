from pathlib import Path
import tomllib

import pytest

from agent_rocko.self_build_static_qualification import _check_regression_package_data


def test_source_only_helper_fails_then_explicit_packaging_passes(tmp_path):
    tests = tmp_path / 'src/agent_rocko/self_build_tests'
    tests.mkdir(parents=True)
    (tests/'test_example.py').write_text('def test_value(): pass\n')
    (tests/'example.mjs').write_text('export const value = 1;\n')
    with pytest.raises(ValueError, match='missing from package-data'):
        _check_regression_package_data(tmp_path, {})
    config = {'tool': {'setuptools': {'package-data': {'agent_rocko': ['self_build_tests/*.mjs']}}}}
    _check_regression_package_data(tmp_path, config)
    config['tool']['setuptools']['exclude-package-data'] = {'agent_rocko': ['self_build_tests/*.mjs']}
    with pytest.raises(ValueError, match='missing from package-data'):
        _check_regression_package_data(tmp_path, config)


@pytest.mark.parametrize('package', ['agent_rocko.self_build_tests', '*'])
def test_subpackage_and_wildcard_declarations(tmp_path, package):
    tests = tmp_path / 'src/agent_rocko/self_build_tests'
    tests.mkdir(parents=True)
    (tests/'example.mjs').write_text('export const value = 1;\n')
    _check_regression_package_data(tmp_path, {'tool': {'setuptools': {'package-data': {package: ['*.mjs']}}}})


def test_current_regression_data_is_packaged():
    root = Path(__file__).resolve().parents[2]
    _check_regression_package_data(root, tomllib.loads((root/'pyproject.toml').read_text()))


def test_nested_helpers_and_generated_bytecode_directory_do_not_hide_packaging_gaps(tmp_path):
    tests = tmp_path / 'src/agent_rocko/self_build_tests'
    (tests / 'nested').mkdir(parents=True)
    (tests / '__pycache__').mkdir()
    (tests / '__pycache__/test_example.cpython-314.pyc').write_bytes(b'cached-bytecode')
    (tests / 'nested/example.mjs').write_text('export const value = 1;\n')
    with pytest.raises(ValueError, match='missing from package-data'):
        _check_regression_package_data(tmp_path, {})
    config = {'tool': {'setuptools': {'package-data': {
        'agent_rocko': ['self_build_tests/**/*.mjs']}}}}
    _check_regression_package_data(tmp_path, config)
