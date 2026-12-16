import pytest

from planner_study import runner

REAL_DISK_FREE_GB = runner.disk_free_gb


@pytest.fixture(autouse=True)
def roomy_disk(monkeypatch):
    """Report a roomy disk, so tests do not depend on the test machine's free space (D54)."""
    monkeypatch.setattr(runner, "disk_free_gb", lambda path: 500.0)


@pytest.fixture
def real_disk_free_gb():
    return REAL_DISK_FREE_GB
