"""Narrow additive account setup under a new finite user Full auto grant.

The host supplies a non-secret snapshot. Nothing here reads a key, contacts a
provider, changes settings or grants the caller an application capability.
"""
from collections.abc import Mapping

from .endpoint_configuration import normalize_endpoint_configurations
from .harness_settings import normalize_settings
from .hosted_providers import normalize_hosted_endpoint


ACTIONS = frozenset({'endpoints.models', 'endpoints.check',
                     'endpoints.update', 'endpoints.harness_save'})
MAX_CHECKS = 4


def permits(payload, snapshot, *, previous=False, allow_default_privacy=False, allow_context_growth=False):
    """Permit bound checks, new routes and single-slot *additional* providers.

    Existing routes are protected except explicit new-grant context growth for
    non-primary free/trial workers. Primary/CLI choices, bridge executables,
    credentials and existing provider limits cannot change here.
    The ordinary handler still owns argument validation, CAS and execution.
    """
    if not isinstance(snapshot, Mapping) or not isinstance(payload, Mapping):
        return False
    try:
        credentials = [row for row in snapshot['credentials']
                       if row.get('configured') is True]
        action = payload['action']
        if action not in ACTIONS:
            return False
        if action == 'endpoints.harness_save':
            saved = snapshot['harness']
            current = normalize_settings(saved['settings'])
            proposed = normalize_settings(payload['settings'])
            old_limits = current.pop('provider_limits')
            new_limits = proposed.pop('provider_limits')
            if current != proposed or any(new_limits.get(k) != v for k, v in old_limits.items()):
                return False
            added = set(new_limits) - set(old_limits)
            providers = {row['provider'] for row in credentials}
            if not added <= providers or any(new_limits[k] != 1 for k in added):
                return False
            return payload['expected_revision'] == saved['revision'] or (
                previous and not added and old_limits == new_limits)

        target = payload.get('route') if action == 'endpoints.update' else payload
        if not isinstance(target, Mapping):
            return False
        privacy = target.get('privacy', 'remote_allowed' if allow_default_privacy else None)
        if privacy != 'remote_allowed':
            return False
        endpoint = normalize_hosted_endpoint(target['endpoint'])
        if not endpoint.startswith('https://'):
            return False
        if not any(row['credential_ref'] == target.get('credential_ref')
                   and row['provider'] == target.get('provider_id')
                   and row['base_url'] == endpoint for row in credentials):
            return False
        if action != 'endpoints.update':
            return True
        proposed = normalize_endpoint_configurations([dict(target)])[0]
        saved = snapshot['routes']
        existing = next((row for row in saved['routes']
                         if row['route_ref'] == proposed['route_ref']), None)
        if existing is not None:
            # Exact completed replays can recover their original store receipt.
            if previous and dict(existing) == proposed:
                return True
            if not allow_context_growth or payload['expected_revision'] != saved['revision']:
                return False
            # Only new grants permit bounded growth of a non-primary free/trial
            # HTTP worker. This does not promise account/model capacity or
            # activate the saved profile; handlers retain their normal CAS.
            protected = snapshot.get('primary_route_refs')
            if (not isinstance(protected, (list, tuple))
                    or any(not isinstance(ref, str) for ref in protected)
                    or proposed['route_ref'] in protected
                    or proposed['usage_policy'] not in {'free_tier', 'trial'}
                    or not existing['context_tokens'] < proposed['context_tokens'] <= 65536):
                return False
            return {k:v for k,v in dict(existing).items() if k != 'context_tokens'} == {
                k:v for k,v in proposed.items() if k != 'context_tokens'}
        return payload['expected_revision'] == saved['revision']
    except (KeyError, TypeError, ValueError):
        return False
