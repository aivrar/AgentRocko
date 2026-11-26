"""What a CLI said when it failed, for the operator.

CLI text is untrusted and can quote the prompt, so it stays out of the operation log, which `logs.read` hands to models.
This file sits beside that log and `logs.read` never opens it. Text is scrubbed of anything shaped like a secret and cut
to MAX_CHARS per field, and the file keeps itself small.
"""
import json
import os
import re
import time
from pathlib import Path

from .log_failure_note import note_failure

FILE_NAME = 'native-cli-errors.jsonl'
MAX_CHARS = 512
MAX_FILE_BYTES = 1024 * 1024
_WINDOW_BYTES = 16 * 1024
BODY_BYTES = 2048
BODY_SECONDS = 2
# A refusal's kind is in its words, so these are read even when no operator file is kept.
REFUSAL_STATUSES = frozenset({400, 413, 422})
_SECRET = re.compile(
    r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"
    r"|(?:api[-_]?key|token|password|secret|authorization)[\"']?\s*[:=]\s*[\"']?[^\s,;\"']+"
    r"|\b(?:sk|gsk|xai|ghp|gho|ghs|pk|rk)[-_][A-Za-z0-9_-]{12,}"
    r"|\bAIza[A-Za-z0-9_-]{20,}"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r"|\b[A-Za-z0-9_=-]{32,}"
)


def scrub(text):
    return _SECRET.sub('[scrubbed]', text)


def _window(raw):
    half = _WINDOW_BYTES // 2
    return raw if len(raw) <= _WINDOW_BYTES else raw[:half] + b'\n' + raw[-half:]


def _bounded(raw):
    """Scrub before cutting, so a cut can't leave part of a secret behind."""
    text = scrub(_window(raw).decode('utf-8', errors='replace')).strip()
    if len(text) <= MAX_CHARS:
        return text
    half = MAX_CHARS // 2
    return text[:half] + ' ... ' + text[-half:]


def _records(raw):
    try:
        yield json.loads(raw)
        return
    except (ValueError, RecursionError):
        pass
    for line in raw.split(b'\n'):
        try:
            yield json.loads(line)
        except (ValueError, RecursionError):
            continue


def _reported(stdout):
    """Only the CLI's own error records: the rest of stdout can be the model's reply."""
    found = []
    for record in _records(_window(stdout)):
        if not isinstance(record, dict):
            continue
        if record.get('type') not in ('error', 'turn.failed') and not ('type' not in record and 'error' in record):
            continue
        error = record.get('error')
        message = record.get('message')
        if message is None and isinstance(error, dict):
            message = error.get('message')
        if message is None:
            message = error
        if isinstance(message, str) and 'type' not in record:
            # The Claude worker's failure line: its reason and state are constant words and counts, never model text.
            if isinstance(record.get('reason'), str):
                message += ': ' + record['reason']
            if isinstance(record.get('state'), dict):
                message += ' ' + json.dumps(record['state'], sort_keys=True, separators=(',', ':'))
        if isinstance(message, str):
            found.append(message)
    return '\n'.join(found).encode('utf-8', errors='replace')


def save_error_body(response, *, provider_id, request_id, status):
    """Keep a hosted refusal's own words for the operator, and return them (scrubbed, cut) so the caller can tell
    what kind of refusal it was: one short read that can't change the failure. Returns '' when nothing was read."""
    log_root = os.environ.get('AR_LOG_ROOT')
    if not log_root and status not in REFUSAL_STATUSES:
        return ''
    try:
        response.fp.raw._sock.settimeout(BODY_SECONDS)
        body = _bounded(response.read1(BODY_BYTES))
    except Exception as noted:
        note_failure('native_cli_error_text.refusal_body_read_failed',
                     "A hosted provider's refusal body could not be read; its kind could not be told.",
                     component='native_cli_error_text', error=noted, code='refusal_body_unreadable',
                     http_status=status, correlation={'provider_id': provider_id, 'request_id': request_id})
        return ''
    try:
        if log_root:
            _append(log_root, {'at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'provider_id': provider_id,
                               'request_id': request_id, 'http_status': status, 'body': body})
    except Exception:
        pass
    return body


def _append(log_root, entry):
    path = Path(log_root) / FILE_NAME
    if path.exists() and path.stat().st_size > MAX_FILE_BYTES:
        os.replace(path, path.with_name('native-cli-errors.old.jsonl'))
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, 'O_NOFOLLOW', 0)
    with os.fdopen(os.open(path, flags, 0o600), 'a', encoding='utf-8') as stream:
        stream.write(json.dumps(entry) + '\n')


def save_error_text(log_root, *, provider_id, request_id, returncode, stdout, stderr):
    """Best effort: a diagnostic never changes the failure it describes."""
    if log_root is None:
        return
    try:
        entry = {'at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'provider_id': provider_id,
                 'request_id': request_id, 'returncode': returncode, 'message': _bounded(_reported(stdout)),
                 'stderr': _bounded(stderr)}
        _append(log_root, entry)
    except (OSError, ValueError, TypeError):
        pass
