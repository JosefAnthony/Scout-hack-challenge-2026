import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Never touch the real database, even at module import time
os.environ["SCOUT_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "test_tasks.db")


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    db_path = str(tmp_path / "tasks.db")
    monkeypatch.setenv("SCOUT_DB_PATH", db_path)
    return db_path
