"""Aggregate limits reject an oversized candidate before any source compiles."""
import pytest

from agent_rocko import self_build_static_qualification as qualification


@pytest.mark.parametrize("limit", ["MAX_CHECK_FILES", "MAX_CHECK_BYTES"])
def test_combined_roots_are_rejected_before_compiling_candidate(tmp_path, monkeypatch, limit):
    for directory in ("src/agent_rocko", "packaging", "engines"):
        root = tmp_path / directory
        root.mkdir(parents=True)
        # Every root is within its own budget. Compiling before the aggregate
        # check would raise SyntaxError instead of the intended capacity error.
        (root / "module.py").write_text("(", encoding="utf-8")
    monkeypatch.setattr(qualification, limit, 2)
    with pytest.raises(ValueError, match="candidate Python exceeds the static-check limits"):
        qualification._check_python(tmp_path)


@pytest.mark.parametrize("path, refused", [
    ("src/agent_rocko/__init__.py", True),
    ("src/agent_rocko/self_build_tests/test_forged.py", True),
    ("src/agent_rocko/self_build_regression_checks.py", False),
    ("packaging/helper.py", False),
])
@pytest.mark.parametrize("marker", ["ROCKO_BEHAVIOR_RESULT", "ROCKO_BEHAVIOR_ALONE", "ROCKO_BASELINE_RESULT"])
def test_only_the_checkers_may_name_a_result_marker(tmp_path, path, refused, marker):
    # Source168 (auditor 005908): candidate code in the checker's process could print a passing record.
    for directory in ("src/agent_rocko", "packaging", "engines"):
        (tmp_path / directory).mkdir(parents=True, exist_ok=True)
        (tmp_path / directory / "plain.py").write_text("VALUE = 1\n", encoding="utf-8")
    target = tmp_path / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"print({marker!r} + '=' + '{{}}')\n", encoding="utf-8")
    if refused:
        with pytest.raises(ValueError, match="names a qualification result marker: " + path):
            qualification._check_python(tmp_path)
    else:
        assert qualification._check_python(tmp_path)["check"] == "python"
