"""Rank EDSL guidance, configured playbooks and saved objects together."""

from __future__ import annotations

import hashlib
import json
import math
import sys
import re
import shlex
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import time
from uuid import UUID

import click
from platformdirs import user_cache_path, user_config_path

from edsl.cli_commands.objects import TIME_FILTERS, object_search_options
from edsl.cli_commands.playbooks import _identifier
from edsl.cli_shared import output, private_output
from edsl.skills.cli import _package_catalog, _SearchQuery, _words, matching_skills


DEFAULT_COLLECTION = "johnjhorton/research-agent"
KINDS = ("skill", "package", "playbook", "object")


def _config_path():
    return user_config_path("edsl") / "search-sources.json"


def _source_id(value):
    try:
        return str(UUID(value))
    except ValueError:
        if re.fullmatch(r"[\w.-]+/[\w-]+", value):
            return value
    raise click.UsageError(f"Expected an owner/alias or UUID, got {value!r}.")


def _sources(collections, playbooks):
    return {
        "collections": list(dict.fromkeys(_source_id(v) for v in collections)),
        "playbooks": list(dict.fromkeys(_source_id(v) for v in playbooks)),
    }


def _configured():
    path = _config_path()
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
        for field in ("collections", "playbooks"):
            if not isinstance(config[field], list) or not all(
                isinstance(v, str) for v in config[field]
            ):
                raise ValueError(f"{field} must be a list of identifiers")
        return _sources(config["collections"], config["playbooks"])
    except FileNotFoundError:
        return _sources([DEFAULT_COLLECTION], [])
    except (KeyError, ValueError, OSError, TypeError) as exc:
        raise click.UsageError(
            f"Cannot read {path}: {exc}. Use 'ep search-sources --reset' to restore the default."
        ) from exc


def source_options(func):
    func = click.option(
        "--playbook",
        multiple=True,
        metavar="OWNER/ALIAS|UUID",
        help="Include this individual prompt. Repeat to include more.",
    )(func)
    return click.option(
        "--collection",
        multiple=True,
        metavar="OWNER/ALIAS|UUID",
        help="Include prompts from this collection. Repeat to include more.",
    )(func)


def _reason(exc):
    # Coop exceptions append lengthy boilerplate after the first line.
    return next(iter(str(exc).splitlines()), type(exc).__name__)


def _source_metadata(coop, kind, identifier, refresh):
    # Membership and descriptions can be private and differ by account or server.
    key = hashlib.sha256(
        f"{coop.api_url}\0{coop.api_key}\0{kind}\0{identifier}".encode()
    ).hexdigest()
    cache = user_cache_path("edsl") / "discovery" / f"{key}.json"
    if not refresh:
        try:
            if 0 <= time.time() - cache.stat().st_mtime < 300:
                rows = json.loads(cache.read_text(encoding="utf-8"))
                if isinstance(rows, list) and all(
                    isinstance(r, dict) and r.get("uuid") for r in rows
                ):
                    return rows, []
        except (OSError, ValueError):
            pass
    if kind == "playbook":
        row = coop.get_metadata(_identifier(identifier))
        if row.get("object_type") != "prompt":
            raise ValueError("The configured playbook is not a Prompt")
        rows, warnings = [row], []
    else:
        collection = coop.pull(
            _identifier(identifier), expected_object_type="collection"
        )
        ids = [m.object_uuid for m in collection if m.object_type == "prompt"]
        rows, warnings = [], []
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(coop.get_metadata, uid) for uid in ids]
            for uid, future in zip(ids, futures):
                try:
                    row = future.result()
                    if row["object_type"] != "prompt":
                        raise ValueError("Expected a Prompt")
                    rows.append(row)
                except Exception as exc:
                    warnings.append(
                        f"{identifier}: could not read member {uid}: {_reason(exc)}"
                    )
    if not warnings:
        try:
            with private_output(cache) as temp:
                temp.write_text(json.dumps(rows), encoding="utf-8")
        except OSError:
            pass  # Searching also works in a read-only environment.
    return rows, warnings


def _remote_hit(row, kind, source):
    uid = str(row["uuid"])
    name = row.get("alias") or uid
    qualified = (
        f"{row['owner_username']}/{name}"
        if row.get("owner_username") and row.get("alias")
        else uid
    )
    if kind == "playbook" and qualified != uid:
        command = ["ep", "playbooks", "show", qualified]
    else:
        command = ["ep", "inspect", uid, "--type", row["object_type"]]
    return {
        "kind": kind,
        "name": name,
        "source": source,
        "description": row.get("description") or "",
        "next_command": shlex.join(command),
        "uuid": uid,
        "identifier": qualified,
        "object_type": row["object_type"],
    }


def _objects(coop, query, community, limit):
    # The list API searches descriptions and UUIDs. Resolve exact aliases separately.
    from edsl.coop.exceptions import CoopServerResponseError

    exact = None
    if re.fullmatch(r"[\w.-]+/[\w-]+", query) or re.fullmatch(
        r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", query
    ):
        identifier = query
    elif re.fullmatch(r"[\w-]+", query):
        identifier = f"{coop.get_profile()['username']}/{query}"
    else:
        identifier = None
    if identifier:
        try:
            exact = coop.get_metadata(_identifier(identifier))
        except CoopServerResponseError as exc:
            if "not found" not in _reason(exc).lower():
                raise
    if exact and exact["object_type"] != "prompt":
        yield _remote_hit(exact, "object", "Expected Parrot")
    scopes = [False, True] if community else [False]
    for public in scopes:
        rows = coop.list(search_query=query, community=public, page=1, page_size=limit)
        for obj in rows:
            row = dict(obj)
            if row["object_type"] != "prompt":
                yield _remote_hit(
                    row,
                    "object",
                    "community objects" if public else "my and shared objects",
                )


def _rank(query, hits, limit):
    """Use document frequency so specific terms outweigh common research words."""
    filler = "am are be can could do does how i is it me my our should the us we what whether would"
    keywords = query.stems - {query.stem(word) for word in filler.split()}
    documents = []
    frequency = Counter()
    for hit in hits:
        aliases = [hit["name"], hit.get("identifier", ""), hit.get("uuid", "")]
        labels = set(
            query.stem(w) for w in _words(" ".join(aliases + hit.get("methods", [])))
        )
        terms = labels | {query.stem(w) for w in _words(hit["description"])}
        frequency.update(terms)
        documents.append((hit, labels, terms, aliases))
    result = []
    for hit, labels, terms, aliases in documents:
        overlap = terms & keywords
        exact = query.text in (alias.casefold() for alias in aliases)
        method_match = any(
            query.words == _words(method) for method in hit.get("methods", [])
        )
        # A long brief often shares incidental verbs with unrelated descriptions.
        # Keep a lone matching term if it names the resource or is distinctive.
        if (
            len(keywords) > 1
            and len(overlap) == 1
            and not (exact or method_match or hit.get("body_match"))
        ):
            term = next(iter(overlap))
            if frequency[term] > 2 and term not in {
                query.stem(w) for w in _words(hit["name"])
            }:
                continue
        score = sum(
            (2 if w in labels else 1)
            * (1 + math.log((1 + len(documents)) / (1 + frequency[w])))
            for w in sorted(overlap)
        )
        # Allow inflections such as "survey" for "edsl-surveys".
        short_skill_match = (
            hit["kind"] == "skill"
            and bool(keywords)
            and keywords == {
                query.stem(word) for word in _words(hit["name"].removeprefix("edsl-"))
            }
        )
        if exact:
            score += 1000
        elif method_match or short_skill_match:
            score += 20
        elif not overlap and not hit.get("body_match"):
            continue
        result.append((score, hit))
    result.sort(key=lambda item: (-item[0], item[1]["kind"], item[1]["name"]))
    return [
        {k: v for k, v in row.items() if k not in ("methods", "body_match")}
        for _, row in result[:limit]
    ]


def discover(text, kinds, sources, community, limit, refresh):
    from edsl.coop import Coop

    query = _SearchQuery(text)
    hits, warnings = [], []
    if "skill" in kinds:
        for skill in matching_skills(query, 50, snippets=True):
            name = skill["name"]
            snippet = skill.get("snippet") or {}
            command = skill["show_command"]
            if skill["match"] == "content":
                command = snippet.get("show_command", command)
            hits.append(
                {
                    "kind": "skill",
                    "name": name,
                    "source": "edsl.skills",
                    "description": skill["description"],
                    "body_match": True,
                    "next_command": command,
                }
            )
    if "package" in kinds:
        for package in _package_catalog():
            name = package["name"]
            hits.append(
                {
                    "kind": "package",
                    "name": name,
                    "source": "expectedparrot/directory",
                    "description": package["description"],
                    "methods": package["methods"],
                    "next_command": shlex.join(["ep", "skills", "guide", name]),
                }
            )
    remote = {}
    need_playbooks = "playbook" in kinds and any(sources.values())
    if "object" in kinds or need_playbooks:
        coop = Coop(interactive=False)
        if not coop.has_api_key:
            warnings.append(
                "Remote sources skipped. Use 'ep auth login' to include hosted playbooks and objects."
            )
        else:
            with redirect_stdout(sys.stderr):
                if need_playbooks:
                    for field, kind in (
                        ("collections", "collection"),
                        ("playbooks", "playbook"),
                    ):
                        for identifier in sources[field]:
                            try:
                                rows, missing = _source_metadata(
                                    coop, kind, identifier, refresh
                                )
                                warnings.extend(missing)
                                for row in rows:
                                    remote.setdefault(
                                        row["uuid"],
                                        _remote_hit(row, "playbook", identifier),
                                    )
                            except Exception as exc:
                                warnings.append(
                                    f"Could not search {kind} {identifier}: {_reason(exc)}"
                                )
                if "object" in kinds:
                    try:
                        for hit in _objects(coop, text, community, max(10, limit)):
                            remote.setdefault(hit["uuid"], hit)
                    except Exception as exc:
                        warnings.append(
                            f"Could not search saved objects: {_reason(exc)}"
                        )
    return _rank(query, hits + list(remote.values()), limit), warnings


def register(app, legacy_search):
    @app.command("search-sources")
    @source_options
    @click.option("--clear", is_flag=True, help="Save an empty playbook source list.")
    @click.option("--reset", is_flag=True, help="Restore the built-in default.")
    def search_sources(collection, playbook, clear, reset):
        """Show your playbook sources, or replace the complete list."""
        if sum((bool(collection or playbook), clear, reset)) > 1:
            raise click.UsageError("Choose source identifiers, --clear, or --reset.")
        path = _config_path()
        if reset:
            path.unlink(missing_ok=True)
        elif clear or collection or playbook:
            with private_output(path) as temp:
                temp.write_text(
                    json.dumps(_sources(collection, playbook), indent=2),
                    encoding="utf-8",
                )
        output({**_configured(), "path": str(path), "using_default": not path.exists()})

    @app.command("search")
    @click.argument("terms", nargs=-1)
    @object_search_options
    @source_options
    @click.option(
        "--kind",
        "kinds",
        multiple=True,
        type=click.Choice(KINDS),
        help="Search only these result kinds.",
    )
    @click.option(
        "--limit",
        type=click.IntRange(1, 50),
        default=10,
        help="Maximum ranked results.",
    )
    @click.option("--refresh", is_flag=True, help="Refresh cached playbook metadata.")
    @click.pass_context
    def search(ctx, terms, collection, playbook, kinds, limit, refresh, **options):
        """Discover EDSL resources with 'ep search WORDS'. Use --query for legacy object search."""
        explicit = {
            k
            for k in ctx.params
            if ctx.get_parameter_source(k) == click.core.ParameterSource.COMMANDLINE
        }
        if terms and explicit.intersection({*TIME_FILTERS, "sort_by", "sort_ascending", "no_total", "ownership", "text", "starred_by_me", "min_stars", "min_downloads"}):
            if explicit & {"collection", "playbook", "kinds", "limit", "refresh"}:
                raise click.UsageError("Object filters and sorting cannot be combined with discovery options.")
            return ctx.invoke(legacy_search, terms=terms, **options)
        if not terms:
            if explicit & {"collection", "playbook", "kinds", "limit", "refresh"}:
                raise click.UsageError(
                    "Supply search terms as positional text, e.g. ep search 'message testing'."
                )
            return ctx.invoke(legacy_search, **options)
        if explicit & {"query", "obj_type", "visibility", "page", "page_size"}:
            raise click.UsageError(
                "For object filters or pagination use 'ep objects search --query TEXT'."
            )
        text = " ".join(terms).strip()
        if not text:
            raise click.UsageError("Supply a non-empty query.")
        sources = (
            _sources(collection, playbook) if collection or playbook else _configured()
        )
        rows, warnings = discover(
            text, kinds or KINDS, sources, options["community"], limit, refresh
        )
        output({"query": text, "sources": sources, "results": rows}, warnings)
