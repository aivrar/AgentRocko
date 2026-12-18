"""Review and release a receipt-owned Model Hub download, including all numbered shards."""
from __future__ import annotations

from contextlib import ExitStack
from functools import partial
import os
from urllib.parse import urlsplit
from uuid import uuid4

from . import disk_shrink, model_hub_removal_storage as storage
from .model_removal_files import ChangedModel
from .endpoint_configuration_service import handle_endpoint_configuration
from .model_hub import ModelHubConflict, _digest


def _uses(configuration, binding):
    for field in ("model_binding", "projector_binding", "draft_model_binding", "companion_model_binding"):
        source = configuration.get(field) or {}
        if source == binding or _same_hub_filename(source, binding):
            return True
        if (source.get("kind") == "huggingface_snapshot" and binding["kind"] == "huggingface_file"
                and all(source[k] == binding[k] for k in ("repository_id", "revision"))):
            return True
    return False


def _same_hub_filename(source, binding):
    return (source.get("kind") == binding["kind"] == "huggingface_file" and
            all(os.path.normcase(source.get(k, "")) == os.path.normcase(binding[k])
                for k in ("repository_id", "revision", "filename")))


def _route_address(route):
    url = urlsplit(route["endpoint"])
    if (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
            and url.path.rstrip("/") in {"", "/v1"} and not route.get("transport")):
        return url.port or 80, route["model"]
    return None


class HubModelRemoval:
    def __init__(self, hub, *, state_root, fleet, on_demand, endpoints, comfy, supervisors):
        self.hub = hub
        self.state_root = state_root
        self.fleet = fleet
        self.on_demand = on_demand
        self.endpoints = endpoints
        self.comfy = comfy
        self.supervisors = supervisors

    def _references(self, context, files, addresses):
        actor = context.principal.principal_id
        blockers, refs, advisories, loaded_addresses = [], [], [], set()
        bindings_in_set = [m.binding for m in files]
        bindings_in_set.extend({**files[0].binding, "filename": name} for name in files[0].absent)

        def add(kind, name, identity, remove):
            refs.append(({"kind": kind, "name": name, "id": identity}, remove))

        def uses(config):
            for field in ("model_binding", "projector_binding", "draft_model_binding", "companion_model_binding"):
                source = config.get(field) or {}
                if any(_same_hub_filename(source, m.binding) and source != m.binding for m in files):
                    blockers.append(f"Setup {config['instance_id']} names {source['filename']} with different receipt details.")
            if not any(_uses(config, binding) for binding in bindings_in_set):
                return False
            addresses.add((config["port"], config["served_model_id"]))
            return True

        for config in self.fleet._loading_models.values():
            loaded_addresses.add((config.port, config.served_model_id))
            if any(_uses(config.as_dict(), binding) for binding in bindings_in_set):
                blockers.append(f"Runtime {config.instance_id} is loading. Stop or unload it first.")
        for row in self.fleet.list_status(probe_health=False, include_configuration=True):
            config = row["configuration"]
            if row["state"] not in {"stopped", "start_failed"} or row.get("contained_process_count"):
                loaded_addresses.add((config["port"], config["served_model_id"]))
            if not uses(config):
                continue
            name = row["instance_id"]
            if row["active_invocation_count"] or row.get("queued_invocation_count"):
                blockers.append(f"A job is using runtime {name}. Stop the job and unload the runtime first.")
            elif (row["state"] not in {"stopped", "start_failed"} or row.get("contained_process_count")):
                blockers.append(f"Runtime {name} is {row['state']}. Stop or unload it first.")

        def check_owner(owner, label):
            if self.on_demand._owner(actor) != "user" and self.on_demand._owner(owner) != self.on_demand._owner(actor):
                blockers.append(f"Ask the owner of {label} to remove it first.")

        retained_by_other_downloads = files[0].binding["kind"] == "product_artifact" and bool(files[0].aliases)
        for owner in self.fleet.saved_load_preset_owners():
            for row in self.fleet.load_presets(principal_id=owner)["presets"]:
                if uses(row["configuration"]) and not retained_by_other_downloads:
                    name = row["name"]
                    check_owner(owner, name)
                    add("local setup", name, [owner, name, row["configuration_sha256"]],
                        partial(self.fleet.delete_load_preset, principal_id=owner, name=name,
                                expected_sha256=row["configuration_sha256"], confirmed=True))

        saved = self.on_demand.snapshot()
        revision = saved["revision"]
        for row in saved["setups"]:
            if not uses(row["recipe"].get("configuration", {})):
                continue
            status = self.on_demand.runtime_status(row)
            name = row["name"]
            if status["state"] in {"loading", "ready", "stopping"}:
                config = row["recipe"]["configuration"]
                loaded_addresses.add((config["port"], config["served_model_id"]))
            if (status["active_requests"] or status["state"] in {"loading", "ready", "stopping"}
                    or (status.get("instance_id") and status["state"] == "unavailable")):
                blockers.append(f"On-demand setup {name} is in use. Stop its jobs and unload it first.")
            if retained_by_other_downloads:
                continue
            check_owner(row["principal"], name)
            add("on-demand setup", name, [row["route_ref"], row["reviewed_sha256"]],
                partial(self.on_demand.remove, principal=actor, route_ref=row["route_ref"],
                        expected_revision=revision, command_id=uuid4().hex, confirmed=True))
            revision += 1

        settings = self.endpoints.harness_settings.snapshot()
        selected = settings["settings"]
        clear = {}
        if uses(selected.get("primary_local_setup") or {}) and not retained_by_other_downloads:
            clear["primary_local_setup"] = None

        # Endpoint records contain no setup or file identity.
        matched_routes = set()
        for row in self.endpoints.store.snapshot()["routes"]:
            if _route_address(row) in addresses:
                ref = row["route_ref"]
                matched_routes.add(ref)
                advisories.append(f"Endpoint {ref} may use this model: check.")
                if _route_address(row) in loaded_addresses:
                    blockers.append(f"Endpoint {ref} has a loaded or loading runtime. Unload it first.")
        if matched_routes and self.endpoints.loaded_pool is not None:
            for status in self.endpoints.loaded_pool.route_statuses():
                if status["route_ref"] in matched_routes and (status["active_invocation_count"] or status.get("queued_invocation_count")):
                    blockers.append(f"A job is using endpoint {status['route_ref']}. Stop it first.")
        if clear:
            add("primary local setup", selected["primary_local_setup"]["instance_id"],
                [sorted(clear), settings["revision"]], partial(handle_endpoint_configuration, self.endpoints, context,
                    {"action": "endpoints.harness_save", "settings": {**selected, **clear},
                     "expected_revision": settings["revision"], "command_id": uuid4().hex}))

        bindings, _ = self.comfy.stored_bindings()
        for row in bindings:
            if any(_same_hub_filename(row["source"], binding)
                   for binding in bindings_in_set[len(files):]):
                blockers.append(f"Comfy binding {row['name']} still names a missing shard. Inspect it first.")
        for member in files:
            links = 0
            binding, raw, aliases = member.binding, member.raw, member.aliases
            for row in bindings:
                source = row["source"]
                if not all(source.get(k) == value for k, value in binding.items()):
                    if _same_hub_filename(source, binding):
                        blockers.append(f"Comfy binding {row['name']} names this file with different receipt details.")
                    continue
                name = row["category"] + "/" + row["name"]
                target = self.comfy._target(row["category"], source, entry=row)[2]
                if (not row["present"] or not os.path.lexists(target)
                        or not os.path.samestat(member.file.check(), target.lstat())):
                    blockers.append(f"Comfy binding {name} no longer links to the downloaded file. Inspect it first.")
                    continue
                links += 1
                add("Comfy binding", name, row["binding_id"],
                    partial(self.supervisors.remove_model_binding, self.comfy, row["binding_id"],
                            expected_file=member.file, check_active=lambda: self._check(context)))
            if member.file.check().st_nlink != links + 1:
                blockers.append(f"Another hard link retains {raw['filename']}. Remove its registration first.")
            if binding["kind"] == "product_artifact":
                if not aliases:
                    for related in self.hub.artifact_store.related(binding["artifact_id"]):
                        if binding["artifact_id"] in related.parent_artifact_ids:
                            blockers.append(f"Artifact {related.artifact_id} retains this model as a parent.")
                for ref in self.hub.artifact_store.references(binding["artifact_id"]):
                    job = ref.owner_kind in {"operation", "job"}
                    if ref.reference_id != "model-hub/" + raw["sha256"] and (job or not aliases):
                        stop = "Stop the job first." if job else "Release it first."
                        blockers.append(f"Artifact {ref.owner_kind} {ref.owner_id} holds {ref.reference_id}. {stop}")
        if any(ref["kind"] == "Comfy binding" for ref, _ in refs):
            try:
                self.supervisors.check_model_binding_idle()
            except RuntimeError as exc:
                blockers.append(str(exc))
        return refs, blockers, sorted(advisories)

    @staticmethod
    def _check(context):
        if context.cancelled() or context.deadline_expired():
            raise ModelHubConflict("Model removal was cancelled.")

    def run(self, context, payload, *, review):
        if not review and not payload.get("review_sha256"):
            raise ModelHubConflict("The review_sha256 is required. Review removal again.")
        also = payload.get("also_remove_references", False)
        if type(also) is not bool:
            raise ValueError("also_remove_references must be boolean")
        owners = (self.endpoints, self.on_demand, self.fleet, self.supervisors, self.comfy)
        if any(owner is None for owner in owners):
            raise ModelHubConflict("Cannot check saved setups, endpoints and runtime owners. Restore their availability first.")
        owner_locks = (self.endpoints._mutation_lock, self.on_demand._lock, self.fleet._lock,
                       self.supervisors._lock, self.comfy._lock, self.hub._submit_lock, self.hub._lock)
        try:
            with ExitStack() as handles:
                opened = None
                while True:
                    with ExitStack() as locks:
                        for lock in owner_locks:
                            locks.enter_context(lock)
                        self._check(context)
                        binding, receipt_id = payload.get("binding"), payload.get("receipt_id")
                        files = storage.members(self.hub, binding, receipt_id, handles, opened=opened,
                                                check_active=lambda: self._check(context))
                        addresses = set()
                        refs, blockers, advisories = self._references(context, files, addresses)
                        selected = next(m for m in files if m.binding == binding)
                        model = {**selected.public(), "size_bytes": sum(m.raw["size_bytes"] for m in files)}
                        if receipt_id:
                            model["receipt_id"] = receipt_id
                        planned = {"model": model, "files": [m.public() for m in files], "advisories": advisories,
                                   "references": [ref for ref, _ in refs], "blockers": blockers,
                                   "other_download_receipts": sorted(selected.aliases)}
                        digest = _digest([planned, [m.fingerprint() for m in files]])
                        if review:
                            return {**planned, "review_sha256": digest}
                        if payload.get("review_sha256") != digest:
                            raise ModelHubConflict("The file on disk or its references differ from the reviewed download. Review removal again. "
                                                   + " ".join(blockers))
                        if blockers:
                            raise ModelHubConflict(" ".join(blockers))
                        if refs and not also:
                            raise ModelHubConflict("Used by " + ", ".join(f"{r['kind']} {r['name']}" for r, _ in refs)
                                                   + ". Review removal and explicitly include these references.")
                        if opened is not None:
                            return self._apply(context, files, model, refs, addresses)
                    # Keep the exact handles, but let downloads and loads proceed during the full read.
                    for member in files:
                        member.file.verify_content()
                    opened = {m.receipt: m.file for m in files}
        except (ChangedModel, OSError) as exc:
            raise ModelHubConflict(str(ChangedModel())) from exc

    def _still_saved(self, ref):
        """An owner may commit its change before returning an error to its caller."""
        kind, identity = ref["kind"], ref["id"]
        if kind == "local setup":
            return any(row["name"] == ref["name"] for row in
                       self.fleet.load_presets(principal_id=identity[0])["presets"])
        if kind == "on-demand setup":
            return any(row["route_ref"] == identity[0] for row in self.on_demand.snapshot()["setups"])
        if kind == "Comfy binding":
            bindings, _ = self.comfy.stored_bindings()
            return any(row["binding_id"] == identity for row in bindings)
        settings = self.endpoints.harness_settings.snapshot()["settings"]
        return any(settings.get(field) is not None for field in identity[0])

    def _apply(self, context, files, model, refs, addresses):
        removed = []
        model_root = disk_shrink.mount_points(self.state_root)["models"] or self.hub.model_root
        device = model_root.stat().st_dev
        result = {"model": model, "files": [m.public() for m in files], "references_removed": removed,
                  "freed_bytes": 0, "model_disk_freed_bytes": 0}

        def recheck():
            self._check(context)
            for m in files:
                transfer = m.receipt.with_name(m.receipt.name.removesuffix(storage.SUFFIX))
                self.hub.check_removal_download_idle(m.binding, transfer)
            still_used, blockers, _ = self._references(context, files, addresses.copy())
            if still_used or blockers:
                names = [r["name"] for r, _ in still_used] + blockers
                raise ModelHubConflict("Model use changed. Review removal again. " + ", ".join(names))

        try:
            for ref, remove in refs:
                self._check(context)
                remove()
                removed.append(ref)
            recheck()
            if len(files) == 1:
                storage.release_one(self.hub, files[0], recheck)
            else:
                storage.release_set(self.hub, files, recheck)
            result.update(status="removed", retained_by_other_downloads=bool(files[0].aliases))
        except Exception as exc:
            remaining = [ref for ref, _ in refs[len(removed):]]
            if remaining:
                try:
                    if not self._still_saved(remaining[0]):
                        removed.append(remaining.pop(0))
                except Exception:
                    result["references_unverified"] = [remaining.pop(0)]
            result.update(status="incomplete", references_remaining=remaining,
                          error=str(exc) or type(exc).__name__,
                          receipt_present=any(m.receipt.exists() for m in files))
            if files[0].binding["kind"] == "product_artifact":
                m = files[0]
                live = self.hub.artifact_store.get(m.binding["artifact_id"]) is not None
                result["artifact_manifest_present"] = live
                if not live and os.path.lexists(m.file.path):
                    result["artifact_leftover"] = {"path": str(m.file.path), "size_bytes": m.file.path.lstat().st_size}
        remaining_files = []
        for member in files:
            info = member.file.info
            if not member.file.unlinked:
                original = member.receipt.with_name(member.receipt.name.removesuffix(storage.SUFFIX))
                if os.path.lexists(member.file.path) or os.path.lexists(original):
                    remaining_files.append(member.raw["filename"])
                continue
            result["freed_bytes"] += info.st_size
            if info.st_dev == device:
                blocks = getattr(info, "st_blocks", None)
                result["model_disk_freed_bytes"] += info.st_size if blocks is None else blocks * 512
        if result["status"] == "incomplete":
            result.update(files_remaining=remaining_files, model_file_present=bool(remaining_files))
        if result["model_disk_freed_bytes"]:
            note = disk_shrink.delete_note("models", state_root=self.state_root)
            if note:
                result["give_back"] = note
        if self.hub.operation_log is not None:
            try:
                self.hub.operation_log.emit(level="INFO" if result["status"] == "removed" else "ERROR",
                    event_type="model.hub.removal", component="model.hub", message="Model Hub removal finished.",
                    details={"actor": context.principal.principal_id, "model": model, "freed_bytes": result["freed_bytes"],
                             "model_disk_freed_bytes": result["model_disk_freed_bytes"],
                             "references_removed_count": len(removed), "references_removed": removed,
                             "file_count": len(files)},
                    outcome=result["status"], durable=True)
            except Exception:
                result["log_error"] = "The operations log could not record this removal."
        return result
