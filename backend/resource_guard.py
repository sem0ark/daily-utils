import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

logger = logging.getLogger(__name__)

COMPUTE_LOCK = asyncio.Lock()


@asynccontextmanager
async def acquire_compute_lock(workload_name: str) -> AsyncIterator[None]:
    """Serialize model workloads and make resource contention visible in logs."""
    if COMPUTE_LOCK.locked():
        logger.info("%s waiting for model resources", workload_name)
    async with COMPUTE_LOCK:
        logger.info("%s acquired model resources", workload_name)
        yield
