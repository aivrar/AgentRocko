"""The guardian's standard-library-only concatenated helper stays unambiguous."""
import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PARTS = ('src/agent_rocko/catalog_overlay.py', 'src/agent_rocko/source_tree_identity.py',
         'src/agent_rocko/engine_source_updates.py', 'packaging/linux/update_application_source.py')


def test_embedded_updater_has_no_shadowed_definitions_or_midstream_future_imports():
    owners, blocks = {}, []
    for relative in PARTS:
        text = (ROOT / relative).read_text(encoding='utf-8')
        tree = ast.parse(text)
        for statement in tree.body:
            assert not (isinstance(statement, ast.ImportFrom) and statement.module == '__future__')
            names = []
            if isinstance(statement, (ast.FunctionDef, ast.ClassDef)):
                names = [statement.name]
            elif isinstance(statement, (ast.Assign, ast.AnnAssign)):
                names = [node.id for node in ast.walk(statement) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)]
            for name in names:
                assert name not in owners, f'{relative} shadows {owners.get(name)}: {name}'
                owners[name] = relative
        blocks.append(text)
    scope = {'__name__': 'embedded_updater_test'}
    exec(compile('\n'.join(blocks), 'guardian_embedded_updater', 'exec'), scope)
    assert callable(scope['Installation']) and callable(scope['_tree_digest'])
    assert callable(scope['engine_source_overrides'])
