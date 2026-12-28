"""Valid-time and transaction-time views over claims."""

from pathlib import Path

import pytest

from edsl.knowledge.ledger.ledger_api import LedgerDatabase


class Clock:
    def __init__(self, now: str) -> None:
        self.now = now

    def __call__(self) -> str:
        return self.now


EVIDENCE = {
    "source_type": "web",
    "url": "https://example.test/ada",
    "retrieved_at": "2025-01-02",
}


@pytest.fixture
def career(tmp_path: Path):
    """Ada works at Acme from 2025, leaves on 2026-03-01 and joins Beta that day.

    Recorded in three sittings: Acme in January 2025, the move in March 2026.
    """
    clock = Clock("2025-01-05T09:00:00Z")
    db = LedgerDatabase(
        tmp_path / "ada",
        create=True,
        name="Ada",
        project_id="prj_ada",
        replica_id="rep_ada",
        clock=clock,
    )
    db.define_kind("Person")
    ada = db.create_entity("Person", "Ada")["entity_id"]
    employer = db.define_question("employer", "Person", "String")["question_id"]
    acme = db.record(
        ada,
        employer,
        "Acme",
        valid_from="2025-01-01",
        source_title="Profile",
        excerpt="Ada works at Acme.",
        **EVIDENCE,
    )["claim_id"]
    clock.now = "2026-03-02T09:00:00Z"
    db.end_claim_validity(acme, "2026-03-01", "Left Acme")
    beta = db.record(
        ada,
        employer,
        "Beta",
        valid_from="2026-03-01",
        source_title="Announcement",
        excerpt="Ada has joined Beta.",
        **EVIDENCE,
    )["claim_id"]
    return db, clock, acme, beta


def values(claims):
    return [claim["value"] for claim in claims]


def test_valid_at_shows_what_was_true_then(career) -> None:
    db, _, acme, _ = career
    assert values(db.claims(valid_at="2025-06-01")) == ["Acme"]
    assert values(db.claims(valid_at="2026-03-01")) == ["Beta"]  # valid_to is exclusive
    assert values(db.claims(valid_at="2026-02-28T23:59:59Z")) == ["Acme"]
    assert values(db.claims(valid_at="2024-12-31")) == []
    every = db.claims()
    assert values(every) == ["Acme", "Beta"]
    assert {c["claim_id"]: c["valid_to"] for c in every}[acme] == "2026-03-01"


def test_known_at_shows_what_was_recorded_then(career) -> None:
    db = career[0]
    then = db.claims(known_at="2025-12-31")
    assert values(then) == ["Acme"]
    assert then[0]["valid_to"] is None  # the end was recorded later
    assert values(db.claims(known_at="2025-12-31", valid_at="2026-06-01")) == ["Acme"]
    assert values(db.claims(known_at="2026-12-31", valid_at="2026-06-01")) == ["Beta"]


def test_known_at_replays_corrections(career) -> None:
    db, clock, acme, _ = career
    clock.now = "2026-04-01T09:00:00Z"
    evidence = db.capture_evidence(
        source_title="Correction",
        source_type="web",
        url="https://example.test/fix",
        retrieved_at="2026-04-01",
        excerpt="Ada worked at Acme Labs, not Acme.",
    )["evidence_id"]
    db.supersede_claim(
        acme, "Acme Labs", valid_from="2025-01-01", evidence_ids=[evidence], reason="Wrong name"
    )

    assert values(db.claims(valid_at="2025-06-01")) == ["Acme Labs"]
    before = db.claims(valid_at="2025-06-01", known_at="2026-03-15")
    assert values(before) == ["Acme"] and before[0]["closed"] is None
    closed = db.claims(include_closed=True, valid_at="2025-06-01")
    assert {c["value"]: c["closed"] for c in closed} == {"Acme": "superseded", "Acme Labs": None}


def test_matrix_cutoffs_and_entities_created_later(career) -> None:
    db, clock, _, _ = career
    clock.now = "2026-05-01T09:00:00Z"
    db.create_entity("Person", "Grace")

    def employers(**cutoffs):
        matrix = db.matrix("Person", **cutoffs)
        names = {e["entity_id"]: e["name"] for e in matrix["entities"]}
        return {
            names[entity]: values(claims)
            for entity, cells in matrix["cells"].items()
            for claims in cells.values()
        }

    assert employers(valid_at="2025-06-01") == {"Ada": ["Acme"], "Grace": []}
    assert employers(known_at="2026-04-01") == {"Ada": ["Acme", "Beta"]}
    assert employers() == {"Ada": ["Acme", "Beta"], "Grace": []}
