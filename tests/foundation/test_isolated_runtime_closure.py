import pytest

from agent_rocko.isolated_python_runtime_worker import validate_assembled_environment


def test_interpreter_seed_packages_must_be_declared_exactly(tmp_path):
    observed = dict(python="3.12.14", prefix=str(tmp_path / "python"),
                    base_prefix=str(tmp_path / "python"),
                    packages={"sglang": "0.5.21", "pip": "26.2.1"})
    lock = {"python": {"version": "3.12.14"},
            "isolated_runtime": {"packages": {"sglang": "0.5.21"}}}
    with pytest.raises(RuntimeError, match=r'package closure.*pip.*26.2.1'):
        validate_assembled_environment(observed, lock, tmp_path)
    lock["isolated_runtime"]["packages"]["pip"] = "26.2.1"
    validate_assembled_environment(observed, lock, tmp_path)
    observed["packages"]["pip"] = "26.2.2"
    with pytest.raises(RuntimeError, match="package closure"):
        validate_assembled_environment(observed, lock, tmp_path)


@pytest.mark.parametrize("field,value", [("python", "3.13.0"),
                                        ("prefix", "other"), ("base_prefix", "other")])
def test_matching_packages_never_hide_wrong_interpreter_or_prefix(tmp_path, field, value):
    observed = dict(python="3.12.14", prefix=str(tmp_path / "python"),
                    base_prefix=str(tmp_path / "python"), packages={"sglang": "0.5.21"})
    lock = {"python": {"version": "3.12.14"},
            "isolated_runtime": {"packages": dict(observed["packages"])}}
    observed[field] = value
    with pytest.raises(RuntimeError, match="Python"):
        validate_assembled_environment(observed, lock, tmp_path)
