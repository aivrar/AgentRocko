"""Directory and module guide derived from one implementation graph transaction."""
import json
import posixpath
import re
from collections import defaultdict

from .history_pages import encoded_size


_AREA_DESCRIPTIONS: dict[tuple[str, str], str] = {
    ("config", "own"): "Application configuration.",
    ("config/product", "own"): "Product configuration and service definitions.",
    ("config/product/harness-library", "own"): "Harness library definitions.",
    ("contracts", "own"): "Application contracts.",
    ("contracts/foundation", "own"): "Foundation contracts.",
    ("contracts/product", "own"): "Product contracts.",
    ("contracts/spine", "own"): "Contract spine specifications.",
    ("engines", "own"): "Engine integrations.",
    ("engines/comfy", "own"): "Agent Rocko's Comfy integration.",
    ("engines/omni", "own"): "Omni engine integration.",
    ("engines/tts_server", "own"): "Text-to-speech server integration.",
    ("native", "own"): "Native platform components.",
    ("native/windows_guardian", "own"): "Windows guardian implementation.",
    ("native/windows_host", "own"): "Windows host implementation.",
    ("packaging", "own"): "Application packaging and distribution files.",
    ("packaging/linbox", "own"): "Linbox package and instance configuration.",
    ("packaging/linux", "own"): "Linux packaging files.",
    ("packaging/windows", "own"): "Windows packaging files.",
    ("src", "own"): "Application source code.",
    ("src/agent_rocko/contract_spine", "own"): "Contract spine implementation.",
    ("src/agent_rocko/creator_data", "own"): "Creator data resources.",
    ("src/agent_rocko/python_set", "own"): "Locked Python package set.",
    ("src/agent_rocko/ui", "own"): "Application user interface.",
    ("src/agent_rocko/self_build_tests", "own"): "Self-build regression tests.",
    ("docs", "own"): "Project documentation.",
    ("tests", "own"): "Application test suites.",
    ("tests/foundation", "own"): "Foundation tests.",
    ("tests/ui", "own"): "User interface tests.",
    ("tests/packaging", "own"): "Packaging tests.",
    ("engines", "vendor"): "Third-party engine sources.",
    ("engines/comfy", "vendor"): "Third-party sources for the Comfy integration.",
    ("engines/comfy/upstream", "vendor"): "Upstream Comfy engine code.",
    ("src", "vendor"): "Third-party code bundled with the application.",
    ("src/agent_rocko", "vendor"): "Third-party code bundled in the Agent Rocko package.",
    ("src/agent_rocko/vendor", "vendor"): "Vendored application dependencies.",
    ("config", "donor"): "Donor material bundled with configuration.",
    ("config/product", "donor"): "Donor sources for product configuration.",
    ("config/product/donor-source", "donor"): "Product donor source material.",
    ("config/product/harness-library", "donor"): "Donor sources for the harness library.",
}


def source_kind(path):
    if path.startswith(("engines/comfy/upstream/", "src/agent_rocko/vendor/")):
        return "vendor"
    if path.startswith(("config/product/donor-source/", "config/product/harness-library/tq-source/",
                        "config/product/harness-library/tq-tool-source/",
                        "config/product/harness-library/tq-required-tool-source/")):
        return "donor"
    return "own"


def rebuild_map(db):
    files = list(db.execute("SELECT path,role,language,summary,size_bytes FROM implementation_files ORDER BY path"))
    aliases = {}
    for path, _, language, _, _ in files:
        aliases[path] = path
        stem = posixpath.splitext(path)[0]
        if language == "python":
            module = stem.replace("/", ".").removesuffix(".__init__")
            aliases[module] = aliases[module.removeprefix("src.")] = path
        elif language in ("javascript", "typescript"):
            aliases[stem] = path
    tests = defaultdict(set)
    for path, target in db.execute(
        "SELECT DISTINCT r.path,r.target_name FROM implementation_relations r "
        "JOIN implementation_files f ON f.path=r.path WHERE f.role='test' AND r.kind IN ('imports','references')"
    ):
        target_path = aliases.get(target) or aliases.get(target.rpartition(".")[0])
        if target_path and target_path != path:
            tests[target_path].add(path)
    definitions = defaultdict(list)
    for path, name in db.execute(
        "SELECT path,qualified_name FROM implementation_symbols WHERE instr(qualified_name,'.')=0 ORDER BY path,line"
    ):
        if len(definitions[path]) < 5:
            definitions[path].append(name[:96])
    rows = []
    directories = {}
    package_docs = {}
    for path, role, language, summary, size in files:
        kind = source_kind(path)
        purpose = re.split(r"(?<=[.!?])\s", summary, maxsplit=1)[0][:250]
        if path.endswith("/__init__.py") and purpose:
            package_docs[path.rpartition("/")[0], kind] = purpose
        if not purpose and definitions[path]:
            purpose = "Defines " + ", ".join(definitions[path])
        row = dict(path=path, kind=kind, role=role, size_bytes=size, purpose=purpose or None,
                   related_tests=sorted(tests[path])[:8], test_count=len(tests[path]))
        rows.append((path, kind, 0, json.dumps(row, ensure_ascii=False)))
        directory = path.rpartition("/")[0]
        # A root-level file is its own overview area.
        if not directory:
            directories[path, kind] = dict(size_bytes=size, files=1, examples=[path], tests=set(tests[path]))
        while directory:
            area = directories.setdefault((directory, kind), dict(size_bytes=0, files=0, examples=[], tests=set()))
            area["size_bytes"] += size
            area["files"] += 1
            area["tests"].update(tests[path])
            if len(area["examples"]) < 3:
                area["examples"].append(path)
            directory = directory.rpartition("/")[0]
    for (path, kind), area in directories.items():
        linked = sorted(area.pop("tests"))
        purpose = (
            package_docs.get((path, kind))
            or _AREA_DESCRIPTIONS.get((path, kind))
            or "Contains " + ", ".join(posixpath.basename(p) for p in area["examples"])
        )
        row = dict(path=path, kind=kind, purpose=purpose, **area, related_tests=linked[:3], test_count=len(linked))
        rows.append((path, kind, 1, json.dumps(row, ensure_ascii=False)))
    db.execute("DELETE FROM implementation_map")
    db.executemany("INSERT INTO implementation_map(path,kind,directory,entry) VALUES (?,?,?,?)", rows)


def map_bindings(db, row, directory):
    path = row["path"]
    if directory:
        where = "(f.path=? OR (f.path>=? AND f.path<?)) AND source_kind(f.path)=?"
        args = (path, path + "/", path + "/\uffff", row["kind"])
    else:
        where, args = "f.path=?", (path,)
    records = db.execute(
        "SELECT DISTINCT c.capability_id,c.record_json FROM implementation_capability_files f "
        "JOIN implementation_capabilities c USING(capability_id) JOIN implementation_files i ON i.path=f.path "
        "WHERE " + where + " ORDER BY c.capability_id", args)
    services, tools, tests = [], set(), set(row["related_tests"])
    declared_tests = set()
    for service, raw in records:
        record = json.loads(raw)
        services.append(service)
        tools.update(record["tool_ids"])
        declared_tests.update(record["test_ids"])
    row.update(capability_ids=services[:8], capability_count=len(services), tool_ids=sorted(tools)[:8],
               tool_count=len(tools), declared_test_count=len(declared_tests), related_tests=sorted(tests | declared_tests)[:8])


def fit_map_entry(entry, budget):
    # Examples and evidence IDs are previews. Preserve exact paths for every row and all counts.
    for key in ("related_tests", "tool_ids", "capability_ids", "examples"):
        while entry.get(key) and encoded_size(entry) > budget:
            entry[key].pop()
