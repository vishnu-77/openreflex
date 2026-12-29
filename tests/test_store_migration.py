"""Opening a database written by an earlier version."""
import sqlite3
import subprocess
import sys

from openreflex.store import SCHEMA_VERSION, Store

from .conftest import run_task
from .test_engine import FIX_SCRIPT


def test_an_older_database_loses_its_reflexes_and_nothing_else(engine, clock, tmp_path):
    run_task(engine, clock, "s1", "Fix the login bug where expired tokens are accepted", FIX_SCRIPT)
    before = {(row["id"], row["data"]) for row in engine.store.db.execute("SELECT id, data FROM nodes")}
    path = tmp_path / "db.sqlite3"
    engine.store.db.execute("CREATE TABLE project_reflexes (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
    engine.store.db.execute("INSERT INTO project_reflexes VALUES ('r1', '{}')")
    engine.store.db.execute("PRAGMA user_version = 3")

    # Hooks start several processes at once, so the first open of an older database is often a race.
    opened = [subprocess.Popen([sys.executable, "-c", "import sys; from pathlib import Path; from openreflex.store "
                                "import Store; Store(Path(sys.argv[1])).close()", str(path)]) for _ in range(4)]
    assert [process.wait(60) for process in opened] == [0] * 4
    db = sqlite3.connect(path)
    assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'project_reflexes'").fetchone()
    assert {(row[0], row[1]) for row in db.execute("SELECT id, data FROM nodes")} == before
    db.close()
    Store(path).close()
