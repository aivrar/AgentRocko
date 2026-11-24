"""Saved native primary selection; the fleet still owns loading and inference."""
from dataclasses import dataclass, replace

from .inference_model_contracts import InferenceModelLaunchConfiguration
from .inference_model_fleet import InferenceModelFleetError
from .model_provider import ModelProviderError, ModelRoute


LOCAL_PRIMARY_ENV = 'AR_HARNESS_PRIMARY_LOCAL_SETUP'


@dataclass(frozen=True)
class LocalPrimaryExecutor:
    manager: object
    configuration: InferenceModelLaunchConfiguration
    native_tool_owner = False

    @property
    def route(self):
        config = self.configuration
        return ModelRoute('agent-rocko-local', f'http://127.0.0.1:{config.port}/v1',
                          config.served_model_id, 'local_only')

    @property
    def context_tokens(self):
        return self.configuration.request_context_tokens

    def bind_caller(self, caller_id):
        # Resolve at dispatch, never at settings save or startup. Capturing the
        # existing fleet binding pins its generation and real per-slot context.
        from .model_route_execution import _FleetModelExecutor, _fleet_unavailable
        if self.manager is None:
            raise ModelProviderError('route_missing', 'Local model controls are unavailable. Review Models > Load before loading the saved primary setup.')
        try:
            binding = self.manager.execution_binding(self.configuration.route_ref)
        except InferenceModelFleetError as exc:
            raise _fleet_unavailable(exc) from exc
        if binding.configuration_sha256 != self.configuration.semantic_sha256 or replace(binding.route, model_key=None) != self.route:
            raise ModelProviderError('model_configuration_changed',
                'The loaded local model differs from the saved primary setup. Review and load that exact setup, or choose a new primary.')
        return _FleetModelExecutor(self.manager, binding, caller_id, 'saved-primary')

    def execute(self, request, **kwargs):
        raise ModelProviderError('caller_required', 'Bind the saved local primary to its conversation or operation before inference.')

    def primary_status(self):
        # A saved selection is not a running model. No probe, reservation or
        # implicit load occurs while producing this status.
        missing = dict(state='needs_load', published=False, active_health=None,
                       worker_generation=None, active_invocation_count=0, available_capacity=0)
        if self.manager is None:
            return missing
        try:
            status = dict(self.manager.status(self.configuration.instance_id, probe_health=False))
        except (KeyError, InferenceModelFleetError):
            return missing
        if status.get('configuration_sha256') != self.configuration.semantic_sha256:
            return {**missing, 'state': 'configuration_changed'}
        return {**{key: status[key] for key in missing},
                **({"resource_admission": dict(status["resource_admission"])}
                   if status.get("resource_admission") is not None else {})}
