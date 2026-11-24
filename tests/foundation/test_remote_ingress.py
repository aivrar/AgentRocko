from __future__ import annotations

import hashlib
import json
import sqlite3
import ssl
from contextlib import closing
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.remote_ingress import (
    REMOTE_INGRESS_SCHEMA_VERSION,
    RemoteIngressAuthority,
    RemoteIngressBindPolicy,
    RemoteIngressError,
    RemoteIngressLimits,
    RemoteIngressConfigurationError,
    load_remote_ingress_configuration,
)


NOW = 2_000_000_000_000_000_000
BODY_HASH = hashlib.sha256(b"{}").hexdigest()
ROOT = Path(__file__).resolve().parents[2]


def _authority(tmp_path, **kwargs):
    return RemoteIngressAuthority(tmp_path / "remote-ingress.sqlite3", **kwargs)


def _issued(authority, **kwargs):
    values = {
        "credential_id": "client.one",
        "principal_id": "operator-one",
        "scopes": ("capabilities:read", "tts:invoke"),
        "now_ns": NOW,
    }
    values.update(kwargs)
    return authority.issue_credential(**values)


def _authorize(authority, token, **kwargs):
    values = {
        "authorization": f"Bearer {token}",
        "request_id": "request-one",
        "request_timestamp_ns": NOW,
        "method": "GET",
        "path": "/api/v1/capabilities",
        "body_sha256": BODY_HASH,
        "request_bytes": 2,
        "now_ns": NOW,
        "monotonic_ns": 50_000,
    }
    values.update(kwargs)
    return authority.authorize(**values)


def test_credential_is_issued_once_and_only_its_hash_is_persisted(tmp_path):
    events = []
    authority = _authority(tmp_path, audit_sink=lambda event: events.append(dict(event)))
    issued = _issued(authority)

    assert issued.credential.schema_version == REMOTE_INGRESS_SCHEMA_VERSION
    assert issued.bearer_token.startswith("ar1.client.one.")
    assert authority.list_credentials() == (issued.credential,)
    database = authority.database_path.read_bytes()
    assert issued.bearer_token.encode() not in database
    assert issued.bearer_token.rsplit(".", 1)[1].encode() not in database
    assert events[0]["event_type"] == "ingress.credential.issued"
    assert issued.bearer_token not in repr(events)

    with pytest.raises(RemoteIngressError, match="already exists"):
        _issued(authority)


def test_admission_projects_scoped_remote_principal_and_releases_concurrency(tmp_path):
    authority = _authority(tmp_path)
    issued = _issued(
        authority,
        limits=RemoteIngressLimits(max_concurrent_requests=1),
    )
    admission = _authorize(authority, issued.bearer_token)

    assert admission.principal.principal_id == "operator-one"
    assert admission.principal.scopes == ("capabilities:read", "tts:invoke")
    assert admission.principal.authenticated is True
    assert admission.principal.remote is True
    assert admission.deadline_monotonic_ns == 120_000_050_000
    assert admission.cancel_event.is_set() is False
    with pytest.raises(RemoteIngressError) as limited:
        _authorize(
            authority,
            issued.bearer_token,
            request_id="request-two",
        )
    assert limited.value.code == "ingress.concurrent_limit"

    authority.release(admission, outcome="completed", status=200, duration_ms=1.25)
    second = _authorize(
        authority,
        issued.bearer_token,
        request_id="request-two",
    )
    authority.release(second, outcome="completed", status=200)


def test_revocation_and_observed_expiry_cancel_only_matching_active_work(tmp_path):
    authority = _authority(tmp_path)
    issued = _issued(
        authority,
        limits=RemoteIngressLimits(max_concurrent_requests=2),
    )
    other = _issued(
        authority,
        credential_id="client.other",
        principal_id="operator-other",
    )
    first = _authorize(authority, issued.bearer_token)
    second = _authorize(
        authority,
        issued.bearer_token,
        request_id="request-two",
    )
    isolated = _authorize(
        authority,
        other.bearer_token,
        request_id="request-other",
    )

    assert first.cancel_event is not second.cancel_event
    authority.revoke_credential("client.one", now_ns=NOW + 1)
    assert first.cancel_event.is_set() is True
    assert second.cancel_event.is_set() is True
    assert isolated.cancel_event.is_set() is False

    authority.release(first, outcome="disconnected", status=499)
    authority.release(second, outcome="disconnected", status=499)
    restarted = _authority(tmp_path)
    with pytest.raises(RemoteIngressError) as persisted_revocation:
        _authorize(
            restarted,
            issued.bearer_token,
            request_id="request-after-restart",
            request_timestamp_ns=NOW + 2,
            now_ns=NOW + 2,
        )
    assert persisted_revocation.value.status == 401

    authority.release(isolated, outcome="completed", status=200)
    authority.revoke_credential("client.other", now_ns=NOW + 2)
    assert isolated.cancel_event.is_set() is False
    with pytest.raises(RuntimeError, match="admission is not active"):
        authority.release(isolated, outcome="completed", status=200)

    expiring = _issued(
        authority,
        credential_id="client.expiry-active",
        principal_id="operator-expiry",
        expires_at_ns=NOW + 10,
    )
    expiring_admission = _authorize(
        authority,
        expiring.bearer_token,
        request_id="request-expiry-active",
    )
    assert expiring_admission.deadline_monotonic_ns == 50_010
    with pytest.raises(RemoteIngressError) as expired:
        _authorize(
            authority,
            expiring.bearer_token,
            request_id="request-expiry-observer",
            request_timestamp_ns=NOW + 10,
            now_ns=NOW + 10,
        )
    assert expired.value.status == 401
    assert expiring_admission.cancel_event.is_set() is True
    authority.release(expiring_admission, outcome="disconnected", status=499)


def test_cross_instance_revoke_signals_active_work_and_bad_timestamp_is_atomic(
    tmp_path,
    monkeypatch,
):
    server_authority = _authority(tmp_path)
    issued = _issued(server_authority)
    cli_authority = RemoteIngressAuthority(server_authority.database_path)
    first = _authorize(server_authority, issued.bearer_token)

    with pytest.raises(ValueError, match="cannot precede issue time"):
        cli_authority.revoke_credential("client.one", now_ns=NOW - 1)
    assert first.cancel_event.is_set() is False
    assert server_authority.list_credentials()[0].revoked_at_ns is None

    original_row_parser = RemoteIngressAuthority._credential_from_row

    def fail_row_parse(_row):
        raise RuntimeError("simulated credential projection failure")

    monkeypatch.setattr(
        RemoteIngressAuthority,
        "_credential_from_row",
        staticmethod(fail_row_parse),
    )
    with pytest.raises(RuntimeError, match="projection failure"):
        cli_authority.revoke_credential("client.one", now_ns=NOW + 1)
    monkeypatch.setattr(
        RemoteIngressAuthority,
        "_credential_from_row",
        staticmethod(original_row_parser),
    )
    assert first.cancel_event.is_set() is False
    assert server_authority.list_credentials()[0].revoked_at_ns is None

    second = _authorize(
        server_authority,
        issued.bearer_token,
        request_id="request-after-failed-revoke",
    )
    cli_authority.revoke_credential("client.one", now_ns=NOW + 1)
    assert first.cancel_event.is_set() is True
    assert second.cancel_event.is_set() is True
    assert cli_authority.cancel_active_requests() == 0

    server_authority.release(first, outcome="failed", status=409)
    server_authority.release(second, outcome="failed", status=409)
    assert server_authority.cancel_active_requests() == 0


def test_instance_cancel_all_is_scoped_and_release_cleans_exact_signals(tmp_path):
    first_authority = _authority(tmp_path)
    issued = _issued(
        first_authority,
        limits=RemoteIngressLimits(max_concurrent_requests=2),
    )
    second_authority = RemoteIngressAuthority(first_authority.database_path)
    first = _authorize(first_authority, issued.bearer_token)
    second = _authorize(
        second_authority,
        issued.bearer_token,
        request_id="request-second-authority",
    )

    assert first_authority.cancel_active_requests() == 1
    assert first.cancel_event.is_set() is True
    assert second.cancel_event.is_set() is False
    first_authority.release(first, outcome="failed", status=409)
    assert first_authority.cancel_active_requests() == 0

    assert second_authority.cancel_active_requests() == 1
    assert second.cancel_event.is_set() is True
    second_authority.release(second, outcome="failed", status=409)
    assert second_authority.cancel_active_requests() == 0


def test_replay_and_request_identity_conflicts_remain_fenced_after_restart(tmp_path):
    authority = _authority(tmp_path)
    issued = _issued(authority)
    admission = _authorize(authority, issued.bearer_token)
    authority.release(admission, outcome="completed", status=200)

    restarted = _authority(tmp_path)
    with pytest.raises(RemoteIngressError) as replay:
        _authorize(restarted, issued.bearer_token)
    assert replay.value.code == "ingress.replay"
    with pytest.raises(RemoteIngressError) as conflict:
        _authorize(
            restarted,
            issued.bearer_token,
            method="POST",
            body_sha256=hashlib.sha256(b'{"changed":true}').hexdigest(),
            request_bytes=16,
        )
    assert conflict.value.code == "ingress.request_id_conflict"


def test_revoked_expired_malformed_and_stale_credentials_fail_closed(tmp_path):
    authority = _authority(tmp_path, max_clock_skew_ns=100)
    issued = _issued(authority, expires_at_ns=NOW + 1_000)

    with pytest.raises(RemoteIngressError) as malformed:
        _authorize(authority, "invalid")
    assert malformed.value.code == "ingress.authentication_required"
    with pytest.raises(RemoteIngressError) as stale:
        _authorize(
            authority,
            issued.bearer_token,
            request_timestamp_ns=NOW - 101,
        )
    assert stale.value.code == "ingress.timestamp_stale"

    revoked = authority.revoke_credential("client.one", now_ns=NOW + 1)
    assert revoked.revoked_at_ns == NOW + 1
    assert authority.revoke_credential("client.one", now_ns=NOW + 2) == revoked
    with pytest.raises(RemoteIngressError) as denied:
        _authorize(
            authority,
            issued.bearer_token,
            request_id="request-revoked",
            request_timestamp_ns=NOW + 1,
            now_ns=NOW + 1,
        )
    assert denied.value.status == 401

    expiring = _issued(
        authority,
        credential_id="client.expiring",
        expires_at_ns=NOW + 10,
    )
    with pytest.raises(RemoteIngressError) as expired:
        _authorize(
            authority,
            expiring.bearer_token,
            request_id="request-expired",
            request_timestamp_ns=NOW + 10,
            now_ns=NOW + 10,
        )
    assert expired.value.status == 401


def test_durable_request_and_byte_windows_enforce_exact_credential_limits(tmp_path):
    rate = _authority(tmp_path / "rate")
    rate_token = _issued(
        rate,
        limits=RemoteIngressLimits(max_requests_per_window=1),
    ).bearer_token
    first = _authorize(rate, rate_token)
    rate.release(first, outcome="completed", status=200)
    with pytest.raises(RemoteIngressError) as rate_limited:
        _authorize(rate, rate_token, request_id="request-two")
    assert rate_limited.value.code == "ingress.rate_limit"

    byte = _authority(tmp_path / "byte")
    byte_token = _issued(
        byte,
        limits=RemoteIngressLimits(max_request_bytes_per_window=2),
    ).bearer_token
    first = _authorize(byte, byte_token)
    byte.release(first, outcome="completed", status=200)
    with pytest.raises(RemoteIngressError) as byte_limited:
        _authorize(byte, byte_token, request_id="request-two", request_bytes=1)
    assert byte_limited.value.code == "ingress.byte_quota"


def test_window_reset_and_expired_replay_allow_a_new_bounded_request(tmp_path):
    authority = _authority(tmp_path, replay_ttl_ns=10)
    token = _issued(
        authority,
        limits=RemoteIngressLimits(window_ns=10, max_requests_per_window=1),
    ).bearer_token
    first = _authorize(authority, token)
    authority.release(first, outcome="completed", status=200)
    second = _authorize(
        authority,
        token,
        request_timestamp_ns=NOW + 10,
        now_ns=NOW + 10,
    )
    authority.release(second, outcome="completed", status=200)


def test_bind_policy_requires_loopback_or_real_tls_and_authenticates_proxy_boundary():
    loopback = RemoteIngressBindPolicy()
    loopback.validate_server("127.0.0.1", None)
    assert loopback.request_is_secure(peer_host="127.0.0.1", headers={})
    with pytest.raises(ValueError, match="direct TLS"):
        loopback.validate_server("0.0.0.0", None)

    tls = RemoteIngressBindPolicy("direct_tls")
    with pytest.raises(ValueError, match="SSLContext"):
        tls.validate_server("0.0.0.0", None)
    tls.validate_server("0.0.0.0", ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER))
    assert tls.request_is_secure(peer_host="192.0.2.10", headers={})

    proxy = RemoteIngressBindPolicy.trusted_reverse_proxy("p" * 32)
    proxy.validate_server("127.0.0.1", None)
    assert proxy.request_is_secure(
        peer_host="127.0.0.1",
        headers={
            "X-Forwarded-Proto": "https",
            "X-Agent-Rocko-Proxy-Authorization": f"Bearer {'p' * 32}",
        },
    )
    assert not proxy.request_is_secure(
        peer_host="127.0.0.1",
        headers={"X-Forwarded-Proto": "https"},
    )


def test_database_schema_mismatch_and_bad_request_bounds_fail_closed(tmp_path):
    database = tmp_path / "bad.sqlite3"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "CREATE TABLE ingress_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO ingress_meta(key, value) VALUES('schema_version', '999')"
        )
        connection.commit()
    with pytest.raises(RemoteIngressError, match="schema version"):
        RemoteIngressAuthority(database)

    authority = _authority(tmp_path / "bounds")
    token = _issued(authority).bearer_token
    with pytest.raises(RemoteIngressError) as timeout:
        _authorize(authority, token, timeout_ms=authority.max_timeout_ms + 1)
    assert timeout.value.code == "ingress.timeout_invalid"
    with pytest.raises(RemoteIngressError) as version:
        _authorize(authority, token, path="/api/v2/capabilities")
    assert version.value.code == "ingress.version_invalid"


def test_packaged_configuration_is_strict_and_matches_its_json_schema(tmp_path):
    path = ROOT / "config/product/remote-ingress.json"
    schema = json.loads(
        (ROOT / "contracts/product/remote-ingress-configuration.schema.json").read_text()
    )
    value = json.loads(path.read_text())
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(value)

    configuration = load_remote_ingress_configuration(path)
    assert configuration.api_version == "v1"
    assert configuration.credential_defaults.max_concurrent_requests == 8
    configured = configuration.authority(tmp_path / "configured.sqlite3")
    assert configured.max_timeout_ms == configuration.max_timeout_ms

    bad = tmp_path / "bad.json"
    bad.write_text(path.read_text().replace('"api_version": "v1"', '"api_version": "v2"'))
    with pytest.raises(RemoteIngressConfigurationError):
        load_remote_ingress_configuration(bad)
