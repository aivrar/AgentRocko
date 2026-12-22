"""Data-only engine-source ownership and receipt checks for the source updater.

Libraries/native payloads keep their immutable identities. An approved source
revision may change only an existing image-owned engine source tree.
"""
import re


MAX_ENGINE_SOURCE_OVERRIDES = 4
ENGINE_SOURCE_SUFFIXES = frozenset({'.py', '.js', '.mjs', '.cjs', '.css', '.html', '.htm',
    '.json', '.yaml', '.yml', '.svg', '.txt', '.md', '.png', '.jpg', '.jpeg', '.webp', '.ico'})


def engine_source_require(condition, message):
    if not condition:
        raise ValueError('Engine source update: ' + message)


def engine_source_sha(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None


def engine_source_roots(component_request):
    rows = component_request.get('dependency_identities')
    engine_source_require(isinstance(rows, list) and len(rows) <= 128, 'invalid immutable identities')
    roots = {}
    seen = set()
    for row in rows:
        engine_source_require(isinstance(row, dict) and set(row) == {'entry_id', 'kind', 'source', 'sha256'},
            'invalid immutable identity')
        entry_id, source = row['entry_id'], row['source']
        engine_source_require(isinstance(entry_id, str) and re.fullmatch(r'[a-z][a-z0-9._-]{0,127}', entry_id)
            and entry_id not in seen and engine_source_sha(row['sha256']), 'invalid immutable owner')
        seen.add(entry_id)
        if row['kind'] != 'bundled_source' or not isinstance(source, str) or not source.startswith('engines/'):
            continue
        engine_source_require(len(source) <= 256 and len(source.split('/')) <= 8
            and all(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', part) for part in source.split('/')),
            'unsupported engine source root')
        roots[entry_id] = dict(row)
    engine_source_require(len(roots) <= MAX_ENGINE_SOURCE_OVERRIDES, 'too many engine source owners')
    return roots


def engine_source_path_owner(name, roots):
    engine_source_require(isinstance(name, str) and '\\' not in name and ':' not in name
        and '\0' not in name and not name.startswith('/'), 'invalid source path')
    parts = name.split('/')
    engine_source_require(all(part and part not in {'.', '..', '__pycache__', 'target', 'build',
        'models', 'weights', 'cache', 'venv'} and not part.startswith('.') for part in parts),
        'excluded source path')
    base = parts[-1].lower()
    engine_source_require(any(base.endswith(suffix) for suffix in ENGINE_SOURCE_SUFFIXES)
        and not base.startswith(('requirements', 'constraints'))
        and base not in {'setup.py', 'setup.cfg', 'pyproject.toml'}, 'dependency or native input requires its component updater')
    owners = [owner for owner, row in roots.items() if name.startswith(row['source'] + '/')]
    engine_source_require(len(owners) == 1, 'source path has no exact immutable owner')
    return owners[0]


def engine_source_overrides(component_request, digests):
    roots = engine_source_roots(component_request)
    engine_source_require(isinstance(digests, dict) and set(digests) == set(roots), 'incomplete source inventory')
    result = []
    for owner, row in sorted(roots.items()):
        current = digests[owner]
        engine_source_require(engine_source_sha(current), 'invalid current source identity')
        if current != row['sha256']:
            result.append({'entry_id': owner, 'source': row['source'],
                'base_sha256': row['sha256'], 'current_sha256': current})
    return result


def verified_engine_source_base_identities(component_request, observed, receipt, *,
        installed_build_id, immutable_request_file_sha256, record_sha256):
    """Return immutable dependency identities after proving the active source layer.

    The separately reported source_update_revision describes current code. This
    result preserves the qualified base's dependency observation, never its files.
    """
    expected = component_request['dependency_identities']
    roots = engine_source_roots(component_request)
    if not isinstance(receipt, dict) or receipt.get('base_build_id') != installed_build_id:
        engine_source_require(observed == expected, 'source differs without a current update receipt')
        return expected
    overrides = receipt.get('bundled_source_overrides', [])
    if not overrides:
        engine_source_require(overrides == [] and observed == expected, 'source differs from its receipt')
        return expected
    engine_source_require(type(receipt.get('schema')) is int and receipt['schema'] == 1
        and engine_source_sha(receipt.get('source_revision'))
        and engine_source_sha(record_sha256) and receipt.get('record_sha256') == record_sha256
        and engine_source_sha(immutable_request_file_sha256)
        and receipt.get('immutable_request_file_sha256') == immutable_request_file_sha256
        and receipt.get('dependency_install_performed') is False
        and receipt.get('rootfs_export_performed') is False, 'update receipt does not bind this runtime')
    engine_source_require(isinstance(overrides, list) and 1 <= len(overrides) <= MAX_ENGINE_SOURCE_OVERRIDES,
        'invalid source override count')
    replacements = {}
    for row in overrides:
        engine_source_require(isinstance(row, dict) and set(row) == {
            'entry_id', 'source', 'base_sha256', 'current_sha256'}, 'invalid source override')
        owner = row['entry_id']
        engine_source_require(isinstance(owner, str) and owner in roots and owner not in replacements, 'unknown or duplicate source owner')
        base = roots[owner]
        engine_source_require(row['source'] == base['source'] and row['base_sha256'] == base['sha256']
            and engine_source_sha(row['current_sha256']), 'override does not bind the immutable source')
        replacements[owner] = {**base, 'sha256': row['current_sha256']}
    engine_source_require([row['entry_id'] for row in overrides] == sorted(replacements), 'source owners are not ordered')
    engine_source_require(observed == [replacements.get(row['entry_id'], row) for row in expected],
        'current source or dependency bytes differ from the receipt')
    return expected


def load_engine_source_update_context(state_root, prefix, installed_build_id, immutable_request_file_sha256):
    """Read only this installation's bounded receipt and actual package RECORD."""
    import hashlib
    import json
    from pathlib import Path
    from agent_rocko.source_tree_identity import _read

    active = Path(state_root) / 'application-updates/active.json'
    if not active.exists() and not active.is_symlink():
        return None
    receipt = json.loads(_read(active, 8192))
    engine_source_require(isinstance(receipt, dict), 'invalid active source receipt')
    if receipt.get('base_build_id') != installed_build_id or receipt.get('bundled_source_overrides', []) == []:
        return None
    records = list((Path(prefix) / 'lib').glob('python*/site-packages/agent_rocko-*.dist-info/RECORD'))
    engine_source_require(len(records) == 1, 'installed package RECORD is ambiguous')
    return {'receipt': receipt, 'installed_build_id': installed_build_id,
        'immutable_request_file_sha256': immutable_request_file_sha256,
        'record_sha256': hashlib.sha256(_read(records[0], 4 * 1024 * 1024)).hexdigest()}
