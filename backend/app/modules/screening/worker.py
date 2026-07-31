import argparse
import asyncio
import logging
import os
import socket
from uuid import uuid4

from app.core.database import SessionFactory, dispose_database_engine
from app.core.logging import configure_logging
from app.core.settings import get_settings
from app.modules.indexing.vector_store import ChromaVectorStore
from app.modules.screening.providers import OpenAIScreeningEvaluator
from app.modules.screening.service import run_screening_cycle

logger = logging.getLogger("cv_screening.screening.worker")


def _worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:12]}"[:160]


async def run(*, once: bool) -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    if SessionFactory is None:
        raise RuntimeError("DATABASE_URL is not configured")
    vector_store = ChromaVectorStore(settings)
    evaluator = OpenAIScreeningEvaluator(settings)
    worker_id = _worker_id()
    try:
        while True:
            processed = await run_screening_cycle(
                SessionFactory,
                vector_store,
                evaluator,
                settings,
                worker_id,
            )
            if once:
                return
            if not processed:
                await asyncio.sleep(settings.screening_worker_idle_seconds)
    finally:
        await evaluator.aclose()
        await dispose_database_engine()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Process durable candidate screening runs"
    )
    parser.add_argument(
        "--once", action="store_true", help="Process at most one eligible run and exit"
    )
    args = parser.parse_args()
    try:
        asyncio.run(run(once=args.once))
    except KeyboardInterrupt:
        logger.info("screening_worker_stopped", extra={"component": "screening_worker"})


if __name__ == "__main__":
    main()
