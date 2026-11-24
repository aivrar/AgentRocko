"""Private ASR receipt connection closes even when SQLite setup raises."""
import sqlite3

import pytest

from .test_tts_transcription_receipts import receipts as receipts


@pytest.mark.parametrize('boundary', ['synchronous', 'trusted_schema', 'body'])
def test_receipt_connection_is_closed_after_setup_or_body_error(tmp_path, receipts, monkeypatch, boundary):
    connections = []
    original_connect = sqlite3.connect

    class SetupFailureConnection(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if boundary != 'body' and sql.startswith('PRAGMA ' + boundary):
                raise sqlite3.OperationalError('injected receipt connection setup error')
            return super().execute(sql, *args, **kwargs)

    def connect(*args, **kwargs):
        connection = original_connect(*args, factory=SetupFailureConnection, **kwargs)
        connections.append(connection)
        return connection

    monkeypatch.setattr(receipts.sqlite3, 'connect', connect)
    store = receipts.TranscriptionReceiptStore.__new__(receipts.TranscriptionReceiptStore)
    store.path = tmp_path / 'receipts.sqlite3'
    with pytest.raises(sqlite3.OperationalError, match='receipt connection'):
        with store._connection():
            assert boundary == 'body'
            raise sqlite3.OperationalError('injected receipt connection body error')
    assert len(connections) == 1
    with pytest.raises(sqlite3.ProgrammingError, match='closed'):
        connections[0].execute('SELECT 1')
