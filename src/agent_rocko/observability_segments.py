"""Zero-copy telemetry segments coordinated by SQLite rollback transactions.

The original database remains the coordinator and retains its event rows. Up to
seven additional files share its generation and global sequence. File names are
derived locally, so moving the complete closed directory preserves the store.
"""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import stat


MAX_SEGMENTS = 8  # Below SQLite's default ten-attached-database limit.
SEGMENTED_STORE_VERSION = 2
DEFAULT_SEGMENT_BYTES = 128 * 1024**2
DEFAULT_SEGMENT_EVENTS = 100_000


class ObservabilityError(RuntimeError):
    """Invalid or unavailable normalized telemetry storage."""


def capacity_exhausted(message: str) -> ObservabilityError:
    """W19.5: the error an append gets once the store's budget or segment limit is reached.

    The same type and message as before; the mark lets the authority latch it and refuse later new rows without
    opening a write transaction (ObservabilityAuthority._capacity_refusal)."""
    error = ObservabilityError(message)
    error.capacity_exhausted = True
    return error


def create_event_tables(db: sqlite3.Connection, schema: str, identities: tuple[str, ...]) -> None:
    # Schema and column names are product constants, never request input.
    columns = ','.join(f'{name} TEXT' for name in identities)
    db.execute(f'''CREATE TABLE IF NOT EXISTS {schema}.observability_events (
        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id TEXT NOT NULL UNIQUE, event_sha256 TEXT NOT NULL,
        occurred_at_ns INTEGER NOT NULL, observed_at_ns INTEGER NOT NULL,
        domain TEXT NOT NULL, event_type TEXT NOT NULL, source_id TEXT NOT NULL,
        source_cursor TEXT NOT NULL, outcome TEXT NOT NULL, confidence TEXT NOT NULL,
        event_json BLOB NOT NULL, {columns}, UNIQUE(source_id,source_cursor))''')
    db.execute(f'CREATE INDEX IF NOT EXISTS {schema}.observability_events_time '
               'ON observability_events(occurred_at_ns,sequence)')
    db.execute(f'CREATE INDEX IF NOT EXISTS {schema}.observability_events_domain '
               'ON observability_events(domain,event_type,sequence)')
    for name in identities:
        # Do not rebuild legacy full indexes during startup.
        db.execute(f'CREATE INDEX IF NOT EXISTS {schema}.observability_events_{name} '
                   f'ON observability_events({name},sequence) WHERE {name} IS NOT NULL')


def initialize_segment_index(db: sqlite3.Connection) -> None:
    db.execute('''CREATE TABLE IF NOT EXISTS observability_segments (
        segment_id INTEGER PRIMARY KEY CHECK(segment_id BETWEEN 1 AND 7),
        first_sequence INTEGER NOT NULL CHECK(first_sequence > 0),
        last_sequence INTEGER NOT NULL,
        event_count INTEGER NOT NULL CHECK(event_count >= 0))''')


class TelemetrySegments:
    def __init__(self, path: Path, identities: tuple[str, ...], *, max_segments: int,
                 max_segment_bytes: int, max_total_bytes: int):
        self.path = path
        self.identities = identities
        self.max_segments = max_segments
        self.max_segment_bytes = max_segment_bytes
        self.max_total_bytes = max_total_bytes

    def path_for(self, number: int) -> Path:
        return self.path.with_name(f'{self.path.name}.segment-{number:04d}.sqlite3')

    @staticmethod
    def generation(db: sqlite3.Connection) -> str:
        row = db.execute('SELECT generation FROM main.observability_meta WHERE singleton=1').fetchone()
        if row is None:
            raise ObservabilityError('observability generation is missing')
        return str(row[0])

    def _attach(self, db: sqlite3.Connection, number: int, *, read_only: bool = False) -> str:
        path = self.path_for(number)
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ObservabilityError('observability segment must be a regular file')
        schema = f'obs{number}'
        # mode=rw must not silently create a replacement for missing history.
        db.execute(f'ATTACH DATABASE ? AS {schema}', (path.as_uri() + '?mode=rw',))
        journal = db.execute(f'PRAGMA {schema}.journal_mode').fetchone()[0]
        if journal not in {'delete', 'persist'}:
            raise ObservabilityError('observability segment requires rollback journaling')
        # Attached databases default to FULL. Synchronous mode cannot be changed
        # inside a transaction; reject a build lacking that durability default.
        if db.execute(f'PRAGMA {schema}.synchronous').fetchone()[0] < 2:
            raise ObservabilityError('observability segment requires FULL durability')
        if not read_only:
            if journal != 'persist':
                db.execute(f'PRAGMA {schema}.journal_mode=PERSIST')
            db.execute(f'PRAGMA {schema}.journal_size_limit=8388608')
        return schema

    def attach_existing(self, db: sqlite3.Connection, *, read_only: bool = False) -> list[str]:
        """Call after BEGIN: the main read/write lock pins the segment index."""
        rows = db.execute('SELECT * FROM main.observability_segments ORDER BY segment_id LIMIT 8').fetchall()
        version = db.execute('PRAGMA main.user_version').fetchone()[0]
        if len(rows) >= MAX_SEGMENTS or bool(rows) != (version == SEGMENTED_STORE_VERSION):
            raise ObservabilityError('observability segment index/version is inconsistent')
        tables = ['main']
        if not rows:
            return tables
        generation = self.generation(db)
        last = db.execute('SELECT sequence FROM main.observability_events ORDER BY sequence DESC LIMIT 1').fetchone()
        previous = 0 if last is None else int(last[0])
        counter = db.execute("SELECT seq FROM main.sqlite_sequence WHERE name='observability_events'").fetchone()
        if counter is not None:
            previous = max(previous, int(counter[0]))
        for number, row in enumerate(rows, 1):
            if (row['segment_id'] != number or row['first_sequence'] != previous + 1
                    or row['event_count'] < 1
                    or row['last_sequence'] != row['first_sequence'] + row['event_count'] - 1):
                raise ObservabilityError('observability segment sequence range is invalid')
            schema = self._attach(db, number, read_only=True) if read_only else self._attach(db, number)
            metadata = db.execute(f'SELECT generation,segment_id,first_sequence FROM {schema}.segment_identity').fetchall()
            if ([tuple(item) for item in metadata] != [(generation, number, row['first_sequence'])]
                    or db.execute(f'PRAGMA {schema}.user_version').fetchone()[0] != 1):
                raise ObservabilityError('observability segment identity does not match its index')
            bounds = db.execute(f'SELECT sequence FROM {schema}.observability_events ORDER BY sequence DESC LIMIT 1').fetchone()
            if bounds is None or bounds[0] != row['last_sequence']:
                raise ObservabilityError('observability segment high watermark is inconsistent')
            previous = row['last_sequence']
            tables.append(schema)
        return tables

    @staticmethod
    def bytes_used(db: sqlite3.Connection, schema: str) -> int:
        return (db.execute(f'PRAGMA {schema}.page_count').fetchone()[0]
                * db.execute(f'PRAGMA {schema}.page_size').fetchone()[0])

    def enforce_total_budget(self, db: sqlite3.Connection, tables: list[str]) -> None:
        if sum(self.bytes_used(db, name) for name in tables) > self.max_total_bytes:
            raise capacity_exhausted('observability aggregate storage budget is exhausted')

    def create_next(self, db: sqlite3.Connection, tables: list[str], sequence: int) -> str:
        if len(tables) >= self.max_segments:
            raise capacity_exhausted('observability segment capacity is exhausted; preserved history requires storage review')
        number = len(tables)
        path = self.path_for(number)
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            # A pre-commit interruption can leave an empty, unregistered file.
            # Attach recovers any hot journal before checking it. Never overwrite
            # or adopt a populated unregistered database.
            pass
        else:
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            if os.name != 'nt':
                directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        schema = self._attach(db, number)
        if (db.execute(f'SELECT 1 FROM {schema}.sqlite_schema LIMIT 1').fetchone() is not None
                or db.execute(f'PRAGMA {schema}.user_version').fetchone()[0] != 0):
            raise ObservabilityError('unregistered observability segment is not empty; refusing to overwrite it')
        create_event_tables(db, schema, self.identities)
        db.execute(f'CREATE TABLE {schema}.segment_identity (generation TEXT NOT NULL, '
                   'segment_id INTEGER NOT NULL, first_sequence INTEGER NOT NULL)')
        db.execute(f'INSERT INTO {schema}.segment_identity VALUES (?,?,?)',
                   (self.generation(db), number, sequence))
        db.execute(f'PRAGMA {schema}.user_version=1')
        db.execute('INSERT INTO main.observability_segments VALUES (?,?,?,0)',
                   (number, sequence, sequence - 1))
        # Older releases must refuse to open a multi-file store, not report only
        # the original file as complete history after a code rollback.
        db.execute(f'PRAGMA main.user_version={SEGMENTED_STORE_VERSION}')
        tables.append(schema)
        return schema

    def storage(self, db: sqlite3.Connection, tables: list[str], max_events: int) -> dict:
        sizes = [self.bytes_used(db, name) for name in tables]
        last = db.execute(f'SELECT sequence FROM {tables[-1]}.observability_events ORDER BY sequence DESC LIMIT 1').fetchone()
        active_count = 0 if last is None else int(last[0])
        if len(tables) > 1:
            active_count = int(db.execute('SELECT event_count FROM main.observability_segments '
                                          'ORDER BY segment_id DESC LIMIT 1').fetchone()[0])
        active_fraction = max(active_count / max_events, sizes[-1] / self.max_segment_bytes)
        total = sum(sizes)
        exhausted = total >= self.max_total_bytes or (len(tables) >= self.max_segments and active_fraction >= 1)
        warning = total >= self.max_total_bytes * 0.8 or (len(tables) >= self.max_segments and active_fraction >= 0.8)
        return {'database_bytes': total, 'max_database_bytes': self.max_total_bytes,
                'max_events': max_events, 'event_limit_scope': 'per_segment',
                'segment_count': len(tables), 'max_segments': self.max_segments,
                'active_segment_bytes': sizes[-1], 'max_segment_bytes': self.max_segment_bytes,
                'active_events_upper_bound': active_count,
                'capacity_pressure': 'exhausted' if exhausted else 'warning' if warning else 'normal',
                'next_append_may_roll_over': active_fraction >= 1 and len(tables) < self.max_segments,
                'retention_mode': 'bounded_segments_preserve_history' if self.max_segments > 1 or len(tables) > 1 else 'fail_closed_at_bound',
                'automatic_deletion': False}
