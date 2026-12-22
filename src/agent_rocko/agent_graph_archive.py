"""Bounded, content-addressed graph snapshots for offline inspection and restore.

Loading reconstructs immutable graph data only. It never writes canonical events,
revives ownership, starts agents, or replaces an active graph authority.
"""
from __future__ import annotations

import json
import hashlib
import re
from collections.abc import Mapping

from .agent_graph_contracts import AgentGraphSnapshot
from .bounded_json import loads_bounded_json
from .harness_artifacts import (
    ImmutableHarnessArtifact, ImmutableHarnessArtifactStore, MAX_HARNESS_ARTIFACT_BYTES,
)

MAX_GRAPH_ARCHIVE_BYTES = 64 * 1024 * 1024
ARCHIVE_MEDIA_TYPE = 'application/vnd.agent-rocko.graph-archive+json'
PAGE_MEDIA_TYPE = 'application/octet-stream'


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False,
                      sort_keys=True, separators=(',', ':')).encode('utf-8')


def _fields(value, names):
    if not isinstance(value, Mapping) or set(value) != set(names):
        raise ValueError('graph archive fields are invalid')
    return value


def _budget(value):
    if type(value) is not int or not 1 <= value <= MAX_GRAPH_ARCHIVE_BYTES:
        raise ValueError('graph archive byte budget is invalid')
    return value


def _reference(value, media_type):
    _fields(value, ImmutableHarnessArtifact.__dataclass_fields__)
    reference = ImmutableHarnessArtifact(**value)
    digest = reference.sha256
    if (not isinstance(digest, str) or re.fullmatch('[0-9a-f]{64}', digest) is None
            or reference.artifact_id != 'sha256:' + digest
            or reference.relative_path != f'blobs/sha256/{digest[:2]}/{digest}'
            or reference.media_type != media_type
            or type(reference.size_bytes) is not int
            or not 1 <= reference.size_bytes <= MAX_HARNESS_ARTIFACT_BYTES):
        raise ValueError('graph archive artifact reference is invalid')
    return reference


class AgentGraphArchive:
    def __init__(self, artifacts: ImmutableHarnessArtifactStore):
        if not isinstance(artifacts, ImmutableHarnessArtifactStore):
            raise TypeError('graph archives require the managed artifact store')
        self.artifacts = artifacts

    def save(self, snapshot: AgentGraphSnapshot, *, max_bytes=MAX_GRAPH_ARCHIVE_BYTES,
             check_active=None):
        if not isinstance(snapshot, AgentGraphSnapshot):
            raise TypeError('snapshot must be a validated agent graph')
        budget = _budget(max_bytes)
        if check_active is not None and not callable(check_active):
            raise TypeError('archive activity check must be callable')
        if check_active is not None:
            check_active()
        def iter_pages():
            pending = bytearray()
            for chunk in snapshot.iter_json():
                if check_active is not None:
                    check_active()
                pending.extend(chunk)
                while len(pending) >= MAX_HARNESS_ARTIFACT_BYTES:
                    yield bytes(pending[:MAX_HARNESS_ARTIFACT_BYTES])
                    del pending[:MAX_HARNESS_ARTIFACT_BYTES]
            if pending:
                yield bytes(pending)

        planned_pages, total = [], 0
        digest = hashlib.sha256()
        for page_bytes in iter_pages():
            total += len(page_bytes)
            if total > budget:
                raise ValueError('graph archive exceeds its byte budget')
            digest.update(page_bytes)
            page_sha = hashlib.sha256(page_bytes).hexdigest()
            planned_pages.append(ImmutableHarnessArtifact(
                artifact_id='sha256:' + page_sha,
                sha256=page_sha,
                size_bytes=len(page_bytes),
                media_type=PAGE_MEDIA_TYPE,
                relative_path=f'blobs/sha256/{page_sha[:2]}/{page_sha}',
            ).as_dict())
        document = dict(schema_version=1, graph_id=snapshot.graph_id,
            revision=snapshot.revision, last_event_hash=snapshot.last_event_hash,
            graph_sha256=digest.hexdigest(), snapshot_bytes=total,
            pages=planned_pages)
        manifest = _json(document)
        if total + len(manifest) > budget:
            raise ValueError('graph archive exceeds its byte budget')
        if check_active is not None:
            check_active()
        pages = [self.artifacts.put_bytes(page_bytes, media_type=PAGE_MEDIA_TYPE)
                 for page_bytes in iter_pages()]
        if [page.as_dict() for page in pages] != planned_pages:
            raise ValueError('graph archive snapshot changed during save')
        if check_active is not None:
            check_active()
        return self.artifacts.put_bytes(manifest, media_type=ARCHIVE_MEDIA_TYPE)

    def load(self, reference: ImmutableHarnessArtifact, *, max_bytes=MAX_GRAPH_ARCHIVE_BYTES):
        budget = _budget(max_bytes)
        if not isinstance(reference, ImmutableHarnessArtifact):
            raise TypeError('archive must be a managed artifact reference')
        reference = _reference(reference.as_dict(), ARCHIVE_MEDIA_TYPE)
        if reference.size_bytes > budget:
            raise ValueError('graph archive manifest exceeds its byte budget')
        document = loads_bounded_json(self.artifacts.read(reference),
                                      max_bytes=MAX_HARNESS_ARTIFACT_BYTES)
        _fields(document, ('schema_version', 'graph_id', 'revision', 'last_event_hash',
                           'graph_sha256', 'snapshot_bytes', 'pages'))
        if type(document['schema_version']) is not int or document['schema_version'] != 1:
            raise ValueError('graph archive version is unsupported')
        if (type(document['snapshot_bytes']) is not int
                or not 1 <= document['snapshot_bytes'] <= budget
                or not isinstance(document['pages'], list)
                or not 1 <= len(document['pages']) <= MAX_GRAPH_ARCHIVE_BYTES // MAX_HARNESS_ARTIFACT_BYTES):
            raise ValueError('graph archive exceeds its byte budget')
        pages = [_reference(item, PAGE_MEDIA_TYPE) for item in document['pages']]
        if (sum(page.size_bytes for page in pages) != document['snapshot_bytes']
                or document['snapshot_bytes'] + reference.size_bytes > budget
                or any(page.size_bytes != MAX_HARNESS_ARTIFACT_BYTES for page in pages[:-1])):
            raise ValueError('graph archive size differs from its manifest')
        # Reconstruct only after validating the total size. The document and the
        # resulting graph occupy memory; this is bounded, not constant-memory.
        raw = bytearray()
        for page in pages:
            raw.extend(self.artifacts.read(page))
        if hashlib.sha256(raw).hexdigest() != document['graph_sha256']:
            raise ValueError('graph archive bytes do not match the canonical hash')
        snapshot = AgentGraphSnapshot.from_dict(loads_bounded_json(bytes(raw), max_bytes=budget))
        if (snapshot.sha256() != document['graph_sha256']
                or snapshot.graph_id != document['graph_id']
                or type(document['revision']) is not int
                or snapshot.revision != document['revision']
                or snapshot.last_event_hash != document['last_event_hash']):
            raise ValueError('graph archive canonical hash does not match')
        return snapshot

    def search(self, reference: ImmutableHarnessArtifact, *, query: str = '',
               after_id: str = '', limit: int = 50, max_bytes: int = MAX_GRAPH_ARCHIVE_BYTES):
        """Verify the complete archive, then return a bounded capsule search page."""
        if not isinstance(query, str) or len(query) > 256 or not isinstance(after_id, str) or len(after_id) > 256:
            raise ValueError('archive search text exceeds its bound')
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('archive search limit must be 1 to 100')
        snapshot = self.load(reference, max_bytes=max_bytes)
        needle = query.casefold()
        matches = [c for c in sorted(snapshot.capsules, key=lambda c: c.capsule_id)
                   if c.capsule_id > after_id and needle in '\n'.join(
                       (c.capsule_id, c.name, c.objective, c.status)).casefold()]
        page = matches[:limit]
        return dict(graph_id=snapshot.graph_id, revision=snapshot.revision,
                    capsules=[dict(capsule_id=c.capsule_id, name=c.name, objective=c.objective,
                                   status=c.status, session=c.session.as_dict()) for c in page],
                    has_more=len(matches) > limit,
                    next_cursor=page[-1].capsule_id if len(matches) > limit else None,
                    verified=True, work_started=False)


def main(argv=None):
    """Explicit offline commands; restored data is never activated as live work."""
    import argparse
    import os
    from pathlib import Path
    import stat
    import tempfile

    from .harness_artifacts import _fsync_directory

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('save', 'verify', 'restore', 'search'))
    parser.add_argument('--query', default='')
    parser.add_argument('--after-id', default='')
    parser.add_argument('--limit', type=int, default=50)
    parser.add_argument('--archive-root', required=True, type=Path)
    parser.add_argument('--input', required=True, type=Path,
                        help='Snapshot JSON for save; artifact reference JSON for verify/restore.')
    parser.add_argument('--output', type=Path, help='New file; existing files are never overwritten.')
    parser.add_argument('--max-bytes', type=int, default=MAX_GRAPH_ARCHIVE_BYTES,
                        help='Archive byte budget including manifest, up to 67108864 bytes.')
    args = parser.parse_args(argv)
    try:
        budget = _budget(args.max_bytes)
        if args.action in {'save', 'restore'} and args.output is None:
            raise ValueError('save and restore require an output file')
        if args.action in {'verify', 'search'} and args.output is not None:
            raise ValueError('verify and search do not write an output file')
        if args.output is not None and (args.output.exists() or args.output.is_symlink()):
            raise FileExistsError('output already exists')
        if args.input.is_symlink():
            raise ValueError('input must be a regular file, not a symlink')
        limit = budget if args.action == 'save' else MAX_HARNESS_ARTIFACT_BYTES

        def validate_input(fd):
            metadata = os.fstat(fd)
            if not stat.S_ISREG(metadata.st_mode) or not 1 <= metadata.st_size <= limit:
                raise ValueError('input file exceeds its size or type bound')

        if hasattr(os, 'O_NOFOLLOW') and hasattr(os, 'O_NONBLOCK'):
            fd = os.open(args.input, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                validate_input(fd)
                source = os.fdopen(fd, 'rb')
            except BaseException:
                os.close(fd)
                raise
            with source:
                data = source.read(limit + 1)
        else:
            with args.input.open('rb') as source:
                validate_input(source.fileno())
                data = source.read(limit + 1)
        document = loads_bounded_json(data, max_bytes=limit)
        if args.action != 'save' and not args.archive_root.is_dir():
            raise ValueError('archive root is missing')
        archive = AgentGraphArchive(ImmutableHarnessArtifactStore(args.archive_root, read_only=args.action != 'save'))
        if args.action == 'search':
            print(json.dumps(archive.search(_reference(document, ARCHIVE_MEDIA_TYPE),
                query=args.query, after_id=args.after_id, limit=args.limit, max_bytes=budget), ensure_ascii=False))
            return 0
        if args.action == 'save':
            snapshot = AgentGraphSnapshot.from_dict(document)
            reference = archive.save(snapshot, max_bytes=budget)
            output_chunks = (_json(reference.as_dict()),)
        else:
            reference = _reference(document, ARCHIVE_MEDIA_TYPE)
            snapshot = archive.load(reference, max_bytes=budget)
            output_chunks = snapshot.iter_json() if args.action == 'restore' else ()
        if args.output is not None:
            # Publish a complete synchronized file without replacing any target.
            with tempfile.NamedTemporaryFile(dir=args.output.parent, delete=False) as output:
                temporary = Path(output.name)
                try:
                    for chunk in output_chunks:
                        output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                except BaseException:
                    output.close()
                    temporary.unlink(missing_ok=True)
                    raise
            try:
                os.link(temporary, args.output)
                _fsync_directory(args.output.parent)
            finally:
                temporary.unlink(missing_ok=True)
        print(json.dumps(dict(action=args.action, graph_id=snapshot.graph_id,
            revision=snapshot.revision, graph_sha256=snapshot.sha256(),
            capsules=len(snapshot.capsules), archive=reference.as_dict(),
            work_started=False), sort_keys=True))
        return 0
    except (OSError, TypeError, ValueError) as error:
        parser.exit(2, f'Graph archive: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
