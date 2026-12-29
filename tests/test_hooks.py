import json
from pathlib import Path

import pytest

from openreflex import hooks
from openreflex.engine import Engine
from openreflex.project import approve
from openreflex.store import Store


@pytest.fixture
def factory(tmp_path, clock):
    """Engine factory sharing one database and clock across hook invocations, like separate hook processes."""
    database = tmp_path / "hooks.sqlite3"

    def make(project: Path) -> Engine:
        return Engine(project, Store(database), clock=clock)
    return make


def call(agent, event, payload, factory):
    return hooks.handle(agent, event, payload, engine_factory=factory)


def seed_experience(project, factory, clock, agent="claude-code"):
    base = {"session_id": "old", "cwd": str(project)}
    call(agent, "UserPromptSubmit", {**base, "prompt": "Fix the login bug where expired tokens are accepted"}, factory)
    # The same failure in three rounds leaves a failure-loop lesson: specific evidence worth injecting next time.
    steps = [("Bash", {"command": "pytest -q"}, "FAILED tests/test_auth.py::test_expired - AssertionError: expired token accepted"),
             ("Edit", {"file_path": "src/auth.py"}, None)] * 3 + [("Bash", {"command": "pytest -q"}, None)]
    for index, (tool, arguments, error) in enumerate(steps):
        clock.advance(10)
        payload = {**base, "tool_name": tool, "tool_input": arguments, "tool_use_id": f"old-{index}"}
        call(agent, "PreToolUse", payload, factory)
        if error:
            call(agent, "PostToolUseFailure", {**payload, "error": error}, factory)
        else:
            call(agent, "PostToolUse", {**payload, "tool_response": {"stdout": "ok"}}, factory)
    call(agent, "Stop", base, factory)
    clock.advance(600)


def test_unapproved_project_is_not_captured_and_notifies_once(project, factory):
    payload = {"session_id": "s", "cwd": str(project), "hook_event_name": "SessionStart", "source": "startup"}
    first = json.loads(call("claude-code", "SessionStart", payload, factory))
    assert "not enabled" in first["systemMessage"]
    assert "/openreflex" in first["systemMessage"]
    assert call("claude-code", "SessionStart", payload, factory) == ""
    call("claude-code", "UserPromptSubmit", {**payload, "prompt": "Fix the login bug with expired tokens"}, factory)
    engine = factory(project)
    assert engine.store.list("Task") == []


def test_claude_code_round_trip_injects_additional_context(project, factory, clock):
    approve(project)
    seed_experience(project, factory, clock)
    output = call("claude-code", "UserPromptSubmit", {"session_id": "new", "cwd": str(project / "src"),
                                                       "prompt": "Fix login bug: expired tokens are still accepted"}, factory)
    data = json.loads(output)
    assert data["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert "looped 3x" in data["hookSpecificOutput"]["additionalContext"]


def test_claude_code_failure_event_records_error_signature(project, factory, clock):
    approve(project)
    base = {"session_id": "s", "cwd": str(project)}
    call("claude-code", "UserPromptSubmit", {**base, "prompt": "Make the payment retry job idempotent please"}, factory)
    payload = {**base, "tool_name": "Bash", "tool_input": {"command": "pytest"}, "tool_use_id": "t1"}
    call("claude-code", "PreToolUse", payload, factory)
    call("claude-code", "PostToolUseFailure", {**payload, "error": "Exit code 1\nE   KeyError: 'retry_id'"}, factory)
    tool = factory(project).store.list("ToolCall")[0]
    assert tool.status == "failure" and tool.category == "test" and "KeyError" in tool.error_signature


def test_codex_failure_is_read_from_tool_response(project, factory):
    approve(project)
    base = {"session_id": "c", "cwd": str(project), "turn_id": "1"}
    call("codex", "UserPromptSubmit", {**base, "prompt": "Fix the flaky cache warmup on startup today"}, factory)
    payload = {**base, "tool_name": "Bash", "tool_input": {"command": "cargo test"}, "tool_use_id": "x"}
    call("codex", "PreToolUse", payload, factory)
    assert call("codex", "PostToolUse", {**payload, "tool_response": "Exit code: 101\nthread panicked"}, factory) == ""
    assert factory(project).store.list("ToolCall")[0].status == "failure"
    assert call("codex", "Stop", base, factory) == "", "Codex rejects plain-text output on Stop"


def test_cursor_delivers_pending_context_on_first_tool_result(project, factory, clock):
    approve(project)
    seed_experience(project, factory, clock)
    base = {"conversation_id": "conv", "generation_id": "g", "workspace_roots": [str(project)], "cursor_version": "2.0"}
    prompt_out = call("cursor", "beforeSubmitPrompt", {**base, "prompt": "Fix login bug: expired tokens still accepted"}, factory)
    assert json.loads(prompt_out) == {"continue": True}, "beforeSubmitPrompt cannot inject context"
    payload = {**base, "tool_name": "Read", "tool_input": {"file_path": "src/auth.py"}, "tool_use_id": "r1"}
    assert json.loads(call("cursor", "preToolUse", payload, factory)) == {}, "never grant or deny permissions"
    first = json.loads(call("cursor", "postToolUse", {**payload, "tool_output": "{\"content\": \"...\"}"}, factory))
    assert "[OpenReflex]" in first["additional_context"]
    payload["tool_use_id"] = "r2"
    call("cursor", "preToolUse", payload, factory)
    assert json.loads(call("cursor", "postToolUse", {**payload, "tool_output": "{}"}, factory)) == {}


def test_cursor_running_claude_code_hooks_is_attributed_to_cursor(project, factory):
    approve(project)
    payload = {"conversation_id": "conv", "cursor_version": "2.0", "workspace_roots": [str(project)],
               "prompt": "Add rate limiting to the public search endpoint"}
    call("claude-code", "UserPromptSubmit", payload, factory)
    call("cursor", "beforeSubmitPrompt", payload, factory)
    tasks = factory(project).store.list("Task")
    assert len(tasks) == 1 and tasks[0].agent == "cursor"


def test_opencode_protocol(project, factory):
    approve(project)
    base = {"session_id": "o", "cwd": str(project)}
    call("opencode", "chat.message", {**base, "prompt": "Implement dark mode toggle in the settings page"}, factory)
    tool = {**base, "tool": "edit", "call_id": "k", "args": {"filePath": str(project / "src" / "theme.ts")}}
    call("opencode", "tool.before", tool, factory)
    assert json.loads(call("opencode", "tool.error", {**tool, "error": "Error: oldString not found"}, factory)) == \
        {"context": None, "notice": None}
    stored = factory(project).store.list("ToolCall")[0]
    assert stored.status == "failure" and stored.files == ["src/theme.ts"]


def test_safe_handle_never_raises(project):
    assert hooks.safe_handle("claude-code", "PostToolUse", "{not json") == ""
    assert json.loads(hooks.safe_handle("cursor", "beforeSubmitPrompt", "[]")) == {"continue": True}
    assert hooks.safe_handle("unknown-agent", "PostToolUse", "{}") == ""


@pytest.mark.parametrize("response, failed", [
    ({"stdout": "ok", "stderr": ""}, False),
    ({"exit_code": 2, "stderr": "boom"}, True),
    ({"isError": True, "content": []}, True),
    ("Exit code 0\nfine", False),
    ("Process exited with code 1", True),
])
def test_response_failure(response, failed):
    assert hooks.response_failure(response)[0] is failed


@pytest.mark.parametrize("command, printed, success", [
    ("pytest -q 2>&1 | tail -3", "FAILED tests/test_a.py::test_x - KeyError: 'id'\n1 failed, 3 passed in 0.42s", False),
    ("pytest -q 2>&1 | tail -1", "4 passed in 0.40s", True),
    ("ruff check src | tail -1", "Found 15 errors.", False),
    ("ruff check --fix src", "Found 3 errors (3 fixed, 0 remaining).", True),
    ("cargo test | tail -2", "test result: ok. 5 passed; 0 failed; 0 ignored; finished in 0.01s", True),
    ("pnpm test 2>&1 | tail -5", "[ELIFECYCLE] Test failed. See above for more details.", False),
    ("pytest missing.py | tail -2", "no tests ran in 0.01s", False),
    ("npm test 2>&1 | tail -4", "ℹ pass 0\nℹ fail 1\nℹ cancelled 0", False),
    ("npm test 2>&1 | grep -E '(pass|fail)'", "pass 1\nfail 0", True),
    ("pytest -q > out.txt 2>&1; echo \"exit=$?\"", "exit=1", False),
    ("pytest -q > out.txt 2>&1; echo \"exit $?\"", "exit 0", True),
    ("ruff check src --output-format=concise | head -1", "src/a.py:1:8: F401 [*] `os` imported but unused", False),
    ("npx vitest run | tail -4", " Test Files  1 failed | 2 passed (3)\n      Tests  1 failed | 9 passed (10)", False),
    ("pytest -q | tail -1; pytest -q tests/b.py | tail -1", "1 passed in 0.1s\n1 failed in 0.2s", False),
    ("pnpm test | tail -1", "Done", None),  # nothing in it says how the tests went
    ("pytest -q -s tests/a.py", "ERROR: 3 errors in 2 files\n1 passed in 0.01s", True),  # the exit code says so
    ("ls nope.txt; pytest -q tests/a.py", "ls: nope.txt: No such file or directory\n1 passed in 0.01s", True),
    ("python -m unittest a 2>&1 | tail", "[Errno 2] No such file or directory: 'nope'\nRan 1 test in 0.001s\n\nOK", True),
    ("cat results.txt", "1 failed, 3 passed in 0.42s", True),  # not a check: only a file about one
])
@pytest.mark.parametrize("agent, event, wrap", [
    ("claude-code", "PostToolUse", lambda text: {"tool_response": {"stdout": text, "stderr": "", "interrupted": False}}),
    ("codex", "PostToolUse", lambda text: {"tool_response": "Exit code: 0\nOutput:\n" + text}),
    ("cursor", "postToolUse", lambda text: {"tool_output": json.dumps({"output": text, "exitCode": 0})}),
])
def test_a_failed_check_is_seen_behind_a_pipe(agent, event, wrap, command, printed, success):
    payload = {"session_id": "s", "conversation_id": "s", "tool_name": "Bash", "tool_input": {"command": command}}
    seen = hooks.normalize(agent, event, {**payload, **wrap(printed)})
    assert seen.success is success and bool(seen.error) is (success is False)


# Payload shapes below were captured from live codex-cli 0.154 sessions: shell results carry no exit code.
CODEX_FAILED_PYTEST = (
    "FF                                                                       [100%]\r\n"
    "================================== FAILURES ===================================\r\n"
    "E       assert (2024, 2, 15) == (2024, 3, 15)\r\n"
    "2 failed in 0.03s\r\n"
)


@pytest.mark.parametrize("command, response, success", [
    ("python -m pytest -q", CODEX_FAILED_PYTEST, False),
    ("python -m pytest -q", "..                                                   [100%]\r\n2 passed in 0.01s\r\n", True),
    ("Get-Content tests/test_dates.py", "def test_x():\n    assert parse('x') == 1  # 2 failed in 3 tries\n", True),
    ("pytset -q", "pytset : The term 'pytset' is not recognized as the name of a cmdlet, function", False),
    ("npm test", "Tests:       1 failed, 3 passed, 4 total", False),
])
def test_codex_shell_failures_are_read_from_output(command, response, success):
    event = hooks.normalize("codex", "PostToolUse", {"session_id": "s", "tool_name": "Bash",
                                                     "tool_input": {"command": command}, "tool_response": response})
    assert event.success is success


def test_claude_code_output_is_reinterpreted_only_for_checks():
    # Claude Code reports a failed call through PostToolUseFailure; only a check behind a pipe can hide its result.
    payload = {"session_id": "s", "tool_name": "Bash", "tool_response": {"stdout": CODEX_FAILED_PYTEST, "stderr": ""}}
    for command, success in (("python run_all.py", True), ("python -m pytest -q | tail", False)):
        event = hooks.normalize("claude-code", "PostToolUse", {**payload, "tool_input": {"command": command}})
        assert event.success is success


def test_codex_apply_patch_exit_code_zero_is_success():
    response = "Exit code: 0\nWall time: 2 seconds\nOutput:\nSuccess. Updated the following files:\nM dates.py\n"
    event = hooks.normalize("codex", "PostToolUse", {"session_id": "s", "tool_name": "apply_patch",
                                                     "tool_input": {"command": "*** Begin Patch\n*** Update File: dates.py\n"},
                                                     "tool_response": response})
    assert event.success is True


@pytest.mark.parametrize("tool_name", ["", None, ["Bash"], 7])
def test_tool_event_without_a_tool_name_records_nothing(project, factory, tool_name):
    approve(project)
    payload = {"session_id": "s", "cwd": str(project), "tool_name": tool_name, "tool_input": {"command": "ls"},
               "tool_use_id": "t1", "tool_response": {"stdout": "ok"}}
    assert call("claude-code", "PreToolUse", payload, factory) == ""
    assert call("claude-code", "PostToolUse", payload, factory) == ""
    engine = factory(project)
    assert engine.store.list("Task") == [] and engine.store.list("ToolCall") == []


def test_why_and_trace_survive_later_activity_without_a_prompt(project, factory, clock):
    approve(project)
    base = {"session_id": "planned", "cwd": str(project)}
    call("claude-code", "UserPromptSubmit", {**base, "prompt": "Fix the pricing bug where the SAVE15 coupon takes too little off"},
         factory)
    clock.advance(30)
    # A different session then runs a tool with no captured prompt, which creates an untracked task.
    other = {"session_id": "resumed", "cwd": str(project), "tool_name": "Read", "tool_input": {"file_path": "README.md"},
             "tool_use_id": "r1", "tool_response": {"content": "x"}}
    call("claude-code", "PreToolUse", other, factory)
    call("claude-code", "PostToolUse", other, factory)
    engine = factory(project)
    assert "No decision snapshot" not in engine.why() and "Recommendation" in engine.why()
    assert "START" in engine.trace()



def _hook_success(agent, base, tool_id, tool, arguments, factory, response=None):
    payload = {**base, "tool_name": tool, "tool_input": arguments, "tool_use_id": tool_id}
    call(agent, "PreToolUse", payload, factory)
    return call(agent, "PostToolUse", {**payload, "tool_response": response or {"stdout": "ok"}}, factory)


def test_claude_hooks_reuse_runner_project_area_across_implementation_plan_and_followup(project, factory, clock):
    """Regression for the real runner transcript: hooks alone must learn and surface the project area."""
    approve(project)
    base = {"session_id": "runner", "cwd": str(project)}

    call(
        "claude-code",
        "UserPromptSubmit",
        {**base, "prompt": "Add GCP-native Bitbucket Kubernetes runner for quest-dev"},
        factory,
    )
    _hook_success(
        "claude-code", base, "tf-edit", "Edit", {"file_path": "terraform/config/runner.tf"}, factory
    )
    clock.advance(2)
    _hook_success(
        "claude-code", base, "helm-edit", "Edit", {"file_path": "helm/bitbucket-runner/Chart.yaml"}, factory
    )
    clock.advance(2)
    _hook_success(
        "claude-code", base, "helm-lint", "Bash", {"command": "helm lint helm/bitbucket-runner"}, factory
    )
    first_stop = json.loads(call("claude-code", "Stop", base, factory))
    assert "COMPLETE" in first_stop["systemMessage"]

    clock.advance(20)
    call(
        "claude-code",
        "UserPromptSubmit",
        {
            **base,
            "prompt": "No I want the complete implementation plan in very simple bullet points to be created and committed in a branch",
        },
        factory,
    )
    _hook_success(
        "claude-code",
        base,
        "plan-edit",
        "Write",
        {"file_path": "docs/bitbucket-runner-plan.md"},
        factory,
    )
    second_stop = json.loads(call(
        "claude-code",
        "Stop",
        {**base, "last_assistant_message": "Created the complete implementation plan and committed it on the branch."},
        factory,
    ))
    assert "COMPLETE" in second_stop["systemMessage"]

    clock.advance(20)
    third = call(
        "claude-code",
        "UserPromptSubmit",
        {**base, "prompt": "Where is the implementation plan committed?"},
        factory,
    )
    # ADR 0001, Phase B: nothing generic is handed to the model unasked.
    assert "additionalContext" not in third
    engine = factory(project)
    follow_up = engine.store.latest("claude-code", base["session_id"])
    context = engine.store.list("Context", "task_id", follow_up.task_id, limit=1)[0]
    assert not context.injected
    assert "inspect-first" not in context.text
    assert "test-first" not in context.text


def test_a_check_started_in_the_background_is_not_a_pass(project, factory):
    approve(project)
    payload = {"session_id": "s", "cwd": str(project), "tool_name": "Bash", "tool_use_id": "b1",
               "tool_input": {"command": "pytest -q", "run_in_background": True}}
    call("claude-code", "PreToolUse", payload, factory)
    call("claude-code", "PostToolUse", {**payload, "tool_response": {"stdout": "", "stderr": "", "backgroundTaskId": "x"}},
         factory)
    assert [c.category for c in factory(project).store.list("ToolCall")] == ["shell"]


def test_a_later_command_failing_does_not_fail_a_check_that_passed():
    payload = {"session_id": "s", "tool_name": "Bash", "tool_input": {"command": "pytest -q; ls nope.txt"},
               "error": "Exit code 2\n4 passed in 0.10s\nls: cannot access 'nope.txt': No such file or directory"}
    assert hooks.normalize("claude-code", "PostToolUseFailure", payload).success is True
    payload["error"] = "Exit code 2\n1 failed, 3 passed in 0.10s\nls: cannot access 'nope.txt'"
    assert hooks.normalize("claude-code", "PostToolUseFailure", payload).success is False


def test_changing_into_an_enabled_repository_is_enough_to_record_there(project, factory, tmp_path):
    approve(project)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    payload = {"session_id": "s", "cwd": str(outside), "tool_name": "Bash", "tool_use_id": "1",
               "tool_input": {"command": f'cd "{project.as_posix()}" && python -m pytest -q'}}
    call("claude-code", "PreToolUse", payload, factory)
    assert [c.category for c in factory(project).store.list("ToolCall")] == ["test"]
