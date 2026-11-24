"""Every browser module import must have an explicit served static route."""
import ast
from pathlib import Path
import posixpath
import re


ROOT = Path(__file__).resolve().parents[2]


def test_all_relative_ui_module_dependencies_have_served_routes():
    tree = ast.parse((ROOT / 'src/agent_rocko/served_ui.py').read_text(encoding='utf-8'))
    declaration = next(node for node in tree.body if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == '_UI_ASSET_SPECS' for target in node.targets))
    routes = ast.literal_eval(declaration.value)
    missing = []
    pattern = re.compile(r'''(?:\bfrom\s+|\bimport\s*(?:\(\s*)?)["'](\./[^"']+)["']''')
    for route, (name, _kind) in routes.items():
        if not name.endswith('.js'):
            continue
        source = ROOT / 'src/agent_rocko/ui' / name
        assert source.is_file(), f'Missing served module: {name}'
        for dependency in pattern.findall(source.read_text(encoding='utf-8')):
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(route), dependency))
            if resolved not in routes:
                missing.append(f'{route} imports unserved {resolved}')
    assert not missing, '\n'.join(sorted(set(missing)))
