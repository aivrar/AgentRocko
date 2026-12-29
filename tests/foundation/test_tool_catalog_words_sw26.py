"""sw26: asked for two workers on a task with a shared file, the lead twice started nothing and told the person a tool
"in the host catalog" could not be called in this session; it never called tool.schema for it and nothing refused it.
A tool the catalog lists for a role is that role's to use; one missing from the current tool list is only not loaded.

From discovery 124 (routing policy 2.149.0) tool.catalog_page, its page's use line, tool.schema and its miss say so;
start_change names the tools for every other shape; the no-work reminder says to load a listed tool and to call a tool
unavailable only after a real refusal, quoting it. Discovery 123 and older keep their exact words."""
from dataclasses import replace

import pytest

from agent_rocko import start_change as sc
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
from agent_rocko.mediated_tool_contracts import TOOL_DISCOVERY_SCHEMA_VERSIONS
from agent_rocko.owner_turn_record import NO_WORK_NOTE
from .test_mediated_application_services import _chat_binding
from .test_mediated_discovery_versions import _context, _registry
from .test_start_change import _registry as _start_change_registry

# Discovery 123's exact words, as they were before sw26.
OLD_CATALOG = (
    "Find tools visible to this role. Exact IDs or dotted suffixes return only exact matches. Otherwise keywords rank "
    "by name/category matches, then total description matches; partial matches are included. Results are bounded "
    "summaries, not callable schemas. Call tool.schema with the selected exact tool_id to expose its complete schema. "
    "Default8 summaries, at most16KiB per page; descriptions are explicit excerpts. Use next_offset with the same "
    "query to continue. If an exact ID is known, skip search.")
OLD_SCHEMA = (
    "Return and promote the full schema for an exact visible tool ID or advertised function name. An unavailable name "
    "is a lookup miss: use tool.catalog_page to find a visible ID. API action names are not tool IDs. Discovery never "
    "grants execution access.")
OLD_NEXT_STEP = ("These are discovery summaries, not argument schemas. Use tool.schema with the exact tool_id to expose "
                 "a missing tool's complete schema before invoking it.")
OLD_MISS = ("No tool schema is available for that name in this role. Use tool.catalog_page to find an exact visible "
            "tool ID. This lookup did not invoke the requested tool or grant access.")
NEW_MISS = ("No tool schema is available for that name in this role. Use tool.catalog_page to find the exact tool ID; "
            "any tool it lists can be loaded here and then called. This lookup ran nothing and changed no permission.")
LISTED = "Every tool listed here is yours to use."
REFUSAL_ONLY = "only a refusal from that call means it is not allowed."
# Words a model read as "not allowed" although nothing refused it.
NOT_PERMISSION_WORDS = ("not callable", "never grants", "grant access", "visible")


def _discovery(version):
    """tool.catalog_page and tool.schema of one discovery version."""
    registry = _registry(version)
    tool_version = TOOL_DISCOVERY_SCHEMA_VERSIONS[version]
    page_version = "1.4.0" if version >= 124 else "1.3.0"
    return (registry.resolve("tool.catalog_page", page_version).definition,
            registry.resolve("tool.schema", tool_version).definition)


def _same_but_words(new, old):
    keep = lambda definition: {key: value for key, value in definition.as_dict().items()
                               if key not in ("description", "version", "implementation_sha256")}
    return keep(new) == keep(old)


def test_discovery_124_is_policy_2_149_and_123_still_resolves():
    policy = default_harness_routing_policy()
    assert policy.version == "2.170.0"  # Scoped creative-effect delegation and discovery 145.
    binding = _chat_binding()
    assert tool_discovery_version_for_binding(binding) == 145  # Scoped creative-effect delegation and discovery 145.
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.169.0")) == 144
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.168.0")) == 143
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.158.0")) == 133
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.150.0")) == 125
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.149.0")) == 124
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.148.0")) == 123
    assert (TOOL_DISCOVERY_SCHEMA_VERSIONS[124], TOOL_DISCOVERY_SCHEMA_VERSIONS[123]) == ("1.4.0", "1.3.0")


def test_from_124_catalog_page_and_tool_schema_say_a_listed_tool_is_yours_and_123_keeps_its_words():
    (page_new, schema_new), (page_old, schema_old) = _discovery(124), _discovery(123)
    assert (page_new.version, page_old.version) == ("1.4.0", "1.3.0")
    assert (schema_new.version, schema_old.version) == ("1.4.0", "1.3.0")
    assert page_old.description == OLD_CATALOG and schema_old.description == OLD_SCHEMA
    assert LISTED in page_new.description
    # tool.schema says the plain part first and keeps the true part: a lookup changes no permission.
    assert schema_new.description.startswith("Load the full schema of a tool this role may use")
    assert schema_new.description.endswith("A lookup changes no permission.")
    assert "tool.schema" in page_new.description and "tool.catalog_page" in schema_new.description
    for text in (page_new.description, schema_new.description):
        assert "next step" in text and REFUSAL_ONLY in text.lower()
        assert not [word for word in NOT_PERMISSION_WORDS if word in text], text
    # Only the words and the version changed: the arguments, effect, authorities and limits are the same.
    assert _same_but_words(page_new, page_old) and _same_but_words(schema_new, schema_old)


def test_from_124_the_page_says_it_on_its_use_line_and_123_keeps_its_line(tmp_path):
    context = _context(tmp_path)

    def page(version):
        entry = _registry(version).resolve("tool.catalog_page", "1.4.0" if version >= 124 else "1.3.0")
        return entry.handler(context, entry.definition.validate_arguments({"query": "history.read"}))
    new, old = page(124), page(123)
    assert old["next_step"] == OLD_NEXT_STEP
    assert new["next_step"].startswith(LISTED) and "tool.schema" in new["next_step"]
    assert REFUSAL_ONLY in new["next_step"].lower()
    assert set(new) == set(old) and new["match_count"] == old["match_count"] >= 1
    assert [row["tool_id"] for row in new["tools"]] == [row["tool_id"] for row in old["tools"]]


def test_from_124_a_miss_says_a_listed_tool_can_be_loaded_and_is_still_the_same_for_hidden_and_unknown(tmp_path):
    base = _context(tmp_path)
    observer = _context(tmp_path, default_harness_routing_policy().bind(
        "operation.context-history.worker", base.routing_binding.route, core_system_prompt="Core"))
    for version, expected in ((124, NEW_MISS), (123, OLD_MISS)):
        schema = _registry(version).resolve("tool.schema", TOOL_DISCOVERY_SCHEMA_VERSIONS[version])
        said = set()
        for context, name in ((observer, "application.history.read"), (base, "application.no_such.tool")):
            with pytest.raises(LookupError) as miss:
                schema.handler(context, {"tool_id": name})
            said.add(str(miss.value))
        assert said == {expected}, "a hidden name and an unknown one still read the same"
        # A tool this role has still loads.
        assert schema.handler(base, {"tool_id": "application.history.read"})["tool"]["tool_id"] == \
            "application.history.read"


def test_the_catalog_identity_moves_with_the_words_and_stays_stable():
    """As with earlier description changes, the catalog hash is computed from the definitions, not pinned: 124 has its
    own identity, and 123 (and the pinned legacy catalogs 1, 2 and 5) keep theirs."""
    assert _registry(124).catalog_sha256 == _registry(124).catalog_sha256
    assert _registry(124).catalog_sha256 != _registry(123).catalog_sha256
    assert _registry(123).catalog_sha256 == _registry(123).catalog_sha256


def test_from_124_start_change_names_the_tools_for_every_other_shape():
    named = ("application.workspaces.manage", "application.orchestrators.create",
             "application.orchestrators.create_workflow", "application.orchestrators.run_workflow")
    registry = _start_change_registry([], discovery=124)
    new = registry._entries[sc.START_CHANGE_TOOL_ID].definition.as_dict()
    old = _start_change_registry([], discovery=123)._entries[sc.START_CHANGE_TOOL_ID].definition.as_dict()
    assert (new["version"], old["version"]) == ("1.12.0", "1.11.0")
    assert old["description"] == sc.START_CHANGE_DESCRIPTION_V2, "123 keeps its exact text"
    assert new["description"] == sc.START_CHANGE_DESCRIPTION_V3
    assert "Use the separate tools" in old["description"] and "Use the separate tools" not in new["description"]
    for tool_id in (*named, "application.contracts.read"):
        assert tool_id in new["description"]
    # Every tool it names to call is in the same catalog as start_change.
    assert set(named) <= {entry.definition.tool_id for entry in registry._entries.values()}
    assert new["argument_schema"] == old["argument_schema"]
    assert new["implementation_sha256"] != old["implementation_sha256"], "the identity covers the words"


def test_the_no_work_reminder_says_load_a_listed_tool_and_quote_a_real_refusal():
    assert ("Any tool the catalog (tool.catalog_page) lists for you is yours to use: load it with tool.schema by its "
            "exact tool_id and call it.") in NO_WORK_NOTE
    assert ("Say a tool is not available to you only after a call to it was refused, and quote that refusal."
            in NO_WORK_NOTE)
    for kept in ("Host record: this turn only looked things up. It started no workflow and changed nothing.",
                 "or start the work now.", "send it again as it is."):
        assert kept in NO_WORK_NOTE


def test_the_lead_role_says_a_schema_is_only_not_loaded_yet():
    role = default_harness_routing_policy().role_map["orchestrator.primary"]
    assert role.version == "1.21.0"
    assert "If a tool's schema is not loaded yet, load it with tool.schema" in role.instructions
    assert "definition is hidden" not in role.instructions
