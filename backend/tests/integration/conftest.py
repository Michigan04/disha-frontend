from __future__ import annotations

import os

import pytest


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "integration: opt-in tests requiring live PostgreSQL/pgvector, MCP, and Ollama",
    )


@pytest.fixture(scope="session")
def integration_enabled():
    if os.getenv("DISHA_RUN_INTEGRATION") != "1":
        pytest.skip(
            "Set DISHA_RUN_INTEGRATION=1 to run live Disha integration tests."
        )
    return True

@pytest.fixture(scope="session")
def anyio_backend():
    return "asyncio"
