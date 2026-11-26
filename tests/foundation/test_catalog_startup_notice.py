"""Native first-party requests receive catalog-adoption and retained-drift notices."""
import json
import pytest
from agent_rocko.served_ui import make_server_from_checkpoint
from agent_rocko.application_services import ApplicationCapabilityStatus, ApplicationServiceDefinition, ApplicationServiceRegistry, ApplicationServiceRoute
from .test_served_ui import _driver, RunningServer, _open_ui_session, _ui_headers


@pytest.mark.parametrize('unknown,changed,refused',[(False,False,False),(True,False,False),(False,True,False),(True,True,False),(False,True,True)])
def test_first_party_notice_is_present_on_the_actual_native_response_path(tmp_path, monkeypatch, unknown, changed, refused):
    monkeypatch.setenv('AR_STATE_ROOT', str(tmp_path/'state'))
    monkeypatch.setenv('AGENT_ROCKO_SOURCE_UPDATE_ROOT', str(tmp_path/'host'))
    active = tmp_path/'state/application-updates/active.json'
    active.parent.mkdir(parents=True)
    active.write_text(json.dumps(dict(base_build_id='build-notice', source_revision='a'*64,
        catalog_additions=['inference.strata','inference.tqllm','inference.magnitude'])))
    host = tmp_path/'host'; host.mkdir()
    rows=[]
    if unknown:rows.append({'path':'config/product/large.bin','reason':'not compared: optional payload larger than 16 MiB; installed copy retained'})
    if changed:rows.append({'path':'config/product/native-host-build-receipt.json'})
    summary = {'retained_differences':rows}
    notice = 'Running the installed version. Merge cli.py with the installed source.'
    if refused:
        summary['startup_refusal'] = notice
    (host/'retained-differences.json').write_text(json.dumps(summary))
    _driver(tmp_path)
    registry = ApplicationServiceRegistry()
    registry.register(ApplicationServiceDefinition('system.echo', 'Echo',
        routes=(ApplicationServiceRoute('GET','/api/v1/echo'),),required_scopes=('system:read',)),
        lambda context,payload:{'ok':True},
        lambda:ApplicationCapabilityStatus('system.echo','available','ready','verified',True))
    registry.freeze()
    server = make_server_from_checkpoint(tmp_path/'repository-slice.json', port=0,
        application_services=registry, build_id='build-notice', instance_id='notice-instance')
    with RunningServer(server) as running:
        _, session, cookie, _ = _open_ui_session(running)
        status, payload, headers = running.request_with_headers('GET','/api/ui/v1/echo',
            headers=_ui_headers(running,'catalog-notice',cookie=cookie,csrf=session['csrf_token']))
        assert status == 200
        if refused:
            assert headers['x-agent-rocko-startup-notice'] == notice
            return
        assert 'Added 3 optional engine choices' in headers['x-agent-rocko-startup-notice']
        if changed:
            assert '1 file in your Agent Rocko folder differs' in headers['x-agent-rocko-startup-notice']
            if unknown:assert '1 large optional file was not checked' in headers['x-agent-rocko-startup-notice']
        else:
            assert 'from the installed app' not in headers['x-agent-rocko-startup-notice']
