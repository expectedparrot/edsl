"""List, search, display, and install the bundled EDSL skills."""

from __future__ import annotations

import json
import math
import posixpath
import re
import shlex
import shutil
import subprocess
import tempfile
import webbrowser
from collections import Counter
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

import click
import requests

from edsl.cli_shared import EXIT_NOT_FOUND, EXIT_REMOTE, EXIT_USAGE, error, output


SKILLS_ROOT = Path(__file__).resolve().parent
_LINK = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
_LABELED_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_SCRIPT_SUFFIXES = {".py", ".sh", ".bash", ".js", ".mjs", ".ts", ".r"}


def _script_paths(skill: dict) -> list[Path]:
    """Return supported script assets in a bundle's scripts directory."""
    scripts_root = skill["path"] / "scripts"
    if not scripts_root.is_dir():
        return []
    bundle_root = skill["path"].resolve()
    return sorted(
        path for path in scripts_root.rglob("*")
        if path.is_file()
        and path.suffix.lower() in _SCRIPT_SUFFIXES
        and path.resolve().is_relative_to(bundle_root)
    )


def _skills() -> list[dict]:
    found = []
    for path in sorted(SKILLS_ROOT.glob("*/SKILL.md")):
        text = path.read_text(encoding="utf-8")
        match = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
        metadata = match.group(1) if match else ""
        name_match = re.search(r"^name:\s*(\S+)\s*$", metadata, re.M)
        description_match = re.search(r"^description:\s*(.+)$", metadata, re.M)
        # Accept native top-level tags and tags nested under Agent Skills metadata.
        tags_match = re.search(r"^[ \t]*tags:\s*\[([^]]*)\]\s*$", metadata, re.M)
        name = name_match.group(1) if name_match else path.parent.name
        description = description_match.group(1).strip().strip("'\"") if description_match else ""
        tags = [tag.strip().strip("'\"") for tag in tags_match.group(1).split(",")] if tags_match else []
        found.append({"name": name, "description": description, "tags": tags, "path": path.parent})
    return found


def _resolve(skill: dict, name: str) -> dict | None:
    return next((item for item in skill["path"].rglob("*") if item.is_file() and item.name == name), None)


def _show_command(name: str, option: str, path: str) -> str:
    return shlex.join(["ep", "skills", "show", name, option, path])


def _linked_markdown(current: Path, root: Path, content: str):
    for target in _LINK.findall(content):
        if target.startswith(("http://", "https://", "#")):
            continue
        local = (current.parent / target.split("#", 1)[0]).resolve()
        if local.suffix.lower() == ".md" and local.is_relative_to(root) and local.is_file():
            yield local


def _read_skill_files(skill: dict) -> list[dict]:
    root = skill["path"].resolve()
    pending = [root / "SKILL.md"]
    files = {}
    while pending:
        current = pending.pop()
        if current in files:
            continue
        content = current.read_text(encoding="utf-8")
        files[current] = {"path": current.relative_to(root).as_posix(), "content": content}
        pending.extend(_linked_markdown(current, root, content))
    return [files[path] for path in sorted(files)]


def _searchable_files(skill: dict) -> dict[Path, str]:
    files = {skill["path"] / item["path"]: item["content"] for item in _read_skill_files(skill)}
    for path in _script_paths(skill):
        files[path] = path.read_text(encoding="utf-8", errors="replace")
    return files


def _words(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[^\W_]+", text.casefold()))


class _SearchQuery:
    """Match English word forms within a single catalog field or source line."""

    def __init__(self, text: str):
        from snowballstemmer import stemmer

        self.text = text.casefold().strip()
        self.words = _words(text)
        self.keywords = set(self.words) - {"a", "an", "and", "for", "in", "of", "the", "to", "with"}
        # One stemmer and vocabulary cache per search, shared across all documents.
        self.stem = lru_cache(maxsize=8192)(stemmer("english").stemWord)
        self.stems = {self.stem(word) for word in self.keywords}

    def matches_words(self, words: tuple[str, ...]) -> bool:
        return bool(self.stems) and self.stems.issubset(self.stem(word) for word in words)

    def matches(self, text: str) -> bool:
        return self.matches_words(_words(text))


def _find_snippet(skill: dict, files: dict[Path, str], query: _SearchQuery, *, literal: bool, context_lines: int = 1, max_chars: int = 360) -> dict | None:
    """Return the first concise matching passage with its source location."""
    if not query.text:
        return None
    for path in sorted(files):
        lines = files[path].splitlines()
        offset = 0
        if path.name == "SKILL.md" and lines and lines[0].strip() == "---":
            closing = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
            if closing is not None:
                offset = closing + 1
        for index, line in enumerate(lines):
            if index < offset:
                continue
            if query.text in line.casefold() or (not literal and query.matches(line)):
                start, end = max(0, index - context_lines), min(len(lines), index + context_lines + 1)
                start = max(start, offset)
                passage = " ".join(part.strip() for part in lines[start:end] if part.strip())
                if len(passage) > max_chars:
                    passage = passage[: max_chars - 1].rstrip() + "…"
                resource = path.relative_to(skill["path"]).as_posix()
                label = resource
                option = "--reference" if path.suffix.lower() == ".md" else "--script"
                return {
                    "path": label,
                    "show_command": _show_command(skill["name"], option, resource),
                    "line": start + 1,
                    "text": passage,
                }
    return None


def _anchor_slug(value: str) -> str:
    """Normalize Markdown headings and link fragments to the same HTML slug."""
    value = unquote(value)
    value = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", value)
    value = re.sub(r"[`*_~]", "", value).casefold()
    return re.sub(r"[^a-z0-9]+", "-", value).strip("-")


def _file_anchor(relative_path: str) -> str:
    return "skill-ref-" + _anchor_slug(relative_path)


def _render_html(name: str, description: str, files: list[dict]) -> Path:
    """Render skill Markdown and linked references to an opened temporary HTML file."""
    from edsl.utilities.pandoc import pandoc_missing, pandoc_path

    pandoc = pandoc_path()
    if shutil.which(pandoc) is None:
        error("DEPENDENCY_ERROR", pandoc_missing("HTML skill output"), "Then retry 'ep skills show <name> --html'.")

    chunks = [f"# {name}\n\n{description}\n"]
    for item in files:
        relative = item["path"]
        anchor = _file_anchor(relative)
        body = item["content"]

        def local_link(match: re.Match) -> str:
            label, target = match.group(1), match.group(2)
            if target.startswith(("http://", "https://", "mailto:")):
                return match.group(0)
            target_path, _, fragment = target.partition("#")
            if target_path:
                target_relative = posixpath.normpath(
                    posixpath.join(posixpath.dirname(relative), target_path)
                )
                target_anchor = _file_anchor(target_relative)
            else:
                target_anchor = anchor
            href = f"#{target_anchor}"
            if fragment:
                href += "-" + _anchor_slug(fragment)
            return f"[{label}]({href})"

        body = _LABELED_LINK.sub(local_link, body)
        # Add a matching local anchor before each reference heading so links with
        # a Markdown heading fragment can target it within the combined page.
        rendered_lines = []
        in_fence = False
        used_heading_slugs: dict[str, int] = {}
        for line in body.splitlines():
            if line.lstrip().startswith("```"):
                in_fence = not in_fence
            heading = None if in_fence else re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
            if heading:
                slug = _anchor_slug(heading.group(2))
                count = used_heading_slugs.get(slug, 0)
                used_heading_slugs[slug] = count + 1
                if count:
                    slug = f"{slug}-{count}"
                rendered_lines.append(f'<a id="{anchor}-{slug}"></a>')
            rendered_lines.append(line)
        body = "\n".join(rendered_lines)
        chunks.append(f'<a id="{anchor}"></a>\n\n## {relative}\n\n{body}')

    markdown = "\n\n---\n\n".join(chunks)
    temp = tempfile.NamedTemporaryFile(prefix=f"edsl-skill-{name}-", suffix=".html", delete=False)
    html_path = Path(temp.name)
    temp.close()
    try:
        result = subprocess.run(
            [pandoc, "--from=gfm", "--to=html5", "--standalone", "--metadata", f"title={name}", "--output", str(html_path)],
            input=markdown,
            text=True,
            capture_output=True,
            check=False,
        )
    except OSError as exc:
        html_path.unlink(missing_ok=True)
        error("HTML_RENDER_ERROR", f"Could not run Pandoc: {exc}", "Confirm Pandoc is installed and available on PATH.")
    if result.returncode != 0:
        html_path.unlink(missing_ok=True)
        error("HTML_RENDER_ERROR", result.stderr.strip() or "Pandoc could not render the skill Markdown.", "Check the skill Markdown and Pandoc installation.")
    return html_path


@click.group("skills", invoke_without_command=True)
@click.pass_context
def skills(ctx: click.Context):
    """Discover and install version-matched EDSL skills."""
    if ctx.invoked_subcommand is None:
        # The router's Task | Skill table is shared with agents that load it directly.
        router = (SKILLS_ROOT / ROUTER / "SKILL.md").read_text(encoding="utf-8")
        routes = re.findall(r"^\|[ \t]*([^|\n]+?)\s*\|[ \t]*`(edsl-[\w-]+)`[ \t]*\|$", router, re.M)
        output({
            "tasks": [
                {"task": task, "show_command": _show_command(name, "--reference", "SKILL.md")}
                for task, name in routes
            ],
            "search_command": 'ep search "<task topic>" --kind skill --kind package',
            "commands": list(skills.commands),
            "help": "Run the show_command for your task. For other tasks, use search_command.",
        })


@skills.command("list")
@click.option("--human", is_flag=True, help="Print readable text instead of JSON.")
@click.option("--routing", is_flag=True, help="Include tags, references, scripts, examples, and commands to fetch them.")
def list_skills(human: bool, routing: bool):
    """List bundled EDSL skills, optionally with routing metadata."""
    items = []
    for skill in _skills():
        item = {"name": skill["name"], "description": skill["description"]}
        item["show_command"] = _show_command(skill["name"], "--reference", "SKILL.md")
        if routing:
            linked_references = [
                file["path"] for file in _read_skill_files(skill)
                if file["path"] != "SKILL.md" and file["path"].endswith(".md")
            ]
            scripts = [path.relative_to(skill["path"]).as_posix() for path in _script_paths(skill)]
            item.update({
                "tags": skill["tags"],
                "references": linked_references,
                "reference_count": len(linked_references),
                "scripts": scripts,
                "script_count": len(scripts),
                "show_command": f"ep skills show {skill['name']}",
                "reference_commands": {
                    reference: _show_command(skill["name"], "--reference", reference)
                    for reference in linked_references
                },
                "script_commands": {
                    script: _show_command(skill["name"], "--script", script)
                    for script in scripts
                },
            })
        items.append(item)
    if human:
        for item in items:
            click.echo(f"{item['name']} — {item['description']}")
            if routing:
                click.echo(f"  tags: {', '.join(item['tags']) or '(none)'}")
                refs = item["references"]
                click.echo(f"  linked references: {len(refs)}")
                for reference in refs:
                    command = item["reference_commands"][reference]
                    click.echo(f"    - {reference}: {command}")
                click.echo(f"  scripts: {len(item['scripts'])}")
                for script in item["scripts"]:
                    click.echo(f"    - {script}: {item['script_commands'][script]}")
                click.echo(f"  fetch: {item['show_command']}")
    else:
        output({"skills": items})


def _partial_package_matches(query: _SearchQuery, catalog: list[dict]) -> list[dict]:
    """Rank multi-term overlap across package fields by TF-IDF cosine similarity."""
    # "EDSL" identifies the catalog as a whole and adds no evidence of intent.
    terms = query.stems - {"edsl"}
    if len(terms) < 2:
        return []
    documents = []
    frequencies = Counter()
    for package in catalog:
        fields = [package["name"], *package["methods"], package["description"]]
        counts = Counter()
        same_field_match = False
        for field in fields:
            stems = [query.stem(word) for word in _words(field)]
            counts.update(stems)
            if len(terms.intersection(stems)) >= 2:
                same_field_match = True
        if same_field_match:
            documents.append((package, counts))
        frequencies.update(counts.keys())
    idf = {
        term: 1 + math.log((1 + len(catalog)) / (1 + freq))
        for term, freq in frequencies.items()
    }
    ranked = []
    for package, counts in documents:
        overlap = terms.intersection(counts)
        if len(overlap) * 2 < len(terms):
            continue
        weights = {term: (1 + math.log(count)) * idf[term] for term, count in counts.items()}
        # Query length is constant across candidates, so its norm cancels for ranking.
        score = sum(weights[term] * idf[term] for term in sorted(overlap))
        norm = math.sqrt(sum(weight * weight for weight in weights.values()))
        ranked.append((score / norm, package))
    return [package for _, package in sorted(ranked, key=lambda item: (-item[0], item[1]["name"]))]


def _package_catalog() -> list[dict]:
    return json.loads((SKILLS_ROOT / "packages.json").read_text(encoding="utf-8"))


def _package_matches(query: _SearchQuery, limit: int) -> list[dict]:
    """Search the public directory snapshot shipped with this EDSL version."""
    if not query.keywords:
        return []
    catalog = _package_catalog()
    ranked = []
    for package in catalog:
        methods = [_words(method) for method in package["methods"]]
        description = _words(package["description"])
        if query.words == _words(package["name"]):
            rank = 0
        elif query.words in methods:
            rank = 1
        elif any(query.keywords.issubset(method) for method in methods):
            rank = 2
        elif query.keywords.issubset(description):
            rank = 3
        elif any(query.matches_words(method) for method in methods):
            rank = 4
        elif query.matches_words(description):
            rank = 5
        else:
            continue
        ranked.append((rank, package["name"], package))
    matches = [package for _, _, package in sorted(ranked, key=lambda item: item[:2])]
    if not matches:
        matches = _partial_package_matches(query, catalog)
    return [
        {**package, "kind": "external_package", "guide_command": f"ep skills guide {shlex.quote(package['name'])}"}
        for package in matches[:limit]
    ]


def _section_match(skill: dict, query: _SearchQuery) -> dict | None:
    """Find query terms shared by a Markdown heading and text underneath it."""
    for doc in _read_skill_files(skill):
        headings = []
        fence = None
        for number, line in enumerate(doc["content"].splitlines(), 1):
            text = line.strip()
            delimiter = re.match(r"^(`{3,}|~{3,})", text)
            if delimiter:
                marker = delimiter[1]
                if fence is None:
                    fence = marker
                elif marker.startswith(fence) and text == marker:
                    fence = None
                continue
            if fence or not text:
                continue
            heading = re.match(r"^(#{1,6})\s+(.+)", text)
            if heading:
                level = len(heading[1])
                headings = [h for h in headings if h[0] < level]
                remaining = headings[-1][2] if headings else query.stems
                remaining = remaining.difference(query.stem(w) for w in _words(heading[2]))
                headings.append((level, heading[2], remaining))
                continue
            if headings:
                remaining = headings[-1][2]
                if len(remaining) < len(query.stems) and remaining.issubset(query.stem(w) for w in _words(text)):
                    title = " / ".join(label for _, label, _ in headings)
                    return {"path": doc["path"], "line": number, "text": f"{title} — {text}"[:360]}
    return None


def matching_skills(search: _SearchQuery, limit: int, *, snippets: bool = False) -> list[dict]:
    q = search.text
    ranked = []
    bundles = _skills()
    for skill in bundles:
        name, description = skill["name"].casefold(), skill["description"].casefold()
        searchable_files = _searchable_files(skill)
        body = "\n".join(searchable_files.values()).casefold()
        if q == name:
            rank, match = 0, "exact_name"
        elif q in name:
            rank, match = 1, "name"
        elif search.matches(name):
            rank, match = 2, "name"
        elif q in description:
            rank, match = 3, "description"
        elif search.matches(description):
            rank, match = 4, "description"
        elif q in body:
            rank, match = 5, "content"
        elif any(search.matches(line) for line in body.splitlines()):
            rank, match = 6, "content"
        else:
            continue
        row = {"name": skill["name"], "description": skill["description"], "match": match}
        row["show_command"] = _show_command(skill["name"], "--reference", "SKILL.md")
        if snippets:
            row["snippet"] = _find_snippet(skill, searchable_files, search, literal=q in body)
        ranked.append((rank, skill["name"], row))
    ranked.sort(key=lambda item: (item[0], item[1]))
    results = [row for _, _, row in ranked[:limit]]
    if not results and len(search.stems) >= 2:
        for skill in bundles:
            section = _section_match(skill, search)
            if section:
                command = shlex.join(["ep", "skills", "show", skill["name"], "--reference", section["path"]])
                row = {"name": skill["name"], "description": skill["description"],
                       "match": "section", "show_command": command}
                if snippets:
                    row["snippet"] = {**section, "show_command": command}
                results.append(row)
                if len(results) == limit:
                    break
    # A sentence in a skill overview can match the entire brief. Keep
    # the runnable design reachable even when that happens. Preserve
    # direct name, description, section and unrelated content matches.
    content_only = bool(results) and all(row["match"] == "content" for row in results)
    if not results or content_only:
        suggestion = _randomization_match(search, bundles, snippets, require_policy=content_only)
        if suggestion:
            others = [row for row in results if row["name"] != suggestion["name"]]
            return [suggestion, *others][:limit]
    return results


def _randomization_match(search, bundles, snippets, *, require_policy=False):
    """Offer a runnable reference for a recognized design brief."""
    from .randomization import guide_skill, suggested_guide

    best = suggested_guide(search, require_policy=require_policy)
    if not best:
        return None
    name = guide_skill(best["design"])
    skill = next((s for s in bundles if s["name"] == name), None)
    if not skill:
        return None
    resource = f"references/{best['design']}.md"
    path = skill["path"] / resource
    if not path.is_file():
        return None
    row = {"name": name, "description": skill["description"], "match": "partial",
           "matched_terms": best["matched_terms"], "show_command": best["show_command"]}
    if snippets:
        row["snippet"] = _find_snippet(
            skill, {path: path.read_text(encoding="utf-8")},
            _SearchQuery(best["brief"]), literal=True,
        )
    return row


@skills.command("search")
@click.argument("terms", nargs=-1, required=True, metavar="QUERY...")
@click.option("--limit", type=click.IntRange(1, 50), default=10, show_default=True,
              help="Maximum matches in each of the skill and package lists.")
@click.option("--human", is_flag=True, help="Print readable text instead of JSON.")
@click.option("--snippets", is_flag=True, help="Include a matching passage with source file and line number.")
def search_skills(terms: tuple[str, ...], limit: int, human: bool, snippets: bool):
    """Search bundled skills and public research packages by name or method.

    A recognized randomization brief may return a partial
    example. Check matched_terms and compare the recipe with the brief.
    """
    query = " ".join(terms)
    if not query.strip():
        error("USAGE_ERROR", "Enter a search term.", "For example: ep skills search survey piping", EXIT_USAGE)
    search = _SearchQuery(query)
    results = matching_skills(search, limit, snippets=snippets)
    packages = _package_matches(search, limit)
    if human:
        if not results and not packages:
            click.echo("No matching EDSL skills or research packages found.")
        for item in results:
            click.echo(f"{item['name']} [{item['match']}] — {item['description']}")
            if item.get("show_command"):
                click.echo(f"  fetch: {item['show_command']}")
            if item.get("snippet"):
                snippet = item["snippet"]
                click.echo(f"  {snippet['path']}:{snippet['line']}: {snippet['text']}")
            passage_command = (item.get("snippet") or {}).get("show_command")
            if passage_command and passage_command != item.get("show_command"):
                click.echo(f"  passage: {passage_command}")
        for package in packages:
            click.echo(f"{package['name']} [external package] — {package['description']}")
            click.echo(f"  Workflow: {package['guide_command']} ({package['guide_url']})")
            click.echo(f"  After installation: {package['installed_guide_command']}")
            if "installed_next_command" in package:
                click.echo(f"  In a project: {package['installed_next_command']}")
            click.echo(f"  README: {package['readme_url']}")
    else:
        output({"query": query, "results": results, "packages": packages})


def _catalog_package(name: str) -> dict | None:
    return next((p for p in _package_catalog() if p["name"].casefold() == name.casefold()), None)


# Earlier names still resolve, so saved prompts and installed copies keep working.
LEGACY_NAMES = {"edsl-harness": "expectedparrot"}
ROUTER = "expectedparrot"


def _canonical_name(name: str) -> str:
    name = name.removeprefix("edsl:")
    return LEGACY_NAMES.get(name, name)


def _bundled_skill(name: str) -> dict | None:
    canonical = _canonical_name(name)
    return next((s for s in _skills() if s["name"] == canonical), None)


@skills.command("guide")
@click.argument("name")
@click.option("--human", is_flag=True, help="Print the workflow guide as Markdown.")
def package_guide(name: str, human: bool):
    """Read a bundled skill overview or a public package's workflow guide."""
    package = _catalog_package(name)
    if package is not None:
        _show_package_guide(package, human)
        return
    skill = _bundled_skill(name)
    if skill is None:
        error("PACKAGE_NOT_FOUND", f"No public package or bundled skill named '{name}'.",
              "Use 'ep skills search <method>' to find its catalog name.", EXIT_NOT_FOUND)
    content = (skill["path"] / "SKILL.md").read_text(encoding="utf-8")
    if human:
        click.echo(content, nl=not content.endswith("\n"))
    else:
        output({"name": skill["name"], "content": content,
                "show_command": f"ep skills show {skill['name']}"})


@click.command("guide")
@click.argument("name", required=False, default=ROUTER)
@click.option("--human", is_flag=True, help="Print the guide as Markdown.")
@click.pass_context
def guide(ctx, name: str, human: bool):
    """Start here: read the Expected Parrot guide, or another skill's or package's guide.

    With no NAME this prints the expectedparrot overview, which routes each
    kind of task to the right command or skill. NAME works as in 'ep skills guide'.

    \b
    Examples:
      ep guide
      ep guide --human
      ep guide edsl-shared-state
    """
    ctx.invoke(package_guide, name=name, human=human)


def _show_package_guide(package: dict, human: bool):
    url = package["guide_url"]
    try:
        response = requests.get(url, timeout=20)
        response.raise_for_status()
        content = response.content.decode("utf-8")
        if not content.strip():
            raise ValueError("Empty document")
    except (requests.RequestException, ValueError) as exc:
        error("REMOTE_ERROR", f"Could not read the workflow guide for {package['name']}: {exc}",
              f"Check the guide at {url} and retry.", EXIT_REMOTE)
    if human:
        click.echo(content, nl=not content.endswith("\n"))
    else:
        data = {"name": package["name"], "guide_url": url, "content": content,
                "installed_guide_command": package["installed_guide_command"]}
        if "installed_next_command" in package:
            data["installed_next_command"] = package["installed_next_command"]
        output(data)


@skills.command("show")
@click.argument("name")
@click.option("--reference", "reference_path", help="Return one linked reference by its bundle-relative path.")
@click.option("--script", "script_path", help="Return one bundled script by its bundle-relative path.")
@click.option("--json", "json_output", is_flag=True, help="Return the JSON envelope instead of Markdown.")
@click.option("--human", is_flag=True, hidden=True, help="Markdown is the default; accepted for older prompts.")
@click.option("--html", "html_output", is_flag=True, help="Render linked skill Markdown to a temporary HTML file and open it.")
def show_skill(name: str, reference_path: str | None, script_path: str | None, json_output: bool, human: bool, html_output: bool):
    """Read a bundled skill or resource, or a public package’s workflow guide.

    Prints Markdown, the form agents read guidance in; --json returns the envelope.
    """
    if sum((json_output, human, html_output)) > 1:
        error("USAGE_ERROR", "--json, --human and --html cannot be combined.", "Choose one output format.", EXIT_USAGE)
    human = not (json_output or html_output)
    skill = _bundled_skill(name)
    if skill is None:
        package = _catalog_package(name)
        if package is None:
            error("SKILL_NOT_FOUND", f"No bundled skill or public package named '{name}'.",
                  "Run 'ep skills list' or 'ep skills search <query>'.", EXIT_NOT_FOUND)
        if any(value is not None for value in (reference_path, script_path)) or html_output:
            error("USAGE_ERROR", "Resource selectors and --html require a bundled skill.",
                  f"Use 'ep skills guide {package['name']}' for its workflow.", EXIT_USAGE)
        _show_package_guide(package, human)
        return
    name = skill["name"]
    selected_options = [reference_path, script_path]
    if sum(value is not None for value in selected_options) > 1:
        error("USAGE_ERROR", "--reference and --script cannot be combined.", "Choose one skill resource.", EXIT_USAGE)
    if script_path is not None:
        scripts = {
            path.relative_to(skill["path"]).as_posix(): path
            for path in _script_paths(skill)
        }
        script = scripts.get(script_path)
        if script is None:
            available = sorted(scripts)
            error(
                "SCRIPT_NOT_FOUND",
                f"No bundled script '{script_path}' in skill '{name}'.",
                "Use 'ep skills list --routing' to see fetchable scripts.",
                EXIT_NOT_FOUND,
                details=[{"available_scripts": available}],
            )
        content = script.read_text(encoding="utf-8")
        if html_output:
            error("USAGE_ERROR", "--html cannot render a script file.", "Fetch the script as text or use --html for a skill/reference.", EXIT_USAGE)
        if human:
            click.echo(content, nl=not content.endswith("\n"))
        else:
            output({"name": name, "script": script_path, "content": content})
        return
    files = _read_skill_files(skill)
    if reference_path is not None:
        selected = next((item for item in files if item["path"] == reference_path), None)
        if selected is None:
            available = [item["path"] for item in files if item["path"] != "SKILL.md"]
            error(
                "REFERENCE_NOT_FOUND",
                f"No linked reference '{reference_path}' in skill '{name}'.",
                "Use 'ep skills list --routing' to see fetchable reference commands.",
                EXIT_NOT_FOUND,
                details=[{"available_references": available}],
            )
        files = [selected]
    root = skill["path"].resolve()
    references = {
        linked.relative_to(root).as_posix()
        for file in files
        for linked in _linked_markdown(root / file["path"], root, file["content"])
    }
    reference_commands = {path: _show_command(name, "--reference", path) for path in sorted(references)}
    data = {
        "name": skill["name"],
        "description": skill["description"],
        "files": files,
        "reference_commands": reference_commands,
    }
    if reference_path is not None:
        data["reference"] = reference_path
    if html_output:
        html_files = list(files)
        if reference_path is None:
            for script in _script_paths(skill):
                relative = script.relative_to(skill["path"]).as_posix()
                language = script.suffix.lower().lstrip(".")
                content = script.read_text(encoding="utf-8")
                html_files.append({
                    "path": relative,
                    "content": f"```{language}\n{content.rstrip()}\n```",
                })
        html_path = _render_html(skill["name"], skill["description"], html_files)
        opened = webbrowser.open_new_tab(html_path.as_uri())
        if opened:
            click.echo(f"Opened skill documentation: {html_path}")
        else:
            click.echo(f"Saved skill documentation: {html_path}\nCould not open a browser automatically; open the file path above.")
    elif human:
        click.echo(f"# {skill['name']}\n\n{skill['description']}")
        for item in files:
            click.echo(f"\n---\n\n## {item['path']}\n\n{item['content'].rstrip()}")
        for command in reference_commands.values():
            click.echo(command)
    else:
        output(data)


@skills.command("install")
@click.option("--target", required=True, type=click.Path(path_type=Path, file_okay=False), help="Directory in which to install each skill bundle.")
@click.option("--skill", "skill_names", multiple=True, help="Install only this skill; repeat to install more than one. Defaults to all bundled skills.")
@click.option("--link", is_flag=True, help="Link skill directories to this EDSL installation.")
@click.option("--executable", type=click.Path(path_type=Path, dir_okay=False),
              help="Record this ep executable in copied skills, for agents whose shell PATH lacks it.")
@click.option("--human", is_flag=True, help="Print readable text instead of JSON.")
def install_skills(target: Path, skill_names: tuple[str, ...], link: bool, executable: Path | None, human: bool):
    """Install or update selected bundled skill files under TARGET."""
    if link and executable is not None:
        error("USAGE_ERROR", "--executable applies only to copied skills.",
              "Omit --link to copy the skills, or omit --executable.", EXIT_USAGE)
    available = _skills()
    by_name = {skill["name"]: skill for skill in available}
    selected_names = list(dict.fromkeys(_canonical_name(name) for name in skill_names))
    unknown = [name for name in selected_names if name not in by_name]
    if unknown:
        error(
            "SKILL_NOT_FOUND",
            f"No bundled skill named '{unknown[0]}'.",
            "Run 'ep skills list' to see available skills, then repeat --skill for each skill to install.",
            EXIT_NOT_FOUND,
            details=[{"unknown_skills": unknown, "available_skills": sorted(by_name)}],
        )
    selected = [by_name[name] for name in selected_names] if selected_names else available

    target.mkdir(parents=True, exist_ok=True)
    for skill in selected:
        dest = target / skill["name"]
        if dest.is_symlink() and dest.readlink() == skill["path"]:
            continue
        if (dest.is_symlink() and not _is_edsl_link(dest)) or (link and dest.exists() and not dest.is_symlink()):
            error("SKILL_CONFLICT", f"Skill already exists at {dest}.",
                  "Move the existing entry to a backup directory and rerun the command.",
                  exit_code=EXIT_USAGE)
        if not link and dest.exists() and not dest.is_dir():
            error("USAGE_ERROR", f"Cannot install over non-directory: {dest}", "Choose a directory target without conflicting files.", EXIT_USAGE)

    removed = _remove_legacy_entries(target) if any(s["name"] in LEGACY_NAMES.values() for s in selected) else []
    # Replace links from an earlier install, including one in another environment. When copying,
    # the other linked skills go too, so that they stop loading alongside the copies.
    removed_links = {}
    selected_paths = {target / skill["name"]: skill["path"] for skill in selected}
    for dest in sorted(target.iterdir()):
        if _is_edsl_link(dest) and (
            not link or (dest in selected_paths and dest.readlink() != selected_paths[dest])
        ):
            removed.append(str(dest))
            removed_links[str(dest)] = str(dest.readlink())
            dest.unlink()
    installed = []
    for skill in selected:
        destination = target / skill["name"]
        if link:
            if not destination.is_symlink():
                destination.symlink_to(skill["path"], target_is_directory=True)
        elif destination.exists():
            shutil.copytree(skill["path"], destination, dirs_exist_ok=True)
        else:
            shutil.copytree(skill["path"], destination)
        if executable is not None:
            _record_executable(destination / "SKILL.md", executable)
        installed.append(str(destination))
    if link and not selected_names:
        # Clean up only links into this installation whose bundle was removed.
        for dest in target.iterdir():
            if (
                dest.is_symlink()
                and dest.name not in by_name
                and dest.readlink() == SKILLS_ROOT / dest.name
                and not (dest / "SKILL.md").exists()
            ):
                dest.unlink()
    if human:
        click.echo(f"Installed {len(installed)} skills into {target.resolve()}")
        for path in removed:
            click.echo(f"Removed earlier skill {path}")
        for path in installed:
            click.echo(f"- {path}")
    else:
        output({"target": str(target.resolve()), "installed": installed, "removed": removed,
                "removed_links": removed_links})


def _is_edsl_link(entry: Path) -> bool:
    """Whether ``entry`` links to the same-named skill in some EDSL package."""
    if not entry.is_symlink():
        return False
    source = entry.readlink()
    return source.name == entry.name and source.parts[-3:-1] == ("edsl", "skills")


def _remove_legacy_entries(target: Path) -> list[str]:
    """Remove earlier EDSL installs of a renamed skill, leaving anything else in place."""
    removed = []
    for old_name in LEGACY_NAMES:
        entry = target / old_name
        if entry.is_symlink():
            # A link is ours if it pointed into some EDSL skills directory.
            if entry.readlink().parent.name == "skills" and entry.readlink().name == old_name:
                entry.unlink()
                removed.append(str(entry))
        elif entry.is_dir():
            skill_file = entry / "SKILL.md"
            if skill_file.is_file() and re.search(
                rf"^name:\s*{re.escape(old_name)}\s*$", skill_file.read_text(encoding="utf-8"), re.M
            ):
                shutil.rmtree(entry)
                removed.append(str(entry))
    return removed


def _record_executable(skill_file: Path, executable: Path) -> None:
    path = executable.expanduser().absolute()
    note = (
        f"\n## This installation\n\nRun `ep` as shown above. Only if the `ep` command is not found, "
        f"use this installation's full path, `{path}`, in its place. Write the path into each "
        "command directly rather than through a shell variable.\n"
    )
    skill_file.write_text(skill_file.read_text(encoding="utf-8").rstrip("\n") + "\n" + note, encoding="utf-8")
