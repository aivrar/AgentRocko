import ast
from pathlib import Path


def test_notice_wording():
    inventory = (Path(__file__).resolve().parents[1] / 'runtime_update_inventory.py').read_text(encoding='utf-8')
    notices = [
        ast.literal_eval(value)
        for node in ast.walk(ast.parse(inventory)) if isinstance(node, ast.Dict)
        for key, value in zip(node.keys, node.values)
        if isinstance(key, ast.Constant) and key.value == 'notice'
    ]
    assert notices == [
        'Upstream metadata is for information only. A different revision is not always a newer or installable release. Review qualified packages before changing a runtime.'
    ]
