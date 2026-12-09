from __future__ import annotations

import asyncio
import logging

from core.llm import LLMClient

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)


async def main() -> None:
    """Run a single Gemini smoke-check prompt and log the status."""
    llm = LLMClient()
    st = llm.status()
    logger.info(
        "LLM status: enabled=%s provider=%s model=%s key_present=%s key_length=%s env_file_found=%s",
        st["enabled"],
        st["provider"],
        st["model"],
        st["key_present"],
        st["key_length"],
        st["env_file_found"],
    )
    res = await llm.complete("Reply with one word: ready", max_tokens=16)
    if res is not None:
        logger.info("Success: %r", res)
    else:
        logger.info("Fallback/Error: %s", llm.last_fallback_reason)


if __name__ == "__main__":
    asyncio.run(main())
