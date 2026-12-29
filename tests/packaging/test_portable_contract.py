"""Static contract checks for the reproducible Linbox/WSL package."""

from __future__ import annotations

import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_linbox_manifest_owns_one_ar_distro_and_ingress():
    manifest = json.loads((ROOT / "packaging/linbox/app.json").read_text())
    assert manifest["name"] == "Agent Rocko"
    assert manifest["distro"] == "linbox-Agent_Rocko"
    assert manifest["port"] == manifest["bridge_port"] == 10190
    assert manifest["snapshot"] is True
    assert manifest["repo"] == ""
    assert manifest["deps"] == ""
    assert "TQ" not in manifest["start"]
    assert "Omni" not in manifest["start"]
    assert "TTS" not in manifest["start"]


def test_linux_runtime_uses_direct_python_and_no_venv():
    setup = (ROOT / "packaging/linux/setup.sh").read_text()
    start = (ROOT / "packaging/linux/start.sh").read_text()
    build = json.loads((ROOT / "packaging/linux/distro-build.json").read_text())
    combined = setup + start
    assert 'AR_PYTHON="/usr/local/bin/python3.14"' in setup
    assert "libzstd-dev" in setup
    assert "libbluetooth-dev" in setup
    assert "rubberband-cli" in setup
    assert "bubblewrap" in setup
    assert "util-linux" in setup
    assert "espeak-ng" in setup
    assert "sox" in setup
    assert "libdb5.3t64" in setup
    assert "libgdbm6t64" in setup
    assert "libreadline8t64" in setup
    assert '"$AR_PYTHON" -m pip install' in setup
    assert "--break-system-packages" in setup
    assert 'if [[ "$AR_IMAGE_BUILD" != "1" ]]; then' in setup
    assert "pip_arguments+=(--no-index)" in setup
    assert "--no-build-isolation" in setup
    assert "qualified-core-cp314.lock" in setup
    assert "qualified-foundation-cp314.lock" not in setup
    assert "speecht5-engine-candidates.txt" not in setup
    assert "omni-music-engine-candidates.txt" not in setup
    assert "vllm-candidates.txt" not in setup
    assert "shared-ml-candidates.txt" not in setup
    assert (
        "PyYAML==6.0.3"
        in (ROOT / "packaging/linux/requirements/qualified-core-cp314.lock").read_text()
    )
    assert (
        "pyarrow==25.0.1"
        in (
            ROOT / "packaging/linux/requirements/qualified-foundation-cp314.lock"
        ).read_text()
    )
    assert (
        "diffusers==0.40.0"
        in (
            ROOT / "packaging/linux/requirements/qualified-foundation-cp314.lock"
        ).read_text()
    )
    assert (
        "vllm==0.28.0"
        not in (
            ROOT / "packaging/linux/requirements/qualified-core-cp314.lock"
        ).read_text()
    )
    assert "qualified-vllm-runtime-cp314.lock" not in setup
    assert 'if [[ -n "$AR_PYTHON_GROUPS" ]]' in setup
    assert '"$AR_PYTHON" -m pip check' in setup
    assert 'exec "$AR_PYTHON" -I -B -X faulthandler "$AR_INSTALLED_SOURCE/packaging/linux/run_service.py" serve' in start
    assert '"$AR_PYTHON" -I -B "$AR_INSTALLED_SOURCE/packaging/linux/configure_resources.py"' in start
    assert '"$AR_PYTHON" -I -B "$AR_INSTALLED_SOURCE/packaging/linux/initialize_state.py"' in start
    assert "packaging/linux/configure_resources.py" in start
    assert "packaging/linux/configure_resources.py" not in setup
    assert "AR_ENABLE_GLOBAL_RESOURCE_BROKER=1" in start
    assert "AR_GLOBAL_RESOURCE_CONFIG" in start
    assert "AR_GLOBAL_RESOURCE_DATABASE" in start
    assert "venv" not in combined.lower()
    assert build["runtime"]["python_installation"] == "direct-ar-owned-cpython"
    assert build["runtime"]["python_target"] == "3.14.7"
    assert build["runtime"]["qualified_foundation_lock"].endswith(".lock")
    assert build["runtime"]["qualified_foundation_lock"].endswith(
        "qualified-core-cp314.lock"
    )
    assert build["runtime"]["venv_default"] is False
    assert build["content_policy"]["donor_distros_required_at_runtime"] is False
    assert "build-essential" not in build["runtime_system_packages"]
    assert (
        "build-essential" in build["build_only_system_packages_removed_before_export"]
    )
    assert 'python_build_required=0' in setup
    assert 'system_packages=("${runtime_packages[@]}")' in setup
    assert 'if [[ "$python_build_required" == "1" ]]; then' in setup
    assert 'system_packages+=("${build_packages[@]}")' in setup
    assert 'apt-get purge -y --auto-remove "${build_packages[@]}"' in setup
    assert "Build-only package remained in the final distro" in setup
    assert "/tmp/*" not in setup
    assert "/var/tmp/*" not in setup


def test_portable_builder_excludes_development_and_donor_runtime_directories():
    builder = (ROOT / "packaging/build-portable.ps1").read_text()
    assert "'.venv'" not in builder
    assert "'tests'" not in builder
    assert "'.git'" not in builder
    assert "config\\migration" not in builder
    assert "contracts\\migration" not in builder
    assert "'engines'" in builder
    assert "'packaging\\windows'" in builder
    assert "'native\\windows_guardian\\src'" in builder
    assert "windows\\build_native_host.ps1" in builder
    assert "linux_template.exe" not in builder
    assert "Copy-Item -LiteralPath $guardianExe -Destination (Join-Path $stageRoot 'AgentRocko.exe')" in builder
    assert "AgentRockoRuntime.exe" in builder
    assert "cargo.exe build --release --locked" in builder
    assert "--guardian-bootstrap" in builder
    assert "guardian-state\\active.guard" in builder
    assert "wsl.exe --export" in builder
    assert "% [uint64]4294967296" in builder
    assert "env -u PYTHONPATH" in builder
    assert "--cd /" in builder
    assert "/usr/local/lib/python3.14/site-packages" in builder
    assert "__pycache__" in builder
    assert "$_.Extension -in @('.pyc', '.pyo')" in builder
    assert "requiredStageFile" in builder
    assert "packaging\\linux\\setup.sh" in builder
    assert "build_toolchain_included = $false" in builder
    assert "System.Text.UTF8Encoding -ArgumentList $false" in builder
    assert "artifact-manifest.json') -Encoding utf8" not in builder


def test_portable_builder_bounds_setup_cpu_and_proves_exact_temporary_cleanup():
    builder = (ROOT / "packaging/build-portable.ps1").read_text(encoding="utf-8")

    assert "$hostLogicalProcessors = [int][Environment]::ProcessorCount" in builder
    assert "$setupCpuCount = [Math]::Max(2, $halfHostLogicalProcessors)" in builder
    assert "$setupCpuCount = [Math]::Min(8, $setupCpuCount)" in builder
    assert (
        "$setupCpuCount = [int][Math]::Min($hostLogicalProcessors, $setupCpuCount)"
        in builder
    )
    assert builder.count("        'taskset',") == 1
    assert "        '--cpu-list',\n        $setupCpuList,\n        'env'," in builder

    try_start = builder.index("try {")
    import_root_create = builder.index(
        "New-Item -ItemType Directory -Path $importRoot | Out-Null", try_start
    )
    wsl_import = builder.index("& wsl.exe --import $buildDistro", import_root_create)
    assert try_start < import_root_create < wsl_import
    assert "$registered =" not in builder

    cleanup = builder[builder.rindex("finally {") :]
    assert cleanup.startswith("finally {\n    if (-not $KeepBuildDistro -and $importAttempted) {")
    assert cleanup.count("& wsl.exe --list --quiet") == 2
    assert "Could not enumerate WSL distributions during build cleanup" in cleanup
    assert "Could not unregister the exact temporary build distro" in cleanup
    assert "Could not verify WSL distributions after build cleanup" in cleanup
    assert "Exact temporary build distro survived cleanup" in cleanup
    assert "[System.IO.FileAttributes]::ReparsePoint" in cleanup
    assert cleanup.index("Exact temporary build distro survived cleanup") < cleanup.index(
        "Remove-Item -LiteralPath $importRoot -Recurse -Force"
    )
    assert "Temporary WSL import root survived cleanup" in cleanup


def test_isolated_wheel_qualifier_uses_the_minimal_package_facade():
    qualifier = (ROOT / "packaging/linux/qualify_wheel_target.py").read_text()
    assert "from agent_rocko.qualified_native_component import (" in qualifier
    assert " resolve_qualified_native_component_lock(" in qualifier
    assert "agent_rocko.resolve_qualified_native_component_lock(" not in qualifier


def test_windows_guardian_is_small_native_and_whole_product_replacement_is_bounded():
    guardian = (ROOT / "native/windows_guardian/src/main.rs").read_text()
    cargo = (ROOT / "native/windows_guardian/Cargo.toml").read_text()
    replacement = (
        ROOT / "src/agent_rocko/installed_product_replacement.py"
    ).read_text()
    start = (ROOT / "packaging/linux/start.sh").read_text()
    contract = json.loads(
        (
            ROOT / "contracts/product/installed-product-replacement.schema.json"
        ).read_text()
    )
    status_contract = json.loads(
        (ROOT / "contracts/product/windows-guardian-state.schema.json").read_text()
    )
    assert "[dependencies]\n\n" in cargo
    assert 'windows_subsystem = "windows"' in guardian
    assert "ENVELOPE_PATHS: [&str; 6]" in guardian
    assert "--guardian-bootstrap" in guardian
    assert "--guardian-apply" in guardian
    assert "--guardian-rollback" in guardian
    assert "--guardian-clear-safe-mode" in guardian
    assert "repeated-runtime-failure" in guardian
    assert "linbox-Agent_Rocko" in guardian
    assert "--wsl-distro" in guardian
    assert "guardian.wsl-replacement.completed" in guardian
    assert "archive_wsl_persistent_state" in guardian
    assert "export_wsl_backup" in guardian
    assert "unregister_wsl" in guardian
    assert "recover_wsl_backup" in guardian
    assert "cmd.exe" not in guardian
    # One fixed ownership check runs absolute System32 PowerShell before any disk is attached. Nothing else does.
    assert 'command::new("powershell' not in guardian.lower()
    assert "windows_seam::system_powershell()" in guardian
    assert guardian.count("powershell_command(") <= 1
    assert guardian.count('include_str!("wsl_owner.ps1")') == 1
    assert "shell=True" not in replacement
    assert "INSTALLED_PRODUCT_ENVELOPE_PATHS" in replacement
    assert "promotion_performed: bool = False" in replacement
    assert "AGENT_ROCKO_RECOVERY_HANDOFF_SHA256" in start
    assert "AR_BUILD_ID" in start
    assert 'AR_INSTALLED_BUILD_ID_FILE="/etc/agent-rocko-build-id"' in start
    assert "Refusing stale Agent Rocko Linux source/rootfs identity" in start
    assert "Refusing guardian launch without an installed Linux build identity" in start
    setup = (ROOT / "packaging/linux/setup.sh").read_text()
    assert 'AR_ENVELOPE_MANIFEST="$AR_SOURCE/artifact-manifest.json"' in setup
    assert 'target = Path("/etc/agent-rocko-build-id")' in setup
    assert 'build_id = f"build-{rootfs_sha256.lower()}"' in setup
    builder = (ROOT / "packaging/build-portable.ps1").read_text()
    assert "'AR_IMAGE_BUILD=1'" in builder
    assert "'--wsl-distro'" in builder
    assert "'linbox-Agent_Rocko'" in builder
    assert (
        'cp -a "$AR_SOURCE/native"' in (ROOT / "packaging/linux/setup.sh").read_text()
    )
    assert contract["additionalProperties"] is False
    assert status_contract["additionalProperties"] is False


def test_tts_engine_is_ar_owned_and_excludes_donor_runtime_payloads():
    setup = (ROOT / "packaging/linux/setup.sh").read_text()
    engine = ROOT / "engines/tts_server"
    config = (engine / "server/config.py").read_text()
    api = (engine / "server/tts_api_server.py").read_text()
    assert 'cp -a "$AR_SOURCE/engines"' in setup
    assert (engine / "ORIGIN.md").is_file()
    assert not (engine / "server/setup.sh").exists()
    assert not (engine / "server/install_model.sh").exists()
    assert "linbox-TTS_Server" not in config
    assert "/opt/tts_server" not in config
    assert "Path(sys.executable).resolve()" in config
    assert '"AR_TTS_INTERNAL_PORT", "18190"' in config
    assert "model-specific Python override environments" in config
    assert "--bind-lan" not in api
    assert "taskkill" not in api


def test_omni_engine_is_ar_owned_and_uses_no_donor_override_or_venv():
    engine = ROOT / "engines/omni"
    runtime = (engine / "server/minimax_music3_runtime.py").read_text()
    worker = (engine / "server/minimax_music3_worker.py").read_text()
    setup = (ROOT / "packaging/linux/setup.sh").read_text()
    assert 'cp -a "$AR_SOURCE/engines"' in setup
    assert (engine / "ORIGIN.md").is_file()
    assert (engine / "app.json").is_file()
    assert "ModularPipeline" in runtime
    assert "pretrained_model_name_or_path=str(self.model_path)" in runtime
    assert "MiniMax component load was incomplete" in runtime
    assert "127.0.0.1" in worker
    assert "AR_OMNI_WORKER_TOKEN" in worker
    assert "refuses venv execution" in worker
    assert "/opt/omni_studio" not in runtime + worker
    assert "overrides/minimax_music3" not in runtime + worker


def test_vme_project_slice_is_ar_owned_and_packaged_without_a_donor_runtime():
    store = (ROOT / "src/agent_rocko/vme_project_store.py").read_text()
    services = (ROOT / "src/agent_rocko/vme_application_services.py").read_text()
    ingress = (ROOT / "src/agent_rocko/served_ui.py").read_text()
    builder = (ROOT / "packaging/build-portable.ps1").read_text()
    contract = json.loads(
        (ROOT / "contracts/product/vme-project-foundation.schema.json").read_text()
    )
    assert "AgentRockoVmeProjectStore" in store
    assert "vme.project" in store
    assert "vme.render-contract/2" in store
    assert "VmeApplicationAuthority" in services
    assert "register_artifact" in services
    assert "vme.timeline.changed" in services
    assert '"/api/project/save"' in ingress
    assert '"/api/project/current"' in ingress
    assert "VmeProjectConflictError" in ingress
    assert "'src'" in builder
    assert "'contracts\\product'" in builder
    assert contract["properties"]["schema"] == {"const": "vme.project"}
    assert "media_bin" in contract["required"]
    assert "video-maker-editor-windows" not in store + services + ingress + builder


def test_structured_operation_log_contract_is_packaged_and_runtime_integrated():
    source = (ROOT / "src/agent_rocko/operation_debug_log.py").read_text()
    runtime = (ROOT / "src/agent_rocko/runtime_supervisor.py").read_text()
    builder = (ROOT / "packaging/build-portable.ps1").read_text()
    contract = json.loads(
        (ROOT / "contracts/product/operation-debug-event.schema.json").read_text()
    )
    assert "class OperationDebugLog" in source
    assert "operations.jsonl" in source
    assert "[REDACTED]" in source
    assert "runtime.minimax.generate" in runtime
    assert "OperationDebugLog" in runtime
    assert "'contracts\\product'" in builder
    assert contract["properties"]["schema_version"] == {"const": "1.0.0"}
    assert contract["additionalProperties"] is False


def test_optional_component_authority_is_packaged_and_keeps_everything_opt_in():
    source = (ROOT / "src/agent_rocko/optional_components.py").read_text()
    catalog = json.loads((ROOT / "config/product/optional-components.json").read_text())
    catalog_contract = json.loads(
        (ROOT / "contracts/product/optional-component-catalog.schema.json").read_text()
    )
    state_contract = json.loads(
        (ROOT / "contracts/product/optional-component-state.schema.json").read_text()
    )
    packaging = (ROOT / "pyproject.toml").read_text()
    builder = (ROOT / "packaging/build-portable.ps1").read_text()
    assert "class OptionalComponentPlanner" in source
    assert "class OptionalComponentStateAuthority" in source
    assert "executes_commands" in source
    assert all(
        (component["default_installed"] is False)
        or (component.get("install_method") == "built_in" and component.get("expensive") is False)
        for component in catalog["components"]
    )
    assert catalog["python"]["version"] == "3.14.7"
    assert catalog["python"]["installation_mode"] == "direct"
    assert catalog["python"]["virtual_environment_policy"] == "none_by_default"
    assert "config/product/*.json" in packaging
    assert "'config\\product'" in builder
    assert catalog_contract["properties"]["schema_version"] == {"const": "1.0.0"}
    assert state_contract["properties"]["schema_version"] == {"const": "1.0.0"}


def test_inference_team_catalog_and_planner_are_packaged_as_no_effect_metadata():
    source = (ROOT / "src/agent_rocko/inference_team_specs.py").read_text()
    catalog = json.loads(
        (ROOT / "config/product/inference-team-specs.json").read_text()
    )
    contract = json.loads(
        (ROOT / "contracts/product/inference-team-spec-catalog.schema.json").read_text()
    )
    packaging = (ROOT / "pyproject.toml").read_text()
    assert "class InferenceTeamSpecCatalog" in source
    assert "executes_commands" in source
    assert "mutates_state" in source
    assert catalog["catalog_id"] == "agent-rocko.inference-team-specs/1"
    assert len(catalog["team_specs"]) == 4
    assert "config/product/*.json" in packaging
    assert contract["properties"]["schema_version"] == {"const": "1.0.0"}
    assert contract["additionalProperties"] is False


def test_application_service_catalog_is_packaged_and_frontend_neutral():
    source = (ROOT / "src/agent_rocko/application_services.py").read_text()
    catalog = json.loads(
        (ROOT / "config/product/application-services.json").read_text()
    )
    contract = json.loads(
        (ROOT / "contracts/product/application-service-catalog.schema.json").read_text()
    )
    packaging = (ROOT / "pyproject.toml").read_text()

    identities = [item["capability_id"] for item in catalog["capabilities"]]
    assert catalog["product_id"] == "agent-rocko"
    # The catalog is the count's source of truth (Phase 2: no fixed number that goes stale as services are added).
    assert identities and len(identities) == len(set(identities))
    from agent_rocko.application_services import load_application_service_catalog
    loaded = load_application_service_catalog(ROOT / "config/product/application-services.json")
    # AR's strict loader takes every one and returns them sorted by capability_id (the catalog file is not sorted).
    assert [definition.capability_id for definition in loaded] == sorted(identities)
    assert "class ApplicationServiceRegistry" in source
    assert "build_application_service_registry" in source
    assert "http.server" not in source
    assert "subprocess" not in source
    assert "config/product/*.json" in packaging
    assert contract["properties"]["schema_version"] == {"const": "1.0.0"}
    assert contract["additionalProperties"] is False


def _inner_html_lines_not_iconmarkup(script: str) -> list[str]:
    """Lines that mention innerHTML in any form other than ``x.innerHTML = iconMarkup(...);``."""
    bad = []
    for line in script.splitlines():
        if "innerHTML" not in line:
            continue
        assignment = re.fullmatch(r"\s*[A-Za-z_$][\w$]*\.innerHTML = iconMarkup\((.*)\);", line)
        depth, closed = 0, assignment is not None
        for character in assignment.group(1) if assignment else "":
            depth += (character == "(") - (character == ")")
            closed = closed and depth >= 0  # the call must end exactly where the statement ends
        if not (assignment and closed and depth == 0):
            bad.append(line.strip())
    return bad


def _font_sizes_px(stylesheet: str) -> list[float]:
    """Every absolute font size the stylesheet sets: px and rem literals, var(--x) resolved from its own
    declaration, clamp() by its first (smallest) argument. em, % and keyword sizes are relative and not counted."""
    declared: dict[str, list[str]] = {}
    for name, value in re.findall(r"(--[\w-]+):\s*([^;]+);", stylesheet):
        declared.setdefault(name, []).append(value)

    def size(value: str) -> list[float]:
        value = re.sub(r"\s*!important\s*$", "", value.strip())
        variable = re.fullmatch(r"var\((--[\w-]+)\)", value)
        if variable:
            return [px for each in declared[variable.group(1)] for px in size(each)]
        clamped = re.fullmatch(r"clamp\(\s*([^,]+),.*\)", value, re.S)
        if clamped:
            return size(clamped.group(1))
        literal = re.fullmatch(r"([0-9]*\.?[0-9]+)(px|rem)", value)
        if literal:
            return [float(literal.group(1)) * (16 if literal.group(2) == "rem" else 1)]
        return []

    values = re.findall(r"(?<![\w-])font-size:\s*([^;}]+)", stylesheet)
    values += re.findall(r"(?<![\w-])font:\s*([0-9]*\.?[0-9]+(?:px|rem))", stylesheet)
    return [px for value in values for px in size(value)]


def test_unified_ui_shell_is_packaged_without_a_frontend_runtime_dependency():
    packaging = (ROOT / "pyproject.toml").read_text()
    index = (ROOT / "src/agent_rocko/ui/index.html").read_text()
    javascript = (ROOT / "src/agent_rocko/ui/app.js").read_text()
    application_client = (ROOT / "src/agent_rocko/ui/application-client.js").read_text()
    browser_modules = {
        name: (ROOT / f"src/agent_rocko/ui/{name}").read_text()
        for name in (
            "canvas-client.js",
            "orchestrator-client.js",
            "poll-scheduler.js",
            "product-state-client.js",
            "settings-client.js",
            "workspace-registry.js",
        )
    }
    stylesheet = (ROOT / "src/agent_rocko/ui/app.css").read_text()

    import tomllib  # Phase 2: read the package data from pyproject itself, not one exact line of it.
    package_data = tomllib.loads(packaging)["tool"]["setuptools"]["package-data"]["agent_rocko"]
    assert {"ui/*.html", "ui/*.css", "ui/*.js", "self_build_tests/*.mjs"} <= set(package_data)
    assert 'src="/ui/app.js"' in index
    assert 'type="module"' in index
    assert 'href="/ui/app.css"' in index
    assert '<link rel="icon" href="data:,">' in index
    assert "agent-rocko-shutdown-token" not in index
    assert "const NAVIGATION" in javascript
    assert "MOUNTED_WORKSPACE_RENDERERS" in javascript
    assert "COMING LATER" in javascript  # the panel for a tab with no mounted renderer (renderReserved)
    # Not a blanket ban: the page sets innerHTML only from iconMarkup(), which returns markup from a fixed map.
    assert _inner_html_lines_not_iconmarkup(javascript) == []
    presentation = (ROOT / "src/agent_rocko/ui/ui-presentation.js").read_text()
    icon_paths = re.search(r"\r?\nconst paths = \{\r?\n(.*?)\r?\n\};\r?\n", presentation, re.S)
    assert icon_paths and "export const paths" not in presentation
    assert all(re.fullmatch(r"  [a-z]+: '<[^'`]*',", row) for row in icon_paths.group(1).splitlines())
    icon_function = re.search(r"export function iconMarkup\(name\) \{\r?\n(.*?)\r?\n\}\r?\n", presentation, re.S)
    assert icon_function
    assert icon_function.group(1).count("${") == 1 and "${paths[name] || paths.file}" in icon_function.group(1)
    assert len(re.findall(r"\bname\b", icon_function.group(1))) == 1  # the argument is only a key into the map
    assert not re.search(r"(?<!const )\bpaths(?:\.\w+|\[[^\]]*\])?\s*=[^=]", presentation)  # the map is never changed
    assert 'from "./application-client.js"' in javascript
    assert 'from "./product-state-client.js"' in javascript
    assert 'from "./settings-client.js"' in javascript
    assert 'from "./workspace-registry.js"' in javascript
    assert 'fetchJson("/api/state")' not in javascript
    assert 'fetchJson("/api/product")' not in javascript
    assert "function currentWorkspaceFocusKey()" in javascript
    assert "rerenderCurrentWorkspace({ focusKey: null });" in javascript
    assert "rerenderCurrentWorkspace({ focusKey: restoreFocusKey });" in javascript
    assert 'const SESSION_PATH = "/api/ui/session"' in application_client
    assert 'const API_PREFIX = "/api/ui/v1"' in application_client
    assert "CanvasClient" in browser_modules["canvas-client.js"]
    assert "OrchestratorClient" in browser_modules["orchestrator-client.js"]
    assert "RecursivePollScheduler" in browser_modules["poll-scheduler.js"]
    assert "ProductStateClient" in browser_modules["product-state-client.js"]
    assert "SettingsClient" in browser_modules["settings-client.js"]
    assert "WorkspaceRegistry" in browser_modules["workspace-registry.js"]
    assert "X-Agent-Rocko-Shutdown-Token" not in javascript
    assert "--canvas" in stylesheet
    assert "height: 100vh;\n  height: 100dvh;" in stylesheet
    assert ".service-state span:last-child {\n    position: absolute;" in stylesheet
    assert '<button class="shutdown-button" id="shutdown-open" type="button">' in index
    font_sizes = _font_sizes_px(stylesheet)
    assert len(font_sizes) > 100 and min(font_sizes) >= 11  # no text below 11px (0.6875rem)
    assert "toast-region" not in index
    assert "toast-region" not in stylesheet
    assert ".brand-copy small,\n  .service-state span:last-child" not in stylesheet
    assert not (ROOT / "package.json").exists()


def test_remote_ingress_is_packaged_with_scoped_credentials_and_no_plaintext_store():
    authority = (ROOT / "src/agent_rocko/remote_ingress.py").read_text()
    adapter = (ROOT / "src/agent_rocko/application_service_http.py").read_text()
    served = (ROOT / "src/agent_rocko/served_ui.py").read_text()
    credential_contract = json.loads(
        (ROOT / "contracts/product/remote-ingress-credential.schema.json").read_text()
    )
    response_contract = json.loads(
        (
            ROOT / "contracts/product/application-service-http-response.schema.json"
        ).read_text()
    )

    assert "class RemoteIngressAuthority" in authority
    assert "request_replay" in authority
    assert "usage_window" in authority
    assert "token_sha256" in authority
    assert "bearer_token TEXT" not in authority
    assert "class ApplicationServiceHttpAdapter" in adapter
    assert "application_services" in served
    assert "remote_ingress_authority" in served
    assert "wrap_socket" in served
    assert credential_contract["$defs"]["credential"]["additionalProperties"] is False
    assert response_contract["additionalProperties"] is False


def test_transactional_component_executor_is_packaged_without_a_shell_escape_hatch():
    source = (ROOT / "src/agent_rocko/component_transaction.py").read_text()
    contract = json.loads(
        (
            ROOT / "contracts/product/optional-component-transaction.schema.json"
        ).read_text()
    )
    assert "class ComponentTransactionExecutor" in source
    assert "class ComponentTransactionJournalStore" in source
    assert "class ManagedTreeInstallDriver" in source
    assert (
        "apply_install_transaction"
        in (ROOT / "src/agent_rocko/optional_components.py").read_text()
    )
    assert "subprocess" not in source
    assert "shell=True" not in source
    assert "python -m venv" not in source
    assert contract["properties"]["schema_version"] == {"const": "1.0.0"}
    assert contract["additionalProperties"] is False


def test_first_native_component_lock_and_driver_are_packaged_and_h2_governed():
    source = (ROOT / "src/agent_rocko/qualified_native_component.py").read_text()
    acquisition = (ROOT / "src/agent_rocko/native_artifact_acquisition.py").read_text()
    installation = (
        ROOT / "src/agent_rocko/native_component_installation.py"
    ).read_text()
    lock = json.loads(
        (
            ROOT / "config/product/component-locks/cli.codex-linux-x86_64.json"
        ).read_text()
    )
    contract = json.loads(
        (
            ROOT / "contracts/product/qualified-native-component-lock.schema.json"
        ).read_text()
    )
    acquisition_contract = json.loads(
        (ROOT / "contracts/product/native-artifact-acquisition.schema.json").read_text()
    )
    installation_contract = json.loads(
        (
            ROOT / "contracts/product/native-component-installation.schema.json"
        ).read_text()
    )
    release = (ROOT / "src/agent_rocko/native_component_release.py").read_text()
    release_plan_contract = json.loads(
        (
            ROOT / "contracts/product/native-component-release-plan.schema.json"
        ).read_text()
    )
    release_journal_contract = json.loads(
        (
            ROOT / "contracts/product/native-component-release-journal.schema.json"
        ).read_text()
    )
    release_contract = json.loads(
        (ROOT / "contracts/product/native-component-release.schema.json").read_text()
    )
    packaging = (ROOT / "pyproject.toml").read_text()
    assert "class QualifiedNativeArchiveInstallDriver" in source
    assert "class ResourceGovernedNativeComponentProbe" in source
    assert "ResourceGovernedNativeProcessRunner" in source
    assert "subprocess" not in source
    assert "shell=True" not in source
    assert "extractall" not in source
    assert "class QualifiedNativeArtifactAcquirer" in acquisition
    assert 'activity_kind="download_job"' in acquisition
    assert "HttpsNativeArtifactDownloader" in acquisition
    assert "class QualifiedNativeComponentInstaller" in installation
    assert "QualifiedNativeArchiveInstallDriver" in installation
    assert "ComponentTransactionExecutor" in installation
    assert "class NativeComponentReleaser" in release
    assert "component_execution_lock" in release
    assert "verify_qualified_native_component_tree" in release
    assert "subprocess" not in release
    assert "shell=True" not in release
    assert "subprocess" not in acquisition + installation
    assert "shell=True" not in acquisition + installation
    assert lock["component_id"] == "cli.codex"
    assert lock["target"] == {"version": "0.153.2", "ref": "rust-v0.153.2"}
    assert lock["qualification"]["status"] == "qualified"
    assert "config/product/component-locks/*.json" in packaging
    assert contract["additionalProperties"] is False
    assert acquisition_contract["additionalProperties"] is False
    assert installation_contract["additionalProperties"] is False
    assert release_plan_contract["additionalProperties"] is False
    assert release_journal_contract["additionalProperties"] is False
    assert release_contract["additionalProperties"] is False


def test_shutdown_script_is_bounded_and_pid_scoped():
    start = (ROOT / "packaging/linux/start.sh").read_text()
    stop = (ROOT / "packaging/linux/stop.sh").read_text()
    assert "AR_DISTRO_INSTANCE_ID" in start
    assert 'AR_ENABLE_EMBEDDED_ENGINES="${AR_ENABLE_EMBEDDED_ENGINES:-0}"' in start
    assert "AR_REQUIRE_CGROUP_V2=1" in start
    assert "cgroup.procs" in start
    assert "cgroup.kill" in start
    assert "/sys/fs/cgroup/unified/cgroup.controllers" in start
    assert "AR_CGROUP_V2_ROOT" in start
    assert "flock -n" in start
    assert "kill -TERM" in stop
    assert "kill -KILL" in stop
    assert "{1..200}" in stop
    assert "supervisor.pid" in stop
    assert "distro-instance-id" in stop
    assert "agent_rocko.cli distro shutdown" in stop
    assert "env -u PYTHONPATH" in stop
    assert 'kill -TERM -- "-$pid"' not in stop
    assert "pkill" not in stop
    assert "wsl.exe --shutdown" not in stop


def test_cgroup_qualification_is_exact_bounded_and_gpu_free():
    qualifier = (ROOT / "packaging/linux/qualify_cgroup_containment.sh").read_text()
    assert "/sys/fs/cgroup/unified" in qualifier
    assert "printf '1\\n' > \"$leaf/cgroup.kill\"" in qualifier
    assert '"$leaf/cgroup.procs"' in qualifier
    assert "{1..50}" in qualifier
    assert "nvidia" not in qualifier.lower()
    assert "pkill" not in qualifier


def test_fresh_rootfs_qualifier_uses_installed_lifecycle_and_exact_identity():
    qualifier = (ROOT / "packaging/linux/qualify_fresh_portable.py").read_text()
    ui_probe = (ROOT / "src/agent_rocko/first_party_ui_probe.py").read_text()
    assert "/usr/local/bin/python3.14" in qualifier
    assert "/usr/local/share/agent-rocko/source/packaging/linux/start.sh" in qualifier
    assert "/usr/local/share/agent-rocko/source/packaging/linux/stop.sh" in qualifier
    assert '"AR_DISTRO_NAME": args.expected_distro' in qualifier
    assert "WSL_DISTRO_NAME" in qualifier
    assert "sys.prefix != sys.base_prefix" in qualifier
    assert '[sys.executable, "-m", "pip", "check"]' in qualifier
    assert '"/api/project/save"' in qualifier
    assert "FirstPartyUiProbe" in qualifier
    assert '"/api/ui/session"' in ui_probe
    assert '"/api/ui/v1{path}"' in ui_probe
    assert '"/system/shutdown"' in ui_probe
    assert '"/api/shutdown"' not in qualifier
    assert "revision_conflict_status" in qualifier
    assert "restart_persistence" in qualifier
    assert "owned_process_survivors" in qualifier
    assert "discovered_capability_ids != contract_capability_ids" in qualifier
    assert '"capability_contract_match": True' in qualifier
