"""Expected contention stays a safe 409 while its internal location is visible."""
import sqlite3
import pytest
from agent_rocko.application_services import ApplicationServiceRegistry
from agent_rocko.orchestrator_application_services import _translate
from .test_application_services import _definition,_context,_ready_status


@pytest.mark.parametrize('operation',['invoke','stream'])
def test_busy_translation_retains_message_free_location_without_changing_the_response(tmp_path,operation):
    events=[]
    registry=ApplicationServiceRegistry(audit_sink=lambda event:events.append(dict(event)))
    database=tmp_path/'busy.sqlite3'
    holder=sqlite3.connect(database,timeout=0)
    contender=sqlite3.connect(database,timeout=0)
    try:
        holder.execute('CREATE TABLE fixture(value TEXT)');holder.commit()
        holder.execute('BEGIN IMMEDIATE')
        def handler(context,payload):
            try:contender.execute('INSERT INTO fixture VALUES(?)',('private-payload',))
            except sqlite3.OperationalError as error:
                raise _translate(error,'tts') from None
        registry.register(_definition(operation_modes=('streaming',)),handler,lambda:_ready_status('tts.synthesize'),
            stream_handler=lambda context,payload,emit:handler(context,payload))
        result=(registry.invoke('tts.synthesize',_context(),{'private':'private-payload'}) if operation=='invoke' else
                registry.stream('tts.synthesize',_context(),{'private':'private-payload'},lambda event:True))
        assert result.status==409 and result.error_code=='tts.storage_busy'
        assert 'exception' not in result.as_dict()
        diagnostic=events[-1].get('exception')
        assert diagnostic and diagnostic['type']=='OperationalError'
        assert diagnostic['frames'][-1]['function']=='handler' and diagnostic['message_omitted']
        assert diagnostic['sqlite_errorcode'] & 255 in {sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED}
        assert len(diagnostic['other_threads'])<=16
        assert all(len(peer['frames'])<=8 for peer in diagnostic['other_threads'])
        assert 'private-payload' not in repr(events) and 'database is locked' not in repr(events)
    finally:
        contender.close();holder.rollback();holder.close()
