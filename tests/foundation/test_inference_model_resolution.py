from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import agent_rocko.inference_model_resolution as inference_model_resolution
from agent_rocko.inference_model_contracts import (
    HuggingFaceFileBinding,
    HuggingFaceSnapshotBinding,
    InferenceModelLaunchConfiguration,
    LlamaCppEngineOptions,
    ProductArtifactBinding,
    VllmEngineOptions,
)
from agent_rocko.inference_model_resolution import (
    InferenceModelResolver,
    InferenceModelUnavailable,
    InferenceRuntimeResolver,
    InferenceRuntimeUnavailable,
)
from agent_rocko.optional_components import (
    load_optional_component_catalog,
    optional_component_catalog_fingerprint,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.resource_contracts import ResourceVector


GPU_UUID = "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
HF_REVISION = "1" * 40


@pytest.mark.parametrize('engine',['magnitude','tqllm'])
def test_selected_managed_native_pack_uses_its_exact_scope_manager(tmp_path,monkeypatch,engine):
    from copy import deepcopy
    from dataclasses import replace
    from types import SimpleNamespace
    from agent_rocko.inference_model_contracts import MagnitudeEngineOptions,TqllmEngineOptions
    catalog=deepcopy(load_optional_component_catalog())
    component=next(row for row in catalog['components']if row['id']=='inference.'+engine)
    catalog['components']=[component]
    component['target']['qualification_status']='qualified'
    assert component['install_method']=='managed_content' and not component['shared_dependency_groups']
    state={'catalog_changed':False,'components':{component['id']:{'status':'installed',
        'installed_version':component['target']['version'],'installed_ref':component['target']['ref'],
        'shared_dependency_groups':[]}},'shared_dependency_groups':{}}
    authority=SimpleNamespace(observe=lambda:state)
    graph=SimpleNamespace(observe=lambda:{})
    directory=tmp_path/'selected';manager=object();calls=[];scope='a'*64
    selected=SimpleNamespace(selected=lambda component_id:{'scope_id':scope},read=lambda scope_id:({'catalog':catalog},directory),
        authority=lambda scope_id:authority,pack_manager=lambda scope_id:manager)
    def resolve_pack(resolver,configuration,selected_component):
        calls.append((resolver.component_root,resolver.python_pack_manager,selected_component['id']))
        assert resolver.optional_releases is None
        return 'verified-native-runtime'
    monkeypatch.setattr(InferenceRuntimeResolver,'_resolve_native_pack',resolve_pack)
    config=InferenceModelLaunchConfiguration(instance_id='selected-'+engine,preset_ref='local.'+engine,
        engine=engine,runtime_build=engine,port=18500,
        served_model_id='hf:Test/Target/target.gguf'if engine=='magnitude'else'test-model',
        model_binding=HuggingFaceFileBinding(repository_id='Test/Target',revision=HF_REVISION,filename='target.gguf',sha256='e'*64),
        supported_roles=('worker',),capacity=1,context_tokens=4096,resource_request=replace(_resources(),process_slots=2),gpu_uuids=(GPU_UUID,),
        engine_options=MagnitudeEngineOptions()if engine=='magnitude'else TqllmEngineOptions())
    resolver=InferenceRuntimeResolver(authority,shared_python_graph=graph,component_root=tmp_path/'base',
        catalog=catalog,optional_releases=selected)
    assert resolver.resolve(config)=='verified-native-runtime'
    assert calls==[(directory/'runtime',manager,component['id'])]


def _canonical_digest(value) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _resources(*, gpu: bool = True) -> ResourceVector:
    return ResourceVector(
        cpu_millicores=1_000,
        ram_bytes=8 * 1024**3,
        process_slots=1,
        io_read_bytes_per_second=0,
        io_write_bytes_per_second=0,
        vram_bytes_by_device={GPU_UUID: 4 * 1024**3} if gpu else {},
    )


def _vllm_configuration(
    *,
    binding: HuggingFaceSnapshotBinding | None = None,
    options: VllmEngineOptions | None = None,
) -> InferenceModelLaunchConfiguration:
    return InferenceModelLaunchConfiguration(
        instance_id="resolved-vllm",
        preset_ref="local.vllm-throughput",
        engine="vllm",
        runtime_build="vllm",
        port=18_500,
        served_model_id="test/model",
        model_binding=binding
        or HuggingFaceSnapshotBinding(
            repository_id="Test/Model",
            revision=HF_REVISION,
        ),
        supported_roles=("worker",),
        capacity=4,
        context_tokens=4_096,
        resource_request=_resources(),
        gpu_uuids=(GPU_UUID,),
        engine_options=options or VllmEngineOptions(),
    )


def _llama_configuration(artifact_id: str) -> InferenceModelLaunchConfiguration:
    return InferenceModelLaunchConfiguration(
        instance_id="resolved-llama",
        preset_ref="local.llama-cpp-stock",
        engine="llama_cpp",
        runtime_build="stock",
        port=18_501,
        served_model_id="test-gguf",
        model_binding=ProductArtifactBinding(artifact_id=artifact_id),
        supported_roles=("worker",),
        capacity=2,
        context_tokens=4_096,
        resource_request=_resources(gpu=False),
        gpu_uuids=(),
        engine_options=LlamaCppEngineOptions(gpu_layers=0),
    )


def _llama_hub_configuration(sha256: str) -> InferenceModelLaunchConfiguration:
    value = _llama_configuration(f"sha256:{sha256}").as_dict()
    value["model_binding"] = HuggingFaceFileBinding(
        repository_id="Test/Model-GGUF",
        revision=HF_REVISION,
        filename="Model-Q4_K_M.gguf",
        sha256=sha256,
    ).as_dict()
    return InferenceModelLaunchConfiguration.from_dict(value)


class _State:
    def __init__(self, catalog, state):
        self.catalog = catalog
        self.state = state

    def observe(self):
        return self.state


class _Graph:
    def __init__(self, *, ready: bool = True):
        self.ready = ready

    def observe(self, group_ids):
        assert group_ids == (
            "python.accelerated-inference",
            "python.vllm-runtime",
        )
        return {
            "environment_ready": self.ready,
            "direct_python": True,
            "virtual_environment_active": False,
            "target_python": "3.14.7",
            "observed_python": "3.14.7",
            "plan_digest": f"sha256:{'5' * 64}",
        }


def _installed_state(catalog):
    component = next(
        item for item in catalog["components"] if item["id"] == "inference.vllm"
    )
    group_ids = component["shared_dependency_groups"]
    groups = {
        item["id"]: item
        for item in catalog["shared_dependency_groups"]
        if item["id"] in group_ids
    }
    return {
        "catalog_fingerprint": optional_component_catalog_fingerprint(catalog),
        "catalog_changed": False,
        "change_token": "components:sha256:test",
        "components": {
            "inference.vllm": {
                "status": "installed",
                "installed_version": component["target"]["version"],
                "installed_ref": component["target"]["ref"],
                "shared_dependency_groups": list(group_ids),
            }
        },
        "shared_dependency_groups": {
            group_id: {
                "status": "installed",
                "installed_version": groups[group_id]["target"]["version"],
                "installed_ref": groups[group_id]["target"]["ref"],
            }
            for group_id in group_ids
        },
    }


def test_vllm_runtime_requires_exact_component_graph_and_console_entrypoint(
    tmp_path: Path,
):
    catalog = load_optional_component_catalog()
    state = _installed_state(catalog)
    executable = tmp_path / "vllm"
    executable.write_bytes(b"qualified-vllm-entrypoint")
    resolver = InferenceRuntimeResolver(
        _State(catalog, state),
        shared_python_graph=_Graph(),
        component_root=tmp_path / "components",
        catalog=catalog,
        distribution_provider=lambda _distribution, _script: (
            next(c["target"]["version"] for c in catalog["components"] if c["id"] == "inference.vllm"), executable
        ),
    )

    runtime = resolver.resolve(_vllm_configuration())

    assert runtime.component_id == "inference.vllm"
    assert runtime.engine == "vllm"
    assert runtime.runtime_build == "vllm"
    assert runtime.executable == executable.resolve()
    assert len(runtime.runtime_identity_sha256) == 64


def test_vllm_runtime_fails_closed_on_graph_or_component_drift(tmp_path: Path):
    catalog = load_optional_component_catalog()
    state = _installed_state(catalog)
    executable = tmp_path / "vllm"
    executable.write_bytes(b"entrypoint")

    def provider(_distribution, _script):
        return "0.28.0", executable

    resolver = InferenceRuntimeResolver(
        _State(catalog, state),
        shared_python_graph=_Graph(ready=False),
        component_root=tmp_path / "components",
        catalog=catalog,
        distribution_provider=provider,
    )
    with pytest.raises(InferenceRuntimeUnavailable, match="not ready"):
        resolver.resolve(_vllm_configuration())

    drifted = _installed_state(catalog)
    drifted["components"]["inference.vllm"]["installed_version"] = "0.27.0"
    resolver = InferenceRuntimeResolver(
        _State(catalog, drifted),
        shared_python_graph=_Graph(),
        component_root=tmp_path / "components",
        catalog=catalog,
        distribution_provider=provider,
    )
    with pytest.raises(InferenceRuntimeUnavailable, match="differs"):
        resolver.resolve(_vllm_configuration())


def test_qualified_but_absent_llama_runtime_is_reported_unavailable(tmp_path: Path):
    catalog = load_optional_component_catalog()
    resolver = InferenceRuntimeResolver(
        _State(catalog, _installed_state(catalog)),
        shared_python_graph=_Graph(),
        component_root=tmp_path / "components",
        catalog=catalog,
    )
    with pytest.raises(InferenceRuntimeUnavailable, match="not installed"):
        resolver.resolve(_llama_configuration(f"sha256:{'6' * 64}"))


@pytest.mark.parametrize("catalog_changed", [False, True])
def test_llama_runtime_resolves_the_native_installer_component_tree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    catalog_changed: bool,
):
    catalog = load_optional_component_catalog()
    component = next(
        item
        for item in catalog["components"]
        if item["id"] == "inference.llama-cpp.stock"
    )
    state = _installed_state(catalog)
    if catalog_changed:
        state["catalog_changed"] = True
        state["catalog_fingerprint"] = "0" * 64
    state["components"][component["id"]] = {
        "status": "installed",
        "installed_version": component["target"]["version"],
        "installed_ref": component["target"]["ref"],
        "shared_dependency_groups": list(component["shared_dependency_groups"]),
    }
    component_root = tmp_path / "runtime"
    expected_root = component_root / "components" / component["id"]

    def verify_tree(lock, root):
        assert root == expected_root.resolve(strict=False)
        executable = root.joinpath(*lock.probe_executable.split("/"))
        executable.parent.mkdir(parents=True)
        executable.write_bytes(b"qualified-llama-server")
        return ({"files": [lock.probe_executable]}, executable.stat().st_size)

    monkeypatch.setattr(
        inference_model_resolution,
        "verify_qualified_native_component_tree",
        verify_tree,
    )
    resolver = InferenceRuntimeResolver(
        _State(catalog, state),
        shared_python_graph=_Graph(),
        component_root=component_root,
        catalog=catalog,
    )

    runtime = resolver.resolve(_llama_configuration(f"sha256:{'6' * 64}"))

    assert runtime.component_id == component["id"]
    assert runtime.executable == expected_root / "bin" / "llama-server"

    # Ignoring unrelated catalog drift must not skip exact target or file checks.
    state["components"][component["id"]]["installed_ref"] = "0" * 40
    with pytest.raises(InferenceRuntimeUnavailable, match="target differs"):
        resolver.resolve(_llama_configuration(f"sha256:{'6' * 64}"))
    state["components"][component["id"]]["installed_ref"] = component["target"]["ref"]
    monkeypatch.undo()
    with pytest.raises(InferenceRuntimeUnavailable):
        resolver.resolve(_llama_configuration(f"sha256:{'6' * 64}"))


def test_ninfer_native_runtime_does_not_require_llama_memory_options(tmp_path, monkeypatch):
    from dataclasses import replace
    from agent_rocko.inference_model_contracts import NinferEngineOptions
    catalog = load_optional_component_catalog()
    component = next(row for row in catalog['components'] if row['id'] == 'inference.ninfer-3090')
    state = _installed_state(catalog)
    state['components'][component['id']] = {'status': 'installed',
        'installed_version': component['target']['version'], 'installed_ref': component['target']['ref'],
        'shared_dependency_groups': component['shared_dependency_groups']}
    def verify_tree(lock, root):
        assert lock.component_id == component['id']
        executable = root / lock.probe_executable
        executable.parent.mkdir(parents=True)
        executable.write_bytes(b'qualified-ninfer')
        return {'files': [lock.probe_executable]}, executable.stat().st_size
    monkeypatch.setattr(inference_model_resolution, 'verify_qualified_native_component_tree', verify_tree)
    configuration = InferenceModelLaunchConfiguration(instance_id='resolved-ninfer', preset_ref='local.ninfer-3090',
        engine='ninfer', runtime_build='ninfer', port=18500, served_model_id='test-ninfer',
        model_binding=HuggingFaceFileBinding(repository_id='Test/NInfer', revision=HF_REVISION,
            filename='target.ninfer', sha256='e'*64), supported_roles=('worker',), capacity=1, context_tokens=8192,
        resource_request=replace(_resources(), ram_bytes=16*1024**3, vram_bytes_by_device={GPU_UUID:22*1024**3}),
        gpu_uuids=(GPU_UUID,), engine_options=NinferEngineOptions())
    resolver = InferenceRuntimeResolver(_State(catalog, state), shared_python_graph=_Graph(),
        component_root=tmp_path/'runtime', catalog=catalog)
    runtime = resolver.resolve(configuration)
    assert runtime.engine == 'ninfer' and runtime.component_id == component['id']
    assert runtime.llama_load_mode is False
    def tampered(*args):
        raise ValueError('fixture tree differs')
    monkeypatch.setattr(inference_model_resolution, 'verify_qualified_native_component_tree', tampered)
    with pytest.raises(InferenceRuntimeUnavailable, match='tree differs'):
        resolver.resolve(configuration)


@pytest.mark.parametrize('help_text,mlock,expected',[
    ('-lm, --load-mode MODE\n',False,True),
    ('-lm, --load-mode MODE\n',True,True),
    ('--mmap, --no-mmap\n--mlock\n',False,False),
    ('--mmap, --no-mmap\n--mlock\n',True,False),
    ('--model MODEL\n',False,None),
    ('--mmap, --no-mmap\n',True,None),
])
def test_llama_memory_syntax_comes_from_locked_installed_help(tmp_path,monkeypatch,help_text,mlock,expected):
    from dataclasses import replace
    from types import SimpleNamespace
    import platform
    catalog=load_optional_component_catalog()
    component=next(c for c in catalog['components']if c['id']=='inference.llama-cpp.stock')
    state=_installed_state(catalog)
    state['components'][component['id']]={'status':'installed','installed_version':component['target']['version'],
        'installed_ref':component['target']['ref'],'shared_dependency_groups':component['shared_dependency_groups']}
    help_path='share/agent-rocko/llama-server-help.txt'
    lock=SimpleNamespace(component_id=component['id'],target_version=component['target']['version'],
        target_ref=component['target']['ref'],platform='linux',architecture={'amd64':'x86_64'}.get(platform.machine().lower(),platform.machine().lower()),
        lock_sha256='a'*64,probe_executable='bin/llama-server',
        payloads=[SimpleNamespace(install_path=help_path,bytes=len(help_text.encode()))])
    def verify_tree(_lock,root):
        executable=root/'bin/llama-server';executable.parent.mkdir(parents=True);executable.write_bytes(b'verified-runtime')
        path=root/help_path;path.parent.mkdir(parents=True);path.write_text(help_text)
        return {'files':['bin/llama-server',help_path]},len(help_text)+16
    monkeypatch.setattr(inference_model_resolution,'verify_qualified_native_component_tree',verify_tree)
    resolver=InferenceRuntimeResolver(_State(catalog,state),shared_python_graph=_Graph(),component_root=tmp_path/'runtime',
        catalog=catalog,native_lock_resolver=lambda source:(tmp_path/'lock.json',lock))
    config=_llama_configuration(f"sha256:{'6'*64}")
    config=replace(config,engine_options=replace(config.engine_options,mmap=False,mlock=mlock))
    if expected is None:
        with pytest.raises(InferenceRuntimeUnavailable,match='Selected controls are absent'):
            resolver.resolve(config)
    else:
        assert resolver.resolve(config).llama_load_mode is expected


def _snapshot(hub_root: Path) -> Path:
    snapshot = hub_root / "models--Test--Model" / "snapshots" / HF_REVISION
    snapshot.mkdir(parents=True)
    (snapshot / "config.json").write_text('{"model_type":"test"}', encoding="utf-8")
    (snapshot / "model.safetensors").write_bytes(b"safe-local-weights")
    return snapshot


def test_huggingface_model_resolution_is_exact_local_only_and_stable(tmp_path: Path):
    hub = tmp_path / "hub"
    hub.mkdir()
    snapshot = _snapshot(hub)
    store = ProductArtifactStore(tmp_path / "artifacts")
    resolver = InferenceModelResolver(
        artifact_store=store,
        huggingface_hub_root=hub,
    )

    first = resolver.resolve(_vllm_configuration())
    second = resolver.resolve(_vllm_configuration())

    assert first.private_path == snapshot.resolve()
    assert first.content_identity_sha256 == second.content_identity_sha256
    assert first.size_bytes == second.size_bytes
    missing = HuggingFaceSnapshotBinding(
        repository_id="Test/Model",
        revision="7" * 40,
    )
    with pytest.raises(InferenceModelUnavailable, match="not present locally"):
        resolver.resolve(_vllm_configuration(binding=missing))


def test_remote_code_review_binds_exact_repository_revision_and_tree(tmp_path: Path):
    hub = tmp_path / "hub"
    hub.mkdir()
    _snapshot(hub)
    store = ProductArtifactStore(tmp_path / "artifacts")
    ordinary = InferenceModelResolver(
        artifact_store=store,
        huggingface_hub_root=hub,
    ).resolve(_vllm_configuration())
    review = {
        "schema_version": 1,
        "review_scope": "huggingface_remote_model_code",
        "decision": "approved",
        "repository_id": "Test/Model",
        "revision": HF_REVISION,
        "model_content_identity_sha256": ordinary.content_identity_sha256,
        "reviewer_id": "operator-local",
        "approved_at_ns": 1,
    }
    review_sha = _canonical_digest(review)
    options = VllmEngineOptions(
        trust_remote_code=True,
        trust_remote_code_review_sha256=review_sha,
    )
    resolver = InferenceModelResolver(
        artifact_store=store,
        huggingface_hub_root=hub,
        trust_review_provider=lambda requested: (
            review if requested == review_sha else None
        ),
    )
    resolved = resolver.resolve(_vllm_configuration(options=options))
    assert resolved.content_identity_sha256 == ordinary.content_identity_sha256

    wrong = dict(review)
    wrong["revision"] = "8" * 40
    resolver = InferenceModelResolver(
        artifact_store=store,
        huggingface_hub_root=hub,
        trust_review_provider=lambda _requested: wrong,
    )
    with pytest.raises(InferenceModelUnavailable, match="differs"):
        resolver.resolve(_vllm_configuration(options=options))


def test_gguf_resolution_uses_verified_product_cas_and_magic(tmp_path: Path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    manifest = store.put_bytes(
        b"GGUF" + b"model-data",
        media_type="application/octet-stream",
        producer="test",
    )
    resolver = InferenceModelResolver(
        artifact_store=store,
        huggingface_hub_root=tmp_path / "unused-hub",
    )
    resolved = resolver.resolve(_llama_configuration(manifest.artifact_id))
    assert resolved.content_identity_sha256 == manifest.sha256
    assert resolved.private_path.read_bytes().startswith(b"GGUF")

    invalid = store.put_bytes(
        b"NOPE" + b"model-data",
        media_type="application/octet-stream",
        producer="test",
    )
    with pytest.raises(InferenceModelUnavailable, match="GGUF"):
        resolver.resolve(_llama_configuration(invalid.artifact_id))


def test_gguf_resolution_uses_single_copy_hub_file_and_exact_digest(tmp_path: Path):
    payload = b"GGUF" + b"shared-hub-model"
    digest = hashlib.sha256(payload).hexdigest()
    hub = tmp_path / "hub"
    model = (
        hub
        / "models--Test--Model-GGUF"
        / "snapshots"
        / HF_REVISION
        / "Model-Q4_K_M.gguf"
    )
    model.parent.mkdir(parents=True)
    model.write_bytes(payload)
    resolver = InferenceModelResolver(
        artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
        huggingface_hub_root=hub,
    )
    resolved = resolver.resolve(_llama_hub_configuration(digest))
    assert resolved.private_path == model.resolve()
    assert resolved.content_identity_sha256 == digest
    assert resolved.size_bytes == len(payload)

    model.write_bytes(b"GGUF" + b"changed")
    with pytest.raises(InferenceModelUnavailable, match="SHA-256"):
        resolver.resolve(_llama_hub_configuration(digest))


def test_gguf_receipt_requires_verification_then_reuses_unchanged_posix_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    payload = b"GGUF" + b"receipt-verified-model"
    digest = hashlib.sha256(payload).hexdigest()
    hub = tmp_path / "hub"
    model = (
        hub
        / "models--Test--Model-GGUF"
        / "snapshots"
        / HF_REVISION
        / "Model-Q4_K_M.gguf"
    )
    model.parent.mkdir(parents=True)
    model.write_bytes(payload)
    binding = _llama_hub_configuration(digest).model_binding
    receipt = {
        "schema_version": 1,
        "repository_id": binding.repository_id,
        "revision": binding.revision,
        "filename": binding.filename,
        "size_bytes": len(payload),
        "sha256": digest,
        "binding": binding.as_dict(),
        "completed_at_ns": model.stat().st_mtime_ns + 1,
        "single_copy_shared_cache": True,
    }
    model.with_name(model.name + ".agent-rocko-model.json").write_text(
        json.dumps(receipt),
        encoding="utf-8",
    )
    checked = []
    hash_file = inference_model_resolution._hash_file
    def record_hash(path):
        checked.append(path)
        return hash_file(path)
    clock = [1000.0]
    monkeypatch.setattr(inference_model_resolution, "_hash_file", record_hash)
    monkeypatch.setattr(inference_model_resolution.time, "monotonic", lambda: clock[0])
    # This case exercises an older unchanged model. Fresh/racy timestamps have
    # their own test; advance wall time consistently with the fake TTL clock.
    wall_epoch=max(model.stat().st_mtime_ns,model.stat().st_ctime_ns)+inference_model_resolution.HUGGINGFACE_FILE_METADATA_MARGIN_NS+1
    monkeypatch.setattr(inference_model_resolution.time,'time_ns',lambda:wall_epoch+int((clock[0]-1000)*1_000_000_000))
    resolver = InferenceModelResolver(
        artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
        huggingface_hub_root=hub,
    )

    resolved = resolver.resolve(_llama_hub_configuration(digest))

    assert resolved.private_path == model.resolve()
    assert resolved.content_identity_sha256 == digest
    assert resolved.size_bytes == len(payload)
    assert len(checked) == 1
    assert resolver.resolve(_llama_hub_configuration(digest)) == resolved
    expected = 1 if inference_model_resolution.os.name == "posix" else 2
    assert len(checked) == expected
    clock[0] += 301
    assert resolver.resolve(_llama_hub_configuration(digest)) == resolved
    assert len(checked) == expected + 1
    # Process-local trust is deliberately not transferred to a fresh resolver.
    fresh = InferenceModelResolver(artifact_store=resolver.artifact_store, huggingface_hub_root=hub)
    assert fresh.resolve(_llama_hub_configuration(digest)) == resolved
    assert len(checked) == expected + 2


def test_managed_projector_resolves_compiles_and_accounts_for_both_files(tmp_path):
    from dataclasses import replace
    from agent_rocko.inference_model_contracts import (
        InferenceModelContractError, InferenceResolvedRuntime, compile_inference_engine_launch,
    )
    store = ProductArtifactStore(tmp_path / "artifacts")
    weights = store.put_bytes(b"GGUF-test-language-model", media_type="application/octet-stream", producer="test")
    projection = store.put_bytes(b"GGUF-test-projector", media_type="application/octet-stream", producer="test")
    plain = _llama_configuration(weights.artifact_id)
    config = replace(plain, projector_binding=ProductArtifactBinding(projection.artifact_id))
    assert "projector_binding" not in plain.as_dict()
    assert InferenceModelLaunchConfiguration.from_dict(config.as_dict()) == config
    resolver = InferenceModelResolver(artifact_store=store, huggingface_hub_root=tmp_path / "hub")
    model = resolver.resolve(config)
    assert model.total_size_bytes == weights.size_bytes + projection.size_bytes
    executable = tmp_path / "llama-server"
    executable.write_bytes(b"runtime")
    runtime = InferenceResolvedRuntime(component_id=config.required_component_id, engine="llama_cpp",
        runtime_build="stock", executable=executable, version_ref="test", runtime_identity_sha256="1"*64, working_directory=tmp_path)
    cache = tmp_path / "cache"
    (cache / "inference" / "llama_cpp").mkdir(parents=True)
    launch = compile_inference_engine_launch(config, runtime, model, cache_root=cache)
    assert launch.argv[launch.argv.index("--mmproj") + 1] == str(model.projector.private_path)
    assert "--no-mmproj-offload" in launch.argv
    with pytest.raises(InferenceModelContractError, match="projector differs"):
        compile_inference_engine_launch(config, runtime, replace(model, projector=None), cache_root=cache)
    with pytest.raises(InferenceModelContractError, match="reserving more RAM"):
        compile_inference_engine_launch(replace(config,
            resource_request=replace(config.resource_request, ram_bytes=model.total_size_bytes),
            engine_options=replace(config.engine_options, mmap=False)), runtime, model, cache_root=cache)
    with pytest.raises(InferenceModelContractError, match="must differ"):
        replace(config, projector_binding=config.model_binding)
    with pytest.raises(InferenceModelUnavailable, match="missing or failed"):
        resolver.resolve(replace(config, projector_binding=ProductArtifactBinding("sha256:"+"a"*64)))


def test_projector_from_shared_hub_verifies_exact_file(tmp_path):
    from dataclasses import replace
    payload = b"GGUF-projector-from-shared-hub"
    digest = hashlib.sha256(payload).hexdigest()
    hub = tmp_path / "hub"
    path = hub / "models--Test--Model-GGUF" / "snapshots" / HF_REVISION / "mmproj-F16.gguf"
    path.parent.mkdir(parents=True)
    path.write_bytes(payload)
    store = ProductArtifactStore(tmp_path / "artifacts")
    weights = store.put_bytes(b"GGUF-model", media_type="application/octet-stream", producer="test")
    config = replace(_llama_configuration(weights.artifact_id), projector_binding=HuggingFaceFileBinding(
        repository_id="Test/Model-GGUF", revision=HF_REVISION, filename="mmproj-F16.gguf", sha256=digest))
    resolver = InferenceModelResolver(artifact_store=store, huggingface_hub_root=hub)
    assert resolver.resolve(config).projector.private_path == path.resolve()
    path.write_bytes(b"GGUF-changed")
    with pytest.raises(InferenceModelUnavailable, match="SHA-256"):
        resolver.resolve(config)


@pytest.mark.parametrize("failure", ["missing", "wrong-format", "escaped-cache"])
def test_missing_or_invalid_companion_is_found_before_target_hashing(tmp_path,monkeypatch,failure):
    from dataclasses import replace
    payload=b'GGUF-primary'
    config=_llama_hub_configuration(hashlib.sha256(payload).hexdigest())
    folder=tmp_path/'hub/models--Test--Model-GGUF/snapshots'/HF_REVISION
    folder.mkdir(parents=True);(folder/config.model_binding.filename).write_bytes(payload)
    projector=folder/'mmproj.gguf'
    if failure=='wrong-format':projector.write_bytes(b'not a GGUF')
    if failure=='escaped-cache':
        outside=tmp_path/'outside.gguf';outside.write_bytes(b'GGUF-other');projector.symlink_to(outside)
    config=replace(config,projector_binding=HuggingFaceFileBinding(
        repository_id='Test/Model-GGUF',revision=HF_REVISION,filename=projector.name,sha256='a'*64))
    resolver=InferenceModelResolver(artifact_store=ProductArtifactStore(tmp_path/'artifacts'),huggingface_hub_root=tmp_path/'hub')
    def no_hash(*args,**kwargs):raise AssertionError('primary model must not be hashed before companion preflight')
    monkeypatch.setattr(inference_model_resolution,'_hash_file',no_hash)
    with pytest.raises(InferenceModelUnavailable,match=r'Vision projector \(mmproj.gguf\)'):
        resolver.resolve(config)
    assert resolver._verified_hub_files=={}


@pytest.mark.parametrize("replacement", [False, True])
def test_gguf_receipt_does_not_authorize_changed_content(tmp_path, replacement):
    import os

    payload = b"GGUF-original-model"
    digest = hashlib.sha256(payload).hexdigest()
    config = _llama_hub_configuration(digest)
    model = (tmp_path / "hub/models--Test--Model-GGUF/snapshots"
             / HF_REVISION / "Model-Q4_K_M.gguf")
    model.parent.mkdir(parents=True)
    model.write_bytes(payload)
    info = model.stat()
    model.with_name(model.name + ".agent-rocko-model.json").write_text(json.dumps({
        "schema_version": 1, "repository_id": config.model_binding.repository_id,
        "revision": HF_REVISION, "filename": model.name,
        "size_bytes": len(payload), "sha256": digest,
        "binding": config.model_binding.as_dict(),
        "completed_at_ns": info.st_mtime_ns + 1, "single_copy_shared_cache": True,
    }))
    resolver = InferenceModelResolver(artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
                                      huggingface_hub_root=tmp_path / "hub")
    assert resolver.resolve(config).content_identity_sha256 == digest
    changed = b"GGUF-modified-model"
    assert len(changed) == len(payload)
    if replacement:
        alternate = model.with_suffix(".replacement")
        alternate.write_bytes(changed)
        os.utime(alternate, ns=(info.st_atime_ns, info.st_mtime_ns))
        os.replace(alternate, model)
    else:
        model.write_bytes(changed)
        os.utime(model, ns=(info.st_atime_ns, info.st_mtime_ns))
    with pytest.raises(InferenceModelUnavailable, match="SHA-256"):
        resolver.resolve(config)
    # A new resolver/process must never bootstrap trust from the old receipt.
    with pytest.raises(InferenceModelUnavailable, match="SHA-256"):
        InferenceModelResolver(artifact_store=resolver.artifact_store,
                               huggingface_hub_root=tmp_path / "hub").resolve(config)


@pytest.mark.skipif(inference_model_resolution.os.name != "posix", reason="POSIX change-time proof")
def test_gguf_rejects_change_during_hash_and_does_not_cache_it(tmp_path, monkeypatch):
    import os

    payload = b"GGUF-original-model"
    config = _llama_hub_configuration(hashlib.sha256(payload).hexdigest())
    model = (tmp_path / "hub/models--Test--Model-GGUF/snapshots"
             / HF_REVISION / "Model-Q4_K_M.gguf")
    model.parent.mkdir(parents=True)
    model.write_bytes(payload)
    resolver = InferenceModelResolver(artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
                                      huggingface_hub_root=tmp_path / "hub")
    hash_file = inference_model_resolution._hash_file
    def change_after_read(path):
        info = path.stat()
        result = hash_file(path)
        path.write_bytes(b"GGUF-modified-model")
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        return result
    monkeypatch.setattr(inference_model_resolution, "_hash_file", change_after_read)
    with pytest.raises(InferenceModelUnavailable, match="changed during verification"):
        resolver.resolve(config)
    monkeypatch.setattr(inference_model_resolution, "_hash_file", hash_file)
    with pytest.raises(InferenceModelUnavailable, match="SHA-256"):
        resolver.resolve(config)


@pytest.mark.skipif(inference_model_resolution.os.name != "posix", reason="POSIX change-time proof")
@pytest.mark.parametrize("change", [None, "replace-first", "bad-projector"])
def test_linked_file_window_starts_after_full_binding_and_cached_reads_never_renew(tmp_path,monkeypatch,change):
    from dataclasses import replace
    import os

    primary=b"GGUF-primary";projector=b"GGUF-projector"
    config=_llama_hub_configuration(hashlib.sha256(primary).hexdigest())
    folder=tmp_path/'hub/models--Test--Model-GGUF/snapshots'/HF_REVISION
    folder.mkdir(parents=True)
    first=folder/config.model_binding.filename;first.write_bytes(primary)
    second=folder/'mmproj.gguf';second.write_bytes(projector)
    config=replace(config,projector_binding=HuggingFaceFileBinding(
        repository_id='Test/Model-GGUF',revision=HF_REVISION,filename=second.name,
        sha256=hashlib.sha256(b'wrong' if change=='bad-projector' else projector).hexdigest()))
    resolver=InferenceModelResolver(artifact_store=ProductArtifactStore(tmp_path/'artifacts'),huggingface_hub_root=tmp_path/'hub')
    clock=[1.0];calls=[];original=inference_model_resolution._hash_file
    def hash_file(path):
        calls.append(path)
        result=original(path)
        clock[0]+=400 if path==first else 320
        if path==second and change=='replace-first':
            alternate=first.with_suffix('.replacement');alternate.write_bytes(primary);os.replace(alternate,first)
        return result
    monkeypatch.setattr(inference_model_resolution,'_hash_file',hash_file)
    monkeypatch.setattr(inference_model_resolution.time,'monotonic',lambda:clock[0])
    wall_epoch=max(first.stat().st_ctime_ns,second.stat().st_ctime_ns)+inference_model_resolution.HUGGINGFACE_FILE_METADATA_MARGIN_NS+1
    monkeypatch.setattr(inference_model_resolution.time,'time_ns',lambda:wall_epoch+int(clock[0]*1_000_000_000))
    if change=='bad-projector':
        with pytest.raises(InferenceModelUnavailable,match='SHA-256'):resolver.resolve(config)
        assert len(calls)==2
        assert next(iter(resolver._verified_hub_files.values()))[1] < clock[0], 'failed binding must not refresh its first proof'
        return
    resolver.resolve(config)
    first_key=(str(first),config.model_binding.sha256)
    if change=='replace-first':
        assert first_key not in resolver._verified_hub_files, 'changed inode cannot receive a refreshed proof'
        return
    assert len(calls)==2
    expires={entry[1]for entry in resolver._verified_hub_files.values()}
    assert expires=={clock[0]+300}, 'the early file must remain reusable after its slow companion finishes'
    clock[0]+=1
    resolver.resolve(config)
    assert len(calls)==2 and {entry[1]for entry in resolver._verified_hub_files.values()}==expires
    clock[0]=max(expires)+1
    resolver.resolve(config)
    assert len(calls)==4, 'cache-only reads must not postpone the next complete hash indefinitely'


@pytest.mark.skipif(inference_model_resolution.os.name != 'posix', reason='POSIX change-time proof')
@pytest.mark.parametrize('mature',[False,True])
def test_only_mature_file_metadata_can_reuse_a_complete_hash(tmp_path,monkeypatch,mature):
    from types import SimpleNamespace
    import time
    payload=b'GGUF-valid-model'
    config=_llama_hub_configuration(hashlib.sha256(payload).hexdigest())
    model=tmp_path/'hub/models--Test--Model-GGUF/snapshots'/HF_REVISION/config.model_binding.filename
    model.parent.mkdir(parents=True);model.write_bytes(payload)
    resolver=InferenceModelResolver(artifact_store=ProductArtifactStore(tmp_path/'artifacts'),huggingface_hub_root=tmp_path/'hub')
    info=model.stat();last=max(info.st_mtime_ns,info.st_ctime_ns)
    now=last+inference_model_resolution.HUGGINGFACE_FILE_METADATA_MARGIN_NS+1 if mature else last
    monkeypatch.setattr(inference_model_resolution,'time',SimpleNamespace(monotonic=time.monotonic,time_ns=lambda:now))
    original=inference_model_resolution._hash_file;calls=[]
    def counted(path):
        calls.append(path);return original(path)
    monkeypatch.setattr(inference_model_resolution,'_hash_file',counted)
    assert resolver.resolve(config).content_identity_sha256==config.model_binding.sha256
    assert resolver.resolve(config).content_identity_sha256==config.model_binding.sha256
    assert len(calls)==(1 if mature else 4)
    assert bool(resolver._verified_hub_files)is mature


def test_qualified_hash_must_read_the_observed_file(tmp_path, monkeypatch):
    path = tmp_path / "model.gguf"
    other = tmp_path / "other.gguf"
    path.write_bytes(b"GGUF-current-bytes")
    other.write_bytes(b"GGUF-current-bytes")
    original_open = Path.open
    def redirected_open(self, *args, **kwargs):
        # Same-size/same-content object: a digest alone cannot identify which
        # file was checked. Simulate pathname replacement across the open.
        return original_open(other if self == path else self, *args, **kwargs)
    monkeypatch.setattr(Path, "open", redirected_open)
    with pytest.raises(inference_model_resolution.InferenceModelResolutionError,
                       match="changed before verification"):
        inference_model_resolution._hash_file(path)


@pytest.mark.parametrize("legacy", [True, False])
def test_windows_hash_handles_supported_stat_generations(tmp_path, monkeypatch, legacy):
    from types import SimpleNamespace

    path = tmp_path / "qualified.bin"
    payload = b"qualified complete bytes"
    path.write_bytes(payload)
    original = path.stat()
    fields = {name: getattr(original, name) for name in
              ("st_dev", "st_ino", "st_mode", "st_size", "st_mtime_ns")}
    path_info = SimpleNamespace(**fields, st_ctime_ns=100)
    fd_info = SimpleNamespace(**fields, st_ctime_ns=100 if legacy else 200)
    if not legacy:
        path_info.st_birthtime_ns = fd_info.st_birthtime_ns = 100
    monkeypatch.setattr(Path, "lstat", lambda self: path_info)
    monkeypatch.setattr(inference_model_resolution, "os",
                        SimpleNamespace(name="nt", fstat=lambda fd: fd_info))
    assert inference_model_resolution._hash_file(path) == (len(payload), hashlib.sha256(payload).hexdigest())
    if legacy:
        fd_info.st_ctime_ns += 1
    else:
        fd_info.st_birthtime_ns += 1
    with pytest.raises(inference_model_resolution.InferenceModelResolutionError,
                       match="changed before verification"):
        inference_model_resolution._hash_file(path)


def _gguf_kv_bytes(fields: list[tuple[str, int, bytes]], *, version: int = 3, endian: str = "<") -> bytes:
    import struct

    def _s(text: str) -> bytes:
        raw = text.encode("utf-8")
        return struct.pack(endian + "Q", len(raw)) + raw

    body = b"".join(_s(k) + struct.pack(endian + "I", kind) + raw for k, kind, raw in fields)
    return b"GGUF" + struct.pack(endian + "IQQ", version, 0, len(fields)) + body


def _gguf_str(value: str, endian: str = "<") -> bytes:
    import struct

    raw = value.encode("utf-8")
    return struct.pack(endian + "Q", len(raw)) + raw


def _gguf_u32(value: int, endian: str = "<") -> bytes:
    import struct

    return struct.pack(endian + "I", value)


def _gguf_u32_array(values: list[int], endian: str = "<") -> bytes:
    import struct

    return struct.pack(endian + "IQ", 4, len(values)) + struct.pack(
        f"{endian}{len(values)}I", *values
    )


@pytest.mark.parametrize("version,endian", [(2, "<"), (3, "<"), (3, ">")])
def test_read_gguf_compatibility_metadata_handles_versions_arrays_and_fallback(
    tmp_path: Path, version: int, endian: str
):
    direct = tmp_path / f"direct-{version}.gguf"
    direct.write_bytes(
        _gguf_kv_bytes(
            [
                ("general.architecture", 8, _gguf_str("qwen35moe", endian)),
                ("qwen35moe.attention.key_length", 4, _gguf_u32(256, endian)),
                ("qwen35moe.attention.value_length", 4, _gguf_u32(256, endian)),
            ],
            version=version,
            endian=endian,
        )
    )
    assert inference_model_resolution._read_gguf_compatibility_metadata(direct) == {
        "architecture": "qwen35moe",
        "key_length": 256,
        "value_length": 256,
    }

    hybrid = tmp_path / f"hybrid-{version}.gguf"
    hybrid.write_bytes(
        _gguf_kv_bytes(
            [
                ("general.architecture", 8, _gguf_str("qwen35", endian)),
                ("qwen35.attention.key_length", 9, _gguf_u32_array([256, 0, 256, 0], endian)),
                ("qwen35.attention.value_length", 9, _gguf_u32_array([256, 0, 256, 0], endian)),
            ],
            version=version,
            endian=endian,
        )
    )
    assert inference_model_resolution._read_gguf_compatibility_metadata(hybrid) == {
        "architecture": "qwen35",
        "key_length": [256, 0, 256, 0],
        "value_length": [256, 0, 256, 0],
    }

    fallback = tmp_path / f"fallback-{version}.gguf"
    fallback.write_bytes(
        _gguf_kv_bytes(
            [
                ("general.architecture", 8, _gguf_str("llama", endian)),
                ("llama.embedding_length", 4, _gguf_u32(4096, endian)),
                ("llama.attention.head_count", 4, _gguf_u32(16, endian)),
            ],
            version=version,
            endian=endian,
        )
    )
    assert inference_model_resolution._read_gguf_compatibility_metadata(fallback) == {
        "architecture": "llama",
        "key_length": 256,
        "value_length": 256,
    }


@pytest.mark.parametrize(
    "fields,allowed",
    [
        (
            [
                ("general.architecture", 8, _gguf_str("qwen35")),
                ("qwen35.attention.key_length", 4, _gguf_u32(256)),
                ("qwen35.attention.value_length", 4, _gguf_u32(256)),
            ],
            True,
        ),
        (
            [
                ("general.architecture", 8, _gguf_str("qwen35")),
                ("qwen35.attention.key_length", 9, _gguf_u32_array([256, 0, 256])),
                ("qwen35.attention.value_length", 9, _gguf_u32_array([0, 256, 256])),
            ],
            True,
        ),
        (
            [
                ("general.architecture", 8, _gguf_str("llama")),
                ("llama.embedding_length", 4, _gguf_u32(4096)),
                ("llama.attention.head_count", 4, _gguf_u32(16)),
            ],
            True,
        ),
        (
            [
                ("general.architecture", 8, _gguf_str("llama")),
                ("llama.attention.key_length", 4, _gguf_u32(128)),
                ("llama.attention.value_length", 4, _gguf_u32(128)),
            ],
            False,
        ),
        (
            [
                ("general.architecture", 8, _gguf_str("qwen35")),
                ("qwen35.attention.key_length", 9, _gguf_u32_array([256, 128, 0])),
                ("qwen35.attention.value_length", 9, _gguf_u32_array([256, 256, 0])),
            ],
            False,
        ),
        (
            [
                ("general.architecture", 8, _gguf_str("llama")),
                ("llama.embedding_length", 4, _gguf_u32(4096)),
                ("llama.attention.head_count", 4, _gguf_u32(32)),
            ],
            False,
        ),
    ],
)
@pytest.mark.parametrize("binding_kind", ["hub", "artifact"])
def test_llamampere_sjkvarn4_preflight_requires_256_head_dim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fields, allowed: bool, binding_kind: str
):
    payload = _gguf_kv_bytes(fields)
    digest = hashlib.sha256(payload).hexdigest()
    store = ProductArtifactStore(tmp_path / "artifacts")
    hub = tmp_path / "hub"
    if binding_kind == "hub":
        model_path = hub / "models--Test--Amp/snapshots" / HF_REVISION / "amp.gguf"
        model_path.parent.mkdir(parents=True)
        model_path.write_bytes(payload)
        binding = HuggingFaceFileBinding("Test/Amp", HF_REVISION, "amp.gguf", digest)
    else:
        manifest = store.put_bytes(payload, media_type="application/octet-stream", producer="test")
        binding = ProductArtifactBinding(manifest.artifact_id)
    config = InferenceModelLaunchConfiguration(
        instance_id="resolved-llamampere",
        preset_ref="local.llamampere",
        engine="llama_cpp",
        runtime_build="llamampere",
        port=18520,
        served_model_id="test-amp",
        model_binding=binding,
        supported_roles=("worker",),
        capacity=1,
        context_tokens=8192,
        resource_request=_resources(gpu=True),
        gpu_uuids=(GPU_UUID,),
        engine_options=LlamaCppEngineOptions(
            kv_cache_dtype="sjkvarn4",
            kv_tail_tokens=1024,
            gpu_layers="all",
        ),
    )
    resolver = InferenceModelResolver(artifact_store=store, huggingface_hub_root=hub)
    if not allowed and binding_kind == "hub":
        monkeypatch.setattr(
            inference_model_resolution,
            "_hash_file",
            lambda *a, **k: pytest.fail("incompatible llamampere GGUF must fail before hashing"),
        )
    if allowed:
        assert resolver.resolve(config).content_identity_sha256 == digest
    else:
        with pytest.raises(InferenceModelUnavailable, match="sjkvarn4"):
            resolver.resolve(config)


def test_parallel_snapshot_verify_preserves_cache_budget_and_single_pass_git_sha1_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from agent_rocko import verification_read_cache as vcache

    hub = tmp_path / "hub"
    blobs = hub / "models--Test--Model" / "blobs"
    snapshot = hub / "models--Test--Model" / "snapshots" / HF_REVISION
    blobs.mkdir(parents=True)
    snapshot.mkdir(parents=True)

    config_bytes = b'{"model_type":"test"}'
    weight_bytes = b"git-sha1-blob-payload-for-single-pass-test" * 64
    extra_bytes = b"tokenizer-payload" * 32

    git_sha1 = hashlib.sha1(
        f"blob {len(weight_bytes)}\0".encode("ascii") + weight_bytes,
        usedforsecurity=False,
    ).hexdigest()
    weight_sha256 = hashlib.sha256(weight_bytes).hexdigest()

    (snapshot / "config.json").write_bytes(config_bytes)
    (snapshot / "tokenizer.json").write_bytes(extra_bytes)

    # Store weights under its git-sha1 blob name and create a matching receipt.
    git_blob = blobs / git_sha1
    git_blob.write_bytes(weight_bytes)
    weight_entry = snapshot / "model.safetensors"
    try:
        weight_entry.symlink_to(git_blob)
    except (NotImplementedError, PermissionError, OSError):
        # Fallback if symlinks are unavailable: place file directly with sha1 name inside snapshot.
        weight_entry = snapshot / git_sha1
        weight_entry.write_bytes(weight_bytes)
        (snapshot / "model.safetensors").write_bytes(b"weights")

    target_rel = weight_entry.relative_to(snapshot).as_posix()
    receipt = {
        "schema_version": 1,
        "repository_id": "Test/Model",
        "revision": HF_REVISION,
        "filename": target_rel,
        "size_bytes": len(weight_bytes),
        "sha256": weight_sha256,
        "binding": HuggingFaceFileBinding(
            "Test/Model", HF_REVISION, target_rel, weight_sha256
        ).as_dict(),
        "completed_at_ns": 1,
        "single_copy_shared_cache": True,
    }
    weight_entry.with_name(weight_entry.name + ".agent-rocko-model.json").write_text(
        json.dumps(receipt), encoding="utf-8"
    )

    real_open = Path.open
    open_counts: dict[Path, int] = {}

    def counting_open(self, *args, **kwargs):
        resolved_self = self.resolve(strict=False)
        open_counts[resolved_self] = open_counts.get(resolved_self, 0) + 1
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", counting_open)
    resolver = InferenceModelResolver(
        artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
        huggingface_hub_root=hub,
    )
    with vcache.verification_cache_scope(16 * 1024**2):
        vcache.record_verification_headroom(64 * 1024**2, 16 * 1024**2)
        resolved = resolver.resolve(_vllm_configuration())
        obs = vcache.verification_cache_observation()
        assert obs["retained_bytes"] > 0

    assert resolved.private_path == snapshot.resolve()
    git_target = weight_entry.resolve()
    assert open_counts[git_target] == 1, f"git-sha1 blob with receipt should be read once, saw {open_counts[git_target]}"

    # Corrupting receipt must still fail closed.
    receipt["sha256"] = "0" * 64
    weight_entry.with_name(weight_entry.name + ".agent-rocko-model.json").write_text(
        json.dumps(receipt), encoding="utf-8"
    )
    with pytest.raises(InferenceModelUnavailable, match="receipt failed"):
        InferenceModelResolver(
            artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
            huggingface_hub_root=hub,
        ).resolve(_vllm_configuration())


def test_single_flight_dedups_same_file_and_allows_concurrent_unrelated_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from concurrent.futures import ThreadPoolExecutor
    import threading

    hub = tmp_path / "hub"
    snap = hub / "models--Test--Model-GGUF/snapshots" / HF_REVISION
    snap.mkdir(parents=True)
    p1 = snap / "Model-Q4_K_M.gguf"
    p2 = snap / "Other-Q4_K_M.gguf"
    b1 = b"GGUF-first-payload"
    b2 = b"GGUF-second-payload"
    p1.write_bytes(b1)
    p2.write_bytes(b2)
    d1 = hashlib.sha256(b1).hexdigest()
    d2 = hashlib.sha256(b2).hexdigest()
    cfg1 = _llama_hub_configuration(d1)
    cfg2_dict = cfg1.as_dict()
    cfg2_dict["model_binding"] = HuggingFaceFileBinding(
        "Test/Model-GGUF", HF_REVISION, "Other-Q4_K_M.gguf", d2
    ).as_dict()
    cfg2 = InferenceModelLaunchConfiguration.from_dict(cfg2_dict)

    resolver = InferenceModelResolver(
        artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
        huggingface_hub_root=hub,
    )
    # Disable the POSIX same-tick double-hash check for freshly created temp fixtures
    # so the single coalesced leader hashes each file exactly once on Linux CI.
    monkeypatch.setattr(
        inference_model_resolution,
        "HUGGINGFACE_FILE_METADATA_MARGIN_NS",
        -10_000_000_000,
    )

    # Part 1: Two concurrent resolves of the same file coalesce to one hash.
    entered = threading.Event()
    release = threading.Event()
    calls: list[Path] = []
    real_hash = inference_model_resolution._hash_file

    def slow_same(path, **kwargs):
        calls.append(path)
        entered.set()
        assert release.wait(5.0)
        return real_hash(path, **kwargs)

    monkeypatch.setattr(inference_model_resolution, "_hash_file", slow_same)
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(resolver.resolve, cfg1)
        assert entered.wait(5.0)
        waiter_attached = threading.Event()
        flight = next(iter(resolver._file_in_flight.values()))
        real_event_wait = flight.event.wait

        def _observed_wait(timeout=None):
            waiter_attached.set()
            return real_event_wait(timeout=timeout)

        monkeypatch.setattr(flight.event, "wait", _observed_wait)
        f2 = pool.submit(resolver.resolve, cfg1)
        assert waiter_attached.wait(5.0)
        release.set()
        r1, r2 = f1.result(), f2.result()
    assert r1 == r2
    assert len(calls) == 1

    # Part 2: Two concurrent resolves of unrelated files run concurrently (no global lock).
    barrier = threading.Barrier(2, timeout=5.0)
    concurrent_paths: list[Path] = []

    def concurrent_hash(path, **kwargs):
        concurrent_paths.append(path)
        barrier.wait()
        return real_hash(path, **kwargs)

    monkeypatch.setattr(inference_model_resolution, "_hash_file", concurrent_hash)
    fresh = InferenceModelResolver(
        artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
        huggingface_hub_root=hub,
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(fresh.resolve, cfg1)
        fb = pool.submit(fresh.resolve, cfg2)
        assert fa.result().content_identity_sha256 == d1
        assert fb.result().content_identity_sha256 == d2
    assert len(concurrent_paths) == 2


def test_cooperative_cancel_aborts_hash_model_runtime_and_fleet_plan(tmp_path: Path):
    import threading
    from agent_rocko.application_services import (
        ApplicationPrincipal,
        ApplicationServiceContext,
        ApplicationServiceError,
    )
    from agent_rocko.component_application_services import (
        build_component_application_service_bindings,
    )
    from agent_rocko.optional_components import OptionalComponentStateAuthority
    from .test_inference_model_fleet import _composition, _configuration, _manager

    # 1. Direct _hash_file cooperative cancel mid-read.
    big = tmp_path / "big.gguf"
    big.write_bytes(b"GGUF" + b"0" * (9 * 1024 * 1024))
    checks = [0]

    def cancel_second() -> bool:
        checks[0] += 1
        return checks[0] >= 3

    with pytest.raises(inference_model_resolution.InferenceModelResolutionError, match="cancelled"):
        inference_model_resolution._hash_file(big, cancel_check=cancel_second)

    # 2. Model resolver cooperative cancel.
    hub = tmp_path / "hub"
    hub.mkdir()
    _snapshot(hub)
    resolver = InferenceModelResolver(
        artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
        huggingface_hub_root=hub,
    )
    with pytest.raises(InferenceModelUnavailable, match="cancelled"):
        resolver.resolve(_vllm_configuration(), cancel_check=lambda: True)

    # 3. Runtime resolver cooperative cancel.
    catalog = load_optional_component_catalog()
    runtime_resolver = InferenceRuntimeResolver(
        _State(catalog, _installed_state(catalog)),
        shared_python_graph=_Graph(),
        component_root=tmp_path / "components",
        catalog=catalog,
    )
    with pytest.raises(InferenceRuntimeUnavailable, match="cancelled"):
        runtime_resolver.resolve(_vllm_configuration(), cancel_check=lambda: True)

    # 4. Fleet plan_load and component_application_services load_plan cancel propagation.
    comp = _composition(tmp_path / "fleet")
    manager = _manager(tmp_path / "fleet", comp)
    cfg = _configuration(18541)
    try:
        with pytest.raises(inference_model_resolution.InferenceModelResolutionError, match="cancelled"):
            manager.plan_load(cfg, cancel_check=lambda: True)

        authority = OptionalComponentStateAuthority(tmp_path / "svc-state", catalog=catalog)
        fleet_binding = {
            item.capability_id: item
            for item in build_component_application_service_bindings(
                authority, model_fleet_manager=manager
            )
        }["models.fleet"]
        cancelled = threading.Event()
        cancelled.set()
        ctx = ApplicationServiceContext(
            "req-cancel-plan",
            ApplicationPrincipal.internal("operator", ("models:manage",)),
            cancel_event=cancelled,
        )
        with pytest.raises(ApplicationServiceError) as exc:
            fleet_binding.handler(
                ctx, {"action": "load_plan", "configuration": cfg.as_dict()}
            )
        assert exc.value.code == "models.fleet.cancelled"
        assert exc.value.status == 409
    finally:
        manager.shutdown()
