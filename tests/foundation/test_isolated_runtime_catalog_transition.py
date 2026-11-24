"""Independent inference options preserve installed shared creative ownership."""
import copy
import json

from agent_rocko.optional_components import OptionalComponentStateAuthority, load_optional_component_catalog
from .test_component_catalog_transition import approval, authority, review


def test_additive_options_preserve_installed_legacy_runtime_and_creative_consumers(tmp_path):
    current_catalog = load_optional_component_catalog()
    old = copy.deepcopy(current_catalog)
    additions = {"inference.sglang", "inference.vllm-isolated"}
    old["components"] = [row for row in old["components"] if row["id"] not in additions]
    prior = OptionalComponentStateAuthority(tmp_path / "state", catalog=old)
    for name in ("inference.vllm", "tts.voxtral", "creative.libraries"):
        entry = next(row for row in old["components"] if row["id"] == name)
        prior.record_component_state(name, status="installed", expected_revision=prior.load()["revision"],
            installed_version=entry["target"]["version"], installed_ref=entry["target"]["ref"],
            shared_dependency_groups=entry["shared_dependency_groups"], operation_id="prior-" + name)
    before = prior.load()
    current = OptionalComponentStateAuthority(prior.state_root, catalog=current_catalog)
    manager = authority(current, tmp_path / "requests")
    reviewed = review(manager, old)
    assert set(reviewed["transition"]["changes"]["components"]["added"]) == additions
    assert reviewed["transition"]["changes"]["components"]["changed_uninstalled"] == []
    manager.apply_catalog_transition(old, reviewed, approval(reviewed), observed_at_ns=12)
    after = json.loads(current.path.read_bytes())
    assert after["components"] == before["components"]
    assert after["shared_dependency_groups"] == before["shared_dependency_groups"]
    assert not additions.intersection(after["components"])
    restarted = authority(OptionalComponentStateAuthority(prior.state_root, catalog=current_catalog), manager.journal_root)
    assert restarted.apply_catalog_transition(old, reviewed, approval(reviewed), observed_at_ns=13)["replayed"]
    assert json.loads(current.path.read_bytes()) == after
