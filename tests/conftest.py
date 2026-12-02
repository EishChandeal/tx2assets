"""Shared pytest fixtures for tx2assets tests."""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def close_tx2assets_log_handlers() -> Iterator[None]:
    """Close and detach tx2assets log handlers after every test for Windows cleanup."""
    yield
    logger = logging.getLogger("tx2assets")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
