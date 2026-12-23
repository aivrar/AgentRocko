"""Independent mixed-runtime requirements and bounded native-byte observation.

Required source and lock identities do not prove installed model payloads or an
immutable generation. Native observation covers executable bytes only, not
linked libraries, GPU behavior, or Python metadata. Callers retain those proofs.
"""

from __future__ import annotations

import hashlib
import json
import platform
import re
import stat
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .bounded_json import loads_bounded_json
from .optional_components import (
    OptionalComponentPlanner,
    optional_component_catalog_fingerprint,
)
from .rootfs_component_replacement import (
    MIXED_ROOTFS_COMPONENT_REPLACEMENT_SCHEMA_VERSION,
    _dependency_identities,
    validate_rootfs_component_replacement_request,
)
from .rootfs_dependency_identity import (
    _chain,
    _native_lock,
    _read,
    _source,
    collect_dependency_identities,
)
from .shared_dependency_graph import SharedPythonGraph


_MAX_LOCK_BYTES = 512 * 1024
_MAX_EXECUTABLE_BYTES = 16 * 1024 * 1024
_MAX_OBSERVATION_BYTES = _MAX_LOCK_BYTES + 4096
_REQUIREMENT = re.compile(r'([A-Za-z0-9][A-Za-z0-9._-]{0,127})==([^\s;]{1,128})')
_NATIVE_ID = 'system.media-core'
BUNDLED_SOURCE_RECEIPT_SCHEMA = 1


def validate_mixed_dependency_observation(value: Any) -> dict[str, Any]:
    """Validate detached report shape only, without asserting provenance."""
    if not isinstance(value, Mapping) or set(value) != {
        'dependency_identities', 'native_executables',
    }:
        raise ValueError('mixed dependency observation has invalid fields')
    identities = _dependency_identities(value['dependency_identities'])
    native_ids = {
        item['entry_id'] for item in identities if item['kind'] == 'native_lock'
    }
    if native_ids - {_NATIVE_ID}:
        raise ValueError('unsupported native dependency identity')
    rows = value['native_executables']
    if not isinstance(rows, list) or len(rows) > 2:
        raise ValueError('native executables must be a bounded array')
    detached: list[dict[str, Any]] = []
    keys: list[tuple[str, str]] = []
    for row in rows:
        if not isinstance(row, Mapping) or set(row) != {
            'entry_id', 'name', 'path', 'size_bytes', 'sha256',
        }:
            raise ValueError('native executable has invalid fields')
        name = row['name']
        if (
            row['entry_id'] != _NATIVE_ID
            or not isinstance(name, str)
            or name not in {'ffmpeg', 'ffprobe'}
            or row['path'] != '/usr/bin/' + name
        ):
            raise ValueError('unsupported native executable identity')
        size = row['size_bytes']
        if type(size) is not int or not 0 < size <= _MAX_EXECUTABLE_BYTES:
            raise ValueError('native executable size exceeds its bound')
        digest = row['sha256']
        if not isinstance(digest, str) or re.fullmatch(r'[0-9a-f]{64}', digest) is None:
            raise ValueError('native executable SHA-256 is invalid')
        keys.append((_NATIVE_ID, name))
        detached.append({
            'entry_id': _NATIVE_ID,
            'name': name,
            'path': '/usr/bin/' + name,
            'size_bytes': size,
            'sha256': digest,
        })
    expected_keys = [(_NATIVE_ID, 'ffmpeg'), (_NATIVE_ID, 'ffprobe')] if native_ids else []
    if keys != expected_keys:
        raise ValueError('native executable rows must exactly cover identities in sorted order')
    encoded = json.dumps(
        {'dependency_identities': identities, 'native_executables': detached},
        ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(',', ':'),
    ).encode('utf-8')
    if len(encoded) > _MAX_OBSERVATION_BYTES:
        raise ValueError('mixed dependency observation exceeds its byte bound')
    return json.loads(encoded)


def observe_system_media_core(group: Mapping[str, Any], *, repository_roots) -> str:
    """Verify system.media-core native executables against their locked digest on Linux x86_64."""
    target = group['target']
    if (sys.platform != 'linux' or platform.machine() != 'x86_64' or group['id'] != _NATIVE_ID
            or group['kind'] != 'system' or target['qualification_status'] != 'qualified'):
        raise ValueError('unsupported native dependency group')
    parts = _source(target['source']).split('/')
    path = next((p for p in (Path(r).resolve().joinpath(*parts) for r in repository_roots) if p.is_file()), None)
    if path is None:
        raise ValueError('native lock is unavailable')
    data = _read(path, _MAX_LOCK_BYTES)
    digest = hashlib.sha256(data).hexdigest()
    if target['ref'] != 'sha256:' + digest:
        raise ValueError('native lock differs from the catalog target')
    lock = loads_bounded_json(data, max_bytes=_MAX_LOCK_BYTES)
    _native_lock(lock, target)
    for row in lock['executables']:
        found = _read(Path('/usr/bin') / row['name'], _MAX_EXECUTABLE_BYTES)
        if len(found) != row['size_bytes'] or hashlib.sha256(found).hexdigest() != row['sha256']:
            raise ValueError('native executable differs from its lock')
    return digest


def _graph_lock(
    root: Path, owner: str, relative: Any, expected_sha256: Any,
) -> tuple[dict[str, str], bytes]:
    source = _source(relative)
    data = _read(root.joinpath(*source.split('/')), _MAX_LOCK_BYTES)
    digest = hashlib.sha256(data).hexdigest()
    if digest != expected_sha256:
        raise ValueError('shared Python lock bytes differ from the qualified graph')
    return {'owner_id': owner, 'relative_path': source, 'sha256': digest}, data


def _verify_requirements(
    component_request: Mapping[str, Any],
    *,
    catalog: Mapping[str, Any],
    graph: SharedPythonGraph,
    repository_root: Path,
    source_update_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    request = validate_rootfs_component_replacement_request(component_request)
    if request['schema_version'] != MIXED_ROOTFS_COMPONENT_REPLACEMENT_SCHEMA_VERSION:
        raise ValueError('mixed runtime requirements require schema version 2')
    planner = OptionalComponentPlanner(catalog)
    if optional_component_catalog_fingerprint(catalog) != request['catalog_fingerprint']:
        raise ValueError('current catalog differs from approved catalog fingerprint')
    plan = planner.plan(request['selected_component_ids'], expensive_work_confirmed=True)
    if list(plan['resolved_components']) != request['resolved_component_ids']:
        raise ValueError('current component closure differs from approved order')
    component_map = {item['id']: item for item in catalog['components']}
    components = [component_map[entry_id] for entry_id in plan['resolved_components']]
    for component in components:
        target = component['target']
        if (
            component['install_method'] not in {'built_in', 'managed_content', 'python_package', 'python_bundle', 'native_archive', 'donor_transfer', 'isolated_python'}
            or target['qualification_status'] != 'qualified'
            or (target['version'] is None and target['ref'] is None)
        ):
            raise ValueError('component lacks a qualified supported exact target')
        if component['install_method'] == 'donor_transfer' and component['compatibility']['environment'] != 'managed_content':
            raise ValueError('donor transfer dependency must be managed content')
    python_components = [
        item for item in components if item['install_method'] in {'python_package', 'python_bundle'}
    ]
    if [item['id'] for item in python_components] != request['rootfs_component_ids']:
        raise ValueError('approved rootfs components differ from Python component order')
    required_groups = sorted({
        group_id for component in components
        for group_id in component['shared_dependency_groups']
    })
    catalog_groups = {item['id']: item for item in catalog['shared_dependency_groups']}
    planned_groups = [item['id'] for item in plan['shared_dependency_groups']]
    if len(planned_groups) != len(set(planned_groups)) or sorted(planned_groups) != required_groups:
        raise ValueError('planned groups differ from the full dependency union')
    python_ids: list[str] = []
    native_groups: list[Mapping[str, Any]] = []
    for group_id in required_groups:
        group = catalog_groups[group_id]
        if group['target']['qualification_status'] != 'qualified':
            raise ValueError('dependency group is not qualified')
        if group['kind'] == 'python':
            python_ids.append(group_id)
        elif group['kind'] == 'system' and group_id == _NATIVE_ID:
            native_groups.append(group)
        else:
            raise ValueError('unsupported mixed runtime dependency group')
    if python_ids != request['shared_python_group_ids']:
        raise ValueError('approved Python groups differ from the dependency union')
    graph_plan = graph.plan(tuple(python_ids))
    if (
        graph_plan['execution_ready'] is not True
        or graph_plan['plan_digest'] != request['shared_python_plan_digest']
    ):
        raise ValueError('qualified Python graph differs from approved plan')
    root = Path(repository_root)
    if '..' in root.parts:
        raise ValueError('repository root contains parent traversal')
    root = root.absolute()
    if not stat.S_ISDIR(_chain(root).st_mode):
        raise ValueError('repository root must be a directory')
    assembly = graph.config['assembly']
    constraints, _ = _graph_lock(
        root, 'shared-python.constraints', assembly['constraints'],
        assembly['constraints_sha256'],
    )
    if graph_plan['constraints_sha256'] != constraints['sha256']:
        raise ValueError('graph plan constraints differ from actual constraints')
    locks = [constraints]
    lock_bytes: dict[str, bytes] = {}
    for group_id in python_ids:
        group = graph.groups.get(group_id)
        if group is None or group['qualification_status'] != 'qualified':
            raise ValueError('selected Python group is unavailable or unqualified')
        target = catalog_groups[group_id]['target']
        if (
            target['qualification_status'] != 'qualified'
            or target['source'] != group['roots_lock']
            or target['ref'] != 'sha256:' + group['roots_lock_sha256']
        ):
            raise ValueError('catalog Python target differs from qualified graph lock')
        row, data = _graph_lock(
            root, group_id, group['roots_lock'], group['roots_lock_sha256'],
        )
        locks.append(row)
        lock_bytes[group_id] = data
    if locks != request['exact_lock_hashes']:
        raise ValueError('actual ordered Python lock identities differ from approval')
    for component in python_components:
        candidates = [
            group_id for group_id in component['shared_dependency_groups']
            if group_id in lock_bytes
            and (
                component['id'] in graph.groups[group_id]['owners']
                if component['install_method'] == 'python_bundle'
                else tuple(graph.groups[group_id]['owners']) == (component['id'],)
            )
            and graph.groups[group_id]['roots_lock'] == component['target']['source']
        ]
        if len(candidates) != 1:
            raise ValueError('Python component requires exactly one narrow owned root')
        if component['install_method'] == 'python_bundle':
            if (
                not component['target']['version']
                or component['target']['ref'] != 'sha256:' + graph.groups[candidates[0]]['roots_lock_sha256']
            ):
                raise ValueError('Python bundle target differs from qualified root lock')
            # Graph construction validates every exact root against constraints;
            # lock_bytes above binds the entire same file, not one anchor package.
            continue
        try:
            lines = lock_bytes[candidates[0]].decode('utf-8').splitlines()
        except UnicodeError:
            raise ValueError('Python component root lock must be UTF-8') from None
        requirements = [line.strip() for line in lines if line.strip() and not line.strip().startswith('#')]
        if len(requirements) != 1 or _REQUIREMENT.fullmatch(requirements[0]) is None:
            raise ValueError('Python component root lock requires one exact requirement')
        if requirements[0].rsplit('==', 1)[1] != component['target']['version']:
            raise ValueError('Python component root version differs from qualified target')
    identities = collect_dependency_identities(root, components, native_groups)
    if source_update_context is not None:
        from .engine_source_updates import verified_engine_source_base_identities
        identities = verified_engine_source_base_identities(request, identities,
            source_update_context['receipt'], installed_build_id=source_update_context['installed_build_id'],
            immutable_request_file_sha256=source_update_context['immutable_request_file_sha256'],
            record_sha256=source_update_context['record_sha256'])
    if identities != request['dependency_identities']:
        raise ValueError('current dependency byte identities differ from approval')
    identity_map = {item['entry_id']: item for item in identities}
    executables: list[dict[str, Any]] = []
    for group in native_groups:
        identity = identity_map[group['id']]
        source = _source(identity['source'])
        data = _read(root.joinpath(*source.split('/')), _MAX_LOCK_BYTES)
        if hashlib.sha256(data).hexdigest() != identity['sha256']:
            raise ValueError('native lock changed after identity collection')
        lock = loads_bounded_json(data, max_bytes=_MAX_LOCK_BYTES)
        _native_lock(lock, group['target'])
        for row in lock['executables']:
            executables.append({
                'entry_id': group['id'],
                'name': row['name'],
                'path': row['path'],
                'size_bytes': row['size_bytes'],
                'sha256': row['sha256'],
            })
    executables.sort(key=lambda row: (row['entry_id'], row['name']))
    return validate_mixed_dependency_observation({
        'dependency_identities': identities,
        'native_executables': executables,
    })


def verify_mixed_dependency_requirements(
    component_request: Mapping[str, Any],
    *,
    catalog: Mapping[str, Any],
    graph: SharedPythonGraph,
    repository_root: Path,
) -> dict[str, Any]:
    """Rederive approved required bytes; this is not runtime observation.

    Catalog closure, Python roots, and source/lock bytes are independently
    checked. Native rows describe expected executable bytes from those locks.
    """
    try:
        return _verify_requirements(
            component_request, catalog=catalog, graph=graph,
            repository_root=repository_root,
        )
    except OSError:
        raise OSError('mixed runtime requirement files could not be read safely') from None
    except Exception as error:
        if isinstance(error, ValueError) and len(str(error)) <= 256:
            raise
        raise ValueError('mixed runtime catalog, graph, or requirement validation failed') from error


def observe_mixed_runtime_dependencies(
    component_request: Mapping[str, Any],
    *,
    catalog: Mapping[str, Any],
    graph: SharedPythonGraph,
    repository_root: Path,
    source_update_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify required identities and actual fixed Linux native executable bytes.

    This does not prove linked libraries, model payloads, GPU behavior, Python
    metadata, or immutable-generation ownership. No executable is launched.
    """
    if source_update_context is None:
        report = verify_mixed_dependency_requirements(
            component_request, catalog=catalog, graph=graph, repository_root=repository_root)
    else:
        report = _verify_requirements(component_request, catalog=catalog, graph=graph,
            repository_root=repository_root, source_update_context=source_update_context)
    if sys.platform != 'linux' or platform.machine() != 'x86_64':
        raise ValueError('mixed runtime observation requires Linux x86_64')
    for row in report['native_executables']:
        try:
            data = _read(Path('/usr/bin') / row['name'], _MAX_EXECUTABLE_BYTES)
        except OSError:
            raise OSError('required native executable could not be read safely') from None
        if len(data) != row['size_bytes'] or hashlib.sha256(data).hexdigest() != row['sha256']:
            raise ValueError('actual native executable bytes differ from approved requirements')
    return report


__all__ = [
    'validate_mixed_dependency_observation',
    'verify_mixed_dependency_requirements',
    'observe_mixed_runtime_dependencies',
]
