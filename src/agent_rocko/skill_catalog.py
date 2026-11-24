"""Paged metadata discovery across skill sources; never selects or activates skills."""
import hashlib
import json

from .skill_candidate_inventory import read_candidates
from .skill_search import matches, search_terms

SOURCES = ("builtin", "published", "reference", "candidate")
STATUSES = ("available", "disabled", "published", "reference_only", "candidate", "archived")
MAX_PAGE_BYTES = 24 * 1024


def _reference_library(fabric):
    # Skill discovery must not initialize unrelated tool archives/dispositions.
    if fabric.harness_behavior_library is None:
        from .harness_behavior_library import HarnessBehaviorLibrary
        with fabric._donor_library_lock:
            if fabric.harness_behavior_library is None:
                try:
                    fabric.harness_behavior_library = HarnessBehaviorLibrary(
                        fabric.source_root / 'config' / 'product' / 'harness-library')
                except Exception as error:
                    fabric.harness_behavior_library_error = type(error).__name__
                else:
                    fabric.harness_behavior_library_error = None
    return fabric.harness_behavior_library


def _entry(identifier, name, description, source, status, *, roles=(), authorities=(),
           tools=(), phases=(), fingerprint=None):
    return {
        "entry_id": source + ":" + identifier, "skill_id": name,
        "source": source, "status": status, "description": description[:512],
        "description_truncated": len(description) > 512,
        "allowed_roles": list(roles[:16]), "allowed_role_count": len(roles),
        "required_authorities": list(authorities[:16]), "required_authority_count": len(authorities),
        "required_tools": list(tools[:16]), "required_tool_count": len(tools),
        "selected_phases": list(phases[:16]), "selected_phase_count": len(phases),
        "fingerprint": fingerprint,
    }


def skill_catalog_page(fabric, owner, *, query=None, source=None, status=None,
                       role_id=None, cursor=None, limit=16):
    terms = search_terms(query)
    if source is not None and source not in SOURCES:
        raise ValueError("Unknown skill source")
    if status is not None and status not in STATUSES:
        raise ValueError("Unknown skill status")
    if type(limit) is not int or not 1 <= limit <= 16:
        raise ValueError("Skill page limit must be 1 to 16")
    policy = None if fabric.harness is None else fabric.harness.runtime.routing_policy
    roles = {} if policy is None else policy.role_map
    if role_id is not None and role_id not in roles:
        raise ValueError("Unknown role in the current routing policy")
    selected_sources = (source,) if source else SOURCES
    selector = hashlib.sha256(json.dumps(
        [owner, terms, source, status, role_id, None if policy is None else policy.policy_sha256],
        separators=(",", ":"), ensure_ascii=True,
    ).encode()).hexdigest()
    start, after = selected_sources[0], None
    if cursor is not None:
        if not isinstance(cursor, str) or len(cursor.encode()) > 256:
            raise ValueError("Invalid skill cursor")
        try:
            saved = json.loads(cursor)
            start, after = saved["source"], saved["after"]
            if set(saved) != {"source", "after", "selector"} or saved["selector"] != selector:
                raise ValueError("Skill filters or routing changed; restart the search")
            if start not in selected_sources or (after is not None and
                    (not isinstance(after, str) or len(after) > 145)):
                raise ValueError("Invalid skill cursor")
        except (KeyError, TypeError, json.JSONDecodeError) as error:
            raise ValueError("Invalid skill cursor") from error

    phases = {}
    if policy is not None:
        for route in policy.phase_routes:
            for skill_id in route.skill_ids:
                phases.setdefault(skill_id, []).append(route.phase)
    result = {"schema_version": 1, "entries": [], "next_cursor": None,
              "unavailable_sources": [], "pending_cleanup_count": 0, "instructions_included": False,
              "activation_performed": False, "query": query or "",
              "policy_version": None if policy is None else policy.version,
              "guidance": "Metadata only. References and candidates are inactive. Discovery does not select a skill, grant tools or activate it. Role filters include only explicit role bindings. All query terms must match. If next_cursor is present, continue with unchanged filters, even on an empty page. Only when entries is empty and next_cursor is null, use fewer terms or omit query. For candidate instructions, use the entry's inspection_request with application.orchestrators.read. The reader still checks owner access; inspection does not activate or qualify the proposal."}

    def continuation(kind, identifier):
        return json.dumps({"source": kind, "after": identifier, "selector": selector}, separators=(",", ":"))

    def add(row):
        # All returned metadata, including long role/tool lists, has a byte bound.
        probe = {**result, "entries": [*result["entries"], row]}
        if len(json.dumps(probe, ensure_ascii=False).encode()) > MAX_PAGE_BYTES - 512:
            if not result["entries"]:
                raise ValueError("Skill metadata exceeds its page bound")
            return False
        result["entries"].append(row)
        return True

    for kind in selected_sources[selected_sources.index(start):]:
        current_after = after if kind == start else None
        rows = []
        next_after = None
        if kind == "builtin":
            if policy is None:
                result["unavailable_sources"].append(kind)
                continue
            for skill in sorted(policy.skills, key=lambda value: value.skill_id):
                if current_after and skill.skill_id <= current_after:
                    continue
                state = "available" if skill.enabled and skill.qualified else "disabled"
                if status and state != status or role_id and role_id not in skill.allowed_roles:
                    continue
                if matches(terms, skill.skill_id, skill.description, *skill.required_authorities):
                    rows.append((skill.skill_id, _entry(skill.skill_id, skill.skill_id,
                        skill.description, kind, state, roles=skill.allowed_roles,
                        authorities=skill.required_authorities,
                        phases=tuple(phases.get(skill.skill_id, ())), fingerprint=skill.instruction_sha256)))
        elif kind == "reference":
            if role_id or status and status != "reference_only":
                continue
            library = _reference_library(fabric)
            if library is None:
                result["unavailable_sources"].append(kind)
                continue
            for skill in sorted(library.entries, key=lambda value: value.entry_id):
                if skill.kind == "profile" or current_after and skill.entry_id <= current_after:
                    continue
                if matches(terms, skill.name, skill.description, *skill.required_tool_ids):
                    rows.append((skill.entry_id, _entry(skill.entry_id, skill.name,
                        skill.description, kind, "reference_only", tools=skill.required_tool_ids,
                        fingerprint=skill.instruction_sha256)))
        elif kind == "candidate":
            if role_id or status and status not in {"candidate", "archived"}:
                continue
            if fabric.skill_packages is None:
                result["unavailable_sources"].append(kind)
                continue
            page = read_candidates(fabric.skill_packages, owner, query=query,
                after_package_id=current_after, include_archived=status != "candidate")
            next_after = page["next_after_package_id"]
            result["pending_cleanup_count"] = page["pending_cleanup_count"]
            for item in page["candidates"]:
                if item.get("cleanup_pending"):
                    continue
                state = "archived" if item["archived"] else "candidate"
                if status is None or status == state:
                    entry = _entry(item["package_id"], item["name"],
                        item["description"], kind, state, fingerprint=item["package_sha256"])
                    entry["inspection_request"] = {"action": "skill_candidate",
                        "capsule_id": owner, "package_id": item["package_id"]}
                    rows.append((item["package_id"], entry))
        else:
            if status and status != "published":
                continue
            if fabric.skill_packages is None:
                result["unavailable_sources"].append(kind)
                continue
            page = fabric.skill_packages.published_page(query=query, role_id=role_id,
                role_authorities=None if role_id is None else roles[role_id].authorities,
                after_package_id=current_after, limit=max(1, limit - len(result["entries"])))
            next_after = page["next_after_package_id"]
            for item in page["entries"]:
                rows.append((item["package_id"], _entry(item["package_id"], item["skill_id"],
                    item["description"], kind, "published", roles=tuple(item["allowed_roles"]),
                    authorities=tuple(item["required_authorities"]), tools=tuple(item["approved_tools"]),
                    phases=tuple(phases.get(item["skill_id"], ())), fingerprint=item["instruction_sha256"])))
        previous = current_after
        for identifier, row in rows:
            if len(result["entries"]) == limit or not add(row):
                result["next_cursor"] = continuation(kind, previous)
                return result
            previous = identifier
        if next_after is not None:
            # A selective search can have an empty page. Continue the bounded scan;
            # never label it as exhausted or skip matching entries beyond the window.
            result["next_cursor"] = continuation(kind, next_after)
            return result
        if len(result["entries"]) == limit and kind != selected_sources[-1]:
            result["next_cursor"] = continuation(selected_sources[selected_sources.index(kind) + 1], None)
            return result
    return result
