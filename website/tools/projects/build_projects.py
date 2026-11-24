"""Build site/projects/index.html from public GitHub data plus the curated projects.json.

Usage (from the website directory):
    python tools/projects/build_projects.py                 # fetch anonymously from the GitHub API
    python tools/projects/build_projects.py --from repos.json   # use a saved API response instead

Never authenticates: it reads only what any visitor can see. New repositories that are not in
projects.json are listed under "More" with a generated title, and a warning names them.
"""
import argparse
import datetime
import html
import json
import sys
import urllib.request
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITE = HERE.parents[1] / "site"
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def fetch_repos(owner):
    url = f"https://api.github.com/users/{owner}/repos?per_page=100&type=owner&sort=pushed"
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "agentrocko-site-builder"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def month(iso):
    return f"{MONTHS[int(iso[5:7]) - 1]} {iso[:4]}"


def esc(text):
    return html.escape(text or "", quote=True)


def build_projects(repos, config):
    known = config["repos"]
    category_ids = {category["id"] for category in config["categories"]}
    projects, unknown = [], []
    for repo in repos:
        name = repo["name"]
        if name in config["exclude"] or (repo["fork"] and name not in known):
            continue
        curated = known.get(name)
        if curated is None:
            unknown.append(name)
            curated = {"title": name.replace("-", " ").replace("_", " ").title(), "category": "more"}
        if curated["category"] not in category_ids | {"more"}:
            raise SystemExit(f"{name}: unknown category {curated['category']!r}")
        projects.append({
            "slug": name,
            "title": curated["title"],
            "category": curated["category"],
            "description": curated.get("description") or repo["description"] or "",
            "stars": repo["stargazers_count"],
            "forks": repo["forks_count"],
            "language": repo["language"],
            "licence": (repo.get("license") or {}).get("spdx_id") or "",
            "pushed": repo["pushed_at"][:10],
            "archived": repo["archived"],
            "topics": repo.get("topics") or [],
            "url": repo["html_url"],
            "extras": curated.get("extras", []),
        })
    projects.sort(key=lambda project: (-project["stars"], project["title"].lower()))
    if unknown:
        print("New repositories not in projects.json (shown under 'More'):", ", ".join(unknown), file=sys.stderr)
    return projects


def licence_label(spdx):
    return spdx if spdx and spdx != "NOASSERTION" else "See repository"


def render_feature(project, rank, owner, lead):
    topics = "".join(f"<li>{esc(topic)}</li>" for topic in project["topics"][:6])
    stats = (f'<div><dt>Forks</dt><dd>{project["forks"]}</dd></div>'
             f'<div><dt>Language</dt><dd>{esc(project["language"] or "—")}</dd></div>'
             f'<div><dt>Licence</dt><dd>{esc(licence_label(project["licence"]))}</dd></div>'
             f'<div><dt>Updated</dt><dd>{month(project["pushed"])}</dd></div>')
    cta = (f'<a class="action-link" href="{esc(project["url"])}" rel="noreferrer"><span>Open on GitHub'
           f'<span class="visually-hidden">: {esc(project["title"])}</span></span>'
           f'<span class="action-arrow is-up" aria-hidden="true"><i>&nearr;</i><i>&nearr;</i></span></a>')
    kind = "feature is-lead reveal" if lead else "feature"
    return f"""          <article class="{kind}">
            <div class="feature-score"><span class="feature-rank">No. {rank:02d}</span><span class="feature-stars" data-count="{project["stars"]}">{project["stars"]}</span><span class="feature-stars-label">GitHub stars</span></div>
            <div class="feature-body">
              <span class="feature-slug">{esc(owner)}/{esc(project["slug"])}</span>
              <h3 class="feature-name">{esc(project["title"])}</h3>
              <p class="feature-desc">{esc(project["description"])}</p>
              <dl class="feature-stats">{stats}</dl>
              {f'<ul class="feature-topics" aria-label="Topics">{topics}</ul>' if topics and lead else ''}
              {cta}
            </div>
          </article>"""


def render_row(project, labels):
    extras = "".join(f' <a class="repo-extra" href="https://github.com/{esc(extra["repo"])}" rel="noreferrer">{esc(extra["label"])}</a>'
                     for extra in project["extras"])
    archived = '<span class="repo-flag">Archived</span>' if project["archived"] else ""
    return f"""          <li class="repo reveal" data-category="{project["category"]}" data-stars="{project["stars"]}" data-updated="{project["pushed"]}" data-name="{esc(project["title"].lower())}">
            <span class="repo-no" aria-hidden="true"></span>
            <div class="repo-main">
              <h3 class="repo-name"><a href="{esc(project["url"])}" rel="noreferrer">{esc(project["title"])}</a>{archived}</h3>
              <p class="repo-desc">{esc(project["description"])}{extras}</p>
            </div>
            <span class="repo-cat">{esc(labels[project["category"]])}</span>
            <dl class="repo-meta"><div><dt>Stars</dt><dd>{project["stars"]}</dd></div><div><dt>Language</dt><dd>{esc(project["language"] or "—")}</dd></div><div><dt>Updated</dt><dd>{month(project["pushed"])}</dd></div></dl>
            <span class="repo-arrow" aria-hidden="true">&nearr;</span>
          </li>"""


def render(projects, config, as_of):
    owner = config["owner"]
    short = {category["id"]: category["short"] for category in config["categories"]} | {"more": "More"}
    by_slug = {project["slug"]: project for project in projects}
    featured = [by_slug[slug] for slug in config["featured"] if slug in by_slug]
    languages = Counter(project["language"] or "Other" for project in projects)
    top = max(languages.values())
    bars = []
    for language, count in sorted(languages.items(), key=lambda item: (item[0] == "Other", -item[1], item[0])):
        width = round(count / top * 100, 1)
        bars.append(f'            <li><span class="lang-name">{esc(language)}</span>'
                    f'<svg class="lang-bar" viewBox="0 0 100 6" preserveAspectRatio="none" aria-hidden="true" focusable="false"><rect width="{width}" height="6"/></svg>'
                    f'<span class="lang-count">{count}</span></li>')
    counts = Counter(project["category"] for project in projects)
    filters = [f'            <button class="filter-chip" type="button" data-filter="all" aria-pressed="true">All <span>{len(projects)}</span></button>']
    for category in config["categories"] + ([{"id": "more", "label": "More"}] if counts["more"] else []):
        if counts[category["id"]]:
            filters.append(f'            <button class="filter-chip" type="button" data-filter="{category["id"]}" aria-pressed="false">{esc(category["label"])} <span>{counts[category["id"]]}</span></button>')
    values = {
        "OWNER": esc(owner),
        "AS_OF": f"{as_of.day} {MONTHS[as_of.month - 1]} {as_of.year}",
        "PROJECT_COUNT": str(len(projects)),
        "STAR_TOTAL": str(sum(project["stars"] for project in projects)),
        "FORK_TOTAL": str(sum(project["forks"] for project in projects)),
        "LANG_COUNT": str(len([language for language in languages if language != "Other"])),
        "MIT_COUNT": str(sum(project["licence"] == "MIT" for project in projects)),
        "LANG_BARS": "\n".join(bars),
        "FEATURE_LEAD": render_feature(featured[0], 1, owner, True) if featured else "",
        "FEATURE_GRID": "\n".join(render_feature(project, rank, owner, False) for rank, project in enumerate(featured[1:], 2)),
        "FILTERS": "\n".join(filters),
        "CATALOG": "\n".join(render_row(project, short) for project in projects),
    }
    page = (HERE / "projects.template.html").read_text(encoding="utf-8")
    for key, value in values.items():
        page = page.replace("{{" + key + "}}", value)
    if "{{" in page:
        raise SystemExit("Unfilled template token remains")
    return page


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--from", dest="source", help="saved GitHub API response (JSON list)")
    arguments = parser.parse_args()
    config = json.loads((HERE / "projects.json").read_text(encoding="utf-8"))
    repos = json.loads(Path(arguments.source).read_text(encoding="utf-8")) if arguments.source else fetch_repos(config["owner"])
    projects = build_projects(repos, config)
    output = SITE / "projects" / "index.html"
    output.parent.mkdir(exist_ok=True)
    output.write_text(render(projects, config, datetime.date.today()), encoding="utf-8", newline="\n")
    print(f"Wrote {output} with {len(projects)} projects.")


if __name__ == "__main__":
    main()
