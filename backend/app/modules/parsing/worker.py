import argparse
import asyncio
import logging
import os
import socket
from uuid import uuid4

from app.core.database import SessionFactory, dispose_database_engine
from app.core.logging import configure_logging
from app.core.settings import get_settings
from app.core.supabase import SupabaseStorageAdapter
from app.modules.chunking.service import ChonkieSectionSplitter
from app.modules.embeddings.providers import OpenRouterEmbeddingProvider
from app.modules.indexing.vector_store import ChromaVectorStore
from app.modules.parsing.providers import (
    LlamaParseAdapter,
    OpenAICandidateProfileExtractor,
)
from app.modules.parsing.service import run_processing_cycle

logger = logging.getLogger("cv_screening.parsing.worker")


def _worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:12]}"[:160]


async def run(*, once: bool) -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    if SessionFactory is None:
        raise RuntimeError("DATABASE_URL is not configured")
    storage = SupabaseStorageAdapter(settings)
    parser = LlamaParseAdapter(settings)
    extractor = OpenAICandidateProfileExtractor(settings)
    splitter = ChonkieSectionSplitter(settings.chunking_chunk_size)
    embedding_provider = OpenRouterEmbeddingProvider(settings)
    vector_store = ChromaVectorStore(settings)
    worker_id = _worker_id()
    try:
        while True:
            processed = await run_processing_cycle(
                SessionFactory,
                storage,
                parser,
                extractor,
                splitter,
                embedding_provider,
                vector_store,
                settings,
                worker_id,
            )
            if once:
                return
            if not processed:
                await asyncio.sleep(settings.parsing_worker_idle_seconds)
    finally:
        await extractor.aclose()
        await embedding_provider.aclose()
        await dispose_database_engine()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Process candidate document ingestion and indexing jobs"
    )
    parser.add_argument(
        "--once", action="store_true", help="Process at most one eligible job and exit"
    )
    args = parser.parse_args()
    try:
        asyncio.run(run(once=args.once))
    except KeyboardInterrupt:
        logger.info("parsing_worker_stopped", extra={"component": "parsing_worker"})


if __name__ == "__main__":
    main()
