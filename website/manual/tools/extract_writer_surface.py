"""Extract the manual writer's control, tool, recipe, and test indexes.

Read-only. Does not import the app or start services.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

TESTER = Path(r"E:\AgentRocko\shadow_auditor\AgentRocko-Tester")
MAIN = Path(r"E:\AgentRocko")
UI = TESTER / "src/agent_rocko/ui"
OUT = Path(__file__).resolve().parents[1]
INV = OUT / "inventory"
CONTROLS = OUT / "controls"

FUNC = re.compile(
    r"(?m)^([ \t]*)(?:export\s+)?(?:async\s+)?function\s+([A-Za-z0-9_]+)\s*\("
)
BUTTON = re.compile(r"""\b(?:button|makeButton)\(\s*(?:el\s*,\s*)?["']([^"'\\]+)["']""")
FIELD_SHELL = re.compile(r"""\bfieldShell\(\s*["']([^"'\\]+)["']""")
FIELD = re.compile(r"""\bfield\(\s*[A-Za-z0-9_]+\s*,\s*["']([^"'\\]+)["']""")
HEADING = re.compile(
    r"""\b(?:el|element|node)\(\s*["'](h[1-4]|summary|button)["']\s*,\s*["'][^"']*["']\s*,\s*["']([^"'\\]+)["']"""
)
FIELD_CALL = re.compile(r"""\bfield\(\s*["']([^"'\\]+)["']""")
OPTION = re.compile(r"""new Option\(\s*["']([^"'\\]+)["']""")
ARIA = re.compile(r"""setAttribute\(\s*["']aria-label["']\s*,\s*["']([^"'\\]+)["']""")
CALL = re.compile(
    r"""\b(?:deps|client|applicationClient|apiClient|ttsClient|omniClient|comfyClient|vmeClient|componentsClient|settingsClient|orchestratorClient|conversationClient|canvasClient|operationsClient|governanceClient|artifactClient|mediaProcessClient|runtimeUpdateClient)\.([A-Za-z_][A-Za-z0-9_]*)\("""
)

# route, file, function names whose brace spans own that screen
ROUTES: list[tuple[str, str, list[str]]] = [
    ("#/welcome/start", "welcome-workspace.js", ["createWelcomeWorkspaceRenderer"]),
    ("#/home/overview", "app.js", ["renderHome"]),
    ("#/chat/conversation", "app.js", ["renderConversationFoundation", "mountConversationHandle", "orchestratorSelector"]),
    ("#/chat/canvas", "canvas-workspace.js", ["createCanvasWorkspaceRenderer"]),
    ("#/chat/canvas browser tools", "canvas-browser-tools.js", ["renderBrowserTools", "renderBrowserResearch"]),
    ("#/chat/process", "orchestrator-workspaces.js", ["createProcessRenderer"]),
    ("#/chat/team", "orchestrator-workspaces.js", ["createTeamRenderer"]),
    ("#/chat/context", "orchestrator-workspaces.js", ["createContextRenderer"]),
    ("#/chat/artifacts", "orchestrator-workspaces.js", ["createArtifactsRenderer"]),
    ("#/chat/evidence", "orchestrator-workspaces.js", ["createEvidenceRenderer"]),
    ("#/chat/manage", "orchestrator-workspaces.js", ["createManageRenderer"]),
    ("#/chat/manage panels", "governance-workspaces.js", ["buildProcessGovernanceControls", "buildTeamGovernanceControls", "buildManageGovernanceControls", "buildSelfAwarenessWorkbench", "buildImplementationBrowser"]),
    ("#/work/active", "app.js", ["renderWorkActive", "renderWorkActiveSnapshot", "renderOperationDetailPanel"]),
    ("#/work/orchestrators", "app.js", ["renderWorkOrchestrators"]),
    ("#/work/workers", "work-operations-workspaces.js", ["workersRenderer"]),
    ("#/work/schedules", "work-operations-workspaces.js", ["schedulesRenderer"]),
    ("#/work/inbox", "app.js", ["renderWorkInbox", "renderWorkInboxSnapshot"]),
    ("#/work/history", "work-operations-workspaces.js", ["historyRenderer"]),
    ("#/create/studio", "app.js", ["renderCreateStudio"]),
    ("#/create/speech", "creative-workspaces.js", ["createSpeechRenderer"]),
    ("#/create/visual", "creative-workspaces.js", ["createOmniRenderer"]),
    ("#/create/audio engines", "creative-workspaces.js", ["createOmniRenderer", "createAudioSuiteRenderer"]),
    ("#/create/audio composer", "vme-creator-workspaces.js", ["createAudioComposerRenderer"]),
    ("#/create/audio beats", "vme-creator-workspaces.js", ["createBeatRenderer"]),
    ("#/create/audio transcription", "vme-creator-workspaces.js", ["createTranscriptionRenderer"]),
    ("#/create/text", "creative-workspaces.js", ["createOmniRenderer"]),
    ("#/create/finish", "finish-workspace.js", [
        "createFinishWorkspaceRenderer", "createFinishEditor", "createAudioEditor",
        "createCompositionEditor", "createTypedTransforms", "createExpertTransforms",
    ]),
    ("#/create/workflows", "creative-workspaces.js", ["createWorkflowsRenderer"]),
    ("#/media/library", "app.js", ["renderMediaLibrary"]),
    ("#/media/player", "app.js", ["renderMediaPlayer"]),
    ("#/media/lineage", "app.js", ["renderMediaLineage"]),
    ("#/projects/all", "project-workspaces.js", ["createAllProjectsRenderer"]),
    ("#/projects/video", "project-workspaces.js", ["createVideoEditorRenderer"]),
    ("#/projects/video tools", "vme-beat-tools.js", ["createBeatToolsPanel"]),
    ("#/projects/video tools", "vme-speech-panel.js", ["createTimelineSpeechPanel"]),
    ("#/projects/video tools", "vme-text-style.js", ["createTextStyleInspector"]),
    ("#/projects/video tools", "vme-curve-editor.js", ["createClipCurveEditor"]),
    ("#/projects/video tools", "vme-motion-presets.js", ["createMotionPresetPanel"]),
    ("#/projects/video tools", "vme-json-studio.js", ["createProjectJsonStudio"]),
    ("#/projects/video tools", "vme-effect-clipboard.js", ["createEffectClipboardRow"]),
    ("#/projects/video tools", "vme-project-import.js", ["createDonorProjectImport", "createDonorRelinkPanel"]),
    ("#/projects/video tools", "vme-live-player.js", ["createVmeLivePlayer"]),
    ("#/projects/video tools", "vme-live-preview.js", ["mountLivePreview"]),
    ("#/projects/video inspectors", "project-workspaces.js", [
        "createSubtitleTranscriptionInspector", "createLightFlashInspector", "createTextureEffectInspector",
        "createKeyColorInspector", "createClipFadeInspector", "createClipTransformInspector",
        "createEffectAnimationInspector", "createManualBeatInspector", "createBackgroundBeatInspector",
        "createBackgroundInspector", "createBeatInspector", "createTrackBeatInspector",
    ]),
    ("#/projects/deliverables", "project-workspaces.js", ["createDeliverablesRenderer"]),
    ("#/models/connect", "first-connection.js", ["createFirstConnectionRenderer"]),
    ("#/models/library", "model-workspaces.js", ["createLibraryRenderer"]),
    ("#/models/install", "app.js", ["renderModelsInstall", "renderModelsInstallSnapshot", "renderComponentManagement", "renderComponentOfferDetail"]),
    ("#/models/load", "model-workspaces.js", ["createLoadRenderer"]),
    ("#/models/lmstudio", "lm-studio-workspace.js", ["createLMStudioRenderer"]),
    ("#/models/loaded", "model-workspaces.js", ["createLoadedRenderer"]),
    ("#/models/routes", "app.js", ["renderModelsRoutes", "renderModelsRoutesSnapshot"]),
    ("#/models/connections", "endpoint-settings.js", ["createEndpointSettingsRenderer"]),
    ("#/models/capacity", "model-workspaces.js", ["createCapacityRenderer"]),
    ("#/models/engines", "model-workspaces.js", ["createEnginesRenderer"]),
    ("#/models/playground", "model-workspaces.js", ["createPlaygroundRenderer"]),
    ("#/operations/overview", "app.js", ["renderOperationsOverview"]),
    ("#/operations/observe", "app.js", [
        "renderOperationsObserve", "renderOperationsObserveSnapshot", "renderWorkerObserveCard",
        "renderComponentsObserveCard", "renderRoutesObserveCard", "renderBrokerObserveCard", "renderHostObserveCard",
    ]),
    ("#/operations/evaluate", "work-operations-workspaces.js", ["evaluateRenderer"]),
    ("#/operations/training", "work-operations-workspaces.js", ["trainingRenderer"]),
    ("#/operations/respond", "work-operations-workspaces.js", ["respondRenderer"]),
    ("#/operations/govern", "work-operations-workspaces.js", ["governRenderer"]),
    ("#/operations/investigate", "app.js", ["renderOperationsInvestigate", "renderOperationsLogsSnapshot", "renderLogCorrelation"]),
    ("#/api/server", "app.js", ["renderApiServer"]),
    ("#/api/routes", "app.js", ["renderApiRoutes", "renderApiRoutesSnapshot"]),
    ("#/api/clients", "app.js", ["renderApiClients", "renderApiClientsSnapshot"]),
    ("#/api/documentation", "app.js", ["renderApiDocumentation", "renderApiDocumentationSnapshot"]),
    ("#/settings/general", "app.js", ["renderGeneralSettings"]),
    ("#/settings/appearance", "app.js", ["renderAppearance"]),
    ("#/settings/intelligence|creation|system|advanced", "settings-workspaces.js", ["createRenderer"]),
    ("#/settings/accounts", "connector-accounts.js", ["createConnectorAccountsPanel"]),
    ("#/settings/system updates", "runtime-update-panel.js", ["createRuntimeUpdatePanel"]),
    ("#/settings/storage", "host-storage-panel.js", ["createHostStoragePanel", "createArtifactBudgetPanel", "createSpeechCachePanel"]),
]


def function_body_end(text: str, open_brace: int) -> int | None:
    """Return the index after the brace that closes a function body.

    Template literals keep ${...} expressions in code mode so braces inside
    them still balance.
    """
    frames = [("code", 1)]
    i = open_brace + 1
    length = len(text)
    while i < length and frames:
        mode, depth = frames[-1]
        char = text[i]
        nxt = text[i + 1] if i + 1 < length else ""
        if mode == "line":
            if char == "\n":
                frames.pop()
            i += 1
            continue
        if mode == "block":
            if char == "*" and nxt == "/":
                frames.pop()
                i += 2
                continue
            i += 1
            continue
        if mode in ("s", "d"):
            if char == "\\":
                i += 2
                continue
            if (mode == "s" and char == "'") or (mode == "d" and char == '"'):
                frames.pop()
            i += 1
            continue
        if mode == "tpl":
            if char == "\\":
                i += 2
                continue
            if char == "`":
                frames.pop()
                i += 1
                continue
            if char == "$" and nxt == "{":
                frames.append(("code", 1))
                i += 2
                continue
            i += 1
            continue
        if char == "/" and nxt == "/":
            frames.append(("line", 0))
            i += 2
            continue
        if char == "/" and nxt == "*":
            frames.append(("block", 0))
            i += 2
            continue
        if char == "'":
            frames.append(("s", 0))
            i += 1
            continue
        if char == '"':
            frames.append(("d", 0))
            i += 1
            continue
        if char == "`":
            frames.append(("tpl", 0))
            i += 1
            continue
        if char == "{":
            frames[-1] = ("code", depth + 1)
        elif char == "}":
            if depth == 1:
                frames.pop()
                if not frames:
                    return i + 1
            else:
                frames[-1] = ("code", depth - 1)
        i += 1
    return None


def parameter_list_end(text: str, open_paren: int) -> int | None:
    frames = [("code", 0)]
    paren = 1
    i = open_paren + 1
    length = len(text)
    while i < length and frames:
        mode = frames[-1]
        char = text[i]
        nxt = text[i + 1] if i + 1 < length else ""
        if mode == "line":
            if char == "\n":
                frames.pop()
            i += 1
            continue
        if mode == "block":
            if char == "*" and nxt == "/":
                frames.pop()
                i += 2
                continue
            i += 1
            continue
        if mode in ("s", "d"):
            if char == "\\":
                i += 2
                continue
            if (mode == "s" and char == "'") or (mode == "d" and char == '"'):
                frames.pop()
            i += 1
            continue
        if mode == "tpl":
            if char == "`":
                frames.pop()
            i += 1
            continue
        if char == "/" and nxt == "/":
            frames.append("line")
            i += 2
            continue
        if char == "/" and nxt == "*":
            frames.append("block")
            i += 2
            continue
        if char == "'":
            frames.append("s")
            i += 1
            continue
        if char == '"':
            frames.append("d")
            i += 1
            continue
        if char == "`":
            frames.append("tpl")
            i += 1
            continue
        if char == "(":
            paren += 1
        elif char == ")":
            paren -= 1
            if paren == 0:
                return i
        i += 1
    return None


def function_spans(text: str) -> dict[str, list[tuple[int, int]]]:
    spans: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for match in FUNC.finditer(text):
        name = match.group(2)
        paren = text.find("(", match.end() - 1)
        end_paren = parameter_list_end(text, paren)
        if end_paren is None:
            continue
        brace = text.find("{", end_paren)
        if brace < 0:
            continue
        end = function_body_end(text, brace)
        if end is None:
            continue
        spans[name].append((match.start(), end))
    return spans


def unique(items: list[str]) -> list[str]:
    seen = set()
    ordered = []
    for item in items:
        cleaned = " ".join(item.split())
        if not cleaned or cleaned in seen:
            continue
        if len(cleaned) > 180:
            continue
        seen.add(cleaned)
        ordered.append(cleaned)
    return ordered


def harvest(chunk: str) -> dict:
    buttons = unique(BUTTON.findall(chunk) + [label for _tag, label in HEADING.findall(chunk) if False])
    headings = unique([label for tag, label in HEADING.findall(chunk) if tag != "button"])
    button_headings = unique([label for tag, label in HEADING.findall(chunk) if tag == "button"])
    return {
        "buttons": unique(buttons + button_headings),
        "fields": unique(FIELD_SHELL.findall(chunk) + FIELD.findall(chunk) + FIELD_CALL.findall(chunk)),
        "headings": headings,
        "options": unique(OPTION.findall(chunk)),
        "aria": unique(ARIA.findall(chunk)),
        "calls": unique(CALL.findall(chunk)),
    }


def line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def controls() -> list[dict]:
    cache: dict[str, tuple[str, dict]] = {}
    rows = []
    for route, filename, names in ROUTES:
        if filename not in cache:
            text = (UI / filename).read_text(encoding="utf-8")
            cache[filename] = (text, function_spans(text))
        text, spans = cache[filename]
        found = []
        missing = []
        for name in names:
            if name not in spans:
                missing.append(name)
                continue
            start, end = spans[name][-1]
            item = harvest(text[start:end])
            item["function"] = name
            item["line"] = line_of(text, start)
            found.append(item)
        rows.append({"route": route, "file": f"src/agent_rocko/ui/{filename}", "functions": found, "missing": missing})
    return rows


def write_controls(rows: list[dict]) -> None:
    CONTROLS.mkdir(parents=True, exist_ok=True)
    groups = [
        ("01-start.md", "Start", ("#/welcome", "#/home")),
        ("02-chat.md", "Chat", ("#/chat",)),
        ("03-work.md", "Work", ("#/work",)),
        ("04-create.md", "Create", ("#/create",)),
        ("05-media.md", "Media", ("#/media",)),
        ("06-projects.md", "Projects", ("#/projects",)),
        ("07-models.md", "Models", ("#/models",)),
        ("08-operations.md", "Operations", ("#/operations",)),
        ("09-api-settings.md", "API and Settings", ("#/api", "#/settings")),
    ]
    for filename, title, prefixes in groups:
        parts = [
            f"# {title} controls",
            "",
            "String literals harvested from the renderer functions on 2026-10-20.",
            "A label here is a control, heading, field, or option the source writes into the page.",
            "Labels built only from variables are absent; jump to the listed line to see those.",
            "Client calls are method names used inside the same function span.",
            "",
        ]
        for row in rows:
            if not row["route"].startswith(prefixes):
                continue
            parts.append(f"## {row['route']}")
            parts.append("")
            parts.append(f"File: `{row['file']}`")
            if row["missing"]:
                parts.append(f"Functions not found: {', '.join(row['missing'])}")
            for item in row["functions"]:
                parts.append("")
                parts.append(f"### `{item['function']}` · line {item['line']}")
                parts.append("")
                for key, heading in (
                    ("buttons", "Buttons"),
                    ("fields", "Fields"),
                    ("headings", "Headings"),
                    ("options", "Options"),
                    ("aria", "Accessible names"),
                    ("calls", "Client calls"),
                ):
                    values = item[key]
                    if not values:
                        continue
                    parts.append(f"**{heading}**")
                    parts.append("")
                    for value in values:
                        parts.append(f"- {value}")
                    parts.append("")
        (CONTROLS / filename).write_text("\n".join(parts).rstrip() + "\n", encoding="utf-8")
        print(filename, (CONTROLS / filename).stat().st_size)


def recipes() -> list[dict]:
    rows = []
    for path in (TESTER / "src/audiogen/recipes").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"Recipe\(\s*id=\"([^\"]+)\",\s*name=\"([^\"]+)\",\s*backend=\"([^\"]+)\"(?:,\s*kind=\"([^\"]+)\")?(?:,\s*description=\"([^\"]+)\")?", text):
            rows.append({
                "id": match.group(1),
                "name": match.group(2),
                "backend": match.group(3),
                "kind": match.group(4) or "music",
                "description": match.group(5) or "",
                "file": path.relative_to(TESTER).as_posix(),
            })
    rows.sort(key=lambda row: (row["backend"], row["id"]))
    return rows


def tools() -> list[dict]:
    found = defaultdict(set)
    for path in (TESTER / "src/agent_rocko").rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="replace")
        for tool_id in re.findall(r"tool_id\s*=\s*\"([a-z][a-z0-9_.]*)\"", text):
            found[tool_id].add(path.name)
    return [{"tool_id": tool_id, "files": sorted(files)} for tool_id, files in sorted(found.items())]


def settings() -> list[dict]:
    text = (TESTER / "src/agent_rocko/settings_contracts.py").read_text(encoding="utf-8")
    rows = []
    for match in re.finditer(r"SettingDefinition\(\s*key=\"([^\"]+)\",\s*area=\"([^\"]+)\",\s*section=\"([^\"]+)\",\s*title=\"([^\"]+)\",\s*description=\"([^\"]+)\",\s*value_type=\"([^\"]+)\",\s*default_value=([^,\n]+)", text):
        rows.append({
            "key": match.group(1),
            "area": match.group(2),
            "section": match.group(3),
            "title": match.group(4),
            "description": match.group(5),
            "value_type": match.group(6),
            "default_value": match.group(7).strip(),
        })
    return rows


def teams() -> dict:
    data = json.loads((TESTER / "config/product/inference-team-specs.json").read_text(encoding="utf-8"))
    specs = []
    for spec in data["team_specs"]:
        specs.append({
            "team_spec_id": spec["team_spec_id"],
            "display_name": spec["display_name"],
            "description": spec["description"],
            "topology": spec["topology"],
            "completion_authority_role_id": spec["completion_authority_role_id"],
            "reviewer_independence_required": spec["reviewer_independence_required"],
            "default_max_parallel_tasks": spec["default_max_parallel_tasks"],
            "roles": [
                {
                    "role_id": role["role_id"],
                    "role_kind": role["role_kind"],
                    "seats": [role["min_count"], role["default_count"], role["max_count"]],
                    "coordinator": role["coordinator"],
                    "independent": role["independent"],
                }
                for role in spec["roles"]
            ],
        })
    return {"role_kinds": data["role_kinds"], "specs": specs}


def tests() -> dict:
    """Index the main tree only. The Tester release does not ship tests.

    UI checks are ``*.mjs``. Python checks live under ``foundation/`` and the
    other package directories. Keyword buckets match the file name, not the
    assertions inside it.
    """
    root = MAIN / "tests"
    keywords = [
        "welcome", "settings", "canvas", "chat", "orchestr", "vme", "video", "comfy", "omni",
        "tts", "speech", "artifact", "media", "model", "component", "api", "harness", "workflow",
        "audio", "browser", "project", "fleet", "team",
    ]
    directories = {}
    for child in sorted(path for path in root.iterdir() if path.is_dir() and path.name != "__pycache__"):
        directories[child.name] = {
            "py": sum(1 for item in child.rglob("*.py") if item.is_file()),
            "mjs": sum(1 for item in child.rglob("*.mjs") if item.is_file()),
        }
    ui = sorted(path.relative_to(root).as_posix() for path in (root / "ui").rglob("*.mjs") if path.is_file())
    foundation = [path for path in (root / "foundation").rglob("*.py") if path.is_file()]
    buckets = {}
    for word in keywords:
        matches = sorted(path.relative_to(root).as_posix() for path in foundation if word in path.name.lower())
        buckets[word] = {"count": len(matches), "files": matches}
    ui_buckets = {}
    for word in keywords:
        matches = [name for name in ui if word in Path(name).name.lower()]
        ui_buckets[word] = {"count": len(matches), "files": matches}
    return {
        "root": str(root),
        "note": "Tester has no tests directory. Read a test only to confirm a behavior the page chapter already names.",
        "top_level_py": sorted(path.name for path in root.glob("test_*.py")),
        "directories": directories,
        "ui_mjs_count": len(ui),
        "ui_files": ui,
        "ui_name_buckets": ui_buckets,
        "foundation_py_count": len(foundation),
        "foundation_name_buckets": buckets,
    }


def main() -> None:
    INV.mkdir(parents=True, exist_ok=True)
    rows = controls()
    (INV / "ui-controls.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    write_controls(rows)
    recipe_rows = recipes()
    (INV / "audiogen-recipes.json").write_text(json.dumps(recipe_rows, indent=2), encoding="utf-8")
    tool_rows = tools()
    (INV / "mediated-tools.json").write_text(json.dumps(tool_rows, indent=2), encoding="utf-8")
    (INV / "settings-keys.json").write_text(json.dumps(settings(), indent=2), encoding="utf-8")
    (INV / "inference-teams.json").write_text(json.dumps(teams(), indent=2), encoding="utf-8")
    (INV / "tests-index.json").write_text(json.dumps(tests(), indent=2), encoding="utf-8")
    print("recipes", len(recipe_rows), "tools", len(tool_rows), "settings", len(settings()))
    missing = [row["route"] for row in rows if row["missing"]]
    print("missing", missing)


if __name__ == "__main__":
    main()
