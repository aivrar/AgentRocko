"""Baby step 8 (W3): the set-lock authoring tool. Its parsing on uv's real output shapes (hashed pins across
continuation lines, an AR-built wheel written as a bare path), and a whole run with a stand-in uv that answers the
two kinds of compile: deterministic output, groups as named lists, refused inputs. The real uv run is proof 1."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("ar_set_lock", ROOT / "packaging/linux/compile_python_set_lock.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

WHOLE = """alpha==1.0 \\
    --hash=sha256:{a} \\
    --hash=sha256:{b}
/w/Gamma_Lib-3.0+ar.1-py3-none-any.whl \\
    --hash=sha256:{d}
beta-pkg==2.0 \\
    --hash=sha256:{c}
""".format(a="a" * 64, b="b" * 64, c="c" * 64, d="d" * 64)


def test_parsing_reads_pins_hashes_and_wheels_given_by_path():
    assert tool.parse_compiled(WHOLE) == [
        {"name": "alpha", "version": "1.0", "hashes": ["a" * 64, "b" * 64]},
        {"name": "beta-pkg", "version": "2.0", "hashes": ["c" * 64]},
        {"name": "gamma-lib", "version": "3.0+ar.1", "wheel": "Gamma_Lib-3.0+ar.1-py3-none-any.whl", "sha256": "d" * 64}]
    assert tool.names_of("alpha==1.0\n/w/Gamma_Lib-3.0+ar.1-py3-none-any.whl\nbeta_pkg==2.0\n") == [
        "alpha", "beta-pkg", "gamma-lib"]
    with pytest.raises(ValueError, match="no hashes"):
        tool.parse_compiled("alpha==1.0\n")
    assert tool.pins("# c\nPyYAML==6.0.3\n\nrpds_py==1.0  # x\n") == {"pyyaml": "6.0.3", "rpds-py": "1.0"}


UV = r'''#!{python}
import sys
args = sys.argv[1:]
if args == ["--version"]:
    print("uv 0.0.0-standin"); sys.exit(0)
roots = open(args[-1]).read()
if "--generate-hashes" in args:
    print(open({whole!r}).read(), end="")
else:
    names = [line.strip() for line in roots.splitlines() if line.strip()]
    print("alpha==1.0")
    for name in names:
        print(name)
'''


def _source(tmp_path: Path, wheel_bytes: bytes, *, core_alpha: str = "1.0") -> tuple[Path, Path]:
    source = tmp_path / "src"
    requirements = source / "packaging/linux/requirements"
    requirements.mkdir(parents=True)
    (requirements / "qualified-foundation-cp314.lock").write_text("alpha==1.0\nbeta-pkg==2.0\ngamma-lib==3.0+ar.1\n")
    (requirements / "qualified-core-cp314.lock").write_text(f"# core\nalpha=={core_alpha}\n")
    (requirements / "g1.lock").write_text("beta-pkg==2.0\n")
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    wheel = wheels / "Gamma_Lib-3.0+ar.1-py3-none-any.whl"
    wheel.write_bytes(wheel_bytes)
    graph = {"assembly": {"constraints": "packaging/linux/requirements/qualified-foundation-cp314.lock"},
             "groups": [{"id": "python.g1", "roots_lock": "packaging/linux/requirements/g1.lock",
                         "wheel_inputs": [{"package": "gamma-lib", "version": "3.0+ar.1",
                                           "relative_path": "config/product/python-wheels/" + wheel.name,
                                           "bytes": len(b"wheel"), "sha256": hashlib.sha256(b"wheel").hexdigest()}]},
                        {"id": "python.unused", "roots_lock": "packaging/linux/requirements/g1.lock"}]}
    (source / "config/product").mkdir(parents=True)
    (source / "config/product/shared-python-graph.json").write_text(json.dumps(graph))
    return source, wheels


def _run(tmp_path, source, wheels, out):
    whole = tmp_path / "whole-standin.txt"
    whole.write_text(WHOLE.replace("/w/", f"{wheels}/"))
    uv = tmp_path / "uv"
    uv.write_text(UV.format(python=sys.executable, whole=str(whole)))
    uv.chmod(uv.stat().st_mode | stat.S_IXUSR)
    return tool.main(["--source-root", str(source), "--uv", str(uv), "--python", sys.executable, "--wheels",
                      str(wheels), "--work", str(tmp_path / "work"), "--out", str(out), "--groups", "python.g1"])


def test_a_run_writes_one_deterministic_lock_with_groups_as_named_lists(tmp_path, capsys):
    source, wheels = _source(tmp_path, b"wheel")
    assert _run(tmp_path, source, wheels, tmp_path / "one.json") == 0
    assert _run(tmp_path, source, wheels, tmp_path / "two.json") == 0
    assert (tmp_path / "one.json").read_bytes() == (tmp_path / "two.json").read_bytes()
    lock = json.loads((tmp_path / "one.json").read_text())
    assert lock["schema"] == 1 and lock["resolver"] == "uv 0.0.0-standin"
    assert sorted(lock["groups"]) == ["core", "python.g1"] and lock["inputs"]["groups"] == ["core", "python.g1"]
    assert lock["groups"]["python.g1"] == ["alpha", "beta-pkg", "gamma-lib"]
    assert [row["name"] for row in lock["packages"]] == ["alpha", "beta-pkg", "gamma-lib"]
    roots = (tmp_path / "work/roots.in").read_text().splitlines()
    assert f"{wheels}/Gamma_Lib-3.0+ar.1-py3-none-any.whl" in roots and "gamma-lib==3.0+ar.1" not in roots
    assert "gamma-lib" not in (tmp_path / "work/constraints.txt").read_text()


def test_a_changed_wheel_or_a_core_pin_off_the_foundation_is_refused(tmp_path):
    source, wheels = _source(tmp_path, b"other")
    with pytest.raises(SystemExit, match="differs from the graph's wheel inputs"):
        _run(tmp_path, source, wheels, tmp_path / "x.json")
    source, wheels = _source(tmp_path / "b", b"wheel", core_alpha="1.1")
    with pytest.raises(SystemExit, match="differs from the foundation pin"):
        _run(tmp_path / "b", source, wheels, tmp_path / "y.json")


UV_C11 = r'''#!{python}
import os, sys
args = sys.argv[1:]
if args == ["--version"]:
    print("uv 0.0.0-standin"); sys.exit(0)
if "--generate-hashes" in args:
    print(open({whole!r}).read(), end="")
    sys.exit(0)
constraints = [open(args[i + 1]).read() for i, word in enumerate(args) if word == "-c"]
url_lines = [line for text in constraints for line in text.splitlines() if " @ file:" in line]
with open({calls!r}, "a") as calls:
    calls.write(str(len(url_lines)) + "\n")
for line in open(args[-1]).read().splitlines():
    if line.startswith("delta"):  # delta depends on gamma-lib, an AR-built wheel of another group
        print("delta==1.0")
        print("gamma-lib==3.0+ar.1" if os.environ.get("STANDIN_FROM_INDEX") else url_lines[0])
    elif line.strip():
        print(line.strip())
'''


@pytest.mark.parametrize("from_index", [False, True])
def test_c11_every_group_resolve_gets_the_wheels_and_a_wheel_from_the_index_is_refused(tmp_path, monkeypatch,
                                                                                       from_index):
    source, wheels = _source(tmp_path, b"wheel")
    requirements = source / "packaging/linux/requirements"
    (requirements / "qualified-foundation-cp314.lock").write_text(
        "alpha==1.0\nbeta-pkg==2.0\ngamma-lib==3.0+ar.1\ndelta==1.0\n")
    (requirements / "g2.lock").write_text("delta==1.0\n")
    graph_path = source / "config/product/shared-python-graph.json"
    graph = json.loads(graph_path.read_text())
    graph["groups"].append({"id": "python.g2", "roots_lock": "packaging/linux/requirements/g2.lock"})
    graph_path.write_text(json.dumps(graph))
    whole = tmp_path / "whole-standin.txt"
    whole.write_text(WHOLE.replace("/w/", f"{wheels}/") + f"delta==1.0 \\n    --hash=sha256:{'e' * 64}\n")
    calls = tmp_path / "calls.txt"
    uv = tmp_path / "uv"
    uv.write_text(UV_C11.format(python=sys.executable, whole=str(whole), calls=str(calls)))
    uv.chmod(uv.stat().st_mode | stat.S_IXUSR)
    if from_index:
        monkeypatch.setenv("STANDIN_FROM_INDEX", "1")
    argv = ["--source-root", str(source), "--uv", str(uv), "--python", sys.executable, "--wheels", str(wheels),
            "--work", str(tmp_path / "work"), "--out", str(tmp_path / "lock.json"), "--groups", "python.g1,python.g2"]
    if from_index:
        with pytest.raises(SystemExit, match=r"python.g2 resolves AR-built wheels from somewhere else: \['gamma-lib'\]"):
            tool.main(argv)
        return
    assert tool.main(argv) == 0
    assert calls.read_text().split() == ["1", "1", "1"]  # core, g1, g2: each got the wheel file as a constraint
    assert (tmp_path / "work/wheel-constraints.txt").read_text() == (
        f"gamma-lib @ {(wheels / 'Gamma_Lib-3.0+ar.1-py3-none-any.whl').resolve().as_uri()}\n")
    assert json.loads((tmp_path / "lock.json").read_text())["groups"]["python.g2"] == ["delta", "gamma-lib"]
    out = argv.index("--out")
    del argv[out:out + 2]  # Without --out it writes where AR finds it: package data beside agent_rocko.
    assert tool.main(argv) == 0
    assert (source / "src/agent_rocko/python_set/python-set-cp314.lock.json").read_bytes() == (
        tmp_path / "lock.json").read_bytes()
