"""Native UI graph serialization without workflow execution or widget guessing."""

import hashlib
import importlib.metadata
import json
import time
from urllib.parse import urlsplit

from .comfy_api import (
    MAX_COMFY_WORKFLOW_BYTES,
    _finite_json_bytes,
    validate_comfy_api_workflow,
)


def installed_stack_identity(source_root, system):
    """Observed package metadata, not a replacement for rootfs qualification."""
    from .bounded_json import read_bounded_bytes

    packages = {}
    for name in (
        "comfyui-frontend-package",
        "comfyui-workflow-templates",
        "comfyui-workflow-templates-core",
        "comfyui-workflow-templates-media-image",
        "comfyui-workflow-templates-media-video",
        "comfyui-workflow-templates-media-audio",
        "comfyui-workflow-templates-media-api",
        "comfyui-workflow-templates-media-other",
    ):
        try:
            dist = importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:
            continue
        version = str(dist.version)
        if len(version) > 128:
            raise ValueError("Installed Comfy package identity exceeds its bound")
        dist_path = getattr(dist, "_path", None)
        record_file = (dist_path / "RECORD") if hasattr(dist_path, "__truediv__") else None
        if record_file is not None and record_file.exists():
            try:
                record_bytes = read_bounded_bytes(record_file, max_bytes=8 * 1024 * 1024)
            except (OSError, ValueError) as exc:
                raise ValueError("Installed Comfy package identity exceeds its bound") from exc
        else:
            record = dist.read_text("RECORD") or ""
            record_bytes = record.encode()
            if len(record_bytes) > 8 * 1024 * 1024:
                raise ValueError("Installed Comfy package identity exceeds its bound")
        packages[name] = dict(
            version=version, record_sha256=hashlib.sha256(record_bytes).hexdigest()
        )
    required = ("comfyui-frontend-package", "comfyui-workflow-templates")
    if any(name not in packages for name in required):
        raise ValueError(
            "Install the qualified Comfy frontend and template packages before export"
        )
    for key in (
        "comfyui_version",
        "required_frontend_version",
        "required_templates_version",
        "installed_templates_version",
    ):
        if not isinstance(system.get(key), str) or not 1 <= len(system[key]) <= 128:
            raise ValueError(
                "Comfy did not report its core/frontend/template compatibility"
            )
    if (
        packages[required[0]]["version"] != system["required_frontend_version"]
        or packages[required[1]]["version"] != system["required_templates_version"]
        or packages[required[1]]["version"] != system["installed_templates_version"]
    ):
        raise ValueError(
            "Comfy core/frontend/templates differ from the required compatible set"
        )
    # The exact serialized assets are recorded by the browser separately. These
    # entry-point bytes identify the observed source without claiming a full
    # source-tree/dependency attestation or caching a conversion across updates.
    source = {}
    for relative in ("requirements.txt", "comfyui_version.py", "main.py"):
        path = source_root / relative
        if path.resolve() != path.absolute():
            raise ValueError("Comfy source identity is not a regular managed path")
        source[relative] = hashlib.sha256(
            read_bounded_bytes(path, max_bytes=1024 * 1024)
        ).hexdigest()
    return dict(
        core_version=system["comfyui_version"],
        packages=packages,
        source_entry_sha256=source,
    )


def validate_ui_template(document):
    """Recognize the native envelope; the installed serializer checks its graph."""
    if (
        not isinstance(document, dict)
        or type(document.get("version")) not in (int, float)
        or document["version"] not in (0.4, 1)
        or not isinstance(document.get("nodes"), list)
        or not isinstance(document.get("links"), list)
    ):
        raise ValueError(
            "Template is neither an API graph nor a supported native UI graph"
        )
    if not document["nodes"] or len(document["nodes"]) > 2048:
        raise ValueError("UI template must contain 1 to 2048 nodes")
    seen = set()
    for node in document["nodes"]:
        if not isinstance(node, dict) or type(node.get("id")) not in (int, str):
            raise ValueError("UI template node identity is invalid")
        identity = str(node["id"])
        if not identity or len(identity) > 256 or identity in seen:
            raise ValueError("UI template node identities must be distinct and bounded")
        seen.add(identity)
        if (
            not isinstance(node.get("type"), str)
            or not node["type"]
            or len(node["type"]) > 256
        ):
            raise ValueError("UI template node type is invalid")
    _finite_json_bytes(document, maximum=MAX_COMFY_WORKFLOW_BYTES)


_NATIVE_EXPORT = r"""async ({document, maximum, timeout_ms}) => {
  let timer;
  const exportGraph = async () => {
  const app = globalThis.comfyAPI?.app?.app;
  if (!app?.rootGraph || typeof app.graphToPrompt !== 'function')
    throw new Error('Installed Comfy frontend does not expose its native exporter');
  const registry = globalThis.LiteGraph?.registered_node_types
    || globalThis.comfyAPI?.litegraph?.LiteGraph?.registered_node_types;
  if (!registry) throw new Error('Installed frontend cannot verify native node registration');
  const subgraphs = new Set((document.definitions?.subgraphs || []).map(s => s.id));
  for (const graph of [document, ...(document.definitions?.subgraphs || [])]) {
    for (const node of graph.nodes || []) {
      if (!(node.type in registry) && !subgraphs.has(node.type))
        throw new Error('Template requires unavailable native or extension nodes');
    }
  }
  // Missing-model metadata/download discovery is unrelated to serialization.
  // AR performs graph/input/model validation separately against the pinned schema.
  if (typeof app.runMissingModelPipeline !== 'function')
    throw new Error('Installed frontend lacks the isolated model-check boundary');
  app.runMissingModelPipeline = async () => ({missingModels: []});
  await app.loadGraphData(structuredClone(document), true, false, 'AR template export', {
    showMissingNodesDialog: false, showMissingModelsDialog: false, deferWarnings: true
  });
  const result = await app.graphToPrompt(app.rootGraph);
  const output = result?.output;
  if (!output || typeof output !== 'object' || Array.isArray(output))
    throw new Error('Native exporter did not return an API graph');
  const text = JSON.stringify(output);
  if (new TextEncoder().encode(text).length > maximum)
    throw new Error('Native API export exceeds its size limit');
  return {workflow: output, serializer: 'native_comfy_frontend.graphToPrompt'};
  };
  try {
    return await Promise.race([exportGraph(), new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error('Native template serialization timed out')), timeout_ms);
    })]);
  } finally { clearTimeout(timer); }
}"""


def export_on_browser_driver(driver, *, endpoint, document, object_info, timeout_ms):
    """Called only on the owned browser worker, with an AR-resolved loopback URL."""
    from .browser_control import BrowserNavigationPolicy, BrowserControlInvalidRequest

    parsed = urlsplit(endpoint)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in ("127.0.0.1", "localhost", "::1")
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
        or parsed.port is None
    ):
        raise BrowserControlInvalidRequest(
            "Template export requires an exact private Comfy instance"
        )
    if driver._page.url != "about:blank":
        raise BrowserControlInvalidRequest(
            "Template export requires a fresh isolated browser session"
        )
    validate_ui_template(document)
    driver._policy = BrowserNavigationPolicy((endpoint,))
    driver._active_policy = "private_exact"
    phase = {"compiling": False, "mutation_attempts": 0}
    assets = {}
    asset_bytes = 0
    asset_failed = False
    deadline = time.monotonic() + timeout_ms / 1000

    def remaining_ms():
        if asset_failed:
            raise BrowserControlInvalidRequest(
                "Native frontend resource identity could not be verified"
            )
        remaining = int((deadline - time.monotonic()) * 1000)
        if remaining <= 0:
            raise BrowserControlInvalidRequest("Native template export timed out")
        return remaining

    def record_asset(response):
        nonlocal asset_bytes, asset_failed
        if asset_failed:
            return
        try:
            url = urlsplit(response.url)
            if (url.scheme, url.netloc) != (parsed.scheme, parsed.netloc):
                return
            if response.status != 200 or not url.path.endswith((".js", ".css", ".html")):
                return
            if len(assets) >= 512:
                raise BrowserControlInvalidRequest(
                    "Native frontend resources exceed the export bound"
                )
            raw_headers = getattr(response, "headers", None)
            if isinstance(raw_headers, dict):
                raw_len = raw_headers.get("content-length") or raw_headers.get("Content-Length")
                if raw_len is not None:
                    try:
                        declared_len = int(str(raw_len).strip())
                    except ValueError:
                        declared_len = -1
                    if declared_len < 0 or asset_bytes + declared_len > 64 * 1024 * 1024:
                        raise BrowserControlInvalidRequest(
                            "Native frontend resources exceed the export bound"
                        )
            content = response.body()
            asset_bytes += len(content)
            if asset_bytes > 64 * 1024 * 1024:
                raise BrowserControlInvalidRequest(
                    "Native frontend resources exceed the export bound"
                )
            digest = hashlib.sha256(content).hexdigest()
            if url.path in assets and assets[url.path] != digest:
                raise BrowserControlInvalidRequest(
                    "Native frontend resource changed during export"
                )
            assets[url.path] = digest
        except Exception:
            # Browser event dispatch may swallow callback exceptions. Refuse
            # at the next synchronous boundary without exposing transport text.
            asset_failed = True

    driver._page.on("response", record_asset)

    # Request policy is installed before the first navigation. The original
    # browser origin policy still runs for every permitted request.
    def readonly(route, request):
        url = urlsplit(request.url)

        def deny():
            if phase["compiling"]:
                phase["mutation_attempts"] += 1
            route.abort("blockedbyclient")

        if request.method not in ("GET", "HEAD"):
            deny()
            return
        if (url.scheme, url.netloc) != (parsed.scheme, parsed.netloc):
            deny()
            return
        # A serializer has no user workspace. Native startup expects these
        # reads, so provide an empty private view instead of exposing saved
        # workflows/settings or allowing its first-run setup to write them.
        path = url.path.removeprefix("/api")
        if path in ('/view', '/user.css') or path == '/userdata/user.css':
            # Input thumbnails and user styling are not graph inputs. Never
            # read private media merely to export a file selector's name.
            route.fulfill(status=404 if path == '/view' else 200,
                          content_type='text/plain', body='')
            return
        if path == "/userdata":
            route.fulfill(status=200, content_type="application/json", body="[]")
            return
        if path.startswith("/userdata/"):
            route.fulfill(status=404, body="")
            return
        if path == "/settings":
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {
                        "Comfy.DevMode": True,
                        "Comfy.TutorialCompleted": True,
                    }
                ),
            )
            return
        if path == "/global_subgraphs":
            route.fulfill(status=200, content_type="application/json", body="{}")
            return
        if url.path in ("/object_info", "/api/object_info"):
            route.fulfill(
                status=200,
                content_type="application/json",
                body=_finite_json_bytes(object_info, maximum=32 * 1024 * 1024),
            )
            return
        # Only native boot metadata and static frontend resources. No history,
        # output files, user files, arbitrary custom endpoints or Comfy manager.
        path = url.path
        static = path.startswith(
            ("/assets/", "/scripts/", "/extensions/", "/lib/", "/fonts/")
        ) and path.endswith(
            (".js", ".css", ".svg", ".png", ".woff", ".woff2", ".ttf", ".json")
        )
        native = path in (
            "/",
            "/index.html",
            "/user.css",
            "/favicon.ico",
            "/materialdesignicons.min.css",
            "/extensions",
            "/api/extensions",
            "/features",
            "/api/features",
            "/system_stats",
            "/api/system_stats",
            "/embeddings",
            "/api/embeddings",
            "/settings",
            "/api/settings",
            "/users",
            "/api/users",
            "/node_replacements",
            "/api/node_replacements",
            "/i18n",
            "/api/i18n",
        )
        if not static and not native:
            deny()
            return
        route.fallback()

    driver._context.route("**/*", readonly)
    websocket = getattr(driver._context, "route_web_socket", None)
    if not callable(websocket):
        raise BrowserControlInvalidRequest(
            "Template exporter requires WebSocket request fencing"
        )
    # Never connect this mocked socket to Comfy. Closing it immediately makes
    # the native frontend reconnect continuously and can starve browser RPCs.
    # The isolated context owns and closes this inert socket at teardown.
    websocket("**/*", lambda socket: None)
    driver.navigate(endpoint + "/", policy="private_exact", timeout_ms=remaining_ms())
    driver._page.wait_for_function(
        "() => !!globalThis.comfyAPI?.app?.app?.positionConversion",
        timeout=remaining_ms(),
    )
    phase["compiling"] = True
    result = driver._page.evaluate(
        _NATIVE_EXPORT,
        dict(
            document=document, maximum=MAX_COMFY_WORKFLOW_BYTES, timeout_ms=remaining_ms()
        ),
    )
    remaining_ms()
    if phase["mutation_attempts"]:
        raise BrowserControlInvalidRequest(
            "Template serialization attempted a mutation or unsupported read; export was refused"
        )
    if not assets:
        raise BrowserControlInvalidRequest(
            "Native frontend resource identity is unavailable"
        )
    result["frontend_resources_sha256"] = hashlib.sha256(
        _finite_json_bytes(assets, maximum=128 * 1024)
    ).hexdigest()
    result["frontend_resource_count"] = len(assets)
    return result


def compile_installed_template(
    context, *, catalog, template_id, expected_sha256, instance_id, runtime, browser
):
    """Reuse browser resource admission, cancellation and clean shutdown ownership."""
    from .application_services import ApplicationServiceError
    from .browser_control import BrowserControlError, BrowserControlNotFound

    if browser is None:
        raise ApplicationServiceError(
            "comfy.template_export_unavailable",
            "Install the browser runtime to export native Comfy templates",
            status=409,
        )
    detail = catalog.get(template_id, include_document=True)
    if detail["document_sha256"] != expected_sha256:
        raise ApplicationServiceError(
            "comfy.template_changed", "Template changed. Inspect it again.", status=409
        )
    validate_ui_template(detail["document"])
    instance = runtime.instances.resolve(instance_id)
    client = runtime._client(instance)
    schema = client.object_info()
    stack = installed_stack_identity(
        catalog.source_root, client.system_stats().get("system", {})
    )

    def digest(value):
        return hashlib.sha256(
            _finite_json_bytes(value, maximum=32 * 1024 * 1024)
        ).hexdigest()

    schema_hash = digest(schema)
    session_id = None
    try:
        session_id = browser.open_session(context, viewport=(1280, 720))["session_id"]
        exported = browser._submit(
            context,
            session_id,
            "comfy.template_export",
            dict(
                endpoint=instance.endpoint,
                document=detail["document"],
                object_info=schema,
                timeout_ms=20000,
            ),
            timeout_seconds=45,
        )
        if (
            runtime.instances.resolve(instance.instance_id) != instance
            or digest(client.object_info()) != schema_hash
            or installed_stack_identity(
                catalog.source_root, client.system_stats().get("system", {})
            )
            != stack
        ):
            raise ApplicationServiceError(
                "comfy.template_runtime_changed",
                "Comfy instance or node schema changed. Export again.",
                status=409,
            )
        if catalog.get(template_id)["document_sha256"] != expected_sha256:
            raise ApplicationServiceError(
                "comfy.template_changed",
                "Template changed during export. Inspect it again.",
                status=409,
            )
        analysis = validate_comfy_api_workflow(
            exported["workflow"], live_object_info=schema
        )
        if not analysis.valid:
            raise ApplicationServiceError(
                "comfy.template_export_invalid",
                "Native export needs missing inputs or unsupported nodes resolved before use: "
                + "; ".join(analysis.blockers)[:1000],
                status=409,
            )
        return dict(
            workflow=exported["workflow"],
            workflow_sha256=analysis.workflow_sha256,
            template_sha256=expected_sha256,
            node_schema_sha256=schema_hash,
            instance_id=instance.instance_id,
            generation=instance.generation,
            serializer=exported["serializer"],
            runtime_identity=stack,
            frontend_resources_sha256=exported["frontend_resources_sha256"],
            frontend_resource_count=exported["frontend_resource_count"],
            queued=False,
            loads_weights=False,
        )
    except BrowserControlError as exc:
        raise ApplicationServiceError(
            "comfy.template_export_failed",
            "Read-only native template export failed: " + str(exc)[:400],
            status=409,
        ) from exc
    finally:
        if session_id is not None:
            try:
                browser.close_session(context, session_id)
            except BrowserControlNotFound:
                # Cancellation/timeout already retires this exact session.
                # Any unresolved native cleanup remains fenced by the runtime.
                pass
