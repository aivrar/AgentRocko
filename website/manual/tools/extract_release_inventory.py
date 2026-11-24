"""Read-only inventory of the Agent Rocko Tester release for the manual writer.

Writes JSON under ../inventory/. Does not import the app, start services,
or read credentials, model disks, caches, or Linux images.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

TESTER = Path(r"E:\AgentRocko\shadow_auditor\AgentRocko-Tester")
MAIN = Path(r"E:\AgentRocko")
OUT = Path(__file__).resolve().parents[1] / "inventory"


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def rel(path: Path, root: Path = TESTER) -> str:
    return path.relative_to(root).as_posix()


def write(name: str, payload) -> None:
    target = OUT / name
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{name}: {target.stat().st_size} bytes")


def _qualification(row: dict):
    target = row.get("target") if isinstance(row.get("target"), dict) else {}
    return row.get("qualification_status") or target.get("qualification_status")


def _catalog_rows(rows: list) -> list[dict]:
    cleaned = []
    for row in rows:
        cleaned.append({
            "id": row.get("id"),
            "display_name": row.get("display_name") or row.get("name"),
            "kind": row.get("kind"),
            "qualification": _qualification(row),
            "default_installed": row.get("default_installed"),
            "install_method": row.get("install_method") or row.get("install_scope"),
            "expensive": row.get("expensive"),
            "summary": row.get("summary") or row.get("description"),
            "depends_on": row.get("depends_on") or row.get("dependencies") or row.get("requires"),
        })
    return cleaned


def optional_components() -> dict:
    data = load(TESTER / "config/product/optional-components.json")
    components = _catalog_rows(data.get("components", []))
    groups = _catalog_rows(data.get("shared_dependency_groups", []))
    return {
        "component_count": len(components),
        "components_by_kind": dict(Counter(row.get("kind") or "unknown" for row in components)),
        "components_by_qualification": dict(Counter(row.get("qualification") or "unspecified" for row in components)),
        "components": components,
        "shared_dependency_group_count": len(groups),
        "shared_dependency_groups": groups,
    }


def capabilities() -> list[dict]:
    data = load(TESTER / "config/product/application-services.json")
    rows = []
    for item in data.get("capabilities", []):
        routes = [
            {"method": route.get("method"), "path": route.get("path")}
            for route in item.get("routes", [])
        ]
        rows.append({
            "capability_id": item.get("capability_id"),
            "summary": item.get("summary"),
            "routes": routes,
            "required_scopes": item.get("required_scopes"),
            "execution_boundaries": item.get("execution_boundaries"),
            "operation_modes": item.get("operation_modes"),
            "remote_policy": item.get("remote_policy"),
            "supports_cancellation": item.get("supports_cancellation"),
            "supports_dry_run": item.get("supports_dry_run"),
        })
    return rows


def omni_engines() -> list[dict]:
    data = load(TESTER / "config/product/omni-engines.json")
    engines = data.get("engines") or data.get("families") or []
    if isinstance(data, dict) and not engines:
        for value in data.values():
            if isinstance(value, list) and value and isinstance(value[0], dict):
                engines = value
                break
    rows = []
    for row in engines:
        if not isinstance(row, dict):
            continue
        rows.append({
            "id": row.get("id") or row.get("engine_id"),
            "display_name": row.get("display_name") or row.get("name"),
            "component": row.get("component") or row.get("component_id"),
            "confidence": row.get("confidence"),
            "transfer_state": row.get("transfer_state") or row.get("transfer"),
            "modalities": row.get("modalities"),
            "placement": row.get("placement") or row.get("placement_family"),
            "summary": row.get("summary") or row.get("description"),
        })
    return rows


def named_records(path: Path, keys: tuple[str, ...]) -> list[dict]:
    if not path.exists():
        return []
    data = load(path)
    rows = None
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        for key in ("entries", "locks", "engines", "presets", "teams", "items", "records"):
            if isinstance(data.get(key), list):
                rows = data[key]
                break
        if rows is None:
            for value in data.values():
                if isinstance(value, list) and value and isinstance(value[0], dict):
                    rows = value
                    break
    if not rows:
        return [{"_top_keys": list(data)[:40]}] if isinstance(data, dict) else []
    cleaned = []
    for row in rows:
        if not isinstance(row, dict):
            cleaned.append({"value": row})
            continue
        cleaned.append({key: row.get(key) for key in keys if key in row} or {
            "id": row.get("id") or row.get("name") or row.get("engine") or row.get("preset_id"),
            "keys": sorted(row)[:24],
        })
    return cleaned


def file_index(root: Path, suffix: str | None = None, limit: int = 400) -> list[str]:
    if not root.exists():
        return []
    paths = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if suffix and path.suffix != suffix:
            continue
        if any(part in {"__pycache__", "EBWebView", ".git"} for part in path.parts):
            continue
        paths.append(rel(path) if path.is_relative_to(TESTER) else str(path))
    paths.sort()
    return paths[:limit]


def ui_files() -> list[dict]:
    ui = TESTER / "src/agent_rocko/ui"
    rows = []
    for path in sorted(ui.iterdir()):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        exports = []
        for line in text.splitlines():
            if line.startswith("export function ") or line.startswith("export class ") or line.startswith("export const "):
                exports.append(line.split("(", 1)[0].replace("export ", "").strip())
        rows.append({
            "file": rel(path),
            "bytes": path.stat().st_size,
            "lines": text.count("\n") + 1,
            "exports": exports[:40],
        })
    return rows


def python_packages() -> dict:
    src = TESTER / "src"
    counts = {}
    for child in sorted(src.iterdir()):
        if child.is_dir():
            counts[child.name] = sum(1 for path in child.rglob("*.py") if path.is_file())
    return counts


def top_dirs(root: Path) -> list[str]:
    if not root.exists():
        return []
    return sorted(path.name for path in root.iterdir())


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    components = optional_components()
    caps = capabilities()
    engines = omni_engines()
    packs = sorted(path.name for path in (TESTER / "config/product/component-packs").glob("*.json"))
    locks = sorted(path.name for path in (TESTER / "config/product/component-locks").glob("*.json"))
    wheels = sorted(path.name for path in (TESTER / "config/product/python-wheels").glob("*.whl"))
    schemas = sorted(path.name for path in (TESTER / "contracts/product").glob("*.json"))
    spine = sorted(path.name for path in (TESTER / "contracts/spine").glob("*.json"))
    harness = file_index(TESTER / "config/product/harness-library")
    donor = file_index(TESTER / "config/product/donor-source", suffix=".md", limit=80)
    write("optional-components.json", components)
    write("capabilities.json", {
        "count": len(caps),
        "route_count": sum(len(row["routes"]) for row in caps),
        "capabilities": caps,
    })
    write("omni-engines.json", {"count": len(engines), "engines": engines})
    write("tts-engine-locks.json", {
        "source": "config/product/tts-engine-lock-status.json",
        "records": named_records(
            TESTER / "config/product/tts-engine-lock-status.json",
            ("id", "engine", "engine_id", "name", "status", "lock_status", "qualification", "component_id"),
        ),
    })
    write("inference-presets.json", {
        "fleet": named_records(
            TESTER / "config/product/inference-fleet-presets.json",
            ("id", "preset_id", "name", "display_name", "summary"),
        ),
        "teams": named_records(
            TESTER / "config/product/inference-team-specs.json",
            ("id", "team_id", "name", "display_name", "summary", "role"),
        ),
    })
    write("packs-locks-wheels.json", {
        "component_packs": packs,
        "component_locks": locks,
        "python_wheels": wheels,
        "product_schemas": schemas,
        "spine_schemas": spine,
    })
    write("ui-modules.json", ui_files())
    write("source-packages.json", {
        "tester_python_files_by_package": python_packages(),
        "tester_top": top_dirs(TESTER),
        "tester_config_product": top_dirs(TESTER / "config/product"),
        "tester_src_agent_rocko_child_dirs": top_dirs(TESTER / "src/agent_rocko"),
        "main_top": top_dirs(MAIN),
        "harness_library_files": harness,
        "donor_markdown": donor,
        "audiogen_files": file_index(TESTER / "src/audiogen", suffix=".py"),
        "vme_core_files": file_index(TESTER / "src/vme_core"),
        "tts_audio_core_files": file_index(TESTER / "src/tts_audio_core"),
    })
    product = load(TESTER / "config/product/agent-rocko.json")
    app = load(TESTER / "app.json")
    skills = load(TESTER / "config/product/published-skill-routes.json")
    write("release-identity.json", {
        "app_json": app,
        "product": product,
        "published_skill_routes": skills,
        "start_here": (TESTER / "START HERE.txt").read_text(encoding="utf-8"),
    })


if __name__ == "__main__":
    main()
