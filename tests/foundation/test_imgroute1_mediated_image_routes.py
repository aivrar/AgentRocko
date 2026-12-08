"""imgroute1: picture steps are offered to a mediated route only when AR's one tool rule lets it take tool calls.

A real endpoint pool (its configured rows, as the fleet listing reads them): a DeepSeek route with reasoning off is
marked worker_images and shows its reasoning value; a DeepSeek thinking route (text-only in AR,
model_route_selection.require_agent_tool_support) is not; a DeepSeek row with no reasoning field (the resolver's fixed
harness rows) is not, since the rule cannot judge it; another remote endpoint route is; a local route is not (AR
records nothing of a local model's tool ability); a CLI route keeps the CLI rule; no ComfyUI marks none. The listing
reads the routes once and marks those same rows.
"""
from types import SimpleNamespace

import pytest

from agent_rocko import cli, cli_job_fabric
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.component_application_services import (IMAGE_WORKER_SELF_START_WORDS, IMAGE_WORKER_WORDS,
                                                        build_component_application_service_bindings)
from agent_rocko.endpoint_model_pool import EndpointModelPool
from agent_rocko.optional_components import OptionalComponentStateAuthority

from .test_component_application_services import _catalog

COMFY = SimpleNamespace(installed=lambda: True)
CLI_REF = "model-route:cli/claude-main"
FIXED_REF = "model-route:harness/worker"
MARKED = {CLI_REF, "endpoint:ds-off", "endpoint:other"}


class Adapter:
    def __init__(self, route, *, api_key, context_tokens, timeout_seconds, **options):
        self.route, self.context_tokens, self.options = route, context_tokens, options


def _deepseek(ref, effort):
    return {"route_ref": ref, "provider_id": "deepseek", "endpoint": "https://api.deepseek.com",
            "model": "deepseek-v4-flash", "privacy": "remote_allowed", "context_tokens": 65536, "capacity": 1,
            "credential_ref": "deepseek:test", "reasoning_effort": effort}


def _pool():
    return EndpointModelPool(
        [_deepseek("endpoint:ds-off", "none"), _deepseek("endpoint:ds-think", "high"),
         {"route_ref": "endpoint:other", "provider_id": "openrouter", "endpoint": "https://openrouter.ai/api/v1",
          "model": "openai/gpt-4.1-mini", "privacy": "remote_allowed", "context_tokens": 8192, "capacity": 1,
          "credential_ref": "openrouter:test"}],
        SimpleNamespace(get_for_endpoint=lambda reference, **binding: "synthetic-key"),
        provider_limits={"deepseek": 2, "openrouter": 2}, adapter_factory=Adapter)


class Resolver:
    """The fleet's resolver: a fixed harness row (model_route_execution's shape: no reasoning field), the real pool's
    rows, a local route (LM Studio's row shape) and a CLI route. Counts its reads."""

    def __init__(self):
        self.pool = _pool()
        self.endpoint_pool_error = None
        self.reads = 0

    def configured_model_routes(self):
        self.reads += 1
        return [{"route_ref": FIXED_REF, "provider_id": "deepseek", "model": "deepseek-v4-flash",
                 "privacy": "remote_allowed", "transport": "OpenAICompatibleModelAdapter",
                 "supported_roles": ["worker", "reviewer"], "capacity": 1, "context_tokens": 65536},
                *self.pool.configured_model_routes(),
                {"route_ref": "lmstudio/qwen", "provider_id": "lmstudio", "model": "qwen", "privacy": "local_only",
                 "transport": "openai_compatible", "supported_roles": ["worker", "reviewer"], "capacity": 1,
                 "context_tokens": 32768},
                {"route_ref": CLI_REF, "provider_id": "anthropic", "model": "claude", "privacy": "remote_allowed",
                 "supported_roles": ["worker"], "capacity": 1}]

    def route_statuses(self):
        return []


def test_only_routes_the_tool_rule_can_judge_and_lets_take_tool_calls_are_marked():
    marked = cli._mediated_image_routes(Resolver().configured_model_routes(), COMFY)
    assert marked == MARKED - {CLI_REF}
    # A CLI route is the CLI rule's alone (its job tools, its worker tools mode), never this one's.
    assert CLI_REF not in marked and FIXED_REF not in marked


@pytest.mark.parametrize("comfy", [None, SimpleNamespace(installed=lambda: False)])
def test_no_comfyui_marks_no_mediated_route(comfy):
    assert cli_job_fabric.mediated_image_routes(Resolver().configured_model_routes(), comfy) == frozenset()


def test_a_route_that_takes_no_worker_step_is_not_marked():
    rows = [{**row, "supported_roles": ["reviewer"]} for row in _pool().configured_model_routes()]
    assert cli_job_fabric.mediated_image_routes(rows, COMFY) == frozenset()


def _listing(tmp_path, resolver, *, starts=False, mediated=None):
    seen = []

    def marks(rows):
        seen.append(rows)
        return cli._mediated_image_routes(rows, COMFY)
    binding = {item.capability_id: item for item in build_component_application_service_bindings(
        OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog()), model_route_resolver=resolver,
        image_worker_routes=lambda: frozenset({CLI_REF}), mediated_image_routes=mediated or marks,
        worker_comfy_starts=lambda: starts)}["models.fleet"]
    context = ApplicationServiceContext("imgroute1", ApplicationPrincipal.internal("capsule/rocko", ("models:read",)))
    # A model caller gets a bounded page by default (af7b8e2); these checks read the whole rows.
    return binding.handler(context, {"action": "routes", "whole": True}), seen


@pytest.mark.parametrize("starts", [False, True])
def test_the_real_fleet_listing_marks_them_shows_reasoning_and_says_the_present_words(tmp_path, starts):
    resolver = Resolver()
    view, seen = _listing(tmp_path, resolver, starts=starts)
    rows = {row["route_ref"]: row for row in view["routes"]}
    assert {ref for ref, row in rows.items() if row.get("worker_images")} == MARKED
    assert rows["endpoint:ds-off"]["reasoning_effort"] == "none"
    assert rows["endpoint:ds-think"]["reasoning_effort"] == "high" and "worker_images" not in rows["endpoint:ds-think"]
    assert "reasoning_effort" not in rows[FIXED_REF] and "worker_images" not in rows[FIXED_REF]
    assert "reasoning_effort" not in rows["endpoint:other"] and "worker_images" not in rows["lmstudio/qwen"]
    assert view["guidance"].endswith(IMAGE_WORKER_SELF_START_WORDS if starts else IMAGE_WORKER_WORDS)
    # Fix round (2): one read of the routes; the marks are of the very rows the listing shows.
    assert resolver.reads == 1 and [row["route_ref"] for row in seen[0]] == list(rows)


def test_a_failing_mark_keeps_the_listing_and_the_cli_marks(tmp_path):
    view, _ = _listing(tmp_path, Resolver(), mediated=lambda rows: 1 / 0)
    assert {row["route_ref"] for row in view["routes"] if row.get("worker_images")} == {CLI_REF}
