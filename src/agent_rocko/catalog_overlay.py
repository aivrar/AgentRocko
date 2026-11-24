"""Data-only validation shared by startup and the embedded stopped-app updater.

No installed product imports: the guardian embeds these exact bytes so recovery
also works when the old Linux image has been restored.
"""
import copy
import hashlib
import json
import re


def overlay_fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
        ensure_ascii=True, allow_nan=False).encode()).hexdigest()


def overlay_require(condition, message):
    if not condition:
        raise ValueError('Catalog overlay: ' + message)


def validate_overlay_receipt(receipt):
    overlay_require(isinstance(receipt, dict) and set(receipt) == {
        'schema', 'base_catalog_fingerprint', 'target_catalog_fingerprint',
        'added_component_ids', 'added_preset_ids', 'added_pack_ids', 'source_revision'},
        'invalid receipt fields')
    overlay_require(type(receipt['schema']) is int and receipt['schema'] == 1,
        'unsupported receipt schema')
    for key in ('base_catalog_fingerprint', 'target_catalog_fingerprint', 'source_revision'):
        overlay_require(isinstance(receipt[key], str) and re.fullmatch('[0-9a-f]{64}', receipt[key]),
            'invalid ' + key)
    for key in ('added_component_ids', 'added_preset_ids', 'added_pack_ids'):
        values = receipt[key]
        overlay_require(isinstance(values, list) and len(values) <= 128 and all(
            isinstance(v, str) and re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,127}', v)
            for v in values) and values == sorted(set(values)), 'invalid ' + key)
    overlay_require(any(receipt[key] for key in ('added_component_ids', 'added_preset_ids', 'added_pack_ids')),
        'empty catalog addition')
    return receipt


def catalog_overlay_base(catalog, component_request, receipt):
    """Return the exact immutable catalog, or refuse every unproved difference."""
    validate_overlay_receipt(receipt)
    overlay_require(overlay_fingerprint(catalog) == receipt['target_catalog_fingerprint'],
        'live catalog does not match receipt')
    overlay_require(receipt['base_catalog_fingerprint'] == component_request['catalog_fingerprint'],
        'receipt is not anchored to this immutable build')
    added = set(receipt['added_component_ids'])
    rows = catalog['components']
    overlay_require(len({r['id'] for r in rows}) == len(rows), 'duplicate component')
    overlay_require(added <= {r['id'] for r in rows}, 'added component is missing')
    selected = set().union(*(component_request.get(key, []) for key in (
        'selected_component_ids', 'resolved_component_ids', 'rootfs_component_ids')))
    overlay_require(not added & selected, 'addition is part of the immutable build')
    for row in rows:
        if row['id'] in added:
            overlay_require(row.get('install_method') != 'built_in'
                and row.get('default_installed') is False, 'addition is installed by default')
    base = copy.deepcopy(catalog)
    base['components'] = [r for r in base['components'] if r['id'] not in added]
    overlay_require(overlay_fingerprint(base) == receipt['base_catalog_fingerprint'],
        'retained components or shared groups changed')
    return base


def additive_overlay_receipt(before, after, component_request, *, previous=None,
        added_preset_ids=(), added_pack_ids=(), source_revision):
    """Review additions against the immutable base, including earlier additions."""
    base = catalog_overlay_base(before, component_request, previous) if previous else before
    overlay_require(overlay_fingerprint(base) == component_request['catalog_fingerprint'],
        'installed catalog is not the immutable base')
    old = {row['id']: row for row in before['components']}
    new = {row['id']: row for row in after['components']}
    overlay_require(all(new.get(key) == value for key, value in old.items()),
        'retained component removed or changed')
    overlay_require([r for r in after['components'] if r['id'] in old] == before['components'],
        'retained component order changed')
    receipt = dict(schema=1, base_catalog_fingerprint=overlay_fingerprint(base),
        target_catalog_fingerprint=overlay_fingerprint(after),
        added_component_ids=sorted(set(new) - {r['id'] for r in base['components']}),
        added_preset_ids=sorted(set(added_preset_ids) | set((previous or {}).get('added_preset_ids', []))),
        added_pack_ids=sorted(set(added_pack_ids) | set((previous or {}).get('added_pack_ids', []))),
        source_revision=source_revision)
    catalog_overlay_base(after, component_request, receipt)
    return receipt
