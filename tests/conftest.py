import pytest

from core.orchestrator.config import Paths
from core.orchestrator.database import connect, migrate


@pytest.fixture
def paths(tmp_path):
    return Paths.resolve(tmp_path / "private", tmp_path / "projects")


@pytest.fixture
def db(paths):
    paths.home.mkdir()
    migrate(paths.db)
    connection = connect(paths.db)
    yield connection
    connection.close()
