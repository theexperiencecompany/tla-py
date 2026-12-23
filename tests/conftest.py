"""Shared by every test."""

import pytest

from tla_py.outside import forgetting_imports


@pytest.fixture(autouse=True)
def _own_modules():
    """Forget the modules a test writes and loads: the next test may write another by the same name."""
    with forgetting_imports():
        yield
