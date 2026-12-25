"""Shared pytest fixtures for DriftBridge test suites."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest


@pytest.fixture
def fixed_now() -> datetime:
    return datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)
