"""Permission and effect checks for role packs on the shared application routes."""

from .application_services import ApplicationServiceError, approved_model_call
from .role_packs import distill_role_skills_preview, stage_distilled_skills

PACK_READ_ACTIONS = {
    "distill_skills_preview": {"capsule_id", "window_limit", "min_support", "after_name", "limit"},
    "role_packs_list": set(),
    "role_packs_seasoning": {"capsule_id"},
    "role_packs_search_github": {"query", "pack_kind"},
}
_BUILD = {
    "capsule_id", "pack_id", "pack_kind", "version", "name", "description",
    "author", "recommended_apps", "model_tier_hint", "include_knowledge",
}
PACK_MANAGEMENT_FIELDS = {
    "distill_skills_stage": {"capsule_id", "name", "expected_sha256", "window_limit", "min_support"},
    "role_packs_export_preview": _BUILD,
    "role_packs_export_zip": {"capsule_id", "plan_id"},
    "role_packs_preflight": {"capsule_id", "source_kind", "source"},
    "role_packs_install": {"capsule_id", "plan_id", "import_profile", "import_lessons", "stage_skills"},
    "role_packs_publish_preview": _BUILD | {"repo_name", "visibility"},
    "role_packs_publish": {"capsule_id", "plan_id"},
    "role_packs_remove": {"capsule_id", "pack_id"},
    "role_packs_configure_milestone": {"capsule_id", "milestone_threshold"},
}
PACK_EFFECT_ACTIONS = frozenset({
    "distill_skills_stage", "role_packs_export_zip", "role_packs_install", "role_packs_publish",
    "role_packs_remove", "role_packs_configure_milestone",
})


def _arguments(payload, fields):
    if set(payload) - fields - {"action"}:
        raise ValueError("Unexpected role pack request fields")
    result = {key: payload[key] for key in fields if key in payload}
    if isinstance(result.get("recommended_apps"), tuple):
        result["recommended_apps"] = list(result["recommended_apps"])
    return result


def _check(context):
    if context.cancelled():
        raise ApplicationServiceError("capability.cancelled", "Role pack request cancelled", status=409)
    if context.deadline_expired():
        raise ApplicationServiceError("capability.deadline_exceeded", "Role pack request deadline expired", status=504)


def _capsule(value):
    if not isinstance(value, str) or not value or len(value.encode()) > 128:
        raise ValueError("capsule_id must identify one role")
    return value


def _readable(fabric, principal, capsule_id=None):
    authority = fabric.history_authority(principal)
    if not authority.readable_capsule_ids or (capsule_id is not None and capsule_id not in authority.readable_capsule_ids):
        raise PermissionError("History is not readable for the selected role")
    return authority


def read_role_packs(host, fabric, context, payload):
    action = payload["action"]
    args = _arguments(payload, PACK_READ_ACTIONS[action])
    principal_id = context.principal.principal_id
    _check(context)
    if action == "role_packs_list":
        initial = _readable(fabric, principal_id)
        result = host.list_packs(readable_capsule_ids=initial.readable_capsule_ids)
        roles = [
            {"id": capsule.capsule_id, "name": capsule.name, "kind": capsule.capsule_kind}
            for capsule in fabric.agent_graph.snapshot().capsules
            if capsule.capsule_id in initial.readable_capsule_ids
        ]
        current = _readable(fabric, principal_id)
        result["roles"] = [role for role in roles if role["id"] in current.readable_capsule_ids]
        result["packs"] = [pack for pack in result["packs"] if pack["capsule_id"] in current.readable_capsule_ids]
        return result
    if action == "role_packs_search_github":
        _readable(fabric, principal_id)
        result = host.search_github(**args)
        _readable(fabric, principal_id)
        return result
    capsule_id = _capsule(args.pop("capsule_id", None))
    for key in ("window_limit", "min_support", "limit"):
        value = args.get(key)
        if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 3:
            args[key] = int(value)
    reader = distill_role_skills_preview if action == "distill_skills_preview" else host.seasoning_summary
    return reader(fabric, capsule_id=capsule_id, principal_id=principal_id, check=lambda: _check(context), **args)


def manage_role_packs(host, fabric, profiles, context, payload, *, is_person):
    action = payload["action"]
    args = _arguments(payload, PACK_MANAGEMENT_FIELDS[action])
    capsule_id = _capsule(args.pop("capsule_id", None))
    principal_id = context.principal.principal_id
    exact_card = approved_model_call(context) and context.local_ui_approved and context.task_grant is None
    if action in PACK_EFFECT_ACTIONS and not (is_person or exact_card):
        raise PermissionError("This role pack action requires the person or exact approval on a card")
    if context.coordination_action is not None:
        raise PermissionError("Coordination calls cannot manage role packs")

    def check():
        _check(context)
        _readable(fabric, principal_id, capsule_id)
        if action in PACK_EFFECT_ACTIONS or action == "role_packs_publish_preview":
            fabric.require_capsule_permission(principal_id=principal_id, capsule_id=capsule_id,
                                              permission="publish_content")

    check()
    identity = {"capsule_id": capsule_id, "principal_id": principal_id, "check": check}
    approval = {"is_person": is_person, "approved_card": exact_card}
    if action == "distill_skills_stage":
        return stage_distilled_skills(fabric, **identity, **approval, **args)
    if action == "role_packs_export_preview":
        return host.export_preview(fabric, **identity, **args)
    if action == "role_packs_export_zip":
        return host.export_zip(**identity, **args)
    if action == "role_packs_preflight":
        return host.preflight(target_capsule_id=capsule_id, principal_id=principal_id,
                              local_file=is_person,
                              can_read_export=lambda owner: owner in _readable(fabric, principal_id).readable_capsule_ids,
                              check=check, **args)
    if action == "role_packs_install":
        return host.install(fabric=fabric, agent_profiles=profiles, target_capsule_id=capsule_id,
                            principal_id=principal_id, check=check, **approval, **args)
    if action == "role_packs_publish_preview":
        return host.publish_preview(fabric, **identity, **args)
    if action == "role_packs_publish":
        return host.publish(**identity, **approval, **args)
    if action == "role_packs_remove":
        return host.remove_pack(capsule_id=capsule_id, **args)
    return host.configure_milestone(capsule_id, args.get("milestone_threshold"))
