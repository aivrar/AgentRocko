"""Bind a Comfy worker to one verified source/interpreter and durable use holds."""
from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
from pathlib import Path
import uuid

from .bounded_json import read_bounded_json
from .group_launch import base_interpreter
from .native_cli_runtime import write_document
from .native_component_usage import claim_native_runtime_use, release_native_runtime_use, validate_native_runtime_use


class OptionalComfyRuntime:
    def __init__(self, scopes, state_root, configuration, *, source_root, python_executable):
        self.scopes = scopes
        self.configuration_sha256 = hashlib.sha256(json.dumps(configuration.as_dict(), sort_keys=True,
            separators=(",", ":")).encode()).hexdigest()
        self.path = Path(state_root) / "runtime-bindings" / (configuration.instance_id + ".json")
        selected = scopes.selected("omni.comfyui")
        self.scope_id = None if selected is None else selected["scope_id"]
        self.source_root = Path(source_root).resolve()
        self.python_executable = Path(python_executable).resolve()
        if selected is not None:
            lock = selected["prepared"]["lock"]
            spec = lock.get("isolated_runtime", {})
            if lock.get("activation") != "isolated_python_runtime" or spec.get("engine") != "comfyui":
                raise ValueError("Selected Comfy runtime has an incompatible preparation")
            target = selected["directory"] / "runtime/components/omni.comfyui/runtime"
            self.source_root = target / "source"
            self.python_executable = target / spec["interpreter_path"]
            self.identity = selected["prepared"]["lock_sha256"]
            roots = [scopes.root, selected["directory"] / "runtime"]
        else:
            if self.python_executable != Path(base_interpreter()).resolve():
                raise ValueError("Bundled Comfy must use direct AR Python")
            self.identity = hashlib.sha256((str(self.source_root) + "\n" + str(self.python_executable)).encode()).hexdigest()
            roots = [scopes.root, scopes.component_root]
            if scopes.pack_manager_factory is not None:
                roots.append(scopes.pack_manager_factory.base_manager.install_root)
        roots = list(dict.fromkeys(Path(root).absolute() for root in roots))
        if self.path.is_symlink():
            raise ValueError("Comfy runtime binding must be a regular file")
        if self.path.exists():
            body = read_bounded_json(self.path, max_bytes=32768)
            if (set(body) != {"schema_version", "configuration_sha256", "scope_id", "claims"}
                    or body["schema_version"] != 1 or body["configuration_sha256"] != self.configuration_sha256
                    or body["scope_id"] != self.scope_id or not isinstance(body["claims"], list)
                    or len(body["claims"]) != len(roots)):
                raise ValueError("Comfy runtime binding differs; stop its saved worker before changing versions")
            self.claims = [validate_native_runtime_use(row) for row in body["claims"]]
            for claim, root in zip(self.claims, roots):
                if (claim["install_root"] != str(root) or claim["component_id"] != "omni.comfyui"
                        or claim["configuration_sha256"] != self.configuration_sha256
                        or claim["runtime_identity_sha256"] != self.identity):
                    raise ValueError("Comfy runtime ownership differs from its verified release")
        else:
            self.claims = [{"claim_id": "use-" + uuid.uuid4().hex, "component_id": "omni.comfyui",
                "install_root": str(root), "configuration_sha256": self.configuration_sha256,
                "runtime_identity_sha256": self.identity} for root in roots]

    def acquire(self, *, cancel_check: Callable[[], bool] | None = None):
        def verify():
            if cancel_check is not None and cancel_check():
                from .component_transaction import ComponentDriverError
                raise ComponentDriverError("Comfy release verification was cancelled or timed out")
            selected = self.scopes.selected("omni.comfyui")
            if (None if selected is None else selected["scope_id"]) != self.scope_id:
                raise ValueError("Comfy release changed before worker startup; try again")
            if self.scope_id is not None:
                if cancel_check is None:
                    self.scopes._verify(self.scope_id)
                else:
                    self.scopes._verify(self.scope_id, cancel_check=cancel_check)
            # The first claim's selection fence is held. Save every owner before
            # the first hold is written so exact stop can still recover them.
            write_document(self.path, {"schema_version": 1, "configuration_sha256": self.configuration_sha256,
                "scope_id": self.scope_id, "claims": self.claims})
            return self.identity
        # The first hold prevents selection changes. Its payload verification is
        # reused for the remaining holds, whose own fences exclude mutation.
        for index, claim in enumerate(self.claims):
            claim_native_runtime_use(claim, verify if index == 0 else lambda: self.identity)

    def matches(self, source, python):
        return Path(source).resolve() == self.source_root.resolve() and Path(python).resolve() == self.python_executable.resolve()

    def release(self):
        # Called only after the existing exact process/resource stop succeeded.
        for claim in reversed(self.claims):
            release_native_runtime_use(claim)
        self.path.unlink(missing_ok=True)


def selected_comfy_source(scopes, fallback):
    selected = scopes.selected("omni.comfyui")
    return Path(fallback) if selected is None else selected["directory"] / "runtime/components/omni.comfyui/runtime/source"
