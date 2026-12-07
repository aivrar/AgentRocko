"""Wave 5 track D: fast measured-only folder sizes, YuE2 not-installed quiet, idle IO reservations, Grok's retired tool
names, ComfyUI offline flags and the UI's rejection rows naming the method and route."""
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import storage_cleanup as cleanup
from agent_rocko.storage_application_services import FOLDER_SIZES, FOLDER_SIZES_MAX_AGE_MS, StorageService

from .test_comfy_private_supervisor import _supervisor as _comfy_supervisor
from .test_first_party_ui import _composition, _open_session, _request, _service_headers

MIB = 1024 ** 2
RETIRED = ("Bash", "PowerShell", "BashOutput", "BashOutputTool", "KillShell", "TaskOutput", "AgentOutputTool",
           "MultiEdit", "NotebookEdit", "LSP", "DeployApp", "AskUserQuestion", "Skill", "ToolSearch", "EnterPlanMode",
           "ExitPlanMode", "CronCreate", "CronDelete")


# --- storage: size-only walk ---------------------------------------------------------------------------------------

def _tree(root: Path, spec: dict):
    for name, value in spec.items():
        if isinstance(value, dict):
            (root / name).mkdir(parents=True, exist_ok=True)
            _tree(root / name, value)
        else:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(b"x" * value)


def _age(path: Path, seconds=2 * 3600):
    """Every entry under path (and path) made `seconds` old, deepest first so a folder keeps its own time."""
    old = time.time() - seconds
    for here, folders, files in os.walk(path, topdown=False):
        for name in files + folders:
            os.utime(os.path.join(here, name), (old, old))  # The trees here hold no links.
    os.utime(path, (old, old))


def _volume(root):
    return cleanup._Volume(root, root.parent / "no-mountinfo")


def _size(root, category, **options):
    return cleanup.folder_size(root, category, deadline_seconds=30, mountinfo=root.parent / "no-mountinfo",
                               **options)


def test_size_only_walk_matches_the_full_measure(tmp_path):
    root = tmp_path / "state"
    _tree(root / "self-build", {"a": {"b": {"c.bin": 3000, "d.bin": 10}, "e.txt": 7}, "f": {}, "g.json": 100})
    full = cleanup._measure(root / "self-build", _volume(root), lambda: False)
    fast = cleanup._measure_size_only(root / "self-build", _volume(root), lambda: False)
    assert (fast["bytes"], fast["entries"], fast["complete"]) == (full["bytes"], full["entries"], True)
    assert fast["entries"] == 7
    measured = _size(root, "self-build")
    assert (measured["bytes"], measured["entries"], measured["complete"]) == (full["bytes"], 7, True)
    assert set(measured) <= {"bytes", "complete", "entries", "seconds", "note"}  # the saved schema is unchanged


def test_size_only_walk_does_no_listing_digest_sort_or_name_search(tmp_path, monkeypatch):
    root = tmp_path / "state"
    _tree(root / "cli-jobs", {"j": {"one.sqlite": 5, "k": {"two.log": 5}}})

    def refuse(*_args, **_kwargs):
        raise AssertionError("not for a size")
    monkeypatch.setattr(cleanup, "_note_listing", refuse)
    monkeypatch.setattr(cleanup.hashlib, "sha256", refuse)
    monkeypatch.setattr(cleanup, "DATABASE", SimpleNamespace(search=refuse))
    real_lstat, lstats = os.lstat, []

    def counted(path, *args, **kwargs):
        lstats.append(os.fspath(path))
        return real_lstat(path, *args, **kwargs)
    monkeypatch.setattr(cleanup.os, "lstat", counted)
    measured = _size(root, "cli-jobs")
    assert measured["complete"] is True and measured["entries"] == 4
    # The state root, the folder and its own walk; at most one more per sub-folder (Windows' DirEntry has no device).
    assert len(lstats) <= 3 + 2


def test_size_only_walk_keeps_the_entry_bound_and_deadline(tmp_path):
    root = tmp_path / "state"
    _tree(root / "cli-jobs", {"j": {f"{index}.log": 10 for index in range(20)}})
    bounded = _size(root, "cli-jobs", entries=5)
    assert bounded["complete"] is False and bounded["entries"] <= 5
    exact = _size(root, "cli-jobs", entries=21)
    assert exact["complete"] is True and exact["entries"] == 21
    calls = iter(range(10 ** 6))
    cut = cleanup._measure_size_only(root / "cli-jobs", _volume(root), lambda: next(calls) >= 4)
    assert cut["complete"] is False and cut["entries"] == 4


def test_size_only_walk_never_follows_a_link(tmp_path):
    root = tmp_path / "state"
    _tree(root / "self-build", {"real.bin": 10})
    _tree(tmp_path / "outside", {"big.bin": 50_000})
    try:
        os.symlink(tmp_path / "outside", root / "self-build" / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name != "nt":
            pytest.skip("symbolic links are not allowed here")
        import _winapi  # A junction needs no privilege on Windows.
        _winapi.CreateJunction(str(tmp_path / "outside"), str(root / "self-build" / "link"))
    measured = _size(root, "self-build")
    assert measured["complete"] is True and measured["entries"] == 2 and measured["bytes"] < 50_000


def test_the_subdir_cache_reuses_settled_builds_and_drops_changed_ones(tmp_path):
    root = tmp_path / "state"
    builds = root / "self-build" / "builds" / "sha256"
    _tree(builds, {"aa": {"x.bin": 4000, "deep": {"y.bin": 300}}, "bb": {"z.bin": 2000}})
    _tree(root / "self-build", {"candidates": {"c1": {"note.txt": 50}}})
    _age(root / "self-build")
    cache: dict = {}
    first = _size(root, "self-build", subdir_cache=cache)
    assert set(cache) == {"self-build/builds/sha256/aa", "self-build/builds/sha256/bb"}
    second = _size(root, "self-build", subdir_cache=cache)
    assert (second["bytes"], second["entries"], second["complete"]) == (first["bytes"], first["entries"], True)
    plain = _size(root, "self-build")
    assert (plain["bytes"], plain["entries"]) == (first["bytes"], first["entries"])
    # A walk that reuses both builds opens no folder inside them.
    opened = []
    real_scandir = os.scandir

    def spy(path="."):
        opened.append(os.fspath(path))
        return real_scandir(path)
    original = cleanup.os.scandir
    cleanup.os.scandir = spy
    try:
        _size(root, "self-build", subdir_cache=cache)
    finally:
        cleanup.os.scandir = original
    assert not any("sha256" + os.sep + "aa" in name or "sha256/aa" in name for name in opened)
    # A new file in a build changes its folder's own time: walked again, the new size, not kept (not settled).
    (builds / "aa" / "new.bin").write_bytes(b"y" * 9000)
    third = _size(root, "self-build", subdir_cache=cache)
    assert third["entries"] == first["entries"] + 1 and third["bytes"] > first["bytes"]
    assert "self-build/builds/sha256/aa" not in cache and "self-build/builds/sha256/bb" in cache
    assert _size(root, "self-build", subdir_cache=cache)["bytes"] == third["bytes"]
    # A folder outside the cached ones is always walked: a file grown in place shows at once.
    (root / "self-build" / "candidates" / "c1" / "note.txt").write_bytes(b"z" * 70_000)
    grown = _size(root, "self-build", subdir_cache=cache)
    assert grown["bytes"] == _size(root, "self-build")["bytes"] and grown["bytes"] > third["bytes"]
    # A build removed leaves the cache at the next complete walk.
    for name in ("z.bin",):
        (builds / "bb" / name).unlink()
    (builds / "bb").rmdir()
    _size(root, "self-build", subdir_cache=cache)
    assert "self-build/builds/sha256/bb" not in cache


def test_the_subdir_cache_skips_running_job_areas_and_honours_the_entry_bound(tmp_path):
    root = tmp_path / "state"
    jobs = root / "cli-jobs"
    _tree(jobs, {"e1": {"c1": {"records": {"r.json": 100}}, "c2": {"records": {"r.json": 100}}}, "running": {}})
    _age(jobs)
    (jobs / "running" / "e1-c2-job1.json").write_text("{}")
    cache: dict = {}
    first = _size(root, "cli-jobs", subdir_cache=cache)
    assert first["complete"] is True
    assert set(cache) == {"cli-jobs/e1/c1"}  # c2 has a running marker: never cached
    again = _size(root, "cli-jobs", subdir_cache=cache, entries=first["entries"] - 1)
    assert again["complete"] is False and again["entries"] <= first["entries"] - 1


def test_a_cache_hit_is_dropped_when_the_folder_time_changes(tmp_path):
    root = tmp_path / "state"
    _tree(root / "application-updates", {"v1": {"bundle.tar": 1000}})
    _age(root / "application-updates")
    cache: dict = {}
    _size(root, "application-updates", subdir_cache=cache)
    entry = cache["application-updates/v1"]
    cache["application-updates/v1"] = {**entry, "bytes": entry["bytes"] + 10 ** 9}  # a size only the cache knows
    assert _size(root, "application-updates", subdir_cache=cache)["bytes"] > 10 ** 9  # reused while unchanged
    newer = time.time() - 3 * 3600
    os.utime(root / "application-updates" / "v1", (newer, newer))
    measured = _size(root, "application-updates", subdir_cache=cache)
    assert measured["bytes"] < 10 ** 9 and measured["bytes"] == _size(root, "application-updates")["bytes"]


# --- storage: the service measures only what is missing or old ------------------------------------------------------

class _Recording:
    def __init__(self, root):
        self.mountinfo, self.calls = root.parent / "no-mountinfo", []

    def folder_size(self, root, category, *, deadline_seconds, clock, subdir_cache=None):
        self.calls.append((category, subdir_cache))
        return cleanup.folder_size(root, category, deadline_seconds=deadline_seconds, clock=clock,
                                   mountinfo=self.mountinfo, subdir_cache=subdir_cache)


class _OldSignature:
    def __init__(self):
        self.calls = []

    def folder_size(self, root, category, *, deadline_seconds, clock):
        self.calls.append(category)
        return {"bytes": 1, "complete": True, "entries": 0, "seconds": 0.0}


def _service(tmp_path, engine):
    root = tmp_path / "state"
    root.mkdir(parents=True, exist_ok=True)
    return root, StorageService(root, None, None, engine=engine)


def _finish(service):
    with service._lock:
        thread = service._sizing
    if thread is not None:
        thread.join(30)
        assert not thread.is_alive()


def _saved(root, folders):
    (root / FOLDER_SIZES).write_text(json.dumps({"schema_version": 1, "folders": folders}), encoding="utf-8")


def test_only_the_missing_or_old_folder_is_measured_again(tmp_path):
    engine_root = tmp_path / "state"
    engine = _Recording(engine_root)
    root, service = _service(tmp_path, engine)
    now = int(time.time() * 1000)
    fresh = {"bytes": 5, "complete": True, "entries": 1, "seconds": 0.1, "measured_at_ms": now}
    categories = list(cleanup.INVENTORY_ONLY)
    _saved(root, {categories[0]: fresh, categories[1]: fresh,
                  categories[2]: {**fresh, "measured_at_ms": now - FOLDER_SIZES_MAX_AGE_MS - 1}})
    assert service._size_folders(False) is True
    _finish(service)
    assert sorted(category for category, _ in engine.calls) == sorted(categories[2:])
    saved = service.folder_sizes()["folders"]
    assert set(saved) == set(categories) and saved[categories[0]] == fresh
    engine.calls.clear()
    assert service._size_folders(False) is False and engine.calls == []  # all fresh now
    assert service._size_folders(True) is True
    _finish(service)
    assert [category for category, _ in engine.calls] == categories
    assert all(cache is service._subdir_cache for _, cache in engine.calls)


def test_the_service_keeps_settled_folder_sizes_between_measures(tmp_path):
    engine = _Recording(tmp_path / "state")
    root, service = _service(tmp_path, engine)
    _tree(root / "self-build" / "builds" / "sha256", {"aa": {"x.bin": 1000}})
    _tree(root / "application-updates", {"v1": {"b.tar": 10}})
    _tree(root / "cli-jobs", {"e1": {"c1": {"r.json": 10}}})
    for name in ("self-build", "application-updates", "cli-jobs"):
        _age(root / name)
    service._size_folders(True)
    _finish(service)
    assert {"self-build/builds/sha256/aa", "application-updates/v1", "cli-jobs/e1/c1"} <= set(service._subdir_cache)
    before = service.folder_sizes()["folders"]
    service._size_folders(True)
    _finish(service)
    after = service.folder_sizes()["folders"]
    assert {key: (value["bytes"], value["entries"]) for key, value in before.items()} == {
        key: (value["bytes"], value["entries"]) for key, value in after.items()}


def test_an_engine_without_the_cache_keyword_still_works(tmp_path):
    engine = _OldSignature()
    root, service = _service(tmp_path, engine)
    service._size_folders(True)
    _finish(service)
    assert engine.calls == list(cleanup.INVENTORY_ONLY)
    assert all(value["bytes"] == 1 for value in service.folder_sizes()["folders"].values())


# --- YuE2: not installed is not a failure ---------------------------------------------------------------------------

def _yue2_content(tmp_path, monkeypatch):
    from agent_rocko import omni_private_worker
    failures = []
    monkeypatch.setattr(omni_private_worker, "note_failure", lambda *args, **kwargs: failures.append((args, kwargs)))
    owner = SimpleNamespace(state_root=tmp_path / "state", operation_log=None)
    return failures, lambda variant="q8": omni_private_worker.OmniPrivateWorkerManager.variant_content(
        owner, "yue2", variant)


def _manifest(tmp_path, variant="q8"):
    component = "omni.yue2" + ("" if variant == "q8" else "-" + variant)
    view = tmp_path / "state" / "component-pack-views" / "components" / component
    view.mkdir(parents=True, exist_ok=True)
    return view / "pack-manifest.json"


def test_yue2_not_installed_is_quietly_not_present(tmp_path, monkeypatch):
    failures, content = _yue2_content(tmp_path, monkeypatch)
    assert content()["content_present"] is False and failures == []  # no view folder at all
    _manifest(tmp_path)  # the view folder, no manifest
    assert content()["content_present"] is False and failures == []


def test_yue2_unreadable_content_is_still_noted(tmp_path, monkeypatch):
    failures, content = _yue2_content(tmp_path, monkeypatch)
    _manifest(tmp_path).write_text("{not json", encoding="utf-8")
    assert content()["content_present"] is False
    assert [kwargs["code"] for _args, kwargs in failures] == ["omni.yue2_content_unreadable"]
    failures.clear()
    _manifest(tmp_path).write_text(json.dumps({"entry_id": "omni.yue2"}), encoding="utf-8")
    from agent_rocko import bounded_json

    def refused(*_args, **_kwargs):
        raise PermissionError("denied")
    monkeypatch.setattr(bounded_json, "read_bounded_json", refused)
    assert content()["content_present"] is False
    assert [kwargs["code"] for _args, kwargs in failures] == ["omni.yue2_content_unreadable"]
    failures.clear()
    assert content("q2")["content_present"] is False  # an unknown variant is still a failure
    assert [kwargs["code"] for _args, kwargs in failures] == ["omni.yue2_content_unreadable"]


def test_yue2_installed_files_are_present(tmp_path, monkeypatch):
    from agent_rocko.yue2_native import VARIANTS
    failures, content = _yue2_content(tmp_path, monkeypatch)
    manifest = _manifest(tmp_path)
    manifest.write_text(json.dumps({"entry_id": "omni.yue2"}), encoding="utf-8")
    model = manifest.parent / "yue2"
    for name in (VARIANTS["q8"], "yue2-vae-f16.gguf", "sidecars/yue2-model-config.json",
                 "sidecars/yue2-generation-config.json", "sidecars/yue2-qwen.tiktoken", "sidecars/yue2-vae-config.json"):
        (model / name).parent.mkdir(parents=True, exist_ok=True)
        (model / name).write_bytes(b"x")
    assert content()["content_present"] is True and failures == []


# --- idle resident IO reservations ----------------------------------------------------------------------------------

class _Stop(Exception):
    pass


class _Broker:
    def __init__(self):
        self.requests = []

    def admit(self, request, **_kwargs):
        self.requests.append(request)
        raise _Stop


def _io(request):
    return request.requested.io_read_bytes_per_second, request.requested.io_write_bytes_per_second


def test_omni_worker_reserves_sixteen_mib_each_way():
    from agent_rocko.omni_private_worker import OmniPrivateWorkerSupervisor
    owner = SimpleNamespace(
        _worker_snapshot=SimpleNamespace(generation=1),
        configuration=SimpleNamespace(vram_budget_mb_by_gpu={}, instance_id="one", operation_id="omni-op",
                                      cpu_memory_mb=1024),
        worker_id="omni-worker", resource_owner_instance_id="owner", resource_lease_duration_ns=60 * 10 ** 9)
    assert _io(OmniPrivateWorkerSupervisor._resource_request(owner)) == (16 * MIB, 16 * MIB)


def test_minimax_supervisor_reserves_sixteen_mib_each_way():
    from agent_rocko.omni_runtime_supervisor import MiniMaxMusic3Supervisor
    broker = _Broker()
    owner = SimpleNamespace(resource_broker=broker, _resource_identity=lambda: (1, "minimax-1"),
                            resource_owner_instance_id="owner", resource_cpu_memory_mb=1024, resource_vram_mb=1024,
                            resource_lease_duration_ns=60 * 10 ** 9, _check_start_allowed=lambda: None)
    with pytest.raises(_Stop):
        MiniMaxMusic3Supervisor._admit_resources(owner, "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    assert _io(broker.requests[0]) == (16 * MIB, 16 * MIB)


# --- ComfyUI ----------------------------------------------------------------------------------------------------------

def test_comfy_starts_offline_with_triton_fusion_and_sixteen_mib_io(tmp_path):
    supervisor, *_ = _comfy_supervisor(tmp_path)
    command = supervisor._command()
    assert "--offline" in command and "--disable-api-nodes" not in command and "--disable-manager-ui" in command
    environment = supervisor._environment()
    assert environment["TRITON_DEFAULT_FP_FUSION"] == "1" and "TRITON_CACHE_DIR" in environment
    broker = _Broker()
    owner = SimpleNamespace(resource_broker=broker, _snapshot=SimpleNamespace(generation=1),
                            configuration=supervisor.configuration, operation_id="comfy-op", worker_id="comfy",
                            lifecycle=SimpleNamespace(instance_id="owner"))
    with pytest.raises(_Stop):
        type(supervisor)._admit_resources(owner)
    assert _io(broker.requests[0]) == (16 * MIB, 16 * MIB)


# --- Grok: no retired names on the command line, still refused in the stream -----------------------------------------

def _grok_jobs(tmp_path, internet):
    from agent_rocko.cli_job_runner import JobSettings, job_command
    adapter = SimpleNamespace(provider_name="grok", executable="/opt/grok", reasoning_effort=None, service_tier=None,
                              route=SimpleNamespace(model="configured-default"))
    made = {}
    for role, reviewer in (("worker", False), ("reviewer", True)):
        command = job_command(adapter, copy=tmp_path, settings=JobSettings(internet=internet),
                              prompt_inside="/tmp/p", sdk_cli=None, reviewer=reviewer)
        made[role] = set(command[command.index("--disallowed-tools") + 1].split(","))
    return made


@pytest.mark.parametrize("internet", [False, True])
def test_grok_argv_names_no_retired_tool(tmp_path, internet):
    from agent_rocko.native_cli_provider import GROK_BUILT_IN_TOOLS, GROK_RETIRED_TOOL_NAMES, GROK_STREAM_BLOCKLIST
    assert set(GROK_RETIRED_TOOL_NAMES) == set(RETIRED) and not set(GROK_BUILT_IN_TOOLS) & set(RETIRED)
    assert GROK_STREAM_BLOCKLIST == set(GROK_BUILT_IN_TOOLS) | set(RETIRED) and "WebSearch" in GROK_BUILT_IN_TOOLS
    made = _grok_jobs(tmp_path, internet)
    for role, denied in made.items():
        assert not denied & set(RETIRED), role
    assert {"spawn_subagent", "ask_user_question", "scheduler_create"} <= made["worker"]
    assert {"run_terminal_command", "bash", "write"} <= made["reviewer"] and "read_file" not in made["reviewer"]
    assert ("WebFetch" in made["worker"]) is (not internet)


def test_grok_brain_argv_names_no_retired_tool(tmp_path):
    from agent_rocko.native_cli_provider import GROK_BUILT_IN_TOOLS
    assert len(GROK_BUILT_IN_TOOLS) == len(set(GROK_BUILT_IN_TOOLS)) == 40
    assert not set(GROK_BUILT_IN_TOOLS) & set(RETIRED)


@pytest.mark.parametrize("internet", [False, True])
def test_grok_stream_still_refuses_retired_and_job_disallowed_names(internet):
    from agent_rocko.cli_job_runner import JobSettings, grok_tool_refused
    settings = JobSettings(internet=internet)
    for name in RETIRED:
        assert grok_tool_refused(name, settings, True), name  # a reviewer: only its read tools
    for name in ("AskUserQuestion", "CronCreate", "CronDelete", "DeployApp", "spawn_subagent", "image_gen"):
        assert grok_tool_refused(name, settings, False), name  # a worker: never these
    assert not grok_tool_refused("read_file", settings, True) and not grok_tool_refused("bash", settings, False)
    assert grok_tool_refused("WebFetch", settings, False) is (not internet)
    assert grok_tool_refused("WebSearch", settings, True) is (not internet)
    assert not grok_tool_refused(None, settings, True) and not grok_tool_refused(["x"], settings, True)


# --- UI: a refused route names its method and path, never its query ------------------------------------------------

def test_route_not_found_row_names_method_and_bare_path(tmp_path):
    audits = []
    adapter, _authority, _calls = _composition(audit_sink=lambda event: audits.append(dict(event)) or True)
    _response, payload, token = _open_session(adapter)
    long_tail = "a" * 400
    response = adapter.handle(_request(
        "GET", "/api/v1/missing/" + long_tail + "?token=secret-value#frag",
        headers=_service_headers(token, payload.get("csrf_token"), "missing-route")))
    assert response.status == 404
    rows = [event for event in audits if event["event_type"] == "ui.request.rejected"]
    assert rows and rows[-1]["error_code"] == "ui.route_not_found"
    details = rows[-1]["details"]
    assert details["method"] == "GET" and details["path"].startswith("/api/v1/missing/")
    assert "secret" not in details["path"] and "?" not in details["path"] and "#" not in details["path"]
    assert len(details["path"]) <= 256 and details["operation"] == "service.invoke"


def test_audit_rejection_sanitizes_and_keeps_old_callers(tmp_path):
    from agent_rocko.first_party_ui import FIRST_PARTY_UI_INITIAL_SCOPES, FirstPartyUiError, FirstPartyUiSessionAuthority
    audits = []
    authority = FirstPartyUiSessionAuthority(FIRST_PARTY_UI_INITIAL_SCOPES,
                                             audit_sink=lambda event: audits.append(dict(event)) or True)
    error = FirstPartyUiError("ui.route_not_found", "missing", status=404)
    authority.audit_rejection(error, request_id=None, operation="service.invoke")
    assert "method" not in audits[-1]["details"] and "path" not in audits[-1]["details"]
    authority.audit_rejection(error, request_id=None, operation="service.invoke", method=" post\n",
                              path="/api/x\r\n\x00y?k=v")
    assert audits[-1]["details"]["method"] == "POST" and audits[-1]["details"]["path"] == "/api/xy"
    authority.audit_rejection(error, request_id=None, operation="service.invoke", method="G E T" * 10, path="?only")
    assert "method" not in audits[-1]["details"] and "path" not in audits[-1]["details"]


def test_a_manual_refresh_rewalks_settled_folders(tmp_path):
    engine = _Recording(tmp_path / "state")
    root, service = _service(tmp_path, engine)
    build = root / "self-build" / "builds" / "sha256" / "aa"
    _tree(build, {"x.bin": 1000, "deep": {"y.bin": 300}})
    _age(root / "self-build")
    service._size_folders(True)
    _finish(service)
    assert "self-build/builds/sha256/aa" in service._subdir_cache
    before = service.folder_sizes()["folders"]["self-build"]["bytes"]
    # A deep file grown in place, its own time put back, leaves every folder time unchanged: only a re-walk sees it.
    deep = build / "deep" / "y.bin"
    times = deep.stat()
    deep.write_bytes(b"y" * 50_000)
    os.utime(deep, ns=(times.st_atime_ns, times.st_mtime_ns))
    grown = deep.stat()
    service._size_folders(False)  # All sizes are fresh: no automatic measure starts.
    _finish(service)
    assert service.folder_sizes()["folders"]["self-build"]["bytes"] == before
    service._size_folders(True)
    _finish(service)
    after = service.folder_sizes()["folders"]["self-build"]["bytes"]
    assert after == before + cleanup._used(grown) - cleanup._used(times)
    assert after > before
    assert after == cleanup.folder_size(root, "self-build", deadline_seconds=30, clock=time.monotonic,
                                        mountinfo=engine.mountinfo)["bytes"]
    assert "self-build/builds/sha256/aa" in service._subdir_cache  # Kept again for the next automatic measure.
