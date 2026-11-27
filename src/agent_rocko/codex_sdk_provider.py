"""Select the SDK per dispatch, retaining a pre-SDK installation until publication."""
import copy
import json
from contextlib import ExitStack

from .cli_job_sandbox import job_program
from .claude_sdk_runtime import CodexSdkRuntimeStore
from .model_provider import ModelProviderError
from .native_cli_provider import CONFIGURED_DEFAULT_MODEL, CodexCliModelAdapter


def selected_sdk(adapter):
    root = getattr(adapter, "managed_cli_state_root", None)
    if root is not None and adapter.provider_name == "codex":
        store = CodexSdkRuntimeStore(root)
        if store.record() is not None:
            return store
    return None


def sdk_command(python, cwd, model, effort, tier, *, sandbox="read-only", internet=False,
                server="{}", mediated=False, read_tools_only=False):
    command = [str(python), "-I", str(job_program("codex_sdk_worker.py")),
               "--cd", str(cwd), "--sandbox", sandbox]
    from .codex_sdk_worker import call_overrides
    if mediated:
        command.append("--mediated")
    overrides = call_overrides(sandbox, internet, server, mediated, effort, tier)
    if read_tools_only:
        overrides += ["features.shell_tool=false", "features.code_mode.enabled=false"]
    for override in overrides:
        command.extend(["--config", override])
    if model != CONFIGURED_DEFAULT_MODEL:
        command.extend(["--model", model])
    return [*command, "-"]


class CodexSdkModelAdapter(CodexCliModelAdapter):
    _sdk_bound = False

    @property
    def host_only_exchange(self):
        # SDK feature switches do not prove that replay is side-effect free.
        if not super().host_only_exchange or self._sdk_bound:
            return False
        try:
            return selected_sdk(self) is None
        except (OSError, ValueError):
            return False

    def _execute_versioned(self, request, **options):
        with ExitStack() as stack:
            try:
                store = selected_sdk(self)
                if store is not None:
                    python, _ = stack.enter_context(store.execution())
            except (OSError, ValueError) as error:
                raise ModelProviderError("provider_unavailable", "Check the installed Codex SDK in Runtime updates.") from error
            if store is None:
                return super()._execute_versioned(request, **options)
            bound = copy.copy(self)
            bound._sdk_bound = True
            bound.executable = str(python)
            from .codex_sdk_worker import subscription_environment
            bound.environment = subscription_environment(self.environment)
            result = bound._execute_pinned(request, **options)
            store.note_served(python)
            return result

    def _command(self, request, prompt_path):
        if not self._sdk_bound:
            return super()._command(request, prompt_path)
        server = "{}"
        mediated = self._uses_host_tools(request)
        if self.mcp_executable and not mediated:
            caller = self.environment.get("AR_MCP_CALLER_ID")
            env = ",env={AR_MCP_CALLER_ID=" + json.dumps(caller) + "}" if caller else ""
            server = ("{agent_rocko={command=" + json.dumps(self.mcp_executable)
                      + ",args=[],required=true,startup_timeout_sec=30" + env + "}}")
        return sdk_command(self.executable, self.workspace_root, self.route.model, self.reasoning_effort,
                           self.service_tier, server=server, mediated=mediated)
