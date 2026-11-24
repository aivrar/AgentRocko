"""Find harvested UI labels absent from each route's draft; suggestions, not proof."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
sections = {}
for path in sorted((ROOT / "book").glob("[0-9][0-9]-*.md")):
    text = path.read_text(encoding="utf-8")
    chunks = re.split(r"(?=^## )", text, flags=re.M)
    for chunk in chunks:
        match = re.search(r"^Route:\s*`([^`]+)`", chunk, re.M)
        if match:
            sections[match.group(1)] = (path.name, chunk.casefold())

for path in sorted((ROOT / "controls").glob("*.md")):
    route = category = None
    missing = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^## (#/[^` ]+)", line)
        if match:
            route = match.group(1)
        if line.startswith("**"):
            category = line.strip("*")
        if not route or route not in sections or category not in {"Buttons", "Fields", "Accessible names"}:
            continue
        match = re.match(r"^- (.+)$", line)
        if not match:
            continue
        label = match.group(1).strip("`")
        if len(label) > 2 and label.casefold() not in sections[route][1] and label not in {"button secondary", "button primary"}:
            missing.setdefault(route, set()).add(label)
    for route, labels in missing.items():
        print(f"{route} ({sections[route][0]}): {', '.join(sorted(labels))}")
