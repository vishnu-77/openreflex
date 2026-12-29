"""A known fix is a fact that can be checked: a named error, the files edited after it, and the same check passing."""
import sqlite3
import subprocess
import sys

import pytest

from openreflex.entrypoint import main
from openreflex.project import approve
from openreflex.store import SCHEMA_VERSION, Store

from .conftest import run_task

PROMPT = "Fix the login bug where expired tokens are accepted"
ERROR = "FAILED tests/test_auth.py::test_expired - AssertionError: expired token accepted\n1 failed in 0.2s"


def check(command="python -m pytest tests/test_auth.py -q", error=None):
    return ("Bash", {"command": command}, error is None, error)


def edit(*paths):
    return [("Edit", {"file_path": path}, True, None) for path in paths]


@pytest.fixture(autouse=True)
def files(project):
    for name in ("src/auth.py", "src/a.py", "src/b.py", "src/c.py", "tests/test_auth.py", "tests/test_other.py"):
        (project / name).parent.mkdir(exist_ok=True)
        (project / name).write_text("")


def texts(engine):
    return [lesson.text for lesson, _ in engine.known_fixes()]


def test_a_fix_names_the_error_the_file_and_the_proof(engine, clock):
    run_task(engine, clock, "s1", PROMPT, [check(error=ERROR), *edit("src/auth.py"), check()])
    assert texts(engine) == ['"FAILED tests/test_auth.py::test_expired - AssertionError: expired token accepted" (from test) '
                             "was resolved by an edit in "
                            
                             "src/auth.py; the same check then passed."]


@pytest.mark.parametrize("why, script", [
    ("another check passed", [check(error=ERROR), *edit("src/auth.py"), check("python -m pytest tests/test_other.py")]),
    ("nothing was edited", [check(error=ERROR), check()]),
    ("the edit came first", [*edit("src/auth.py"), check(error=ERROR), check()]),
    ("it never passed", [check(error=ERROR), *edit("src/auth.py")]),
    ("an error that names no test", [check(error="E   KeyError: 'id'"), *edit("src/auth.py"), check()]),
    ("only a total", [check("ruff check src", error="Found 15 errors."), *edit("src/auth.py"), check("ruff check src")]),
    ("only an exit code", [check(error="Exit code 1"), *edit("src/auth.py"), check()]),
    ("too many files", [check(error=ERROR), *edit("src/auth.py", "src/a.py", "src/b.py", "src/c.py"), check()]),
    ("a script may have fixed it", [check(error=ERROR), *edit("src/auth.py"),
                                    ("Bash", {"command": "python patch.py"}, True, None), check()]),
    ("not a check", [("Bash", {"command": "python run.py"}, False, "KeyError: 'id'"), *edit("src/auth.py"),
                     ("Bash", {"command": "python run.py"}, True, None)]),
])
def test_nothing_unproven_is_kept(engine, clock, why, script):
    run_task(engine, clock, "s1", PROMPT, script)
    assert texts(engine) == [], why


def test_the_same_files_checked_another_way_prove_a_fix(engine, clock):
    run_task(engine, clock, "s1", PROMPT, [check(error=ERROR), *edit("src/auth.py"),
                                           check("python -m pytest tests/test_auth.py tests/test_other.py -x | tail -3")])
    assert len(texts(engine)) == 1


def test_a_runner_banner_does_not_hide_the_failing_test(engine, clock):
    output = ("FAILED tests/test_auth.py::test_expired - AssertionError: expired token accepted\n"
              "!!!!!!!!!!!! stopping after 1 failures !!!!!!!!!!!!\n============ 1 failed in 0.21s ============")
    run_task(engine, clock, "s1", PROMPT, [check(error=output), *edit("src/auth.py"), check()])
    assert len(texts(engine)) == 1 and "test_expired" in texts(engine)[0]


def hint(engine, clock, session, *after):
    _, said = run_task(engine, clock, session, "Refactor how sessions are stored in the login code",
                       [check(error=ERROR), *after])
    return any("resolved before" in (text or "") for text in said)


def test_a_fix_is_not_shown_once_its_file_is_gone(engine, clock, project):
    run_task(engine, clock, "s1", PROMPT, [check(error=ERROR), *edit("src/auth.py"), check()])
    assert hint(engine, clock, "s2")
    (project / "src/auth.py").unlink()
    assert not hint(engine, clock, "s3") and not engine.known_fixes()


def test_a_fix_nobody_uses_stops_being_shown(engine, clock):
    run_task(engine, clock, "s1", PROMPT, [check(error=ERROR), *edit("src/auth.py"), check()])
    assert [hint(engine, clock, f"n{i}") for i in range(5)] == [True, True, True, False, False]


def test_a_fix_that_was_used_keeps_being_shown(engine, clock):
    run_task(engine, clock, "s1", PROMPT, [check(error=ERROR), *edit("src/auth.py"), check()])
    assert hint(engine, clock, "n0", ("Read", {"file_path": "src/auth.py"}, True, None))
    assert all(hint(engine, clock, f"n{i}") for i in range(1, 5))


def test_fixes_command_lists_them(project, clock, capsys):
    from openreflex.engine import Engine
    approve(project)
    assert main(["fixes", "--project", str(project)]) == 0 and "none yet" in capsys.readouterr().out
    engine = Engine(project, clock=clock)
    run_task(engine, clock, "s1", PROMPT, [check(error=ERROR), *edit("src/auth.py"), check()])
    engine.close()
    assert main(["fixes", "--project", str(project)]) == 0 and "src/auth.py" in capsys.readouterr().out


def test_an_older_database_loses_its_reflexes_and_nothing_else(engine, clock, tmp_path):
    run_task(engine, clock, "s1", PROMPT, [check(error=ERROR), *edit("src/auth.py"), check()])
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
