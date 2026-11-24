"""Offline TTL propagation and exact-owned lifecycle checks; no model requests."""
from contextlib import asynccontextmanager
import copy
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.lm_studio import LMStudioManagement, load_options
from agent_rocko.lm_studio_application_service import handle_lm_studio
from agent_rocko.lm_studio_lifecycle import LMStudioLifecycle
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


class Namespace:
    def __init__(self):
        self.models = []
        self.loads = []

    async def list_loaded(self):
        return list(self.models)

    async def load_new_instance(self, key, identifier, **options):
        self.loads.append(options)
        async def info():
            return SimpleNamespace(to_dict=lambda: {"modelKey": key, "identifier": identifier})
        async def config():
            return SimpleNamespace(to_dict=lambda: options["config"])
        async def context():
            return options["config"]["contextLength"]
        model = SimpleNamespace(identifier=identifier, get_info=info, get_load_config=config, get_context_length=context)
        self.models.append(model)
        return model

    async def unload(self, identifier):
        self.models = [model for model in self.models if model.identifier != identifier]


def management():
    namespace = Namespace()
    @asynccontextmanager
    async def factory(_host):
        yield SimpleNamespace(llm=namespace)
    return LMStudioManagement("http://127.0.0.1:1234", client_factory=factory), namespace


class SDK:
    endpoint = "http://127.0.0.1:1234"
    api_endpoint = endpoint

    def __init__(self):
        self.models = {"user-model": {"instanceReference": "external"}}
        self.loads = []
        self.unloads = []

    def load(self, key, instance_id, *, config, on_progress, **options):
        self.loads.append(options["ttl_seconds"])
        on_progress(1)
        self.models[instance_id] = {"modelKey": key, "instanceReference": "ref-" + instance_id,
            "identifier": instance_id, "load_config": config, "context_length": config["contextLength"]}
        return copy.deepcopy(self.models[instance_id])

    def inspect(self, instance_id, model_type="llm", **_kwargs):
        if instance_id not in self.models:
            raise LookupError("absent")
        return copy.deepcopy(self.models[instance_id])

    def unload(self, instance_id, model_type="llm", *, expected_reference=None):
        if expected_reference != self.models[instance_id]["instanceReference"]:
            raise RuntimeError("wrong instance")
        self.unloads.append(instance_id)
        del self.models[instance_id]


class LMStudioIdleExpiryTests(unittest.TestCase):
    def test_zero_is_explicit_sdk_none_and_positive_seconds_are_exact(self):
        self.assertEqual(load_options()["ttl_seconds"]["minimum"], 0)
        for seconds, expected in [(0, None), (1, 1), (604800, 604800)]:
            with self.subTest(seconds=seconds):
                service, namespace = management()
                service.load("small-model", "ar-test", config={"contextLength": 4096}, ttl_seconds=seconds)
                self.assertIs(namespace.loads[0]["ttl"], None) if expected is None else self.assertEqual(namespace.loads[0]["ttl"], expected)
                self.assertEqual(service.unload("ar-test")["state"], "unloaded")
                self.assertEqual(namespace.models, [])

    def test_invalid_ttl_is_rejected_before_sdk_dispatch(self):
        service, namespace = management()
        for seconds in [-1, True, 1.5, 604801, None]:
            with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                service.load("small-model", "ar-test", config={"contextLength": 4096}, ttl_seconds=seconds)
        self.assertEqual(namespace.loads, [])

    def test_manual_and_tool_service_preserve_zero_and_require_confirmation(self):
        seen = []
        manager = SimpleNamespace(load=lambda **request: seen.append(request) or {"state": "ready"})
        context = SimpleNamespace(cancelled=lambda: False, deadline_expired=lambda: False)
        for seconds in [0, 604800]:
            payload = {"action": "lmstudio.load", "command_key": "command-ttl", "model_key": "small-model",
                "config": {"contextLength": 8192}, "resources": {}, "ttl_seconds": seconds, "confirmed": True}
            handle_lm_studio(manager, context, payload)
            self.assertEqual(seen[-1]["ttl_seconds"], seconds)
        with self.assertRaises(ApplicationServiceError):
            handle_lm_studio(manager, context, payload | {"confirmed": False})
        self.assertEqual(len(seen), 2)

    def test_zero_remains_immutable_through_restart_and_shutdown_releases_only_owned_model(self):
        def vector(ram):
            return ResourceVector(0, ram, 0, 0, 0, {})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            broker = GlobalResourceBroker(root / "global.sqlite3", ResourceBudget(vector(16 * 1024**3), vector(0), vector(0)), broker_id="ttl-test")
            sdk = SDK()
            manager = LMStudioLifecycle(root, sdk, broker, "first-owner")
            restarted = None
            request = dict(command_key="command-ttl", model_key="small-model", config={"contextLength": 8192, "gpu": {"ratio": "off"}},
                resources=vector(2 * 1024**3), ttl_seconds=0)
            try:
                result = manager.load(**request)
                self.assertEqual(result["request"]["ttl_seconds"], 0)
                self.assertEqual(manager.load(**request), result)
                with self.assertRaisesRegex(ValueError, "immutable"):
                    manager.load(**(request | {"ttl_seconds": 600}))
                for invalid in [-1, True, 604801]:
                    with self.subTest(ttl=invalid), self.assertRaises(ValueError):
                        manager.load(**(request | {"command_key": "invalid", "ttl_seconds": invalid}))
                self.assertEqual(sdk.loads, [0])
                record = manager._get(result["instance_id"])
                record["receipt"] = None  # Crash after admission but before the receipt save.
                manager._save(record)
                os.close(manager._owner_fd)
                manager._owner_fd = None
                restarted = LMStudioLifecycle(root, sdk, broker, "next-owner")
                restarted.reconcile()
                self.assertEqual(restarted.status()[0]["state"], "ready")
                self.assertEqual(restarted.status()[0]["request"]["ttl_seconds"], 0)
                self.assertEqual(sdk.loads, [0], "restart must not reload a non-expiring instance")
                self.assertEqual(len(broker.active_leases()), 1)
                restarted.stop()
                self.assertEqual(sdk.unloads, [result["instance_id"]])
                self.assertEqual(sdk.models, {"user-model": {"instanceReference": "external"}})
                self.assertFalse(broker.active_leases())
            finally:
                if restarted is not None:
                    restarted.stop()
                elif manager._owner_fd is not None:
                    manager.stop()


if __name__ == "__main__":
    unittest.main()
