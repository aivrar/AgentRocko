"""Baby step 8 (W3): author the one hashed Python set lock from the qualified foundation pins.

uv resolves every chosen group's roots together (plus the core lock) under the foundation constraints, with hashes,
for this interpreter; each group is then resolved alone under that result to name its members. One version per
package across all groups; each group is a named list inside the one lock. AR-built wheels (the graph's wheel inputs)
are given by path and hash-checked first, so no index file of the same version can stand in for them; the lock
records them by file name and sha256. Standard library only; run where uv, the interpreter and the wheels are:

  python3.14 -I -S compile_python_set_lock.py --source-root SRC --uv UV --python PY --wheels DIR --work DIR \\
      --out LOCK.json [--groups id,id,...] [--index-url URL]

The output is deterministic (no times), so the lock's sha256 is its identity.

F16, RECORD exceptions (never a hand edit): after a proof build that the builder refused for RECORD mismatches,

  python3.14 -I -S compile_python_set_lock.py record-exceptions --lib ENV.building/lib --lock LOCK.json --wheels DIR

finds each file whose bytes are none of its RECORD lines', fetches the owning distribution's pinned wheel by its sha256
(an AR-built wheel from --wheels, any other from the lock's index), and writes an entry under that package's
"record_exceptions" only when the installed bytes equal the wheel's own bytes for that member. Anything else gets no
entry and is reported. The lock is rewritten in place, deterministically."""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import unquote

CORE = "core"
CORE_LOCK = "packaging/linux/requirements/qualified-core-cp314.lock"
OUT = "src/agent_rocko/python_set/python-set-cp314.lock.json"  # Package data: a source update carries it.
GRAPH = "config/product/shared-python-graph.json"


def canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def pins(text: str) -> dict[str, str]:
    """name -> version from an exact-pin file (comments and blank lines skipped)."""
    result = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            name, version = line.split("==", 1)
            result[canonical(name)] = version.strip()
    return result


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def parse_compiled(text: str) -> list[dict]:
    """uv pip compile output (--generate-hashes, --no-annotate, --no-header) -> package rows."""
    joined = re.sub(r"\\\n\s*", " ", text)
    rows = []
    for line in joined.splitlines():
        line = line.split(" #", 1)[0].strip()
        if not line or line.startswith(("#", "-")):
            continue
        hashes = re.findall(r"--hash=sha256:([0-9a-f]{64})", line)
        head = line.split(" --hash", 1)[0].strip()
        if " @ " in head or head.endswith(".whl"):
            location = head.split(" @ ", 1)[-1].strip()  # uv writes a wheel given by path as the bare path.
            wheel = location.rsplit("/", 1)[-1]
            name, version = wheel.split("-")[:2]
            if len(hashes) != 1:
                raise ValueError(f"{name}: an AR-built wheel must carry exactly one hash")
            rows.append({"name": canonical(name), "version": version, "wheel": wheel, "sha256": hashes[0]})
        else:
            name, version = head.split("==", 1)
            if not hashes:
                raise ValueError(f"{name}: no hashes in the compiled output")
            rows.append({"name": canonical(name), "version": version.strip(), "hashes": sorted(set(hashes))})
    return sorted(rows, key=lambda row: row["name"])


def heads_of(text: str) -> dict[str, str]:
    """name -> the requirement as uv wrote it (a wheel's path or URL, or name==version)."""
    heads = {}
    for line in re.sub(r"\\\n\s*", " ", text).splitlines():
        line = line.split(" #", 1)[0].strip()
        if line and not line.startswith(("#", "-")):
            head = line.split(" --hash", 1)[0].strip()
            heads[parse_compiled_loose(head)[0]["name"]] = head
    return heads


def names_of(text: str) -> list[str]:
    return sorted({row["name"] for row in parse_compiled_loose(text)})


def parse_compiled_loose(text: str) -> list[dict]:
    """uv pip compile output without hashes -> rows with names only."""
    rows = []
    for line in re.sub(r"\\\n\s*", " ", text).splitlines():
        line = line.split(" #", 1)[0].strip()
        if not line or line.startswith(("#", "-")):
            continue
        head = line.split(" --hash", 1)[0].strip()
        if head.endswith(".whl"):
            rows.append({"name": canonical(head.rsplit("/", 1)[-1].split("-")[0])})
        else:
            rows.append({"name": canonical(head.split(" @ ", 1)[0] if " @ " in head else head.split("==", 1)[0])})
    return rows


def roots_lines(roots: dict[str, str], wheels: dict[str, Path]) -> str:
    return "".join(f"{wheels[name]}\n" if name in wheels else f"{name}=={version}\n"
                   for name, version in sorted(roots.items()))


def _wheel_tags(filename: str) -> set[str]:
    python, abi, platform = filename.removesuffix(".whl").split("-")[-3:]
    return {f"{p}-{a}-{q}" for p in python.split(".") for a in abi.split(".") for q in platform.split(".")}


def index_fetcher(index_url: str, opener=urllib.request.urlopen):
    """row, installed wheel tags -> the bytes of the index file whose sha256 the row pins and whose tags were installed
    (PEP 691 JSON from the lock's index), or None when the index names none."""
    def fetch(row: dict, tags: set[str]) -> bytes | None:
        request = urllib.request.Request(f"{index_url.rstrip('/')}/{row['name']}/",
                                         headers={"Accept": "application/vnd.pypi.simple.v1+json"})
        with opener(request, timeout=60) as response:
            files = json.loads(response.read())["files"]
        for item in files:
            if item.get("hashes", {}).get("sha256") in row.get("hashes", ()) and _wheel_tags(item["filename"]) & tags:
                with opener(item["url"], timeout=600) as response:
                    return response.read()
        return None
    return fetch


def record_exceptions(lock: dict, lib: Path, wheels: Path, fetch) -> list[dict]:
    """F16: the installed files whose bytes are none of their RECORD lines' (the builder's own rule: every owner's
    line counts); for each, the owners' pinned wheels are compared member by member. Writes an entry into the lock's
    row only on equal bytes; returns one fact per mismatched file (entry written, or why not)."""
    claims: dict[str, list[tuple[str, str]]] = {}
    for record in sorted(lib.glob("*.dist-info/RECORD")):
        for parts in csv.reader(io.StringIO(record.read_text(encoding="utf-8"))):
            if len(parts) == 3 and parts[1].startswith("sha256="):
                claims.setdefault(parts[0], []).append((parts[1].removeprefix("sha256="), record.parent.name))
    rows = {canonical(row["name"]): row for row in lock["packages"]}
    wheels_read: dict[str, zipfile.ZipFile | str] = {}
    facts = []
    for relative, owners in sorted(claims.items()):
        try:
            installed = (lib / relative).read_bytes()
        except OSError:
            facts.append({"file": relative, "entry": False, "why": "the installed file is missing"})
            continue
        present = hashlib.sha256(installed)
        if base64.urlsafe_b64encode(present.digest()).rstrip(b"=").decode() in {value for value, _ in owners}:
            continue
        why = "no owner is a pinned package of the lock"
        for _, owner in owners:
            name, _, version = owner.removesuffix(".dist-info").rpartition("-")
            row = rows.get(canonical(name))
            if row is None or row.get("version") != version:
                continue
            if owner not in wheels_read:
                wheels_read[owner] = _pinned_wheel(row, lib / owner, wheels, fetch)
            wheel = wheels_read[owner]
            if isinstance(wheel, str):
                why = wheel
                continue
            if relative not in wheel.namelist():
                why = "the pinned wheel has no such member"
                continue
            if hashlib.sha256(wheel.read(relative)).hexdigest() != present.hexdigest():
                why = "the installed bytes differ from the pinned wheel's"
                continue
            entries = {**row.get("record_exceptions", {}), relative: present.hexdigest()}
            row["record_exceptions"] = dict(sorted(entries.items()))
            facts.append({"file": relative, "distribution": owner, "entry": True})
            break
        else:
            facts.append({"file": relative, "entry": False, "why": why})
    return facts


def _pinned_wheel(row: dict, dist_info: Path, wheels: Path, fetch) -> zipfile.ZipFile | str:
    """The row's pinned wheel, hash-checked, or why it could not be had."""
    if row.get("wheel"):
        try:
            data = (wheels / row["wheel"]).read_bytes()
        except OSError:
            return "the AR-built wheel is not in the wheels folder"
        if hashlib.sha256(data).hexdigest() != row.get("sha256"):
            return "the AR-built wheel is not the one the lock pins"
    else:
        try:
            tags = {line.split(":", 1)[1].strip() for line in (dist_info / "WHEEL").read_text().splitlines()
                    if line.startswith("Tag:")}
        except OSError:
            return "the installed distribution names no wheel tags"
        data = fetch(row, tags)
        if data is None:
            return "the index has no file the lock pins for the installed tags"
        if hashlib.sha256(data).hexdigest() not in row.get("hashes", ()):
            return "the fetched wheel is not one the lock pins"
    return zipfile.ZipFile(io.BytesIO(data))


def record_exceptions_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="compile_python_set_lock.py record-exceptions")
    for option in ("--lib", "--lock", "--wheels"):
        parser.add_argument(option, required=True)
    args = parser.parse_args(argv)
    out = Path(args.lock)
    lock = json.loads(out.read_bytes())
    facts = record_exceptions(lock, Path(args.lib), Path(args.wheels), index_fetcher(lock["index_url"]))
    data = json.dumps(lock, sort_keys=True, indent=1).encode() + b"\n"
    out.write_bytes(data)
    print(json.dumps({"lock_sha256": hashlib.sha256(data).hexdigest(), "facts": facts}, indent=1))
    return 0 if all(fact["entry"] for fact in facts) else 3


def main(argv: list[str]) -> int:
    if argv[:1] == ["record-exceptions"]:
        return record_exceptions_main(argv[1:])
    parser = argparse.ArgumentParser()
    for option in ("--source-root", "--uv", "--python", "--wheels", "--work"):
        parser.add_argument(option, required=True)
    # The set lock is package data (decision 2026-11-16): by default it is written where AR finds it.
    parser.add_argument("--out", default=None)
    parser.add_argument("--groups", default="")
    parser.add_argument("--index-url", default="https://pypi.org/simple")
    args = parser.parse_args(argv)
    source, work = Path(args.source_root), Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    graph_bytes = (source / GRAPH).read_bytes()
    graph = json.loads(graph_bytes)
    foundation_path = source / graph["assembly"]["constraints"]
    foundation_bytes, core_bytes = foundation_path.read_bytes(), (source / CORE_LOCK).read_bytes()
    foundation, core = pins(foundation_bytes.decode()), pins(core_bytes.decode())
    for name, version in core.items():
        if foundation.get(name, version) != version:
            raise SystemExit(f"core pin {name}=={version} differs from the foundation pin {foundation[name]}")
    chosen = [group for group in graph["groups"]
              if not args.groups or group["id"] in args.groups.split(",")]
    if args.groups and len(chosen) != len(args.groups.split(",")):
        raise SystemExit("unknown group in --groups")
    group_roots: dict[str, dict[str, str]] = {CORE: core}
    wheels: dict[str, Path] = {}
    own_wheels: dict[str, set[str]] = {CORE: set()}  # A group's wheel inputs are its members even when not roots.
    for group in chosen:
        group_roots[group["id"]] = pins((source / group["roots_lock"]).read_text())
        own_wheels[group["id"]] = {canonical(row["package"]) for row in group.get("wheel_inputs", [])}
        for row in group.get("wheel_inputs", []):
            path = Path(args.wheels) / Path(row["relative_path"]).name
            if path.is_symlink() or not path.is_file() or path.stat().st_size != row["bytes"] \
                    or file_sha256(path) != row["sha256"]:
                raise SystemExit(f"AR-built wheel {path.name} is missing or differs from the graph's wheel inputs")
            wheels[canonical(row["package"])] = path
    constraints = "".join(f"{name}=={version}\n" for name, version in sorted(foundation.items()) if name not in wheels)
    (work / "constraints.txt").write_text(constraints)
    everything = {name: version for roots in group_roots.values() for name, version in roots.items()}
    for name in wheels:
        everything.setdefault(name, "")
    (work / "roots.in").write_text(roots_lines(everything, wheels))
    common = [args.uv, "pip", "compile", "--no-config", "--no-header", "--no-annotate", "--python", args.python,
              "--index-url", args.index_url, "-c", str(work / "constraints.txt")]
    whole = subprocess.run([*common, "--generate-hashes", str(work / "roots.in")], capture_output=True, text=True)
    (work / "whole.txt").write_text(whole.stdout + whole.stderr)
    if whole.returncode != 0:
        print(whole.stderr[-4000:], file=sys.stderr)
        return 3
    packages = parse_compiled(whole.stdout)
    exact = "".join(f"{row['name']}=={row['version']}\n" for row in packages if "wheel" not in row)
    (work / "whole-pins.txt").write_text(exact)
    # C11: every group resolve gets the same AR-built wheel files the whole resolve used, as constraints by file URL,
    # so a group that reaches another group's wheel through a dependency resolves that wheel, not an index file.
    wheel_lines = [f"{name} @ {path.resolve().as_uri()}" for name, path in sorted(wheels.items())]
    (work / "wheel-constraints.txt").write_text("".join(line + "\n" for line in wheel_lines))
    members: dict[str, list[str]] = {}
    for group_id, roots in group_roots.items():
        group_wheels = {name: path for name, path in wheels.items() if name in roots or name in own_wheels[group_id]}
        source_file = work / f"group-{group_id}.in"
        source_file.write_text(roots_lines({**{name: "" for name in group_wheels}, **roots}, group_wheels))
        alone = subprocess.run([*common, "-c", str(work / "whole-pins.txt"), "-c", str(work / "wheel-constraints.txt"),
                                str(source_file)], capture_output=True, text=True)
        (work / f"group-{group_id}.txt").write_text(alone.stdout + alone.stderr)
        if alone.returncode != 0:
            print(alone.stderr[-4000:], file=sys.stderr)
            return 4
        members[group_id] = names_of(alone.stdout)
        from_index = sorted(name for name, head in heads_of(alone.stdout).items()
                            if name in wheels and not unquote(head).endswith(wheels[name].name))
        if from_index:
            raise SystemExit(f"{group_id} resolves AR-built wheels from somewhere else: {from_index}")
        outside = set(members[group_id]) - {row["name"] for row in packages}
        if outside:
            raise SystemExit(f"{group_id} resolves packages the whole set does not hold: {sorted(outside)}")
    version = subprocess.run([args.uv, "--version"], capture_output=True, text=True).stdout.strip()
    lock = {"schema": 1, "python": subprocess.run([args.python, "-I", "-S", "-c",
                                                   "import sys,sysconfig;print(sys.version.split()[0],"
                                                   "sysconfig.get_platform())"],
                                                  capture_output=True, text=True).stdout.strip(),
            "resolver": version, "index_url": args.index_url,
            "inputs": {"graph_sha256": hashlib.sha256(graph_bytes).hexdigest(),
                       "foundation_sha256": hashlib.sha256(foundation_bytes).hexdigest(),
                       "core_sha256": hashlib.sha256(core_bytes).hexdigest(),
                       "groups": sorted(group_roots)},
            "packages": packages, "groups": members}
    data = json.dumps(lock, sort_keys=True, indent=1).encode() + b"\n"
    out = Path(args.out) if args.out else source / OUT
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    print(json.dumps({"lock_sha256": hashlib.sha256(data).hexdigest(), "packages": len(packages),
                      "groups": {group: len(names) for group, names in members.items()}}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
