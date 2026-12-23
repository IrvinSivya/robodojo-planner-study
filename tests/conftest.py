import pytest

from planner_study import runner
from planner_study.executors import machine

REAL_DISK_FREE_GB = runner.disk_free_gb
REAL_FIND_CONDA = machine.find_conda


@pytest.fixture(autouse=True)
def roomy_disk(monkeypatch):
    """Report a roomy disk, so tests do not depend on the test machine's free space (D54)."""
    monkeypatch.setattr(runner, "disk_free_gb", lambda path: 500.0)


@pytest.fixture
def real_disk_free_gb():
    return REAL_DISK_FREE_GB


@pytest.fixture(autouse=True)
def conda_on_path(monkeypatch):
    """Report conda on PATH, so tests do not depend on the test machine's shell (D55)."""
    monkeypatch.setattr(machine, "find_conda", lambda: "/opt/conda/bin/conda")


@pytest.fixture
def real_find_conda():
    return REAL_FIND_CONDA


@pytest.fixture(autouse=True)
def kit_eula_accepted(monkeypatch):
    """The shell a run starts from has OMNI_KIT_ACCEPT_EULA=YES, as the checklist says (D56)."""
    monkeypatch.setenv(machine.KIT_EULA, "YES")
