"""Every provider gets room for workers by default, and a saved limit still caps it."""
import importlib.util
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch


from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_configuration import DEFAULT_PROVIDER_SLOTS, SERVER_MODEL_PROVIDERS
from agent_rocko.product_resource_policy import ProductHostCapacity, build_default_product_resource_configuration

CLAUDE = "anthropic.claude-sdk"
PHASES = {"chat": CLAUDE, "worker": CLAUDE, "reviewer": "xai.grok-cli"}


def _generated():
    return build_default_product_resource_configuration(ProductHostCapacity(8000, 16 * 1024**3, 128))


def _slots(configuration):
    return configuration.budget.total.provider_slots_by_provider


def test_the_startup_path_raises_every_provider_it_knows():
    generated = _generated().with_server_provider_routes({"cohere": 1, "openrouter": 2})
    slots = _slots(generated.with_server_provider_routes())
    assert all(slots[provider] == DEFAULT_PROVIDER_SLOTS for provider in (*SERVER_MODEL_PROVIDERS, "cohere", "openrouter"))


def test_a_higher_limit_stays_and_a_saved_lower_limit_wins():
    generated = _generated().with_server_provider_routes({"openrouter": 12})
    assert _slots(generated.with_server_provider_routes())["openrouter"] == 12
    slots = _slots(generated.with_server_provider_routes({CLAUDE: 3, "openrouter": 2}))
    assert slots[CLAUDE] == 3 and slots["openrouter"] == 2 and slots["xai.grok-cli"] == DEFAULT_PROVIDER_SLOTS


def test_the_phase_path_raises_its_providers_and_a_saved_limit_may_only_undercut_the_default():
    import pytest

    slots = _slots(_generated().with_phase_provider_routes(PHASES))
    assert all(slots[provider] == DEFAULT_PROVIDER_SLOTS for provider in (*SERVER_MODEL_PROVIDERS, *PHASES.values()))
    assert _slots(_generated().with_phase_provider_routes(PHASES, pool_provider_slots={CLAUDE: 2}))[CLAUDE] == 2
    with pytest.raises(ValueError, match="undercut"):
        _generated().with_phase_provider_routes(PHASES, pool_provider_slots={CLAUDE: 1})


def test_a_chosen_background_count_stays_exact_either_side_of_the_default():
    assert _slots(_generated().with_phase_provider_routes(PHASES, background_slots=12))[CLAUDE] == 13
    slots = _slots(_generated().with_phase_provider_routes(PHASES, background_slots=2))
    assert slots[CLAUDE] == 3 and slots["xai.grok-cli"] == DEFAULT_PROVIDER_SLOTS


def test_stale_phase_providers_are_still_dropped_on_a_rebind():
    moved = _generated().with_phase_provider_routes({**PHASES, "worker": "dropped"}).with_phase_provider_routes(PHASES)
    assert "dropped" not in _slots(moved)


def test_only_provider_ceilings_change():
    before, after = _generated(), _generated().with_server_provider_routes()
    assert (replace(after.budget.total, provider_slots_by_provider={})
            == replace(before.budget.total, provider_slots_by_provider={}))
    assert after.budget.interactive_reserve == before.budget.interactive_reserve
    assert after.budget.recovery_reserve == before.budget.recovery_reserve
    assert after.phase_resources == before.phase_resources
    assert after.activity_resources == before.activity_resources


def test_startup_writes_the_default_a_saved_limit_and_a_budget_the_broker_opens(tmp_path, monkeypatch):
    from tests.packaging.test_configure_resources import _module

    module = _module()
    monkeypatch.setattr(module, "observe_product_host_capacity", lambda: ProductHostCapacity(8000, 16 * 1024**3, 128))
    path, database = tmp_path / "resources/config.json", tmp_path / "resources/global.sqlite3"
    _, first = module.configure(path)
    assert _slots(first)[CLAUDE] == DEFAULT_PROVIDER_SLOTS
    broker = GlobalResourceBroker(database, first.budget, broker_id=first.broker_id)
    _, capped = module.configure(path, database=database, pool_provider_slots={CLAUDE: 2})
    assert _slots(capped)[CLAUDE] == 2
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["budget"]["total"]["provider_slots_by_provider"][CLAUDE] == 2
    _, raised = module.configure(path, database=database)
    assert _slots(raised)[CLAUDE] == DEFAULT_PROVIDER_SLOTS
    assert broker.budget.total.provider_slots_by_provider[CLAUDE] == DEFAULT_PROVIDER_SLOTS


def test_shared_provider_counts_chat_and_review_in_addition_to_workers():
    import pytest

    provider = "google.antigravity-cli"
    phases = dict.fromkeys(PHASES, provider)
    config = _generated()
    with pytest.raises(ValueError, match="undercut"):
        config.with_phase_provider_routes(phases, background_slots=12, pool_provider_slots={provider: 12})
    assert _slots(config.with_phase_provider_routes(
        phases, background_slots=12, pool_provider_slots={provider: 14}))[provider] == 14


class LegacyProviderStartupTest(TestCase):
    def test_saved_limits_survive_repeated_startup(self):
        from agent_rocko.harness_settings import (
            DOCUMENT_ID, DOCUMENT_SCHEMA, HarnessSettingsStore, defaults,
            resource_inputs, startup_environment,
        )

        script = Path(__file__).resolve().parents[2] / "packaging/linux/configure_resources.py"
        spec = importlib.util.spec_from_file_location("configure_resources", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        provider = "google.antigravity-cli"
        role = {"transport": "antigravity_cli", "model": "configured-default",
                "reasoning_effort": "medium", "context_tokens": 8192, "capacity": 2}
        settings = {**defaults(), "cli": {"worker": role, "reviewer": role},
                    "background_slots": 12, "provider_limits": {provider: 12, "other": 2}}
        host = ProductHostCapacity(8000, 16 * 1024**3, 128)
        with TemporaryDirectory() as directory, patch.object(
            module, "observe_product_host_capacity", return_value=host
        ):
            root = Path(directory)
            store = HarnessSettingsStore(root)
            with self.assertRaisesRegex(ValueError, "need 14"):
                store.save(settings, expected_revision=0, command_id="save", actor_id="operator")
            store.store.create(DOCUMENT_ID, settings, document_schema=DOCUMENT_SCHEMA,
                               document_schema_version=1, command_id="legacy")
            before = store.snapshot()
            output = root / "resources/config.json"
            for expected in ("created", "reused"):
                snapshot = HarnessSettingsStore(root).snapshot()
                inputs = resource_inputs(startup_environment(snapshot, {}))
                status, configuration = module.configure(output, **inputs)
                self.assertEqual(status, expected)
                self.assertEqual(_slots(configuration)[provider], 12)
                self.assertEqual(_slots(configuration)["other"], 2)
            self.assertEqual(store.snapshot(), before)
