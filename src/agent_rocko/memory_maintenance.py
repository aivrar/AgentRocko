"""Opt-in policy archival on the existing clock, with one atomic bounded pass.

Policy revisions consume the existing memory byte/revision budget. Scheduling
state and note archival commit in the same database transaction. No model,
confidence decay, physical deletion, new clock or unbounded queue is involved.
"""
from datetime import datetime, timezone
import hashlib
import json
import time

from .capsule_memory import (_id, _integer, _text, _encoded, _digest,
    MemoryConflict, MemoryCapacityError, MemoryRevisionSizeError, MAX_REVISIONS)
from .memory_cleanup import cleanup_archive

DEFAULT_POLICY = dict(enabled=False, attention='expired', max_confidence=None, interval_seconds=3600, batch_size=4)
MAX_POLICIES = 128
STOP_RESERVE_BYTES = 2048


def stop_reserve(connection):
    """Reserve one bounded final revision for each enabled policy's stop action."""
    count = connection.execute('SELECT COUNT(*) FROM cleanup_policies WHERE next_due_ms IS NOT NULL').fetchone()[0]
    return dict(reserved_bytes=count * STOP_RESERVE_BYTES, reserved_revisions=count)


def check_capacity(connection, store, additional_bytes, *, enabled_delta=0):
    capacity = connection.execute('SELECT bytes,revisions FROM capacity WHERE singleton=1').fetchone()
    reserve = stop_reserve(connection)
    if (capacity['bytes'] + additional_bytes + reserve['reserved_bytes'] + enabled_delta * STOP_RESERVE_BYTES > store.max_retained_bytes
            or capacity['revisions'] + 1 + reserve['reserved_revisions'] + enabled_delta > MAX_REVISIONS):
        raise MemoryCapacityError('Memory retention is full; space for stopping enabled policies remains reserved')


def migrate(connection, *, begin_immediate=None):
    # Additive private tables leave the base memory schema readable by rollback
    # versions. They never reinterpret or rewrite a retained note revision.
    count = connection.execute("SELECT COUNT(*) FROM sqlite_schema WHERE type='table' AND name IN ('cleanup_policies','cleanup_policy_revisions','cleanup_runs')").fetchone()[0]
    if count == 3:
        return
    if count != 0:raise RuntimeError('Cleanup policy schema is incomplete')
    if begin_immediate is not None:
        begin_immediate(connection)
    else:
        connection.execute('BEGIN IMMEDIATE')
    try:
        count = connection.execute("SELECT COUNT(*) FROM sqlite_schema WHERE type='table' AND name IN ('cleanup_policies','cleanup_policy_revisions','cleanup_runs')").fetchone()[0]
        if count == 0:
            connection.execute('''CREATE TABLE cleanup_policy_revisions (
                capsule_id TEXT NOT NULL, revision INTEGER NOT NULL, command_id TEXT NOT NULL UNIQUE,
                request_sha256 TEXT NOT NULL, document BLOB NOT NULL CHECK(length(document)<=2048),
                sha256 TEXT NOT NULL, PRIMARY KEY(capsule_id,revision))''')
            connection.execute('''CREATE TABLE cleanup_policies (
                capsule_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, next_due_ms INTEGER,
                last_run BLOB CHECK(length(last_run)<=8192), last_run_sha256 TEXT)''')
            connection.execute('CREATE INDEX cleanup_due ON cleanup_policies(next_due_ms,capsule_id) WHERE next_due_ms IS NOT NULL')
            connection.execute('''CREATE TABLE cleanup_runs (
                sequence INTEGER PRIMARY KEY, capsule_id TEXT NOT NULL, policy_revision INTEGER NOT NULL,
                due_ms INTEGER NOT NULL, document BLOB NOT NULL CHECK(length(document)<=8192), sha256 TEXT NOT NULL,
                UNIQUE(capsule_id,policy_revision,due_ms))''')
            connection.execute('CREATE INDEX cleanup_runs_owner ON cleanup_runs(capsule_id,sequence)')
        elif count != 3:raise RuntimeError('Cleanup policy schema is incomplete')
        connection.commit()
    except BaseException:
        connection.rollback(); raise


def validate_policy(value):
    if type(value) is not dict or set(value) not in (set(DEFAULT_POLICY), set(DEFAULT_POLICY)-{'max_confidence'}):
        raise ValueError('Automatic cleanup needs enabled, attention, max_confidence, interval_seconds and batch_size')
    value={'max_confidence':None,**value}
    if type(value['enabled']) is not bool or value['attention'] not in ('expired','invalidated','low_confidence'):
        raise ValueError('Choose an explicit cleanup mode and enabled flag')
    _integer(value['interval_seconds'], 'interval_seconds', 60, 86400)
    _integer(value['batch_size'], 'batch_size', 1, 8)
    confidence=value['max_confidence']
    if value['attention']=='low_confidence':
        if type(confidence) not in (int,float) or not 0<=confidence<=1:
            raise ValueError('Low-confidence cleanup needs a finite ceiling from 0 to 1')
    elif confidence is not None:
        raise ValueError('Confidence ceiling applies only to low-confidence cleanup')
    return dict(value)


def _record(row):
    if row is None: raise RuntimeError('Cleanup policy revision is missing')
    raw=row['document']
    if type(raw) is not bytes or len(raw)>2048 or _digest(raw)!=row['sha256']:
        raise RuntimeError('Cleanup policy failed integrity verification')
    value=json.loads(raw)
    if (type(value) is not dict or set(value)!={'schema_version','capsule_id','revision','policy','actor','updated_at'}
            or value['schema_version']!=1 or type(value['schema_version']) is not int
            or value['capsule_id']!=row['capsule_id'] or value['revision']!=row['revision'] or _encoded(value)!=raw):
        raise RuntimeError('Cleanup policy identity differs')
    _id(value['capsule_id'],'capsule_id'); _integer(value['revision'],'revision',1,MAX_REVISIONS)
    _text(value['actor'],'actor',256); _text(value['updated_at'],'updated_at',64)
    if validate_policy(value['policy'])!=value['policy']:raise RuntimeError('Cleanup policy is not canonical')
    return {**value,'sha256':row['sha256']}


def _current(connection, capsule_id):
    state=connection.execute('SELECT * FROM cleanup_policies WHERE capsule_id=?',(capsule_id,)).fetchone()
    if state is None: return None,None
    record=_record(connection.execute('SELECT * FROM cleanup_policy_revisions WHERE capsule_id=? AND revision=?',
        (capsule_id,state['revision'])).fetchone())
    if record['policy']['enabled'] != (state['next_due_ms'] is not None):
        raise RuntimeError('Cleanup policy schedule differs from its authority')
    return state,record


def read_policy(*, store, capsule_id, check, before_sequence=0):
    _id(capsule_id,'capsule_id'); check()
    _integer(before_sequence,'before_sequence',0,MAX_REVISIONS)
    with store._connect(check=check, capsule_id=capsule_id, create=False) as connection:
        if connection is None:
            return dict(schema_version=1,capsule_id=capsule_id,record=None,
                policy=dict(DEFAULT_POLICY),revision=0,next_due_ms=None,
                last_run=None,runs=[],next_before_sequence=None,automatic_deletion=False)
        connection.execute('BEGIN')
        try:
            state,record=_current(connection,capsule_id)
            last=None
            if state is not None and state['last_run'] is not None:
                raw=state['last_run']
                if type(raw) is not bytes or len(raw)>8192 or _digest(raw)!=state['last_run_sha256']:
                    raise RuntimeError('Cleanup result failed integrity verification')
                last=json.loads(raw)
            rows=connection.execute('''SELECT sequence,policy_revision,due_ms,
                CASE WHEN length(document)<=8192 THEN document END AS document,sha256 FROM cleanup_runs
                WHERE capsule_id=? AND sequence<? ORDER BY sequence DESC LIMIT 9''',
                (capsule_id,before_sequence or MAX_REVISIONS+1)).fetchall()
            runs=[]
            for row in rows[:8]:
                raw=row['document']
                if type(raw) is not bytes or _digest(raw)!=row['sha256']:raise RuntimeError('Cleanup run failed integrity verification')
                run=json.loads(raw)
                if (run['capsule_id']!=capsule_id or run['policy_revision']!=row['policy_revision'] or run['due_ms']!=row['due_ms']
                        or _encoded(run)!=raw):raise RuntimeError('Cleanup run identity differs')
                authority = _record(connection.execute('SELECT * FROM cleanup_policy_revisions WHERE capsule_id=? AND revision=?',
                    (capsule_id, row['policy_revision'])).fetchone())
                if run['policy_sha256'] != authority['sha256']:raise RuntimeError('Cleanup run policy identity differs')
                runs.append(dict(sequence=row['sequence'],sha256=row['sha256'],**run))
            check()
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        return dict(schema_version=1,capsule_id=capsule_id,record=record,
            policy=dict(DEFAULT_POLICY) if record is None else record['policy'],
            revision=0 if record is None else record['revision'], next_due_ms=None if state is None else state['next_due_ms'],
            last_run=last,runs=runs,next_before_sequence=rows[7]['sequence'] if len(rows)>8 else None,automatic_deletion=False)


def save_policy(*, store, capsule_id, policy, expected_revision, command_id, actor, check, now_ms=None):
    _id(capsule_id,'capsule_id');_id(command_id,'command_id');_text(actor,'actor',256)
    _integer(expected_revision,'expected_revision',0,MAX_REVISIONS); policy=validate_policy(policy)
    now_ms=time.time_ns()//1000000 if now_ms is None else _integer(now_ms,'now_ms',0,253402300799999)
    request_hash=_digest(_encoded(dict(capsule_id=capsule_id,policy=policy,expected_revision=expected_revision,actor=actor)))
    check()
    with store._connect(check=check, capsule_id=capsule_id, create=True) as connection:
        store._begin_immediate(connection, check)
        try:
            old=connection.execute('SELECT * FROM cleanup_policy_revisions WHERE command_id=?',(command_id,)).fetchone()
            if old is not None:
                if old['request_sha256']!=request_hash:raise MemoryConflict('Cleanup command changed; use its original request')
                record=_record(old);check();connection.commit()
                return dict(record=record,replayed=True)
            state,current=_current(connection,capsule_id)
            if (0 if current is None else current['revision'])!=expected_revision:
                raise MemoryConflict('Cleanup policy changed; reload before saving')
            record=dict(schema_version=1,capsule_id=capsule_id,revision=expected_revision+1,policy=policy,actor=actor,
                updated_at=datetime.now(timezone.utc).isoformat())
            raw=_encoded(record)
            if (len(raw)>2048 or (state is None and connection.execute('SELECT COUNT(*) FROM cleanup_policies').fetchone()[0]>=MAX_POLICIES)):
                raise MemoryCapacityError('Memory policy retention is full; no policy changed')
            enabled_delta = int(policy['enabled']) - int(current is not None and current['policy']['enabled'])
            check_capacity(connection, store, len(raw), enabled_delta=enabled_delta)
            if enabled_delta >= 0 and hasattr(store, 'check_capsule_quota'):
                store.check_capsule_quota(connection, capsule_id, len(raw), is_new_record=False)
            digest=_digest(raw)
            connection.execute('INSERT INTO cleanup_policy_revisions VALUES(?,?,?,?,?,?)',
                (capsule_id,record['revision'],command_id,request_hash,raw,digest))
            connection.execute('''INSERT INTO cleanup_policies VALUES(?,?,?,NULL,NULL) ON CONFLICT(capsule_id)
                DO UPDATE SET revision=excluded.revision,next_due_ms=excluded.next_due_ms''',
                (capsule_id,record['revision'],now_ms+policy['interval_seconds']*1000 if policy['enabled'] else None))
            connection.execute('UPDATE capacity SET bytes=bytes+?,revisions=revisions+1 WHERE singleton=1',(len(raw),))
            check();connection.commit()
            return dict(record={**record,'sha256':digest},replayed=False)
        except BaseException:
            connection.rollback();raise


def _finish(connection, record, now_ms, result, *, expected_due_ms=None):
    raw=_encoded(dict(policy_revision=record['revision'],observed_at_ms=now_ms,**result))
    if len(raw)>8192:raise ValueError('Cleanup result exceeds its bound')
    if expected_due_ms is None:
        cur=connection.execute('UPDATE cleanup_policies SET next_due_ms=?,last_run=?,last_run_sha256=? WHERE capsule_id=? AND revision=?',
            (now_ms+record['policy']['interval_seconds']*1000,raw,_digest(raw),record['capsule_id'],record['revision']))
    else:
        cur=connection.execute('UPDATE cleanup_policies SET next_due_ms=?,last_run=?,last_run_sha256=? WHERE capsule_id=? AND revision=? AND next_due_ms=?',
            (now_ms+record['policy']['interval_seconds']*1000,raw,_digest(raw),record['capsule_id'],record['revision'],expected_due_ms))
    return cur.rowcount > 0


def _retain_run(connection, store, record, now_ms, due_ms, result):
    """Every pass that changes notes has immutable, quota-accounted evidence."""
    raw=_encoded(dict(capsule_id=record['capsule_id'],policy_revision=record['revision'],policy_sha256=record['sha256'],
        due_ms=due_ms,observed_at_ms=now_ms,**result))
    if len(raw)>8192:
        raise MemoryCapacityError('Memory retention cannot preserve cleanup evidence')
    check_capacity(connection, store, len(raw))
    if hasattr(store, 'check_capsule_quota'):
        store.check_capsule_quota(connection, record['capsule_id'], len(raw), is_new_record=False)
    connection.execute('INSERT INTO cleanup_runs(capsule_id,policy_revision,due_ms,document,sha256) VALUES(?,?,?,?,?)',
        (record['capsule_id'],record['revision'],due_ms,raw,_digest(raw)))
    connection.execute('UPDATE capacity SET bytes=bytes+?,revisions=revisions+1 WHERE singleton=1',(len(raw),))


def run_due(*, store, now_ms, check):
    """One policy per clock pass; no catch-up burst and no work when disabled."""
    _integer(now_ms,'now_ms',0,253402300799999)
    db_paths = []
    if store.database_path.exists():
        db_paths.append(store.database_path)
    if getattr(store, 'per_capsule_dir', None) is not None and store.per_capsule_dir.exists():
        db_paths.extend(p for p in sorted(store.per_capsule_dir.glob('*.sqlite3')) if p.is_file() and not p.is_symlink())
    if not db_paths:
        return None
    for db_path in db_paths:
        res = _run_due_in_db(store=store, db_path=db_path, now_ms=now_ms, check=check)
        if res is not None:
            return res
    return None


def _run_due_in_db(*, store, db_path, now_ms, check):
    record=None
    due_ms=None
    try:
        with store._connect_path(db_path) as connection:
            # Skip the writer lock unless the indexed read finds work due.
            due=connection.execute('SELECT capsule_id FROM cleanup_policies WHERE next_due_ms<=? ORDER BY next_due_ms,capsule_id LIMIT 1',(now_ms,)).fetchone()
            if due is None:return None
            connection.execute('BEGIN IMMEDIATE')
            try:
                state,record=_current(connection,due['capsule_id'])
                if state is None or state['next_due_ms'] is None or state['next_due_ms']>now_ms:
                    connection.rollback();return None
                due_ms=state['next_due_ms']
                verify=lambda:check(record['actor'],record['capsule_id'])
                verify();policy=record['policy']
                predicate={'expired':"json_extract(attributes,'$.valid_to_ms')<=?",
                    'invalidated':"json_extract(attributes,'$.invalidated')=1",
                    'low_confidence':"json_extract(attributes,'$.confidence')<=?"}[policy['attention']]
                args=[record['capsule_id']]
                if policy['attention']=='expired':args.append(now_ms)
                elif policy['attention']=='low_confidence':args.append(policy['max_confidence'])
                rows=connection.execute('SELECT memory_id FROM records WHERE capsule_id=? AND archived=0 '
                    "AND COALESCE(json_extract(attributes,'$.read_only'),0)=0 AND "+predicate+' ORDER BY memory_id LIMIT ?',
                    (*args,policy['batch_size']+1)).fetchall()
                selections=[]
                for row in rows[:policy['batch_size']]:
                    note=store._current_record(connection,capsule_id=record['capsule_id'],memory_id=row['memory_id'])
                    selections.append({key:note[key] for key in ('memory_id','revision','sha256')})
                criteria=dict(attention=policy['attention'])
                if policy['attention']=='expired':criteria['attention_at_ms']=now_ms
                elif policy['attention']=='low_confidence':criteria['max_confidence']=policy['max_confidence']
                result=dict(status='completed',records=[],more_pending=len(rows)>policy['batch_size'])
                if selections:
                    command='scheduled-memory-'+hashlib.sha256(_encoded([record['capsule_id'],record['revision'],state['next_due_ms']])).hexdigest()
                    archived=cleanup_archive(store=store,capsule_id=record['capsule_id'],policy=criteria,selections=selections,
                        command_id=command,actor=record['actor'],check=verify,_connection=connection)
                    result['records']=archived['records']
                    _retain_run(connection,store,record,now_ms,state['next_due_ms'],result)
                _finish(connection,record,now_ms,result);verify();connection.commit()
                return dict(capsule_id=record['capsule_id'],**result)
            except BaseException:
                connection.rollback();raise
    except (PermissionError, MemoryCapacityError, MemoryConflict, MemoryRevisionSizeError) as error:
        # Keep failed attempts visible and back off without blocking other schedules.
        if record is None:raise
        result=dict(status='blocked',reason=type(error).__name__,records=[],more_pending=False)
        with store._connect_path(db_path) as connection:
            connection.execute('BEGIN IMMEDIATE')
            try:
                updated=_finish(connection,record,now_ms,result,expected_due_ms=due_ms)
                connection.commit()
            except BaseException:
                connection.rollback();raise
        if not updated:
            return None
        return dict(capsule_id=record['capsule_id'],**result)
