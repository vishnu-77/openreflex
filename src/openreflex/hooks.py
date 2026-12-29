"""Lifecycle-hook adapters: translate each agent's hook payloads to engine calls and render its output format.

Supported agents and their native hook protocols:
  claude-code  SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, PostToolUseFailure, PreCompact, Stop, SessionEnd
  codex        same names as Claude Code; there is no failure event, so failures are read from tool_response
  cursor       sessionStart, beforeSubmitPrompt, preToolUse, postToolUse, postToolUseFailure, preCompact, stop,
               sessionEnd; context can only be injected on sessionStart/postToolUse, so prompt-time context is
               delivered with the first tool result
  opencode     events forwarded by plugins/opencode/openreflex.ts (see that file)

A hook must never break the agent: every failure path degrades to an empty, non-blocking response.
"""

import json
import os
import random
import re
import sqlite3
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

from .engine import Engine, is_substantial
from .privacy import VERIFICATION, categorize, named_files, shows_exit_code
from .project import (approval, approved_repository, log_error, project_resolution, project_root, register_session,
                      should_notify_unapproved)

AGENTS = ("claude-code", "codex", "cursor", "opencode")


@dataclass
class Event:
    kind: str
    session: str
    cwd: str | None
    prompt: str = ""
    tool: str = ""
    tool_id: str | None = None
    arguments: object = field(default_factory=dict)
    success: bool | None = True  # None: the result was not seen
    error: str | None = None
    output_chars: int = 0
    assistant_response_chars: int = 0
    assistant_response_substantial: bool = False
    pending_background: int = 0
    pending_crons: int = 0
    transcript: str = ""
    source: str = ""


CLAUDE_KINDS = {"SessionStart": "session_start", "UserPromptSubmit": "prompt", "PreToolUse": "tool_start",
                "PostToolUse": "tool_end", "PostToolUseFailure": "tool_end", "PreCompact": "compaction",
                "PostCompact": "ignored", "Stop": "stop", "SessionEnd": "stop"}
CURSOR_KINDS = {"sessionStart": "session_start", "beforeSubmitPrompt": "prompt", "preToolUse": "tool_start",
                "postToolUse": "tool_end", "postToolUseFailure": "tool_end", "preCompact": "compaction",
                "stop": "stop", "sessionEnd": "stop"}
OPENCODE_KINDS = {"session.created": "session_start", "chat.message": "prompt", "tool.before": "tool_start",
                  "tool.after": "tool_end", "tool.error": "tool_end", "session.compacted": "compaction",
                  "session.idle": "stop", "session.deleted": "stop"}
EXIT_CODE = re.compile(r"(?im)(?:^exit code|exit(?:ed)? with (?:code|status)|exit status|exit_code[\"']?)\s*[:=]?\s*(-?\d+)")


def _size(value: object) -> int:
    if value is None:
        return 0
    return len(value) if isinstance(value, str) else len(json.dumps(value, default=str))


def response_failure(response: object) -> tuple[bool, str | None]:
    if isinstance(response, dict):
        if response.get("is_error") or response.get("isError") or response.get("success") is False \
                or response.get("interrupted") is True:
            return True, str(response.get("error") or response.get("stderr") or response.get("output") or "tool error")
        for key in ("exit_code", "exitCode", "returncode", "status_code"):
            code = response.get(key)
            if isinstance(code, int) and code != 0:
                return True, str(response.get("stderr") or response.get("output") or response.get("stdout")
                                 or f"Exit code {code}")
        return False, None
    if isinstance(response, str):
        match = EXIT_CODE.search(response[:400])
        if match:
            return int(match.group(1)) != 0, response[:4000] if int(match.group(1)) != 0 else None
    return False, None


CHECK_FAILED = re.compile(
    r"(?im)"
    r"^(?:=+ )?(?:\d+ \w+, )*[1-9]\d* (?:failed|errors?)\b.* in \d[\d.]*m?s"
    r"|^={3,} (?:FAILURES|ERRORS) ={3,}|^FAILED \S+::|^no tests ran in |^ERROR: (?:file or directory )?not found"
    r"|^FAILED \((?:failures|errors)="
    r"|^\s*(?:Tests?|Test Files|Test Suites):?\s+[1-9]\d* failed|^\s*[1-9]\d* failing\b"
    r"|^\S* ?fail [1-9]\d*\s*$"  # node --test
    r"|^(?:--- )?(?-i:FAIL)\b"
    r"|test result: FAILED"
    r"|error(?:\[E\d+\])?: could not compile|^error\[E\d+\]"
    r"|\berror TS\d+:"
    r"|✖ \d+ problems?"
    r"|^\S+?:\d+:\d+: (?:[A-Z]{1,4}\d{2,4}|error)\b"  # one lint finding per line
    r"|^Found [1-9]\d* errors?\b(?!.*\b0 remaining)"
    r"|npm ERR!|^npm error|ELIFECYCLE|Test failed\. See above|ERR_PNPM_|Command failed with exit code [1-9]"
    r"|^exit(?: ?code)?\s*[=:]?\s*[1-9]\d*\s*$"
    r"|BUILD FAILED|^FAILURE: Build failed"
)
CHECK_PASSED = re.compile(
    r"(?im)"
    r"^(?:=+ )?(?:\d+ \w+, )*\d+ passed\b.* in \d|^OK\b"
    r"|^\s*(?:Tests?|Test Files|Test Suites):?\s+\d+ passed|^\s*\d+ passing\b|^\S* ?fail 0\s*$"
    r"|test result: ok|^ok\s+\S+\s+[\d.(]"
    r"|All checks passed|\b0 remaining\b|^Success: no issues|already formatted|^\d+ files? left unchanged|\b0 errors\b"
    r"|\bbuilt in \d|Compiled successfully|BUILD SUCCESS|^\s*Finished .* in \d|Build succeeded"
    r"|^exit(?: ?code)?\s*[=:]?\s*0\s*$"
)
SHELL_FAILURE = re.compile(
    r"(?i)is not recognized as (the name of a cmdlet|an internal or external command)"
    r"|CommandNotFoundException|: command not found|No such file or directory"
)


def call_result(agent: str, event: "Event", response: object) -> tuple[bool | None, str | None]:
    """Whether a finished call succeeded, and its error. None: a check whose result cannot be seen.

    A check behind a pipe exits 0 whatever it found, and on real sessions 341 of 361 failing checks were run that way.
    So the exit code counts only when it is the check's own; otherwise the check's own summary has to say how it went.
    """
    failed, error = response_failure(response)
    if failed:
        return False, error
    text = response if isinstance(response, str) else ""
    if isinstance(response, dict):
        text = "\n".join(str(response.get(key) or "") for key in ("stdout", "stderr", "output"))
    exit_code = agent == "claude-code" or (isinstance(response, dict) and "exitCode" in response) \
        or bool(EXIT_CODE.search(text[:400]))
    if categorize(event.tool, event.arguments) in VERIFICATION:
        if isinstance(response, dict) and response.get("backgroundTaskId"):
            return None, None  # only started
        if exit_code and shows_exit_code(event.arguments):
            return True, None
        return printed_result(EXIT_CODE.sub("", text, count=1) if isinstance(response, str) else text)  # not Codex's own
    if agent == "codex" and not exit_code and len(text) < 800 and SHELL_FAILURE.search(text):
        return False, text
    return True, None


def printed_result(output: str) -> tuple[bool | None, str | None]:
    tail = output[-6000:]
    if CHECK_FAILED.search(tail):
        return False, tail
    if CHECK_PASSED.search(tail):
        return True, None
    return (False, output) if len(output) < 800 and SHELL_FAILURE.search(output) else (None, None)


def detect_agent(agent: str, payload: dict) -> str:
    if "cursor_version" in payload or ("conversation_id" in payload and "session_id" not in payload):
        return "cursor"
    return agent


def _text(payload: dict, key: str) -> str:
    value = payload.get(key)
    return value if isinstance(value, str) else ""


def _ident(value: object) -> str:
    return str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ""


def _message(value: object, default: str) -> str:
    if isinstance(value, str) and value:
        return value
    return json.dumps(value, default=str)[:4000] if value not in (None, "", {}, []) else default


def _arguments(value: object) -> object:
    return value if isinstance(value, (dict, list, str)) else {}


def normalize(agent: str, name: str, payload: dict) -> Event:
    if agent in ("claude-code", "codex"):
        name = name or _text(payload, "hook_event_name")
        event = Event(CLAUDE_KINDS.get(name, "ignored"), _ident(payload.get("session_id")), _text(payload, "cwd") or None,
                      prompt=_text(payload, "prompt"), tool=_text(payload, "tool_name"),
                      tool_id=_ident(payload.get("tool_use_id")) or None, arguments=_arguments(payload.get("tool_input")),
                      transcript=_text(payload, "transcript_path"), source=_text(payload, "source"))
        if name == "PostToolUseFailure":
            event.success = False
            interrupted = payload.get("is_interrupt") is True
            event.error = "interrupted by user" if interrupted else _message(payload.get("error"), "tool failed")
            event.output_chars = _size(payload.get("error"))
            if not interrupted and categorize(event.tool, event.arguments) in VERIFICATION \
                    and not shows_exit_code(event.arguments) and printed_result(EXIT_CODE.sub("", event.error, count=1))[0]:
                event.success, event.error = True, None  # the check passed; something else in the command failed
        elif name == "PostToolUse":
            response = payload.get("tool_response")
            event.output_chars = _size(response)
            event.success, event.error = call_result(agent, event, response)
        elif name == "Stop":
            message = _text(payload, "last_assistant_message").strip()
            event.assistant_response_chars = len(message)
            event.assistant_response_substantial = is_substantial(message)
            background = payload.get("background_tasks")
            crons = payload.get("session_crons")
            event.pending_background = len(background) if isinstance(background, list) else 0
            event.pending_crons = len(crons) if isinstance(crons, list) else 0
        return event

    if agent == "cursor":
        name = name or _text(payload, "hook_event_name")
        raw_roots = payload.get("workspace_roots")
        roots = [root for root in raw_roots if isinstance(root, str)] if isinstance(raw_roots, list) else []
        cwd = _text(payload, "cwd") or (roots[0] if roots else None) or os.environ.get("CURSOR_PROJECT_DIR")
        event = Event(CURSOR_KINDS.get(name, "ignored"),
                      _ident(payload.get("conversation_id")) or _ident(payload.get("session_id")), cwd,
                      prompt=_text(payload, "prompt"), tool=_text(payload, "tool_name"),
                      tool_id=_ident(payload.get("tool_use_id")) or None, arguments=_arguments(payload.get("tool_input")))
        if name == "postToolUseFailure":
            event.success = False
            event.error = _message(payload.get("error_message"), _text(payload, "failure_type") or "tool failed")
            event.output_chars = _size(payload.get("error_message"))
        elif name == "postToolUse":
            output = payload.get("tool_output")
            event.output_chars = _size(output)
            try:
                parsed = json.loads(output) if isinstance(output, str) else output
            except ValueError:
                parsed = output
            event.success, event.error = call_result(agent, event, parsed)
        return event

    if agent == "opencode":
        name = name or _text(payload, "event")
        chars = payload.get("output_chars")
        event = Event(OPENCODE_KINDS.get(name, "ignored"), _ident(payload.get("session_id")), _text(payload, "cwd") or None,
                      prompt=_text(payload, "prompt"), tool=_text(payload, "tool"),
                      tool_id=_ident(payload.get("call_id")) or None, arguments=_arguments(payload.get("args")),
                      output_chars=int(chars) if isinstance(chars, (int, float)) and chars >= 0 else 0)
        if name == "tool.error":
            event.success, event.error = False, _message(payload.get("error"), "tool failed")
        return event
    raise ValueError(f"Unsupported agent: {agent}")


_CLAUDE_CONTEXT = {"SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop"}
# Events whose hook output each agent actually shows the model. Alerts raised elsewhere are held for the next one.
CONTEXT_EVENTS = {"claude-code": _CLAUDE_CONTEXT, "codex": _CLAUDE_CONTEXT,
                  "cursor": {"sessionStart", "postToolUse"}, "opencode": {"chat.message", "tool.after"}}


def render_deny(reason: str) -> str:
    """Claude Code PreToolUse: refuse the call before it runs; the reason is shown to the model instead."""
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                              "permissionDecisionReason": reason}})


def render(agent: str, name: str, context: str | None, notice: str | None = None) -> str:
    if agent in ("claude-code", "codex"):
        output: dict = {}
        if context and name in CONTEXT_EVENTS[agent]:
            output["hookSpecificOutput"] = {"hookEventName": name, "additionalContext": context}
        if notice:
            output["systemMessage"] = notice
        return json.dumps(output) if output else ""
    if agent == "cursor":
        if name == "beforeSubmitPrompt":
            return json.dumps({"continue": True})
        if context and name in CONTEXT_EVENTS[agent]:
            return json.dumps({"additional_context": context})
        return json.dumps({})
    if agent == "opencode":
        return json.dumps({"context": context, "notice": notice})
    return ""


def follow_files(agent: str, event: Event, project: Path, engine_factory) -> Path:
    """Record a session started outside any repository (a home folder) in the enabled repository it works on.

    The first file in one moves the session there; after that only an edit in another does, so a look at a
    neighbouring repository does not split the task.
    """
    start = project_resolution(event.cwd)
    if not str(start["source"]).endswith("/directory"):
        return project
    if str(project) != start["project"] and categorize(event.tool, event.arguments) != "edit":
        return project
    base = Path(event.cwd or start["project"])
    found = next(filter(None, map(approved_repository, named_files(event.arguments, base, base, folders=True))), None)
    if found is None or found == project:
        return project
    task = None
    if approval(project):
        engine = engine_factory(project)
        try:
            task = engine.leave(agent, event.session)
        finally:
            engine.close()
    register_session(found, event.session)
    if task:
        engine = engine_factory(found)
        try:
            engine.prompt(agent, event.session, task, can_inject=False)
        finally:
            engine.close()
    return found


def handle(agent: str, name: str, payload: dict, engine_factory=Engine) -> str:
    agent = detect_agent(agent, payload)
    name = name or payload.get("hook_event_name") or payload.get("event") or ""
    event = normalize(agent, name, payload)
    # A tool event that names no tool is malformed; recording it would create a nameless call and a phantom task.
    if event.kind == "ignored" or not event.session or (event.kind in ("tool_start", "tool_end") and not event.tool):
        return render(agent, name, None)
    project = project_root(event.cwd, hook_session=event.session)
    if event.kind == "tool_start":
        project = follow_files(agent, event, project, engine_factory)
    if not approval(project):
        notice = None
        if event.kind in ("session_start", "prompt") and should_notify_unapproved(project):
            if agent == "claude-code":
                notice = (
                    f"↺ OpenReflex · OFF\nLocal project memory is not enabled for {project.name}. "
                    "Run /openreflex once (or /openreflex:openreflex if Claude shows the namespaced form)."
                )
            else:
                notice = (
                    f"OpenReflex is installed but not enabled for {project.name}. "
                    "Run `openreflex approve` in this project to enable local execution memory."
                )
        return render(agent, name, None, notice)

    engine = engine_factory(project)
    try:
        context = None
        notice = None
        if event.kind == "session_start":
            # /clear starts a new session: hand it the cleared task's summary instead of its full history.
            context = (engine.handoff(agent) if event.source == "clear" else
                       engine.recovery(agent, event.session) if event.source == "compact" else None)
        elif event.kind == "prompt":
            hint = engine.context_reset_hint(agent, event.session, event.prompt) if agent == "claude-code" else None
            context = engine.prompt(agent, event.session, event.prompt, can_inject=agent != "cursor")
            if agent == "claude-code":
                notice = "\n\n".join(part for part in (hint, engine.take_notice(agent, event.session)) if part) or None
        elif event.kind == "tool_start":
            if agent == "claude-code" and name == "PreToolUse":
                reason = engine.blocked_retry(agent, event.session, event.tool, event.arguments)
                if reason:
                    return render_deny(reason)
            context = engine.tool_start(agent, event.session, event.tool_id, event.tool, event.arguments,
                                        deliverable=name in CONTEXT_EVENTS.get(agent, ()), cwd=event.cwd)
        elif event.kind == "tool_end":
            context = engine.tool_end(agent, event.session, event.tool_id, event.tool, event.arguments,
                                      event.success, event.error, event.output_chars,
                                      deliverable=name in CONTEXT_EVENTS.get(agent, ()), cwd=event.cwd)
            if agent == "claude-code":
                notice = engine.take_notice(agent, event.session)
        elif event.kind == "compaction":
            engine.compaction(agent, event.session)
        elif event.kind == "stop":
            if name == "Stop" and (event.pending_background or event.pending_crons):
                engine.wait(agent, event.session, event.transcript)
                total = event.pending_background + event.pending_crons
                detail = []
                if event.pending_background:
                    detail.append(f"{event.pending_background} background")
                if event.pending_crons:
                    detail.append(f"{event.pending_crons} scheduled")
                notice = f"↺ OpenReflex · WAITING\n{total} pending · " + " · ".join(detail)
            else:
                engine.stop(agent, event.session, assistant_completed=event.assistant_response_substantial,
                            transcript=event.transcript)
                # Missing verification is retained as internal evidence state. Ambient Stop never
                # nags the agent or user merely because OpenReflex did not observe a post-change check.
                if agent == "claude-code":
                    notice = engine.take_notice(agent, event.session)
        return render(agent, name, context, notice)
    finally:
        engine.close()


def safe_handle(agent: str, name: str, raw: str) -> str:
    started = time.monotonic()
    try:
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            raise ValueError("hook payload must be a JSON object")
        while True:
            try:
                return handle(agent, name, payload)
            except sqlite3.OperationalError as error:
                if "locked" not in str(error) or time.monotonic() - started > 3:
                    raise
                time.sleep(random.uniform(0.05, 0.3))
    except Exception as error:  # noqa: BLE001 - a hook must never take the agent down
        frames = [frame for frame in traceback.extract_tb(error.__traceback__) if "openreflex" in frame.filename]
        site = f" at {os.path.basename(frames[-1].filename)}:{frames[-1].lineno}" if frames else ""
        log_error(f"hook {agent} {name}: {type(error).__name__}: {error}{site}")
        try:
            return render(agent if agent in AGENTS else "claude-code", name, None)
        except Exception:  # noqa: BLE001
            return ""
