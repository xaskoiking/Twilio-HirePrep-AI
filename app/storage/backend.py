"""Minimal transactional document storage: Firestore in production, memory for tests/local runs.

All business rules live in `store.py` as pure functions passed to `transact`, so both backends
run exactly the same limit and token logic.
"""

import asyncio
import copy
from typing import Any, Callable, Protocol, TypeVar

T = TypeVar("T")
Doc = dict[str, Any]
Docs = dict[str, Doc | None]
# Receives current documents by path; returns (result, documents to write; None deletes).
# It can run more than once if a transaction is retried, so it must not have side effects.
TxFunction = Callable[[Docs], tuple[T, Docs]]


class DocumentBackend(Protocol):
    async def get(self, path: str) -> Doc | None: ...
    async def transact(self, paths: list[str], fn: TxFunction[T]) -> T: ...


class MemoryBackend:
    """Single-process backend. State is lost on restart, so outbound calling may not use it."""

    def __init__(self) -> None:
        self.docs: dict[str, Doc] = {}
        self._lock = asyncio.Lock()

    async def get(self, path: str) -> Doc | None:
        return copy.deepcopy(self.docs.get(path))

    async def transact(self, paths: list[str], fn: TxFunction[T]) -> T:
        async with self._lock:
            result, writes = fn({p: copy.deepcopy(self.docs.get(p)) for p in paths})
            for path, doc in writes.items():
                if doc is None:
                    self.docs.pop(path, None)
                else:
                    self.docs[path] = copy.deepcopy(doc)
            return result


class FirestoreBackend:
    """Cloud Firestore (Native mode) backend using optimistic transactions."""

    def __init__(self, project_id: str, client: Any | None = None) -> None:
        if client is None:
            from google.cloud import firestore

            client = firestore.AsyncClient(project=project_id)
        self._client = client

    async def get(self, path: str) -> Doc | None:
        snapshot = await self._client.document(path).get()
        return snapshot.to_dict() if snapshot.exists else None

    async def transact(self, paths: list[str], fn: TxFunction[T]) -> T:
        from google.cloud import firestore

        refs = {path: self._client.document(path) for path in paths}

        @firestore.async_transactional
        async def _run(transaction: Any) -> T:
            docs: Docs = dict.fromkeys(paths)
            async for snapshot in self._client.get_all(
                list(refs.values()), transaction=transaction
            ):
                if snapshot.exists:
                    docs[snapshot.reference.path] = snapshot.to_dict()
            result, writes = fn(docs)
            for path, doc in writes.items():
                ref = refs.get(path) or self._client.document(path)
                if doc is None:
                    transaction.delete(ref)
                else:
                    transaction.set(ref, doc)
            return result

        return await _run(self._client.transaction())
