"""Run catalog consumers, including tests using helpers from another test module.

Usage: python -B scripts/test_api_examples.py [pytest arguments]
Use --list to inspect the selected modules without running tests.
"""
from pathlib import Path
import ast
import sys


def select_tests(root):
    tests = root / 'tests'
    paths = sorted(tests.rglob('test_*.py'))
    selected, dependencies = set(), {}
    for path in paths:
        source = path.read_text(encoding='utf-8-sig')
        if ('example' in path.stem or any(token in source for token in (
                'load_api_examples', 'api-examples-v1.json'))):
            selected.add(path)
        dependencies[path] = {
            node.module.rsplit('.', 1)[-1]
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.ImportFrom) and node.module
            and any('example' in alias.name for alias in node.names)
        }
    # Follow example helpers, not unrelated fixtures shared by those modules.
    # Never imports a test or starts AR while selecting.
    while True:
        names = {path.stem for path in selected}
        expanded = selected | {path for path, imports in dependencies.items() if imports & names}
        if expanded == selected:
            return sorted(str(path.relative_to(root)).replace('\\', '/') for path in selected)
        selected = expanded


if __name__ == '__main__':
    root = Path(__file__).resolve().parents[1]
    chosen = select_tests(root)
    if sys.argv[1:] == ['--list']:
        print('\n'.join(chosen))
    else:
        import pytest
        sys.dont_write_bytecode = True
        raise SystemExit(pytest.main(['-p', 'no:cacheprovider', *[str(root / p) for p in chosen], *sys.argv[1:]]))
