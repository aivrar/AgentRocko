"""A revised install-time estimate does not change an installed native identity."""
from .test_native_generation_continuity import COMPONENT, setup, runtime, offer, adopt


def test_offered_native_install_estimate_can_change_without_replacing_installed_engine(tmp_path):
    current = setup(tmp_path)
    original = runtime(current)
    installed = current.state.observe()['components'][COMPONENT]

    def estimate(component):
        component['estimate']['install_seconds'] += 30

    _, _, state, manager = offer(current, tmp_path, catalog_change=estimate)
    _, result = adopt(current, manager)
    assert result['replayed'] is False
    assert state.observe()['components'][COMPONENT] == installed
    assert runtime(current, state) == original
