"""Saved current-source reviews shared by user and agent install requests."""
from __future__ import annotations

import hashlib
import json
import re

from .contract_spine.json_value import thaw_json_value
from .job_document_store import DurableJobDocumentStore, JobDocumentConflict
from .log_failure_note import note_failure
from .native_release_preparation import _NATIVE_LLAMA
from .python_release_preparation import PYTHON_ENGINES, OptionalRuntimePreparer, validate_current_preparation_review, python_source_identity, PACK_PREPARATION_RECIPES
from .optional_release_scopes import OptionalReleaseScopes
from .upstream_component_releases import FrozenComponentReleaseSelections, OptionalComponentReleaseResolver

_REVIEW_SCHEMA = "components.optional-release-review"
_PREPARED_SCHEMA = "components.prepared-optional-release"
_REF = re.compile(r"optional-release-review-([0-9a-f]{64})\Z")
_REMOVED = object()  # Source350: a saved preparation whose release folder was removed as superseded.


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _identity(value):
    if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}", value) is None:
        raise ValueError("Optional release review requires an owner and operation identity")
    return value


class OptionalNativeReleases:
    def __init__(self, *, store, scopes, resolver=None, preparer=None, architecture):
        if not isinstance(store, DurableJobDocumentStore) or not isinstance(scopes, OptionalReleaseScopes):
            raise TypeError("Optional release reviews need their owning durable store and scopes")
        if architecture not in {"x86_64", "aarch64"}:
            raise ValueError("Optional native release architecture is unsupported")
        self.store, self.scopes, self.architecture = store, scopes, architecture
        self.selections = FrozenComponentReleaseSelections(store, resolver or OptionalComponentReleaseResolver())
        self.preparer = preparer or OptionalRuntimePreparer()

    @staticmethod
    def supports(component_id):
        # An unmerged feature proposal must not follow a moving stock release.
        # Its exact tested package remains installable through the bundled path.
        if component_id == "inference.llama-cpp.expert-cache":
            return False
        from .native_pack_release_preparation import COMPONENTS
        return component_id in _NATIVE_LLAMA or component_id in PYTHON_ENGINES or component_id in COMPONENTS or component_id == "inference.ninfer-3090"

    @staticmethod
    def _view(reference, body):
        # A browser must return this exact review unchanged. Nanoseconds
        # exceed JavaScript's safe integer range, so encode only the public
        # transport timestamp as text; saved source authority remains integer.
        preparation = json.loads(json.dumps(body["preparation"]))
        source = preparation["release"]
        source["checked_at_ns"] = str(source["checked_at_ns"])
        return {"schema_version": 1, "review_reference": reference,
            "component_id": source["component_id"], "resolved_version": source["version"],
            "source_revision": source["revision"], "source_channel": source["channel"],
            "checked_at_ns": source["checked_at_ns"], "preparation": preparation,
            "selected_revision": body["selection_revision"], "executes_commands": False,
            "notice": ("Official BeeLlama CUDA 12.4 package. Qualification requires NVIDIA driver 550.54.14+ on Linux or 551.61+ on Windows/WSL. The package's own libraries and notices are verified before selection."
                if preparation["recipe"] == "beellama-linux-cuda-asset" else
                "Installing prepares and verifies this exact upstream release. A build can take several minutes. Existing working versions stay selected until verification and idle activation succeed.")
                + (" Publisher release is marked beta/pre-release by its version name; this does not claim stable model qualification." if re.search(r"(?i)(?:beta|alpha|preview|(?:^|[-.])rc[0-9])", source["version"]) else "")
                + (" Uses the separately published Linux NInfer channel; Windows release numbers may differ. The shared host cache stays within your selected memory budget." if source["component_id"] == "inference.ninfer-3090" else "")
                + (" Includes current core patches and KVarN. Optional FA2/PTH attention extensions are not installed by this recipe." if source["component_id"] == "inference.hyperqwen" else "")
                + (" Preserves distinct tool-call IDs across multi-step tool use with a reviewed compatibility patch." if source["component_id"] == "inference.tqllm" else "")
                + (" Bundled AR-specific Comfy nodes remain subject to their checkout compatibility checks; this source update does not claim their qualification." if source["component_id"] == "omni.comfyui" else "")}

    def review(self, *, owner_id, operation_id, component_id, ref=None, cancelled=lambda: False):
        owner_id, operation_id = _identity(owner_id), _identity(operation_id)
        identity = _digest([owner_id, operation_id])
        reference = "optional-release-review-" + identity
        try:
            existing = self.read(reference, owner_id=owner_id)
        except KeyError:
            existing = None
        if existing is not None:
            source = existing["preparation"]["release"]
            if (source["component_id"] != component_id
                    or (ref is None and source["channel"] == "explicit")
                    or (ref is not None and (source["channel"] != "explicit" or source["upstream_ref"] != ref))):
                raise JobDocumentConflict("This optional review operation already selects another component or reference")
            return self._view(reference, existing)
        saved = self.store.enumerate_current_checked(document_schema=_REVIEW_SCHEMA, limit=64)
        for checked in saved:
            if checked.snapshot is None:
                note_failure(
                    "optional_native_releases.record_unreadable",
                    "A saved optional release review record failed its integrity check; it was left as saved and still counts toward the review history limit.",
                    component="optional_native_releases",
                    error=checked.error,
                    code="optional_native_releases.record_unreadable",
                    correlation={"document_id": checked.document_id},
                )
        if len(saved) >= 64:
            raise ValueError("Optional release review history is full; remove finished update records first")
        source = self.selections.get_or_resolve("optional-" + identity, component_id, ref=ref, cancelled=cancelled)
        preparation = self.preparer.review(source, architecture=self.architecture)
        if cancelled():
            raise RuntimeError("Optional release review was cancelled before it was saved")
        selection_revision = self.scopes.selection_revision(component_id)
        body = {"schema_version": 1, "owner_id": owner_id, "operation_id": operation_id,
            "preparation": preparation, "selection_revision": selection_revision}
        try:
            self.store.create("optional-review-" + identity, body, document_schema=_REVIEW_SCHEMA,
                document_schema_version=1, command_id="review-optional-" + identity)
        except JobDocumentConflict:
            # The first complete exact review wins, including its asset digest.
            body = self.read(reference, owner_id=owner_id)
        return self._view(reference, body)

    def _read_saved(self, reference, *, owner_id, allow_removed=False):
        match = _REF.fullmatch(reference) if isinstance(reference, str) else None
        if match is None:
            raise ValueError("Optional installation needs its saved exact review reference")
        row = self.store.load("optional-review-" + match[1], include_deleted=allow_removed)
        body = thaw_json_value(row.document)
        if (row.revision != (2 if row.deleted else 1)
                or row.document_schema != _REVIEW_SCHEMA or row.document_schema_version != 1
                or not isinstance(body, dict) or set(body) != {"schema_version", "owner_id", "operation_id", "preparation", "selection_revision"}
                or type(body["schema_version"]) is not int or body["schema_version"] != 1
                or _digest([body["owner_id"], body["operation_id"]]) != match[1] or type(body["selection_revision"]) is not int
                or body["selection_revision"] < 0):
            raise ValueError("Saved optional release review is invalid")
        if owner_id not in {body["owner_id"], "user"}:
            raise PermissionError("Optional release review belongs to another request owner")
        if not isinstance(body["preparation"], dict) or body["preparation"].get("architecture") != self.architecture:
            raise ValueError("Saved optional review targets a different architecture")
        return None if row.deleted else body

    def read(self, reference, *, owner_id):
        body = self._read_saved(reference, owner_id=owner_id)
        validate_current_preparation_review(body["preparation"])
        return body

    def bundle(self, review):
        return {"schema_version": 3, "component_id": review["component_id"],
            "upstream_review": review, "executes_commands": False}

    def validate_bundle(self, bundle, component_id, *, owner_id):
        if (not isinstance(bundle, dict) or set(bundle) != {"schema_version", "component_id", "upstream_review", "executes_commands"}
                or type(bundle["schema_version"]) is not int or bundle["schema_version"] != 3
                or bundle["component_id"] != component_id or bundle["executes_commands"] is not False
                or not isinstance(bundle["upstream_review"], dict)):
            raise ValueError("Optional native review bundle has invalid fields")
        reference = bundle["upstream_review"].get("review_reference")
        body = self.check_install(reference, owner_id=owner_id)
        if bundle["upstream_review"] != self._view(reference, body):
            raise ValueError("Optional native review bundle changed after review")
        return body

    def check_bundled_install(self, component_id):
        if self.scopes.selected(component_id) is not None:
            raise ValueError("A current upstream runtime is selected. Remove that optional version when idle before installing the bundled version; installing the base copy would not switch the selected runtime.")

    def check_install(self, reference, *, owner_id):
        review = self.read(reference, owner_id=owner_id)
        source = review["preparation"]["release"]
        selected = self.scopes.selected(source["component_id"])
        revision = self.scopes.selection_revision(source["component_id"])
        if revision != review["selection_revision"]:
            target = None if selected is None else selected["prepared"]["catalog"]["components"][0]["target"]
            if target is None or target["version"] != source["version"] or target["ref"] != source["revision"]:
                raise JobDocumentConflict("Selected optional runtime changed; request a fresh release review")
        return review

    @staticmethod
    def _matches_preparation(body, review):
        preparation = review["preparation"]
        source, asset = preparation["release"], preparation["asset"]
        component = body["catalog"]["components"][0]
        target, lock = component["target"], body["lock"]
        if preparation["recipe"] in {"tqllm-cmake", "maya-cmake"}:
            engine = "tqllm" if preparation["recipe"] == "tqllm-cmake" else "maya"
            digest = hashlib.sha256(python_source_identity(preparation)).hexdigest()
            return (body["component_id"] == source["component_id"] and lock.get("entry_id") == source["component_id"]
                and target["version"] == source["version"] and target["ref"] == source["revision"]
                and lock.get("activation") == "native_inference_runtime" and lock.get("isolated_runtime", {}).get("engine") == engine
                and any(row["relative_path"] == f"bin/{engine}" and row["sha256"] == preparation["adapter_sha256"] for row in lock.get("files", ()))
                and any(row["relative_path"] == "preparation/source-release.json" and row["sha256"] == digest for row in lock.get("files", ())))
        if preparation["recipe"] == "magnitude-linux-asset":
            digest = hashlib.sha256(python_source_identity(preparation)).hexdigest()
            return (body["component_id"] == source["component_id"]
                and target["version"] == source["version"] and target["ref"] == source["revision"]
                and lock.get("entry_id") == source["component_id"] and lock.get("activation") == "native_inference_runtime"
                and lock.get("isolated_runtime", {}).get("engine") == "magnitude"
                and any(r["relative_path"] == "inputs/runtime.tar.gz" and r["sha256"] == asset["sha256"]
                    and r["size_bytes"] == asset["bytes"] and r["source_uri"] == asset["url"] for r in lock.get("files", ()))
                and any(r["relative_path"] == "bin/magnitude" and r["sha256"] == preparation["adapter_sha256"] for r in lock.get("files", ()))
                and any(r["relative_path"] == "preparation/source-release.json" and r["sha256"] == digest for r in lock.get("files", ())))
        if preparation["recipe"] in PACK_PREPARATION_RECIPES:
            digest = hashlib.sha256(python_source_identity(preparation)).hexdigest()
            return (body["component_id"] == source["component_id"] and lock.get("entry_id") == source["component_id"]
                and target["version"] == source["version"] and target["ref"] == source["revision"]
                and lock.get("activation") == "isolated_python_runtime"
                and (lock.get("python", {}).get("version", "").startswith(preparation["python_family"] + ".")
                     if preparation["recipe"] == "strata-release-components" else lock.get("python", {}).get("version") == preparation["python_version"])
                and any(row["relative_path"] == "preparation/source-release.json" and row["sha256"] == digest
                    for row in lock.get("files", ())))
        qualification = lock.get("qualification", {})
        return (body["component_id"] == source["component_id"]
            and target["version"] == source["version"] and target["ref"] == source["revision"]
            and lock.get("architecture") == preparation["architecture"]
            and qualification.get("source_authority") == (source["source_url"] if asset is None else asset["url"])
            and (asset is None or ("prepared-input-sha256:" + asset["sha256"]) in qualification.get("evidence", ()))
            and (preparation.get("runtime_support_sha256") is None or ("prepared-support-sha256:" + preparation["runtime_support_sha256"]) in qualification.get("evidence", ()))
            and (preparation.get("runtime_asset") is None or ("prepared-runtime-sha256:" + preparation["runtime_asset"]["sha256"]) in qualification.get("evidence", ())))

    def prepared(self, reference, *, owner_id):
        review = self.read(reference, owner_id=owner_id)
        scope = self._retained_prepared_for_review(reference, review)
        if scope is _REMOVED:
            # Source350: its release was removed after a newer one was selected. Installing from this review would
            # build the old release again only for the selection's revision fence to refuse it.
            raise JobDocumentConflict("This review's prepared release was removed after a newer one was selected; "
                                      "request a fresh release review")
        if scope is not None:
            return scope
        # Installation can reuse a selected exact source without a saved
        # preparation. History cleanup only follows explicit retained records.
        source = review["preparation"]["release"]
        selected = self.scopes.selected(source["component_id"])
        if selected is None:
            return None
        return selected["scope_id"] if self._matches_preparation(selected["prepared"], review) else None

    def prepared_for_cleanup(self, reference, *, owner_id):
        # Cleanup checks the immutable saved provenance, not whether an old
        # recipe is still executable. This never authorizes installation.
        review = self._read_saved(reference, owner_id=owner_id, allow_removed=True)
        if review is None:
            return None
        scope = self._retained_prepared_for_review(reference, review)
        return None if scope is _REMOVED else scope  # Source350: a removed release leaves nothing to clean up.

    def _retained_prepared_for_review(self, reference, review):
        try:
            row = self.store.load("optional-prepared-" + _REF.fullmatch(reference)[1])
        except KeyError:
            return None
        value = thaw_json_value(row.document)
        if (row.deleted or row.revision != 1 or row.document_schema != _PREPARED_SCHEMA
                or row.document_schema_version != 1 or not isinstance(value, dict)
                or set(value) != {"review_reference", "scope_id"} or value["review_reference"] != reference):
            raise ValueError("Saved optional preparation record is invalid")
        directory = self.scopes._scope(value["scope_id"])
        if not directory.exists() and not directory.is_symlink():
            return _REMOVED  # Source350: removed as superseded (optional_preparation_retention.collect_superseded).
        body, _ = self.scopes.read(value["scope_id"])
        if not self._matches_preparation(body, review):
            raise ValueError("Prepared optional scope differs from its reviewed source and exact input")
        return value["scope_id"]

    def retain_prepared(self, reference, scope_id, *, owner_id):
        # The scope must have its exact retained native input, not a flag saying
        # it passed. The ordinary installer still probes and commits afterward.
        review = self.read(reference, owner_id=owner_id)
        body, directory = self.scopes.read(scope_id)
        if not self._matches_preparation(body, review):
            raise ValueError("Prepared optional scope differs from its reviewed source and exact input")
        existing = self.prepared(reference, owner_id=owner_id)
        if existing is not None:
            if existing != scope_id:
                raise JobDocumentConflict("This review already owns a different exact preparation")
            return existing
        from .qualified_native_component import validate_qualified_native_component_lock
        if body["lock"].get("activation") in {"isolated_python_runtime", "native_inference_runtime"}:
            from .component_packs import validate_component_pack_lock
            lock = validate_component_pack_lock(body["lock"])
            for item in lock["files"]:
                path = directory / "inputs" / item["sha256"]
                if path.is_symlink() or not path.is_file() or path.stat().st_size != item["size_bytes"]:
                    raise ValueError("Prepared optional pack inputs are incomplete")
        else:
            lock = validate_qualified_native_component_lock(body["lock"])
            self.scopes.retain_native_artifact(scope_id, directory / "inputs" / lock.artifact_file_name)
        self.store.create("optional-prepared-" + _REF.fullmatch(reference)[1], {"review_reference": reference, "scope_id": scope_id},
            document_schema=_PREPARED_SCHEMA, document_schema_version=1,
            command_id="retain-optional-prepared-" + _REF.fullmatch(reference)[1])
        if self.prepared(reference, owner_id=owner_id) != scope_id:
            raise ValueError("Saved optional preparation changed")
        return scope_id


    def remove_review(self, reference, *, owner_id):
        if self._read_saved(reference, owner_id=owner_id, allow_removed=True) is None:
            return
        suffix = _REF.fullmatch(reference)[1]
        for document_id in ("optional-pack-review-" + suffix, "optional-prepared-" + suffix, "optional-review-" + suffix):
            try:
                row = self.store.load(document_id)
            except KeyError:
                continue
            self.store.delete(document_id, expected_revision=row.revision,
                command_id="remove-" + document_id,
                confirmation=f"delete:{document_id}:{row.revision}")
        # Exact installed scope/archives remain; this only releases an unused
        # review from the bounded inbox. Durable document history is retained.
