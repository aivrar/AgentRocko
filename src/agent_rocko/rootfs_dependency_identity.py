"""Byte identities for caller-reviewed runtime dependencies.

These identities prove neither an installed immutable generation nor installed
payloads or native binaries. Managed and native identities hash required lock
manifests only; no referenced payload or executable is read or executed.
"""

from __future__ import annotations

import hashlib
import re
import stat
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .bounded_json import loads_bounded_json
from .component_packs import ComponentPackError, validate_component_pack_lock
from .qualified_native_component import (
    QualifiedNativeComponentError,
    validate_qualified_native_component_lock,
)


from .source_tree_identity import (
    MAX_COMPONENT_INPUTS as MAX_COMPONENT_INPUTS,
    MAX_NATIVE_INPUTS as MAX_NATIVE_INPUTS,
    MAX_OUTPUT_IDENTITIES as MAX_OUTPUT_IDENTITIES,
    MAX_SOURCE_CHARS as MAX_SOURCE_CHARS,
    MAX_TREE_ENTRIES as MAX_TREE_ENTRIES,
    MAX_TREE_FILES as MAX_TREE_FILES,
    MAX_TREE_DEPTH as MAX_TREE_DEPTH,
    MAX_SOURCE_FILE_BYTES as MAX_SOURCE_FILE_BYTES,
    MAX_TREE_BYTES as MAX_TREE_BYTES,
    MAX_LOCK_BYTES as MAX_LOCK_BYTES,
    MAX_TEXT_CHARS as MAX_TEXT_CHARS,
    MAX_EXECUTABLE_BYTES as MAX_EXECUTABLE_BYTES,
    _text as _text,
    _source as _source,
    _stat as _stat,
    _chain as _chain,
    _identity as _identity,
    _read as _read,
    _tree_digest as _tree_digest,
)


def _native_lock(value: Any, target: Mapping[str, Any]) -> None:
    fields = {'schema_version', 'platform', 'distribution', 'package', 'executables', 'qualification_evidence'}
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError('unsupported native lock fields')
    if (
        type(value['schema_version']) is not int or value['schema_version'] != 1
        or value['platform'] != 'linux-x86_64'
        or value['distribution'] != 'ubuntu-24.04'
    ):
        raise ValueError('unsupported native lock format')
    package = value['package']
    if not isinstance(package, dict) or set(package) != {'name', 'version'} or package['name'] != 'ffmpeg':
        raise ValueError('unsupported native package')
    version = _text(package['version'])
    if not re.fullmatch(r'(?:[0-9]+:)?[^:\s]+', version) or version.split(':')[-1] != target.get('version'):
        raise ValueError('native package version differs from target')
    rows = value['executables']
    if not isinstance(rows, list) or len(rows) != 2:
        raise ValueError('native lock requires ffmpeg and ffprobe')
    names: set[str] = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'name', 'path', 'version_line', 'size_bytes', 'sha256'}:
            raise ValueError('unsupported native executable fields')
        name = _text(row['name'])
        if name not in {'ffmpeg', 'ffprobe'} or name in names or row['path'] != '/usr/bin/' + name:
            raise ValueError('unsafe or duplicate native executable')
        names.add(name)
        _text(row['version_line'])
        if type(row['size_bytes']) is not int or not 0 < row['size_bytes'] <= MAX_EXECUTABLE_BYTES:
            raise ValueError('invalid native executable size')
        if not isinstance(row['sha256'], str) or not re.fullmatch(r'[0-9a-f]{64}', row['sha256']):
            raise ValueError('invalid native executable digest')
    _source(value['qualification_evidence'])


def collect_dependency_identities(
    repository_root: Path,
    components: Sequence[Mapping[str, Any]],
    native_groups: Sequence[Mapping[str, Any]],
) -> list[dict[str, str]]:
    """Collect detached identities; callers retain lifecycle proof responsibility.

    The source tree must remain stable during collection. Metadata checks reject
    observed changes; this is not an atomic snapshot of a concurrently writable
    repository. Lock digests are not evidence of installed content or binaries.
    """
    root = Path(repository_root)
    if '..' in root.parts:
        raise ValueError('repository root contains parent traversal')
    root = root.absolute()
    if not stat.S_ISDIR(_chain(root).st_mode):
        raise ValueError('repository root must be a directory')
    for values, limit in ((components, MAX_COMPONENT_INPUTS), (native_groups, MAX_NATIVE_INPUTS)):
        if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
            raise ValueError('dependency inputs must be sequences')
        if len(values) > limit:
            raise ValueError('dependency input exceeds bound')
    seen_ids: set[str] = set()
    seen_sources: set[str] = set()
    result: list[dict[str, str]] = []
    for values, native in ((components, False), (native_groups, True)):
        for item in values:
            if not isinstance(item, Mapping):
                raise ValueError('dependency record must be a mapping')
            entry_id = _text(item.get('id'))
            if entry_id in seen_ids:
                raise ValueError('duplicate dependency ID')
            seen_ids.add(entry_id)
            target = item.get('target')
            if not isinstance(target, Mapping) or target.get('qualification_status') != 'qualified':
                raise ValueError('dependency target is not qualified')
            if native:
                if item.get('kind') != 'system' or entry_id != 'system.media-core':
                    raise ValueError('unsupported native dependency format')
                kind = 'native_lock'
            else:
                method = item.get('install_method')
                if method in {'python_package', 'python_bundle'}:
                    continue
                if method not in {'built_in', 'managed_content', 'native_archive', 'donor_transfer', 'isolated_python'}:
                    raise ValueError('unsupported component method')
                if method == 'donor_transfer' and item.get('compatibility', {}).get('environment') != 'managed_content':
                    raise ValueError('donor transfer dependency must be managed content')
                kind = {
                    'built_in': 'bundled_source',
                    'managed_content': 'managed_content_lock',
                    'donor_transfer': 'managed_content_lock',
                    'native_archive': 'native_archive_lock',
                    'isolated_python': 'managed_content_lock',
                }[method]
            source = _source(target.get('source'))
            if source in seen_sources:
                raise ValueError('duplicate output source path')
            seen_sources.add(source)
            if len(result) >= MAX_OUTPUT_IDENTITIES:
                raise ValueError('output identities exceed bound')
            path = root.joinpath(*source.split('/'))
            if kind == 'bundled_source':
                digest = _tree_digest(path)
            else:
                data = _read(path, MAX_LOCK_BYTES)
                digest = hashlib.sha256(data).hexdigest()
                value = loads_bounded_json(data, max_bytes=MAX_LOCK_BYTES)
                if native:
                    if target.get('ref') != 'sha256:' + digest:
                        raise ValueError('native lock digest differs from target ref')
                    _native_lock(value, target)
                elif kind == 'native_archive_lock':
                    try:
                        lock = validate_qualified_native_component_lock(value)
                    except QualifiedNativeComponentError:
                        raise ValueError('invalid qualified native archive lock') from None
                    if (
                        lock.component_id != entry_id
                        or lock.target_version != target.get('version')
                        or lock.target_ref != target.get('ref')
                    ):
                        raise ValueError('native archive lock differs from component target')
                else:
                    try:
                        lock = validate_component_pack_lock(value)
                    except ComponentPackError:
                        raise ValueError('invalid managed content lock') from None
                    if (
                        lock['entry_id'] != entry_id
                        or lock['entry_category'] != 'component'
                        or lock['activation'] != ('isolated_python_runtime' if method == 'isolated_python' else 'managed_content_view')
                        or lock['version'] != target.get('version')
                        or lock['ref'] != target.get('ref')
                    ):
                        raise ValueError('managed content lock differs from component target')
            result.append({'entry_id': entry_id, 'kind': kind, 'source': source, 'sha256': digest})
    return sorted(result, key=lambda row: row['entry_id'])
