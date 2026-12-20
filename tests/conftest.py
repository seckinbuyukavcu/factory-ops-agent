import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "data"))
sys.path.insert(0, str(ROOT / "evals"))

from generate_data import generate  # noqa: E402
from factory_agent import db  # noqa: E402


@pytest.fixture(scope="session")
def db_path(tmp_path_factory):
    return generate(tmp_path_factory.mktemp("data") / "factory.db")


@pytest.fixture
def con(db_path):
    connection = db.connect(db_path)
    yield connection
    connection.close()
