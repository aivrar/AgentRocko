"""Bounded metadata-only media filters and deterministic paging order."""
from __future__ import annotations

import math
import re
from collections.abc import Mapping

SORTS = ('newest', 'oldest', 'name', 'size')
NAME_PATHS = ('metadata.display_name', 'metadata.title', 'metadata.label', 'metadata.filename', 'provenance.descriptor.filename')
# ECMAScript trim characters: keep Python/SQLite selection aligned with the UI.
NAME_TRIM_CODEPOINTS = (9, 10, 11, 12, 13, 32, 160, 5760, *range(8192, 8203), 8232, 8233, 8239, 8287, 12288, 65279)
NAME_TRIM_CHARS = ''.join(map(chr, NAME_TRIM_CODEPOINTS))
_DIGEST_NAME = re.compile(r'(?:sha256:)?[a-f0-9]{16,64}(?:_[0-9]{5}_)?(?:\.[a-z0-9]{1,8})?', re.IGNORECASE | re.ASCII)


def media_name(manifest):
    for path in NAME_PATHS:
        value = getattr(manifest, path.split('.')[0])
        for part in path.split('.')[1:]:
            value = value.get(part) if isinstance(value, Mapping) else None
        if isinstance(value, str):
            value = value.strip(NAME_TRIM_CHARS)
            if value and not _DIGEST_NAME.fullmatch(value):
                return value[:1024]
    return manifest.artifact_id


def media_sort_key(manifest, sort):
    value = (manifest.created_at_ns if sort in ('newest', 'oldest') else
             manifest.size_bytes if sort == 'size' else media_name(manifest))
    return value, manifest.artifact_id


def _text(path):
    document = 'CAST(a.manifest_json AS TEXT)'
    return f"CASE WHEN json_type({document}, '$.{path}')='text' THEN json_extract({document}, '$.{path}') END"


def _name_sql(path):
    value = f"trim({_text(path)},char({','.join(map(str, NAME_TRIM_CODEPOINTS))}))"
    # Name intermediate strings rather than repeat json_extract/trim everywhere.
    return ("(SELECT CASE WHEN length(hex_stem) BETWEEN 16 AND 64 "
            "AND hex_stem NOT GLOB '*[^0-9a-f]*' AND "
            "(ext='' OR (length(ext) BETWEEN 2 AND 9 AND substr(ext,1,1)='.' "
            "AND substr(ext,2) NOT GLOB '*[^0-9a-z]*')) THEN NULL ELSE nullif(name,'') END "
            "FROM (SELECT *,CASE WHEN substr(stem,-7) GLOB '_[0-9][0-9][0-9][0-9][0-9]_' "
            "THEN substr(stem,1,length(stem)-7) ELSE stem END AS hex_stem FROM "
            "(SELECT name,CASE WHEN instr(token,'.')>0 THEN substr(token,1,instr(token,'.')-1) ELSE token END AS stem,"
            "CASE WHEN instr(token,'.')>0 THEN substr(token,instr(token,'.')) ELSE '' END AS ext FROM "
            "(SELECT name,CASE WHEN substr(lower(name),1,7)='sha256:' THEN substr(lower(name),8) ELSE lower(name) END AS token "
            f"FROM (SELECT {value} AS name)))))")


NAME_SQL = "substr(coalesce(" + ','.join(_name_sql(path) for path in NAME_PATHS) + ",a.artifact_id),1,1024)"


def media_sql_filters(*, source='', subdir='', prefix='', prompt_id='', since=None, sort='newest'):
    if sort not in SORTS:
        raise ValueError('media sort is invalid')
    for name, value in [('source', source), ('subdir', subdir), ('prefix', prefix), ('prompt_id', prompt_id)]:
        if not isinstance(value, str) or len(value.encode('utf-8')) > 512 or any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError(f'media {name} must be control-free text within 512 UTF-8 bytes')
    if subdir and (subdir.startswith('/') or '\\' in subdir or any(p in ('', '.', '..') for p in subdir.split('/'))):
        raise ValueError('media subdir must be a relative folder without traversal')
    predicates, parameters = [], []
    if source:
        predicates.append(f"instr(lower(coalesce({_text('producer')},'')), lower(?)) > 0")
        parameters.append(source)
    if prefix:
        predicates.append(f'substr({NAME_SQL},1,length(?)) = ? COLLATE BINARY')
        parameters.extend((prefix, prefix))
    if subdir:
        folder = f"coalesce({_text('provenance.descriptor.subfolder')},'')"
        predicates.append(f'({folder} = ? COLLATE BINARY OR substr({folder},1,length(?)+1) = ? COLLATE BINARY)')
        parameters.extend((subdir, subdir, subdir+'/'))
    if prompt_id:
        predicates.append(f"{_text('provenance.prompt_id')} = ? COLLATE BINARY")
        parameters.append(prompt_id)
    if since is not None:
        if isinstance(since, bool) or not isinstance(since, (int, float)) or not math.isfinite(since) or not 0 <= since <= 9_000_000_000:
            raise ValueError('media since must be a finite Unix timestamp within 0..9000000000')
        predicates.append('a.created_at_ns >= ?')
        parameters.append(int(since * 1_000_000_000))
    expression = NAME_SQL if sort == 'name' else 'a.size_bytes' if sort == 'size' else 'a.created_at_ns'
    direction = 'ASC' if sort in ('oldest', 'name') else 'DESC'
    return predicates, parameters, expression, direction
