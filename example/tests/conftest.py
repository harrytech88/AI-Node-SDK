"""Reusable fixtures for the sample package tests."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sample_dw.main import create_package  # noqa: E402


@pytest.fixture
def sample_package():
    return create_package()
