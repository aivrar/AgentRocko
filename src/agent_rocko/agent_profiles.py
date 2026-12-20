"""Owner-scoped agent creation presets; never a second permission/router owner."""
from __future__ import annotations

import hashlib
import threading
import re
from collections.abc import Mapping

from .contract_spine.json_value import thaw_json_value
from .job_document_store import DurableJobDocumentStore, JobDocumentConflict

MAX_PROFILES = 32
KINDS = ("sub_orchestrator", "worker", "verifier", "reviewer")
TEMPLATE_FIELDS = {"name", "objective", "capsule_kind", "project_ids", "capability_ids",
                   "can_create_children", "max_descendant_depth", "model_route_ref"}


def text(value, name, maximum=256, *, empty=False):
    if not isinstance(value, str) or (not empty and not value.strip()) or len(value.encode()) > maximum:
        raise ValueError(f"{name} must be bounded text")
    return value


def identifier(value, name):
    text(value, name)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}", value):
        raise ValueError(f"{name} must be an opaque identifier")
    return value


def validate_profile(value):
    if not isinstance(value, Mapping) or set(value) != {"profile_id", "description", "template"}:
        raise ValueError("Profile fields differ from the supported contract")
    ident = identifier(value["profile_id"], "profile_id")
    description = text(value["description"], "description", 1024, empty=True)
    template = value["template"]
    if not isinstance(template, Mapping) or set(template) != TEMPLATE_FIELDS:
        raise ValueError("Profile template fields differ from supported agent controls")
    result = dict(template)
    result["name"] = text(result["name"], "name", 256)
    result["objective"] = text(result["objective"], "objective", 16 * 1024)
    if result["capsule_kind"] not in KINDS:
        raise ValueError("Choose a supported agent role")
    for key in ("project_ids", "capability_ids"):
        values = result[key]
        if not isinstance(values, (list, tuple)) or len(values) > 256:
            raise ValueError(f"{key} must contain at most 256 identifiers")
        result[key] = [identifier(v, key) for v in values]
        if len(set(result[key])) != len(result[key]):
            raise ValueError(f"{key} contains duplicate identifiers")
    if type(result["can_create_children"]) is not bool or type(result["max_descendant_depth"]) is not int:
        raise ValueError("Delegation controls are invalid")
    depth = result["max_descendant_depth"]
    if not 0 <= depth <= 31 or (not result["can_create_children"] and depth != 0):
        raise ValueError("Depth must be 0..31, and zero when delegation is disabled")
    if result["can_create_children"] and result["capsule_kind"] != "sub_orchestrator":
        raise ValueError("Only an orchestrator profile may create children")
    if result["model_route_ref"] is not None:
        result["model_route_ref"] = identifier(result["model_route_ref"], "model_route_ref")
    return {"profile_id": ident, "description": description, "template": result}


def validate_profiles_request(value):
    """Pure save validation, shared by service writes and pre-approval tools."""
    required = {'profiles', 'default_profile_id', 'expected_revision', 'command_id'}
    if not isinstance(value, Mapping) or not required <= set(value) or set(value) - required - {'preserve_existing'}:
        raise ValueError('Profile save requires profiles, default_profile_id, expected_revision and command_id')
    profiles = value['profiles']
    if not isinstance(profiles, (list, tuple)) or len(profiles) > MAX_PROFILES:
        raise ValueError(f'Keep at most {MAX_PROFILES} agent profiles')
    normalized = [validate_profile(v) for v in profiles]
    ids = [v['profile_id'] for v in normalized]
    if len(set(ids)) != len(ids) or (value['default_profile_id'] is not None and value['default_profile_id'] not in ids):
        raise ValueError('Profile IDs must be unique and the default must exist')
    if type(value['expected_revision']) is not int or value['expected_revision'] < 0:
        raise ValueError('expected_revision must be a nonnegative integer')
    identifier(value['command_id'], 'command_id')
    if type(value.get('preserve_existing',False)) is not bool:
        raise ValueError('preserve_existing must be boolean')
    return normalized


def profile_tool_payload(arguments):
    """Build canonical null defaults that the compact typed schema can omit."""
    value = thaw_json_value(arguments)
    value.setdefault('default_profile_id', None)
    for row in value.get('profiles', ()):
        if isinstance(row, dict) and isinstance(row.get('template'), dict):
            row['template'].setdefault('model_route_ref', None)
    validate_profiles_request(value)
    return value


_PROFILE_WRITE_LOCKS_GUARD = threading.Lock()
_PROFILE_WRITE_LOCKS: dict[str, threading.Lock] = {}


def _profile_write_lock(store_path) -> threading.Lock:
    key = str(store_path)
    with _PROFILE_WRITE_LOCKS_GUARD:
        lock = _PROFILE_WRITE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PROFILE_WRITE_LOCKS[key] = lock
        return lock


class AgentProfiles:
    def __init__(self, path, *, operator_capsule_id=None):
        self.store = DurableJobDocumentStore(path)
        self.operator_capsule_id = operator_capsule_id

    def _owner(self, principal):
        principal = text(principal, "principal", 256)
        is_operator = self.operator_capsule_id is not None and principal == "capsule/" + self.operator_capsule_id
        owner = "user" if principal.startswith("first-party-ui:") or is_operator else principal
        return "agent-profiles:" + hashlib.sha256(owner.encode()).hexdigest()

    def read(self, principal):
        try:
            snapshot = self.store.load(self._owner(principal))
        except KeyError:
            value = {"schema_version": 1, "revision": 0, "profiles": [], "default_profile_id": None}
        else:
            value = {**thaw_json_value(snapshot.document), "revision": snapshot.revision}
        if self.operator_capsule_id is not None and principal == "capsule/" + self.operator_capsule_id:
            # Older private master profiles remain readable. Do not silently
            # merge conflicting IDs into the operator's versioned catalog.
            legacy_id = "agent-profiles:" + hashlib.sha256(principal.encode()).hexdigest()
            try:
                legacy = self.store.load(legacy_id)
            except KeyError:
                pass
            else:
                old = thaw_json_value(legacy.document)
                if old["profiles"]:
                    value["legacy_private_profiles"] = old["profiles"]
                    value["legacy_guidance"] = "Older private master profiles are retained here. Copy selected entries into profiles using profiles_save and the current operator revision to make them available in the UI. Resolve duplicate IDs explicitly."
        return value

    def save(self, principal, *, profiles, default_profile_id, expected_revision, command_id, preserve_existing=False):
        normalized = validate_profiles_request(dict(profiles=profiles, default_profile_id=default_profile_id,
            expected_revision=expected_revision, command_id=command_id, preserve_existing=preserve_existing))
        ident = self._owner(principal)
        # Namespace command IDs by authenticated owner and preservation mode so
        # flipping preserve_existing cannot replay an earlier save receipt.
        mode_tag = "preserve" if preserve_existing else "replace"
        command = hashlib.sha256((ident + ":" + mode_tag + ":" + identifier(command_id, "command_id")).encode()).hexdigest()
        doc = {"schema_version": 1, "profiles": normalized, "default_profile_id": default_profile_id}
        with _profile_write_lock(getattr(self.store, "database_path", id(self.store))):
            if preserve_existing:
                current = self.read(principal)
                if current['revision'] < expected_revision:
                    raise JobDocumentConflict(
                        "Agent profile revision mismatch",
                        current_revision=current['revision'],
                    )
                # On an older revision the store decides exact-command replay
                # versus conflict; any matched replay already passed preservation.
                if current['revision'] == expected_revision:
                    prior_ids = {row['profile_id'] for row in current['profiles']}
                    if not prior_ids <= {row['profile_id'] for row in normalized}:
                        raise ValueError('Agent profile saves cannot remove existing profiles; '
                            'preserve the current catalog. To remove profiles, save the catalog without them with '
                            'preserve_existing false (application.orchestrators.manage action profiles_save)')
            if expected_revision == 0:
                snapshot = self.store.create(ident, doc, document_schema="agent.creation-profiles",
                    document_schema_version=1, command_id=command)
            else:
                snapshot = self.store.save(ident, doc, expected_revision=expected_revision, command_id=command)
        return {**thaw_json_value(snapshot.document), "revision": snapshot.revision}


__all__ = ["AgentProfiles", "JobDocumentConflict", "validate_profile"]
