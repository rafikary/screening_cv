import argparse
import asyncio
import json
from dataclasses import asdict

from app.core.database import SessionFactory, dispose_database_engine
from app.core.logging import configure_logging
from app.core.settings import get_settings
from app.modules.chunking.service import ChonkieSectionSplitter
from app.modules.embeddings.providers import OpenRouterEmbeddingProvider
from app.modules.indexing.service import (
    index_document,
    load_reindex_request,
    preview_document_chunks,
)
from app.modules.indexing.vector_store import ChromaVectorStore


async def run(
    *,
    organization_id: int,
    document_id: int,
    generation: int | None,
    actor_user_id: int | None,
    dry_run: bool,
    embedding_model: str | None,
    chunking_version: str | None,
    collection_name: str | None,
) -> None:
    settings = get_settings().model_copy(
        update={
            key: value
            for key, value in {
                "embedding_model": embedding_model,
                "chunking_version": chunking_version,
                "chroma_candidate_collection": collection_name,
            }.items()
            if value is not None
        }
    )
    configure_logging(settings.log_level)
    if SessionFactory is None:
        raise RuntimeError("DATABASE_URL is not configured")
    splitter = ChonkieSectionSplitter(settings.chunking_chunk_size)
    async with SessionFactory() as session:
        request = await load_reindex_request(
            session,
            organization_id,
            document_id,
            generation,
            actor_user_id,
        )
        if dry_run:
            preview = await preview_document_chunks(session, request, settings, splitter)
            print(json.dumps(asdict(preview), sort_keys=True))
            return

    embedding_provider = OpenRouterEmbeddingProvider(settings)
    vector_store = ChromaVectorStore(settings)
    try:
        result = await index_document(
            SessionFactory,
            request,
            settings,
            splitter,
            embedding_provider,
            vector_store,
        )
        print(
            json.dumps(
                {
                    "document_id": request.document_id,
                    "generation": request.generation,
                    "document_index_id": result.id,
                    "index_version": result.index_version,
                    "status": result.status,
                    "chunk_count": len(result.chunks),
                    "embedding_dimension": result.embedding_dimension,
                    "collection_name": result.collection_name,
                },
                sort_keys=True,
            )
        )
    finally:
        await embedding_provider.aclose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Rebuild and safely activate a candidate document index")
    parser.add_argument("--organization-id", type=int, required=True)
    parser.add_argument("--document-id", type=int, required=True)
    parser.add_argument("--generation", type=int)
    parser.add_argument("--actor-user-id", type=int)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--embedding-model")
    parser.add_argument("--chunking-version")
    parser.add_argument("--collection-name")
    args = parser.parse_args()
    if args.organization_id <= 0 or args.document_id <= 0:
        parser.error("organization and document IDs must be positive")
    if args.generation is not None and args.generation <= 0:
        parser.error("generation must be positive")
    if args.actor_user_id is not None and args.actor_user_id <= 0:
        parser.error("actor user ID must be positive")
    asyncio.run(_run_and_dispose(vars(args)))


async def _run_and_dispose(arguments: dict) -> None:
    try:
        await run(**arguments)
    finally:
        await dispose_database_engine()


if __name__ == "__main__":
    main()
