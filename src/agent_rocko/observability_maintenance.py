"""Explicit, atomic maintenance of legacy telemetry identity indexes.

Run while the app is stopped. Startup deliberately does not rebuild large indexes.
Only index definitions change; event rows, collector state and generation remain.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import stat
import time

from .observability import OBSERVABILITY_IDENTITY_FIELDS, OBSERVABILITY_STORE_SCHEMA_VERSION
from .observability_segments import SEGMENTED_STORE_VERSION


def maintain_identity_indexes(database_path: str | Path, *, timeout_seconds: int = 120) -> dict:
    """Replace known full indexes with NULL-excluding equivalents in one transaction.

    The SQL time budget bounds lock waits and rebuilding. Filesystem sync can
    finish later; a successful return always follows the durable commit.
    """
    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 600:
        raise ValueError("timeout_seconds must be an integer between 1 and 600")
    path = Path(database_path).absolute()
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("telemetry database must be an existing regular file")
    started = time.monotonic()
    deadline = started + timeout_seconds
    connection = sqlite3.connect(path.as_uri() + '?mode=rw', uri=True,
                                 isolation_level=None, timeout=timeout_seconds)
    changed = []
    try:
        connection.execute('PRAGMA trusted_schema=OFF')
        connection.execute('PRAGMA synchronous=FULL')
        connection.execute('PRAGMA temp_store=FILE')
        connection.execute('PRAGMA cache_size=-8192')
        connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        # Readers or another writer must leave before any index is replaced.
        connection.execute('BEGIN EXCLUSIVE')
        version = connection.execute('PRAGMA user_version').fetchone()[0]
        if version not in (OBSERVABILITY_STORE_SCHEMA_VERSION, SEGMENTED_STORE_VERSION):
            raise ValueError("telemetry schema is unsupported")
        if connection.execute('PRAGMA journal_mode').fetchone()[0].lower() != 'delete':
            raise ValueError("telemetry journal mode is unsupported")
        generation = connection.execute(
            'SELECT generation FROM observability_meta WHERE singleton=1').fetchone()
        if generation is None:
            raise ValueError("telemetry generation is missing")
        indexes = {row[1]: row for row in connection.execute('PRAGMA index_list(observability_events)')}
        pending = []
        # Check every definition before changing any index. Names come only from
        # the fixed product schema, never from database content or CLI input.
        for field in OBSERVABILITY_IDENTITY_FIELDS:
            name = 'observability_events_' + field
            row = indexes.get(name)
            definition = connection.execute(
                'SELECT sql FROM sqlite_schema WHERE type=? AND name=?', ('index', name)).fetchone()
            full = f'create index {name} on observability_events({field},sequence)'
            partial = full + f' where {field} is not null'
            sql = '' if definition is None else ' '.join(definition[0].lower().split())
            sql = sql.replace('create index if not exists ', 'create index ', 1)
            columns = [item[2] for item in connection.execute(f'PRAGMA index_info({name})')]
            if (row is None or row[2] or row[3] != 'c' or columns != [field, 'sequence']
                    or sql not in (full, partial) or bool(row[4]) != (sql == partial)):
                raise ValueError(f"unrecognized telemetry index definition: {name}")
            if not row[4]:
                pending.append((name, field))
        for name, field in pending:
            if time.monotonic() >= deadline:
                raise TimeoutError("telemetry index maintenance exceeded its SQL time budget")
            connection.execute(f'DROP INDEX {name}')
            connection.execute(f'CREATE INDEX {name} ON observability_events({field},sequence) '
                               f'WHERE {field} IS NOT NULL')
            changed.append(name)
        if time.monotonic() >= deadline:
            raise TimeoutError("telemetry index maintenance exceeded its SQL time budget")
        connection.execute('COMMIT')
        return dict(schema_version=version, generation=generation[0],
                    changed_indexes=changed, already_current=not changed,
                    seconds=round(time.monotonic() - started, 3))
    except BaseException:
        # Cancellation must not interrupt rollback or leave dropped indexes.
        connection.set_progress_handler(None, 0)
        if connection.in_transaction:
            connection.execute('ROLLBACK')
        raise
    finally:
        connection.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True, type=Path)
    parser.add_argument('--timeout-seconds', type=int, default=120)
    args = parser.parse_args()
    print(json.dumps(maintain_identity_indexes(args.database, timeout_seconds=args.timeout_seconds)))


if __name__ == '__main__':
    main()
