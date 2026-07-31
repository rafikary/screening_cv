import asyncio
import math
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Protocol

import chromadb

from app.core.settings import Settings


async def _run_sync[T](operation: Callable[[], T]) -> T:
    # Python 3.13 can leave the event loop's default executor waiting at
    # shutdown. A bounded owned executor keeps the synchronous SDK isolated.
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="chroma-sdk")
    try:
        return await asyncio.get_running_loop().run_in_executor(executor, operation)
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


class VectorStoreProcessingError(RuntimeError):
    def __init__(self, code: str, safe_message: str, *, retryable: bool) -> None:
        super().__init__(safe_message)
        self.code = code
        self.safe_message = safe_message
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class VectorRecord:
    id: str
    embedding: list[float]
    document: str
    metadata: dict[str, str | int | float | bool]


@dataclass(frozen=True, slots=True)
class VectorSearchHit:
    id: str
    document: str
    metadata: dict[str, str | int | float | bool]
    distance: float


class VectorStore(Protocol):
    provider_name: str

    async def existing_ids(self, collection_name: str, ids: list[str]) -> set[str]: ...

    async def upsert(self, collection_name: str, records: list[VectorRecord]) -> None: ...

    async def validate(self, collection_name: str, ids: list[str]) -> bool: ...

    async def query(
        self,
        collection_name: str,
        query_embeddings: list[list[float]],
        *,
        n_results: int,
        where: dict[str, Any],
    ) -> list[list[VectorSearchHit]]: ...

    async def delete(self, collection_name: str, ids: list[str]) -> None: ...


class ChromaVectorStore:
    provider_name = "chroma"

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        self._settings = settings
        self._client = client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not (
            self._settings.chroma_api_key
            and self._settings.chroma_tenant
            and self._settings.chroma_database
        ):
            raise VectorStoreProcessingError(
                "vector_store_not_configured",
                "The vector store is not configured",
                retryable=False,
            )
        try:
            self._client = chromadb.CloudClient(
                tenant=self._settings.chroma_tenant,
                database=self._settings.chroma_database,
                api_key=self._settings.chroma_api_key,
            )
        except Exception as exc:
            raise VectorStoreProcessingError(
                "vector_store_connection_failed",
                "The vector store could not be reached",
                retryable=True,
            ) from exc
        return self._client

    def _collection(self, collection_name: str) -> Any:
        try:
            return self._get_client().get_or_create_collection(
                name=collection_name,
                configuration={"hnsw": {"space": "cosine"}},
            )
        except VectorStoreProcessingError:
            raise
        except Exception as exc:
            raise VectorStoreProcessingError(
                "vector_store_collection_failed",
                "The vector collection could not be opened",
                retryable=True,
            ) from exc

    async def existing_ids(self, collection_name: str, ids: list[str]) -> set[str]:
        if not ids:
            return set()

        def operation() -> set[str]:
            try:
                result = self._collection(collection_name).get(ids=ids, include=[])
                return set(result.get("ids") or [])
            except VectorStoreProcessingError:
                raise
            except Exception as exc:
                raise VectorStoreProcessingError(
                    "vector_store_read_failed",
                    "The vector store could not verify indexed records",
                    retryable=True,
                ) from exc

        return await _run_sync(operation)

    async def upsert(self, collection_name: str, records: list[VectorRecord]) -> None:
        if not records:
            return

        def operation() -> None:
            try:
                self._collection(collection_name).upsert(
                    ids=[record.id for record in records],
                    embeddings=[record.embedding for record in records],
                    documents=[record.document for record in records],
                    metadatas=[record.metadata for record in records],
                )
            except VectorStoreProcessingError:
                raise
            except Exception as exc:
                raise VectorStoreProcessingError(
                    "vector_store_upsert_failed",
                    "Candidate evidence could not be indexed",
                    retryable=True,
                ) from exc

        await _run_sync(operation)

    async def validate(self, collection_name: str, ids: list[str]) -> bool:
        return await self.existing_ids(collection_name, ids) == set(ids)

    async def query(
        self,
        collection_name: str,
        query_embeddings: list[list[float]],
        *,
        n_results: int,
        where: dict[str, Any],
    ) -> list[list[VectorSearchHit]]:
        if not query_embeddings:
            return []
        if n_results <= 0:
            raise ValueError("n_results must be positive")

        def invalid_response() -> VectorStoreProcessingError:
            return VectorStoreProcessingError(
                "vector_store_response_invalid",
                "The vector store returned an invalid search response",
                retryable=True,
            )

        def operation() -> list[list[VectorSearchHit]]:
            try:
                result = self._collection(collection_name).query(
                    query_embeddings=query_embeddings,
                    n_results=n_results,
                    where=where,
                    include=["documents", "metadatas", "distances"],
                )
                ids = result.get("ids")
                documents = result.get("documents")
                metadatas = result.get("metadatas")
                distances = result.get("distances")
                groups = (ids, documents, metadatas, distances)
                if any(not isinstance(group, list) for group in groups):
                    raise invalid_response()
                if any(len(group) != len(query_embeddings) for group in groups):
                    raise invalid_response()

                output: list[list[VectorSearchHit]] = []
                for group_ids, group_documents, group_metadata, group_distances in zip(
                    ids,
                    documents,
                    metadatas,
                    distances,
                    strict=True,
                ):
                    nested = (group_ids, group_documents, group_metadata, group_distances)
                    if not all(isinstance(group, list) for group in nested):
                        raise invalid_response()
                    if not (
                        len(group_ids)
                        == len(group_documents)
                        == len(group_metadata)
                        == len(group_distances)
                    ):
                        raise invalid_response()
                    hits: list[VectorSearchHit] = []
                    for item_id, document, metadata, distance in zip(
                        group_ids,
                        group_documents,
                        group_metadata,
                        group_distances,
                        strict=True,
                    ):
                        if (
                            not isinstance(item_id, str)
                            or not isinstance(document, str)
                            or not isinstance(metadata, dict)
                            or not isinstance(distance, (int, float))
                            or not math.isfinite(float(distance))
                            or not all(
                                isinstance(value, (str, int, float, bool))
                                for value in metadata.values()
                            )
                        ):
                            raise invalid_response()
                        hits.append(
                            VectorSearchHit(
                                id=item_id,
                                document=document,
                                metadata=metadata,
                                distance=float(distance),
                            )
                        )
                    output.append(hits)
                return output
            except VectorStoreProcessingError:
                raise
            except Exception as exc:
                raise VectorStoreProcessingError(
                    "vector_store_query_failed",
                    "Candidate evidence could not be retrieved",
                    retryable=True,
                ) from exc

        return await _run_sync(operation)

    async def delete(self, collection_name: str, ids: list[str]) -> None:
        if not ids:
            return

        def operation() -> None:
            try:
                self._collection(collection_name).delete(ids=ids)
            except VectorStoreProcessingError:
                raise
            except Exception as exc:
                raise VectorStoreProcessingError(
                    "vector_store_delete_failed",
                    "Candidate evidence could not be removed from the vector store",
                    retryable=True,
                ) from exc

        await _run_sync(operation)
