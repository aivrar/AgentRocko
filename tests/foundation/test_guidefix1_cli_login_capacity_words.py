"""guidefix1: asked to set the Codex login's capacity to 2, Rocko proposed a whole harness settings save of
cli.worker.capacity, the role profile read once at start, not the login's limit. A CLI login's limit is the capacity
on its route row, changed through server.cli configure. From discovery 127 (routing policy 2.152.0) models.fleet says
so; 126 keeps its exact words."""
from dataclasses import replace

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import CLI_LOGIN_CAPACITY_WORDS, application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry, tool_discovery_version_for_binding
from .test_mediated_application_services import _chat_binding, _specialist_service


GENERAL = ("application.models.fleet", "application.models.fleet.effects")  # Where Rocko read harness_save.


def _fleet_tools(version):
    """models.fleet's tools as the real catalog of that discovery version registers them."""
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        _specialist_service("models.fleet", []), principal_id="capsule/rocko", discovery_version=version),
        discovery_version=version)
    return {entry.definition.tool_id: entry.definition for entry in registry._entries.values()
            if entry.definition.tool_id.startswith("application.models.fleet")}


def test_discovery_127_is_current_and_126_still_resolves():
    assert default_harness_routing_policy().version == "2.170.0"  # 2.152.0 still resolves to 127.
    binding = _chat_binding()
    assert tool_discovery_version_for_binding(binding) == 145  # Scoped creative-effect delegation and discovery 145.
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.169.0")) == 144
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.168.0")) == 143
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.158.0")) == 133
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.152.0")) == 127
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.151.0")) == 126


def test_models_fleet_says_where_a_cli_logins_capacity_lives_from_127_only():
    new, old = _fleet_tools(127), _fleet_tools(126)
    assert set(GENERAL) <= set(new) and set(new) == set(old)
    for tool_id, tool in new.items():
        # The general models.fleet tools gain the sentence (later catalog words follow it); a specialist projection
        # (creator-observe) is built apart and keeps its words.
        said = tool.description.count(CLI_LOGIN_CAPACITY_WORDS)
        assert said == (tool_id in GENERAL)
        assert tool.description.replace(CLI_LOGIN_CAPACITY_WORDS, "") == old[tool_id].description
        assert CLI_LOGIN_CAPACITY_WORDS not in old[tool_id].description
        keep = lambda d: {k: v for k, v in d.as_dict().items() if k not in ("description", "implementation_sha256")}
        assert keep(tool) == keep(old[tool_id])  # Words only: no schema, effect or action changes.
    for words in ("server.cli", '\\"action\\":\\"status\\"', '\\"action\\":\\"configure\\"', "only that row's capacity",
                  "cli.<role>.capacity", "read once at start"):
        assert words.replace('\\"', '"') in CLI_LOGIN_CAPACITY_WORDS
