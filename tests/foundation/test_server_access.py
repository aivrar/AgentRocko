import hashlib
import http.client
import json
from pathlib import Path
import socket
import ssl
import threading
import time

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, ApplicationCapabilityStatus, ApplicationServiceError,
    ApplicationServiceBinding, build_application_service_registry,
)
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.gateway_cli_routes import GatewayCliRoutes
from agent_rocko.remote_ingress import RemoteIngressAuthority, RemoteIngressBindPolicy
from agent_rocko.repository_vertical_slice import RepositoryVerticalSliceOperation
from agent_rocko.served_ui import make_server
from agent_rocko.server_access import ServerAccessManager, network_addresses
from agent_rocko.server_application_services import build_server_application_bindings


def context(remote=False, mediated=False):
    if mediated:
        return ApplicationServiceContext("server-control", ApplicationPrincipal.internal("capsule/test", ("server:manage",)),
            operation_id="operation", mediated_workload_id="worker", mediated_lease_id="lease", mediated_fencing_token=1)
    p = ApplicationPrincipal("remote" if remote else "first-party-ui:operator", scopes=("server:manage", "system:read", "models:manage"),
        authenticated=True, remote=remote, transport="http")
    return ApplicationServiceContext("server-control", p)


def test_https_network_and_local_ui_share_port_registry_and_scoped_tokens(tmp_path):
    addresses = network_addresses()
    if not addresses:
        pytest.skip("No non-loopback IPv4 interface on this test host")
    interface = addresses[0]
    authority = RemoteIngressAuthority(tmp_path / "remote.sqlite3")
    network_authority = RemoteIngressAuthority(tmp_path / "remote.sqlite3")
    token = authority.issue_credential("network.test", "external-client", ("models:invoke",)).bearer_token
    state = RepositoryVerticalSliceOperation.create(tmp_path / "slice.json",
        SessionIdentity(1, "agent_rocko", "build", "instance", "server"), repository_root=str(tmp_path))
    ready = lambda: ApplicationCapabilityStatus("models.catalog", "available", "ready", "qualified_with_limits", True)
    registry = build_application_service_registry((ApplicationServiceBinding("models.catalog", lambda c,p: {
        "models": [{"id": "test.model", "served_model": "test.model"}]}, ready),))
    local = make_server(state, port=0, application_services=registry, remote_ingress_authority=authority)
    thread = threading.Thread(target=local.serve_forever, kwargs={"poll_interval": .05}, daemon=True);thread.start()
    manager = ServerAccessManager(tmp_path, port=local.server_port)
    manager.attach(lambda host,port,tls: make_server(state,host=host,port=port,application_services=registry,
        remote_ingress_authority=network_authority, remote_ingress_policy=RemoteIngressBindPolicy("direct_tls"),
        tls_context=tls))
    try:
        manager.configure({"enabled": True,"listen_address": interface,"public_host": interface})
        tls = ssl.create_default_context(cafile=str(tmp_path / "gateway/network-ca.pem"))
        connection = http.client.HTTPSConnection(interface, local.server_port, context=tls, timeout=4)
        connection.request("GET", "/v1/models", headers={"Authorization": "Bearer " + token})
        response = connection.getresponse();body=json.loads(response.read());connection.close()
        assert response.status == 200 and body["data"][0]["id"] == "test.model"
        connection = http.client.HTTPSConnection(interface,local.server_port,context=tls,timeout=4)
        connection.request("GET", "/v1/models")
        response=connection.getresponse();response.read();connection.close()
        assert response.status == 401
        from agent_rocko.reference_client import AgentRockoClient
        # The downloadable stdlib client can trust this instance without changing
        # the operating system's trust store or disabling certificate validation.
        native = AgentRockoClient(token, base_url=f"https://{interface}:{local.server_port}",
            ca_certificate=tmp_path / "gateway/network-ca.pem")
        assert native.invoke("GET", "/api/v1/models/catalog")["models"][0]["id"] == "test.model"
        # A LAN listener close must not cancel an admitted request on the local interface.
        admission = authority.authorize(authorization="Bearer " + token, request_id="local-in-progress",
            request_timestamp_ns=time.time_ns(), method="GET",path="/v1/models",body_sha256=hashlib.sha256(b"").hexdigest(),request_bytes=0)
        network_admission = network_authority.authorize(authorization="Bearer " + token, request_id="network-in-progress",
            request_timestamp_ns=time.time_ns(), method="GET",path="/v1/models",body_sha256=hashlib.sha256(b"").hexdigest(),request_bytes=0)
        manager.configure({"enabled": False,"listen_address": interface,"public_host": interface})
        assert not admission.cancel_event.is_set()
        assert network_admission.cancel_event.is_set()
        authority.release(admission,outcome="completed",status=200,duration_ms=0)
        network_authority.release(network_admission,outcome="failed",status=499,duration_ms=0)
        local_connection=http.client.HTTPConnection("127.0.0.1",local.server_port,timeout=4)
        local_connection.request("GET","/v1/models",headers={"Authorization":"Bearer "+token})
        response=local_connection.getresponse();response.read();local_connection.close()
        assert response.status==200
    finally:
        manager.stop();local.shutdown();local.server_close();thread.join(2)
    assert not thread.is_alive()


def test_client_secrets_are_local_operator_only_and_scopes_checked(tmp_path):
    ingress=RemoteIngressAuthority(tmp_path/'remote.sqlite3')
    manager=ServerAccessManager(tmp_path)
    cli=GatewayCliRoutes(tmp_path,installed=lambda t:False)
    bindings={b.capability_id:b for b in build_server_application_bindings(manager,ingress,cli,scope_provider=lambda:{"models:invoke"})}
    handler=bindings['server.clients'].handler
    issue={'action':'issue','credential_id':'desktop.app','scopes':['models:invoke'],'expires_seconds':3600,
           'requests_per_minute':120,'max_concurrent':4,'confirmed':True}
    for denied in (context(remote=True),context(mediated=True)):
        with pytest.raises(ApplicationServiceError) as caught:handler(denied,issue)
        assert caught.value.status==403
    issued=handler(context(),issue)
    token=issued['bearer_token']
    listed=handler(context(),{'action':'list'})
    assert token not in json.dumps(listed) and issued['shown_once'] is True
    handler(context(),{'action':'revoke','credential_id':'desktop.app','confirmed':True})
    assert ingress.list_credentials()[0].revoked_at_ns is not None
    with pytest.raises(ApplicationServiceError) as caught:handler(context(),dict(issue,credential_id='bad.scope',scopes=['unknown:scope']))
    assert caught.value.status==400


def test_invalid_saved_network_configuration_does_not_block_local_start(tmp_path):
    folder=tmp_path/'gateway';folder.mkdir()
    (folder/'network.json').write_text('{"broken":true}',encoding='utf-8')
    manager=ServerAccessManager(tmp_path)
    assert manager.snapshot()['state']=='disabled'
    assert 'invalid' in manager.snapshot()['last_error']
    manager.configure({'enabled':False,'listen_address':'','public_host':''})
    assert manager.snapshot()['last_error'] is None


def test_new_server_tools_are_absent_from_saved_discovery_versions(tmp_path):
    from agent_rocko.mediated_application_services import MediatedApplicationServiceCatalog
    bindings = build_server_application_bindings(ServerAccessManager(tmp_path),
        RemoteIngressAuthority(tmp_path/'remote.sqlite3'), GatewayCliRoutes(tmp_path, installed=lambda t: False),
        scope_provider=lambda: {'models:invoke'})
    registry = build_application_service_registry(bindings)
    older = MediatedApplicationServiceCatalog(registry, 'capsule/test', discovery_version=75).entries()
    assert not any(e['capability_id'].startswith('server.') for e in older)
    entries = MediatedApplicationServiceCatalog(registry, 'capsule/test', discovery_version=76).entries()
    assert {e['capability_id'] for e in entries} - {e['capability_id'] for e in older} == {b.capability_id for b in bindings}


def test_controls_accept_the_registrys_immutable_nested_json(tmp_path):
    from agent_rocko.gateway_cli_routes import default_routes
    manager = ServerAccessManager(tmp_path)
    registry = build_application_service_registry(build_server_application_bindings(manager,
        RemoteIngressAuthority(tmp_path/'remote.sqlite3'), GatewayCliRoutes(tmp_path, installed=lambda t: False),
        scope_provider=lambda: {'models:invoke'}))
    for capability, payload in (
        ('server.manage', {'action': 'network.configure', 'config':
            {'enabled': False, 'listen_address': '', 'public_host': ''}, 'confirmed': True}),
        ('server.cli', {'action': 'configure', 'routes': default_routes(), 'confirmed': True}),
        ('server.clients', {'action': 'issue', 'credential_id': 'fixture', 'scopes': ['models:invoke'],
            'expires_seconds': 60, 'requests_per_minute': 120, 'max_concurrent': 4, 'confirmed': True}),
    ):
        response = registry.invoke(capability, context(), payload)
        assert response.ok, response.as_dict()
