"""What a session worked on is recorded wherever it was started, and handed back after a compaction."""
import os
from pathlib import Path

import pytest

from openreflex.engine import Engine
from openreflex.hooks import handle
from openreflex.privacy import file_paths
from openreflex.project import approve, project_root

from .conftest import run_task

TASK = "Fix the login bug where expired tokens are accepted"


def repository(root: Path, *files: str) -> Path:
    (root / ".git").mkdir(parents=True)
    for name in files:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("x = 1\n", encoding="utf-8")
    return root


@pytest.fixture
def repo(tmp_path):
    root = repository(tmp_path / "work" / "app", "src/auth.py", "src/api.py", "tests/test_auth.py", "my notes.md")
    approve(root)
    return root


def call(name, cwd, **payload):
    return handle("claude-code", name, {"session_id": "s1", "cwd": str(cwd), **payload})


def use(cwd, tool, error=None, **arguments):
    use.count = getattr(use, "count", 0) + 1
    payload = {"tool_name": tool, "tool_use_id": f"t{use.count}", "tool_input": arguments}
    call("PreToolUse", cwd, **payload)
    if error:
        return call("PostToolUseFailure", cwd, **payload, error=error)
    return call("PostToolUse", cwd, **payload, tool_response="ok")


def recorded(project, kind="ToolCall"):
    engine = Engine(project)
    try:
        return engine.store.list(kind)
    finally:
        engine.close()


@pytest.mark.parametrize("command, expected", [
    ("sed -n 1,20p src/auth.py", ["src/auth.py"]),
    ("cd src && cat auth.py api.py | head", ["src/api.py", "src/auth.py"]),
    ("cat 'my notes.md' src/missing.py", ["my notes.md"]),
    ("ruff check --config=src/api.py src/auth.py:12", ["src/api.py", "src/auth.py"]),
    ("cat <<'EOF'\nsrc/auth.py\nEOF", []),
    ("cat ../outside.py", []),
    ("echo done", []),
])
def test_files_named_in_a_shell_command_are_recorded(repo, command, expected):
    (repo.parent / "outside.py").write_text("")
    assert file_paths({"command": command}, repo, repo) == expected


def test_a_network_path_in_a_command_is_never_looked_up(repo, monkeypatch):
    asked = []
    monkeypatch.setattr(Path, "is_file", lambda self: asked.append(str(self)) or False)
    file_paths({"command": "cat //server/share/a.py \\\\server\\share\\b.py"}, repo, repo)
    assert not [path for path in asked if "server" in path]


@pytest.mark.skipif(os.name != "nt", reason="Git Bash drive paths")
def test_git_bash_paths_are_understood(repo):
    drive, rest = os.path.splitdrive(repo.as_posix())
    assert file_paths({"command": f"cd /{drive[0].lower()}{rest}/src && cat auth.py"}, repo, repo.parent) == ["src/auth.py"]


def test_an_error_with_no_name_or_no_file_teaches_nothing(engine, clock):
    script = [("Bash", {"command": "ls a"}, False, "Exit code 1"), ("Bash", {"command": "ls b"}, True, None),
              ("Bash", {"command": "pytest"}, False, "KeyError: 'retry_id'"), ("Bash", {"command": "pytest -q"}, True, None)]
    _, messages = run_task(engine, clock, "s1", TASK, script)
    assert not engine.store.list("Lesson", "kind", "resolution")
    _, messages = run_task(engine, clock, "s2", TASK, script)
    assert not [m for m in messages if m and "resolved before" in m]


def test_a_session_started_outside_any_repository_is_recorded_where_it_works(tmp_path, repo):
    home = tmp_path / "work"
    approve(home)
    call("UserPromptSubmit", home, prompt=TASK)
    use(home, "Read", file_path=str(repo / "src/auth.py"))
    use(home, "Bash", command="cat app/src/api.py")

    assert [c.files for c in sorted(recorded(repo), key=lambda c: c.started_at)] == [["src/auth.py"], ["src/api.py"]]
    assert [t.description for t in recorded(repo, "Task")] == [TASK], "the task continues in the repository"
    assert not recorded(home) and not recorded(home, "Experience"), "nothing of it stays behind"
    assert project_root(home, hook_session="s1") == repo.resolve()
    assert project_root(home, hook_session="other") == home.resolve()


def test_only_an_edit_moves_a_session_to_another_repository(tmp_path, repo):
    other = repository(tmp_path / "work" / "lib", "lib.py")
    private = repository(tmp_path / "work" / "private", "secret.py")
    approve(other)
    home = tmp_path / "work"
    use(home, "Read", file_path=str(repo / "src/auth.py"))
    use(home, "Read", file_path=str(other / "lib.py"))
    assert project_root(home, hook_session="s1") == repo.resolve()
    use(home, "Edit", file_path=str(private / "secret.py"))
    assert project_root(home, hook_session="s1") == repo.resolve(), "a repository that is not enabled is never used"
    use(home, "Edit", file_path=str(other / "lib.py"))
    assert project_root(home, hook_session="s1") == other.resolve()


def test_a_session_started_in_a_repository_stays_there(tmp_path, repo):
    other = repository(tmp_path / "work" / "lib", "lib.py")
    approve(other)
    use(other, "Edit", file_path=str(repo / "src/auth.py"))
    assert project_root(other, hook_session="s1") == other.resolve() and not recorded(repo)


def test_a_compaction_hands_back_the_files_and_the_last_check(repo):
    call("UserPromptSubmit", repo, prompt=TASK)
    for _ in range(3):
        use(repo, "Read", file_path=str(repo / "src/auth.py"))
    use(repo, "Bash", command="cat src/api.py")
    (repo / "src/api.py").unlink()
    use(repo, "Bash", command="pytest tests/test_auth.py", error="Exit code 1\nFAILED tests/test_auth.py::test_expired - AssertionError: expired token accepted")
    assert call("SessionStart", repo, source="startup") in ("", "{}")
    note = call("SessionStart", repo, source="compact")
    assert "worked with most: src/auth.py, tests/test_auth.py." in note, "a deleted file is not offered"
    assert "Last test: failed (FAILED tests/test_auth.py::test_expired - AssertionError: expired token accepted)." in note
    use(repo, "Edit", file_path=str(repo / "src/auth.py"))
    assert "expired token accepted), before the latest edit." in call("SessionStart", repo, source="compact")


def test_a_folder_that_is_not_a_repository_gets_no_compaction_note(tmp_path):
    home = tmp_path / "work"
    home.mkdir()
    (home / "notes.txt").write_text("x")
    approve(home)
    call("UserPromptSubmit", home, prompt=TASK)
    use(home, "Read", file_path=str(home / "notes.txt"))
    assert recorded(home) and "worked with most" not in call("SessionStart", home, source="compact")


def test_a_held_out_task_gets_no_compaction_note(repo, isolated_home):
    (isolated_home / "config.toml").write_text("[evaluation]\nholdout_percent = 100\n", encoding="utf-8")
    call("UserPromptSubmit", repo, prompt=TASK)
    use(repo, "Read", file_path=str(repo / "src/auth.py"))
    assert "worked with most" not in call("SessionStart", repo, source="compact")
