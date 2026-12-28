"""Ledger-first, crash-recoverable writes for knowledge bases."""

from __future__ import annotations

import hashlib
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from ._compat import lock_file, unlock_file
from .errors import KnowledgeBaseError
from .ledger import LedgerRepository, Operation, Transaction, canonical_bytes
from .ledger_projection import LedgerProjector


def _request_digest(operations: list[Operation] | tuple[Operation, ...]) -> str:
    semantic = [
        {
            "type": operation.type,
            "version": operation.version,
            "requires": list(operation.requires),
            "payload": operation.payload,
            "metadata": operation.metadata,
        }
        for operation in operations
    ]
    return "sha256:" + hashlib.sha256(canonical_bytes(semantic)).hexdigest()


class LedgerWriter:
    """Serialize local writers while keeping the immutable ledger authoritative."""

    def __init__(self, repository: LedgerRepository, *, lock_timeout: float = 10) -> None:
        self.repository = repository
        self.projector = LedgerProjector(repository)
        self.lock_timeout = lock_timeout
        self.lock_path = repository.state_dir / "write.lock"

    def commit(
        self,
        operations: list[Operation] | tuple[Operation, ...],
        *,
        actor: str,
        recorded_at: str,
        idempotency_key: str | None = None,
        parents: list[str] | tuple[str, ...] | None = None,
        transaction_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        before_append: Callable[[], Any] | None = None,
        after_append: Callable[[Transaction], None] | None = None,
    ) -> dict[str, Any]:
        if not operations:
            raise KnowledgeBaseError("empty_transaction", "Ledger write requires at least one operation")
        request_digest = _request_digest(operations)
        with self._lock():
            self.projector.build()
            if idempotency_key:
                existing = self._idempotent_result(actor, idempotency_key, request_digest)
                if existing is not None:
                    projection = self.projector.build()
                    return {
                        "transaction": existing,
                        "projection": projection,
                        "created": False,
                    }
            transaction_metadata = dict(metadata or {})
            if "request_digest" in transaction_metadata:
                raise KnowledgeBaseError(
                    "reserved_metadata", "request_digest is managed by the ledger writer"
                )
            transaction_metadata["request_digest"] = request_digest
            transaction = Transaction.create(
                self.repository.config.project_id,
                self.repository.config.replica_id,
                actor,
                operations,
                recorded_at=recorded_at,
                parents=self.repository.frontier() if parents is None else parents,
                transaction_id=transaction_id,
                idempotency_key=idempotency_key,
                metadata=transaction_metadata,
            )
            self.projector.dry_run(transaction)
            # Only retain evidence after validation, before the ledger can refer to it.
            if before_append is not None:
                before_append()
            created = self.repository.append(transaction)
            if after_append is not None:
                after_append(transaction)
            projection = self.projector.build()
            return {
                "transaction": transaction,
                "projection": projection,
                "created": created,
            }

    def _idempotent_result(
        self, actor: str, idempotency_key: str, request_digest: str
    ) -> Transaction | None:
        matches = [
            transaction
            for transaction in self.repository.transactions()
            if transaction.actor == actor and transaction.idempotency_key == idempotency_key
        ]
        if len(matches) > 1:
            raise KnowledgeBaseError(
                "duplicate_idempotency_key",
                f"Multiple transactions use idempotency key {idempotency_key!r} for {actor}",
            )
        if not matches:
            return None
        existing = matches[0]
        if existing.metadata.get("request_digest") != request_digest:
            raise KnowledgeBaseError(
                "idempotency_conflict",
                f"Idempotency key {idempotency_key!r} was used for another request",
            )
        return existing

    @contextmanager
    def _lock(self) -> Iterator[None]:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        deadline = time.monotonic() + self.lock_timeout
        try:
            while True:
                try:
                    lock_file(descriptor, blocking=False)
                    break
                except BlockingIOError as error:
                    if time.monotonic() >= deadline:
                        raise KnowledgeBaseError(
                            "ledger_write_locked",
                            f"Timed out waiting for project writer lock: {self.lock_path}",
                        ) from error
                    time.sleep(0.01)
            yield
        finally:
            try:
                unlock_file(descriptor)
            finally:
                os.close(descriptor)
