"""Read-only manual coverage and source-drift check; never imports or starts AR.

Baseline since 2026-10-30: the book describes the development tree (MAIN). The packaged
Tester (TESTER) is only compared, to report how the two builds differ.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
TESTER = Path(r"E:\AgentRocko\shadow_auditor\AgentRocko-Tester")
MAIN = Path(r"E:\AgentRocko")
UI = Path("src/agent_rocko/ui")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def navigation(path: Path) -> set[str]:
    text = path.read_text(encoding="utf-8")
    block = text.split("const NAVIGATION = [", 1)[1].split("const THEMES = [", 1)[0]
    section = None
    routes = set()
    for line in block.splitlines():
        match = re.match(r'^        id: "([^\"]+)"', line)
        if match:
            section = match.group(1)
        match = re.match(r'^\s{10,12}(?:\{\s*)?id: "([^\"]+)"', line)
        if match and section:
            routes.add(f"#/{section}/{match.group(1)}")
    return routes


def slug(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text).lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def main() -> int:
    books = sorted((ROOT / "book").glob("*.md")) + [ROOT / "FIGURE-PLAN.md", ROOT / "MANUAL-VALIDATION.md", ROOT / "figures/README.md"]
    routes = {}
    errors = []
    links = 0
    for path in books:
        text = path.read_text(encoding="utf-8")
        for chunk in re.split(r"(?=^## )", text, flags=re.M):
            match = re.search(r"^Route:\s*`([^`]+)`", chunk, re.M)
            if not match:
                continue
            route = match.group(1)
            routes.setdefault(route, []).append(path.name)
            for heading in ("What this page is for", "What you see", "What happens next", "Requires", "Source read"):
                if not re.search(rf"^### {re.escape(heading)}\s*$", chunk, re.M):
                    errors.append(f"{path.name} {route}: missing {heading} section")
            if not re.search(r"^### (?:Workspace )?Controls\s*$", chunk, re.M | re.I):
                errors.append(f"{path.name} {route}: missing controls section")
        for target in re.findall(r"\]\(([^)\s]+)\)", text):
            if re.match(r"^[a-z]+:", target):
                continue
            name, _, fragment = target.partition("#")
            destination = (path.parent / unquote(name)).resolve() if name else path
            links += 1
            if not destination.is_file():
                errors.append(f"{path.name}: missing file {target}")
                continue
            if fragment and destination.suffix.lower() == ".md":
                headings = re.findall(r"^#{1,6}\s+(.+?)\s*$", destination.read_text(encoding="utf-8"), re.M)
                if fragment not in {slug(heading) for heading in headings}:
                    errors.append(f"{path.name}: missing heading {target}")
    tester = navigation(TESTER / UI / "app.js")
    active = navigation(MAIN / UI / "app.js")
    for route in sorted(active - routes.keys()):
        errors.append(f"Missing development route: {route}")
    for route in sorted(routes.keys() - active):
        errors.append(f"Not in development navigation: {route}")
    for route, paths in routes.items():
        if len(paths) > 1:
            errors.append(f"Duplicate route {route}: {', '.join(paths)}")
    old_files = {p.name: p for p in (TESTER / UI).iterdir() if p.is_file() and p.suffix in {".js", ".html", ".css"}}
    new_files = {p.name: p for p in (MAIN / UI).iterdir() if p.is_file() and p.suffix in {".js", ".html", ".css"}}
    changed = sorted(name for name in old_files.keys() & new_files.keys() if digest(old_files[name]) != digest(new_files[name]))
    print(f"Development routes: {len(active)}; documented: {len(routes)}; Tester routes: {len(tester)}")
    print(f"Main-only routes: {', '.join(sorted(active - tester)) or 'none'}")
    print(f"Tester-only routes: {', '.join(sorted(tester - active)) or 'none'}")
    print(f"Markdown links checked: {links}; errors: {len(errors)}")
    for error in errors:
        print(f"  {error}")
    print(f"UI files changed between trees: {len(changed)}; main-only: {len(new_files.keys() - old_files.keys())}; Tester-only: {len(old_files.keys() - new_files.keys())}")
    print("Changed: " + ", ".join(changed))
    print("Main-only: " + ", ".join(sorted(new_files.keys() - old_files.keys())))
    for filename, key in (("optional-components.json", "components"), ("application-services.json", "capabilities"), ("omni-engines.json", "engines")):
        tester_file = TESTER / "config/product" / filename
        main_file = MAIN / "config/product" / filename
        a = json.loads(tester_file.read_text(encoding="utf-8"))
        b = json.loads(main_file.read_text(encoding="utf-8"))
        print(f"{filename}: Tester {len(a[key])}, main {len(b[key])}; {'identical' if a == b else 'different'}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
