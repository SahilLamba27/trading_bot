"""Loguru setup — import this once in main.py; everywhere else just do `from loguru import logger`."""
import sys
from pathlib import Path

from loguru import logger

import config


def setup_logging() -> None:
    """Configure loguru sinks: stderr (INFO+) and rotating file (DEBUG+)."""
    logger.remove()

    log_format = (
        "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
        "<level>{level: <8}</level> | "
        "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | "
        "{message}"
    )

    logger.add(sys.stderr, format=log_format, level="INFO", colorize=True)

    Path(config.LOG_FILE).parent.mkdir(parents=True, exist_ok=True)
    logger.add(
        config.LOG_FILE,
        format=log_format,
        level="DEBUG",
        rotation=config.LOG_ROTATION,
        retention=config.LOG_RETENTION,
        compression="gz",
        enqueue=True,
    )

    mode = "LIVE" if config.LIVE_TRADING else "PAPER"
    logger.info(f"Logging initialised — trading mode: {mode}")


if __name__ == "__main__":
    setup_logging()
    logger.debug("debug message")
    logger.info("info message")
    logger.warning("warning message")
    logger.success("Smoke test passed")
