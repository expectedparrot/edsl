"""KnowledgeBase: an evidence-backed, versioned record of facts about things.

A knowledge base holds typed facts (claims) about entities. Every claim cites evidence (a
source, an excerpt, when it was retrieved) and says when it was true. Nothing is ever
overwritten: corrections supersede or retract earlier claims, so the knowledge base can always
answer "why do we believe this" and "what did we believe in March".

The data is an append-only ledger of immutable JSON transactions in a directory. A
SQLite projection under ``.knowledge/`` answers queries and is rebuilt from the ledger
whenever it is missing or stale. ``knowledge.git.save("acme.ep")`` commits the ledger and
packs it into one ``.ep`` file.
"""

from __future__ import annotations

import base64
import shutil
import tempfile
import unicodedata
import weakref
from collections.abc import Callable
from pathlib import Path
from typing import Any

from edsl.base import Base

from .knowledge_base_git import KnowledgeBaseGitDescriptor, ledger_files
from .ledger.errors import KnowledgeBaseError
from .ledger.ledger import CONFIG_FILE, LEGACY_CONFIG_FILE, project_config, seeded_ids
from .ledger.ledger_api import LedgerDatabase, _now
from .ledger.ledger_diagnostics import diagnose
from .ledger.ledger_exports import (
    RESERVED_COLUMNS,
    export_ledger,
    legacy_matrix,
    projection_records,
)
from .ledger.ledger_values import ref_kind

NOW = "now"
EPIQ_CONFIG_FILE = "epiq.toml"

# LedgerDatabase methods reachable directly on a KnowledgeBase.
_DELEGATED = frozenset(
    {
        "transact",
        "define_kind",
        "create_entity",
        "define_question",
        "capture_evidence",
        "snapshot",
        "assert_claim",
        "support_claim",
        "supersede_claim",
        "set_entity_visibility",
        "add_entity_alias",
        "merge_entities",
        "set_question_visibility",
        "evolve_question",
        "assess_evidence",
        "review_claim",
        "retract_claim",
        "end_claim_validity",
        "challenge_question",
        "resolve_question_challenge",
        "record_not_found",
        "derive_claim",
        "create_proposal",
        "review_proposal",
        "record_report",
        "entities",
        "kinds",
        "questions",
        "evidence",
        "claims",
        "matrix",
        "conflicts",
        "question_challenges",
        "research_outcomes",
        "derivations",
        "proposals",
        "reports",
        "status",
    }
)


class KnowledgeBase(Base):
    """An evidence-backed, versioned record of facts about entities.

    >>> d = KnowledgeBase.example()
    >>> d.counts()["claims"]
    1
    >>> d.to_scenario_list("Company")[0]["employees"]
    12
    """

    git = KnowledgeBaseGitDescriptor()

    def __init__(
        self,
        name: str | None = None,
        *,
        path: str | Path | None = None,
        actor: str = "human:python",
        project_id: str | None = None,
        replica_id: str | None = None,
        clock: Callable[[], str] | None = None,
    ) -> None:
        """Open the knowledge base at ``path``, or create one.

        Args:
            name: Name for a new knowledge base. Required when creating one.
            path: The knowledge base's directory. Omitted, a new knowledge base is created in a
                temporary directory that is removed when the object is.
            actor: Who writes the genesis transaction, e.g. ``"human:ana"``.
            project_id, replica_id, clock: Fixed values for reproducible tests.
        """
        owned: Path | None = None
        if path is None:
            owned = Path(tempfile.mkdtemp(prefix="edsl-knowledge-"))
            path = owned / "knowledge"
        path = Path(path)
        exists = project_config(path).exists()
        if not exists and name is None:
            if owned is not None:
                shutil.rmtree(owned, ignore_errors=True)
            if (path / EPIQ_CONFIG_FILE).exists():
                raise KnowledgeBaseError(
                    "epiq_project",
                    f"{path} is an Epiq project",
                    "Use KnowledgeBase.from_epiq(path) to copy it into a knowledge base.",
                )
            raise KnowledgeBaseError(
                "knowledge_not_found",
                f"No knowledge base at {path}",
                "Create one with `ep knowledge init` or KnowledgeBase(name, path=...).",
            )
        self._db = LedgerDatabase(
            path,
            create=not exists,
            name=name,
            actor=actor,
            project_id=project_id,
            replica_id=replica_id,
            clock=clock,
        )
        self._owned_tempdir = None
        self._tempdir_cleanup = None
        if owned is not None:
            _own_tempdir(self, owned)

    # Opening and creating ---------------------------------------------------

    @classmethod
    def open(cls, path: str | Path) -> KnowledgeBase:
        """Open an existing knowledge base directory."""
        return cls(path=path)

    @classmethod
    def from_epiq(cls, source: str | Path, path: str | Path | None = None) -> KnowledgeBase:
        """Copy an Epiq ledger project into a knowledge base. The source is left unchanged.

        The transactions and artifacts are copied byte for byte, so digests and IDs
        are preserved.
        """
        source = Path(source)
        if not (source / EPIQ_CONFIG_FILE).is_file():
            raise KnowledgeBaseError("epiq_project_not_found", f"No epiq.toml in {source}")
        if path is None:
            destination = Path(tempfile.mkdtemp(prefix="edsl-knowledge-")) / "knowledge"
        else:
            destination = Path(path)
            if destination.exists() and any(destination.iterdir()):
                raise KnowledgeBaseError("knowledge_exists", f"{destination} is not empty")
        destination.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / EPIQ_CONFIG_FILE, destination / CONFIG_FILE)
        for top in ("ledger", "artifacts"):
            if (source / top).is_dir():
                shutil.copytree(source / top, destination / top)
        (destination / ".gitignore").write_text(".knowledge/\n", encoding="utf-8")
        knowledge = cls(path=destination)
        if path is None:
            _own_tempdir(knowledge, destination.parent)
        return knowledge

    # Identity ----------------------------------------------------------------

    @property
    def db(self) -> LedgerDatabase:
        """The underlying ledger, with every write and read operation."""
        return self._db

    @property
    def path(self) -> Path:
        return self._db.path

    @property
    def name(self) -> str:
        return self._db.repository.config.name

    @property
    def project_id(self) -> str:
        return self._db.repository.config.project_id

    def __getattr__(self, name: str) -> Any:
        if name in _DELEGATED:
            db = self.__dict__.get("_db")
            if db is not None:
                return getattr(db, name)
        raise AttributeError(
            f"{type(self).__name__!r} object has no attribute {name!r}"
        )

    def __dir__(self) -> list[str]:
        return sorted(set(super().__dir__()) | _DELEGATED)

    # Writing with names ------------------------------------------------------

    def kind(self, kind: str, **kwargs: Any) -> dict[str, Any]:
        """Define an entity kind, such as ``"Company"`` or ``"Person"``.

        Defining a kind that already exists writes nothing, so build scripts can
        be rerun.
        """
        if kind in self._db.kinds():
            return {"kind": kind, "unchanged": True}
        return self._db.define_kind(kind, **kwargs)

    def entity(self, kind: str, name: str, **kwargs: Any) -> dict[str, Any]:
        """Create an entity of ``kind``. Returns its ``entity_id``.

        With an ``entity_id`` that already names an entity of the same kind and
        name, writes nothing and returns it, so build scripts can be rerun.
        """
        entity_id = kwargs.get("entity_id")
        if entity_id is not None:
            for existing in self._db.entities(kind=kind):
                if existing["entity_id"] == entity_id and existing["name"] == name:
                    return {"entity_id": entity_id, "unchanged": True}
        return self._db.create_entity(kind, name, **kwargs)

    def question(
        self,
        name: str,
        kind: str,
        value_type: str,
        *,
        label: str | None = None,
        cardinality: str | None = None,
        definition: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Define a typed field for entities of ``kind``.

        ``value_type`` is one of String, URL, Image, Date, DateTime, Year,
        Interval[Date], Int, Float, Probability, Bool, Json, Enum[a,b], Quantity[unit],
        Distribution[...] or Ref[Kind]. ``cardinality`` is "one" (default) or "many".
        """
        if name in RESERVED_COLUMNS:
            raise KnowledgeBaseError(
                "reserved_question_name",
                f"{name!r} is reserved for the entity in records and exports",
            )
        definition = dict(definition or {})
        if label is not None:
            definition["label"] = label
        if cardinality is not None:
            definition["cardinality"] = cardinality
        # The same definition again writes nothing, so build scripts can be rerun;
        # a second, different definition of the name is still recorded (and shows
        # up as a conflict).
        for existing in self._db.questions(kind=kind):
            if (
                existing["name"] == name
                and kwargs.get("question_id") in (None, existing["question_id"])
                and existing["value_type"] == value_type
                and all(
                    existing["definition"].get(k) == v for k, v in definition.items()
                )
            ):
                return {"question_id": existing["question_id"], "unchanged": True}
        return self._db.define_question(
            name, kind, value_type, definition=definition, **kwargs
        )

    def record(
        self,
        subject: str,
        question: str,
        value: Any,
        *,
        kind: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Record evidence and the claim it supports, in one transaction.

        ``subject`` and ``question`` are IDs or names (``kind`` disambiguates). The
        remaining keywords are those of :meth:`LedgerDatabase.record`: valid_from,
        source_title, source_type, url, retrieved_at and excerpt are required.
        """
        subject_id = self.entity_id(subject, kind=kind)
        subject_kind = self._entity(subject_id)["kind"]
        question_id = self.question_id(question, kind=subject_kind)
        value = self._resolve_references(question_id, value)
        return self._db.record(subject_id, question_id, value, **kwargs)

    def _resolve_references(self, question_id: str, value: Any) -> Any:
        """For a Ref[Kind] question, turn entity names in ``value`` into IDs."""
        question = next(
            q for q in self._db.questions() if q["question_id"] == question_id
        )
        target = ref_kind(str(question["value_type"]))
        if target is None:
            return value
        if isinstance(value, list):
            return [
                self.entity_id(item, kind=target) if isinstance(item, str) else item
                for item in value
            ]
        return self.entity_id(value, kind=target) if isinstance(value, str) else value

    def entity_id(self, name_or_id: str, *, kind: str | None = None) -> str:
        """Resolve an entity ID, name or alias to its ID.

        Names and aliases match ignoring case and repeated spaces. An entity that was
        merged into another resolves to the entity it was merged into.
        """
        entities = self._db.entities(kind=kind)
        by_id = {entity["entity_id"]: entity for entity in entities}
        if name_or_id in by_id:
            return by_id[name_or_id]["merged_into"] or name_or_id
        wanted = _name_key(name_or_id)
        matches = [
            entity
            for entity in entities
            if _name_key(entity["name"]) == wanted
            or any(_name_key(alias) == wanted for alias in entity.get("aliases", []))
        ]
        resolved = {entity["merged_into"] or entity["entity_id"] for entity in matches}
        if len(resolved) == 1:
            return resolved.pop()
        return self._one(matches, "entity_id", "entity", name_or_id, kind)

    def question_id(self, name_or_id: str, *, kind: str | None = None) -> str:
        """Resolve a question name to its ID."""
        questions = self._db.questions(kind=kind)
        for question in questions:
            if question["question_id"] == name_or_id:
                return name_or_id
        matches = [question for question in questions if question["name"] == name_or_id]
        return self._one(matches, "question_id", "question", name_or_id, kind)

    @staticmethod
    def _one(
        matches: list[dict[str, Any]],
        key: str,
        noun: str,
        name: str,
        kind: str | None,
    ) -> str:
        scope = f" of kind {kind}" if kind else ""
        if not matches:
            raise KnowledgeBaseError(f"{noun}_not_found", f"No {noun}{scope} named {name!r}")
        if len(matches) > 1:
            raise KnowledgeBaseError(
                f"ambiguous_{noun}",
                f"{len(matches)} {noun}s{scope} are named {name!r}",
                f"Pass the {key} or a kind.",
            )
        return matches[0][key]

    def _entity(self, entity_id: str) -> dict[str, Any]:
        for entity in self._db.entities():
            if entity["entity_id"] == entity_id:
                return entity
        raise KnowledgeBaseError("entity_not_found", f"No entity {entity_id}")

    # Reading ------------------------------------------------------------------

    def counts(self) -> dict[str, int]:
        """How many kinds, entities, questions, evidence records and current claims."""
        return {
            "kinds": len(self._db.kinds()),
            "entities": len(self._db.entities()),
            "questions": len(self._db.questions()),
            "evidence": len(self._db.evidence()),
            "claims": len(self._db.claims()),
        }

    def doctor(self, *, rebuild: bool = False) -> dict[str, Any]:
        """Check the ledger's integrity and the projection's freshness."""
        return diagnose(self.path, rebuild=rebuild)

    def export(
        self,
        output: str | Path,
        export_format: str,
        *,
        kind: str | None = None,
        include_closed: bool = False,
        valid_at: str | None = None,
        known_at: str | None = None,
    ) -> Path:
        """Write matrix-json, matrix-csv, claims-jsonl, claims-csv or html to ``output``.

        ``valid_at`` and ``known_at`` (ISO dates, timestamps or "now") are as for
        :meth:`records`; by default nothing is filtered by date.
        """
        return export_ledger(
            self._db,
            output,
            export_format,
            kind=kind,
            include_closed=include_closed,
            valid_at=_resolve_time(valid_at),
            known_at=_resolve_time(known_at),
        )

    def to_html(
        self,
        output: str | Path,
        *,
        kind: str | None = None,
        valid_at: str | None = NOW,
        known_at: str | None = None,
    ) -> Path:
        """Write a self-contained HTML explorer of the knowledge base to ``output``.

        One table per kind (or just ``kind``); clicking a value shows the claims and
        quoted evidence behind it. The page needs no server. ``valid_at`` and
        ``known_at`` are as for :meth:`records`: by default it shows what is true now.
        """
        return self.export(
            output, "html", kind=kind, valid_at=valid_at, known_at=known_at
        )

    def records(
        self,
        kind: str,
        *,
        valid_at: str | None = NOW,
        known_at: str | None = None,
    ) -> list[dict[str, Any]]:
        """One plain dict per entity of ``kind``, with its value for each field.

        Args:
            valid_at: Show what was true at this date or timestamp. Defaults to
                "now", so a claim that has ended, or starts later, is left out.
                None shows every current claim regardless of its dates.
            known_at: Show what the knowledge base recorded by this date: later claims
                and corrections are ignored. Defaults to everything recorded.

        A contested field (several claims valid at once) gives the list of values.
        """
        return projection_records(self._matrix(kind, valid_at, known_at))[0]

    def to_scenario_list(
        self, kind: str, *, valid_at: str | None = NOW, known_at: str | None = None
    ):
        """Values for each entity of ``kind``, one Scenario per entity.

        ``valid_at`` and ``known_at`` are as for :meth:`records`.
        """
        from edsl.scenarios import Scenario, ScenarioList

        records, codebook = projection_records(self._matrix(kind, valid_at, known_at))
        return ScenarioList(
            [Scenario(record, name=record["entity_name"]) for record in records],
            codebook=codebook,
        )

    def to_agent_list(
        self, kind: str, *, valid_at: str | None = NOW, known_at: str | None = None
    ):
        """Values for each entity of ``kind``, one Agent per entity, as traits.

        ``valid_at`` and ``known_at`` are as for :meth:`records`.
        """
        from edsl.agents import Agent, AgentList

        records, codebook = projection_records(self._matrix(kind, valid_at, known_at))
        codebook = {
            key: value for key, value in codebook.items() if key != "entity_name"
        }
        return AgentList(
            [
                Agent(
                    name=record["entity_name"],
                    traits={k: v for k, v in record.items() if k != "entity_name"},
                    codebook=codebook,
                )
                for record in records
            ],
            codebook=codebook,
        )

    def _matrix(
        self, kind: str, valid_at: str | None, known_at: str | None
    ) -> dict[str, Any]:
        return legacy_matrix(
            self._db,
            kind,
            valid_at=_resolve_time(valid_at),
            known_at=_resolve_time(known_at),
        )

    # Serialization --------------------------------------------------------------

    def to_dict(self, add_edsl_version: bool = True) -> dict[str, Any]:
        """The whole ledger: text files verbatim, artifacts base64-encoded."""
        files: dict[str, str] = {}
        artifacts: dict[str, str] = {}
        for name in ledger_files(self.path):
            content = (self.path / name).read_bytes()
            if name.startswith("artifacts/"):
                artifacts[name] = base64.b64encode(content).decode("ascii")
            else:
                files[CONFIG_FILE if name == LEGACY_CONFIG_FILE else name] = content.decode("utf-8")
        data: dict[str, Any] = {
            "name": self.name,
            "files": files,
            "artifacts": artifacts,
        }
        if add_edsl_version:
            from edsl import __version__

            data["edsl_version"] = __version__
            data["edsl_class_name"] = "KnowledgeBase"
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any], path: str | Path | None = None) -> KnowledgeBase:
        """Rebuild a knowledge base from :meth:`to_dict`, in ``path`` or a temporary directory.

        Every transaction's digest is checked when the knowledge base opens.
        """
        owned = path is None
        root = (
            Path(tempfile.mkdtemp(prefix="edsl-knowledge-")) / "knowledge"
            if owned
            else Path(path)
        )
        if root.exists() and any(root.iterdir()):
            raise KnowledgeBaseError("knowledge_exists", f"{root} is not empty")
        entries = [(name, text.encode("utf-8")) for name, text in data["files"].items()]
        entries += [
            (name, base64.b64decode(content))
            for name, content in data.get("artifacts", {}).items()
        ]
        if LEGACY_CONFIG_FILE in data["files"] and CONFIG_FILE in data["files"]:
            raise KnowledgeBaseError("ambiguous_project", "Multiple project configurations")
        for name, content in entries:
            relative = Path(CONFIG_FILE if name == LEGACY_CONFIG_FILE else name)
            if relative.is_absolute() or ".." in relative.parts:
                raise KnowledgeBaseError(
                    "invalid_knowledge", f"Unsafe path in knowledge base data: {name}"
                )
            if relative.parts[0] not in {CONFIG_FILE, "ledger", "artifacts"}:
                raise KnowledgeBaseError(
                    "invalid_knowledge", f"Unexpected file in knowledge base data: {name}"
                )
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        (root / ".gitignore").write_text(".knowledge/\n", encoding="utf-8")
        knowledge = cls(path=root)
        knowledge._db.repository.validate()
        if owned:
            _own_tempdir(knowledge, root.parent)
        return knowledge

    @classmethod
    def example(cls) -> KnowledgeBase:
        """A knowledge base with one company and one evidence-backed claim.

        IDs and timestamps are fixed, so ``to_dict`` gives the same result every time.
        """
        with seeded_ids("edsl-knowledge-example", 1767225600000):
            knowledge = cls(
                "Example knowledge base",
                project_id="prj_example",
                replica_id="rep_example",
                clock=lambda: "2026-01-01T00:00:00Z",
            )
            knowledge.kind("Company")
            acme = knowledge.entity("Company", "Acme", entity_id="ent_acme")["entity_id"]
            employees = knowledge.question(
                "employees",
                "Company",
                "Int",
                label="Employees",
                question_id="q_employees",
            )["question_id"]
            knowledge.record(
                acme,
                employees,
                12,
                valid_from="2026-01-01",
                source_title="Acme company profile",
                source_type="web",
                url="https://example.com/acme",
                retrieved_at="2026-01-01",
                excerpt="Acme has 12 employees.",
                source_id="src_acme_profile",
                evidence_id="evd_acme_profile",
                claim_id="clm_acme_employees",
            )
        knowledge._db._clock = _now  # later writes get real timestamps
        return knowledge

    def code(self) -> str:
        return f"KnowledgeBase.from_dict({self.to_dict(add_edsl_version=False)!r})"

    def _eval_repr_(self) -> str:
        return self.code()

    def _summary_repr(self) -> str:
        counts = self.counts()
        return (
            f"KnowledgeBase({self.name!r}, {counts['entities']} entities, "
            f"{counts['claims']} claims)"
        )

    def __repr__(self) -> str:
        return self._summary_repr()

    def __str__(self) -> str:
        return self._summary_repr()


def _resolve_time(value: str | None) -> str | None:
    """Turn "now" into the current UTC timestamp; pass other values through."""
    return _now() if value == NOW else value


def _name_key(value: str) -> str:
    """Compare names as the ledger does: NFKC, case-folded, single-spaced."""
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _own_tempdir(knowledge: KnowledgeBase, directory: Path) -> None:
    """Remove ``directory`` when ``knowledge`` is garbage-collected."""
    knowledge._owned_tempdir = directory
    knowledge._tempdir_cleanup = weakref.finalize(knowledge, shutil.rmtree, directory, True)
