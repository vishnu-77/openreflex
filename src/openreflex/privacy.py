"""Minimize telemetry before persistence; never read accessed files or transcripts."""

import hashlib
import json
import os
import re
from collections.abc import Iterator
from pathlib import Path

SECRET = re.compile(
    r"(?i)(bearer\s+|authorization:\s*\w+\s+)[\w.\-+/=]+|"
    r"((?:api[_-]?key|access[_-]?key(?:[_-]?id)?|token|password|passwd|secret)[\"']?\s*[=:]\s*|"
    r"--?[\w-]*(?:password|passwd|token|secret|api-?key)\s+)(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)|"
    r"(://[^\s:/@]+:)[^\s@]+(?=@)|"  # user:password in an address
    r"\b(?:sk-|gh[opsur]_|github_pat_|glpat-|npm_|xox[a-z]-)[\w\-]{8,}|\bA[KS]IA[0-9A-Z]{16}\b|\bAIza[\w\-]{30,}|"
    r"\beyJ[\w\-]{10,}\.[\w\-]+\.[\w\-]+|"
    r"-----BEGIN [^-]*PRIVATE KEY-----[\s\S]*?-----END [^-]*PRIVATE KEY-----"
)
PATCH_FILE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.MULTILINE)

CATEGORY_BY_TOOL = {
    "read": "read", "view": "read", "notebookread": "read", "read_file": "read",
    "edit": "edit", "write": "edit", "multiedit": "edit", "notebookedit": "edit", "apply_patch": "edit",
    "str_replace": "edit", "create": "edit", "patch": "edit", "edit_file": "edit", "write_file": "edit",
    "grep": "search", "glob": "search", "ls": "search", "list": "search", "codebase_search": "search",
    "file_search": "search", "search": "search", "list_dir": "search",
    "webfetch": "web", "websearch": "web", "fetch": "web",
    "task": "delegate", "agent": "delegate",
    "todowrite": "plan", "todoread": "plan", "exitplanmode": "plan", "update_plan": "plan",
}
SHELL_TOOLS = {"bash", "shell", "local_shell", "exec_command", "run_terminal_cmd", "terminal", "powershell"}
COMMAND_CATEGORIES = [
    ("test", re.compile(r"\b(pytest|jest|vitest|mocha|rspec|phpunit|unittest|nox|tox|go test|cargo test|"
                        r"dotnet test|node (?:--\S+ )*--test|mvn (?:-\S+ )*test|gradlew? test|(?:npm|pnpm|yarn|bun) (?:run )?test|"
                        r"make test|ctest|helm (?:test|unittest)|ct install)\b")),
    ("lint", re.compile(r"\b(ruff|eslint|flake8|pylint|mypy|pyright|clippy|golangci-lint|prettier|biome|"
                        r"stylelint|tsc --noEmit|(?:npm|pnpm|yarn|bun) (?:run )?(?:lint|typecheck)|"
                        r"helm lint|ct lint|kubeconform|kubeval|yamllint)\b")),
    ("build", re.compile(r"\b(tsc|cargo build|go build|mvn|gradlew?|make|cmake|webpack|vite build|"
                         r"(?:npm|pnpm|yarn|bun) (?:run )?build|dotnet build|helm template|helmfile template)\b|"
                         r"\bhelm (?:install|upgrade)\b[^;&|\n]*--dry-run\b")),
    ("vcs", re.compile(r"^\s*(git|gh)\b")),
    ("search", re.compile(r"^\s*(grep|rg|ag|find|fd|ls|tree|dir|Get-ChildItem|Select-String)\b")),
    ("read", re.compile(r"^\s*(cat|head|tail|less|more|sed -n|type|Get-Content)\b")),
]
VERIFICATION = {"test", "lint", "build"}
PROGRESS = VERIFICATION | {"edit"}
NOISE_LINE = re.compile(r"^(Traceback|File \"|\s*at |[-=~^]{3,}|\s*$)")
# A runner's closing lines: that something failed, not what.
RUN_SUMMARY = re.compile(r"^[=!]{3,} |^(?:(?:Tests?|Test Suites|Test Files):?\s*)?\d+ (?:failed|passed|errors?)\b|"
                         r"^\[?ELIFECYCLE|Test failed\. See above|^error: test failed|^FAILED \(|^npm (?:ERR!|error)\b", re.I)
# The line with which a runner names the test that failed.
FAILED_TEST = re.compile(r"^(?:FAILED \S+::\S|(?:--- )?FAIL: \S|FAIL\s+\S+ > |test \S+ \.\.\. FAILED|not ok \S+ - \S|"
                         r"[✖✗×●] (?!failing tests|\S+ problems?|Test suite failed))")
FAILED_COUNT = re.compile(r"\b(\d+) fail(?:ed|ing|ures?)\b|\b(?:fail|failures=)\s?(\d+)\b|\b(?:failures|errors)=(\d+)")
UNCHANGING = {"read", "search", "web", "plan"}  # calls that cannot change a file


def redact(value: str, limit: int = 2000) -> str:
    return SECRET.sub(lambda m: (m.group(1) or m.group(2) or m.group(3) or "") + "[REDACTED]", value)[:limit]


# Arguments that describe or bound a call without changing what it does. Claude's Bash tool gets a fresh
# model-written `description` every time, which made identical retried commands look distinct.
VOLATILE_ARGUMENTS = frozenset({"description", "justification", "timeout", "timeout_ms"})


def fingerprint(name: str, arguments: object) -> str:
    # Full inputs are deliberately discarded, but the hash distinguishes repeated calls.
    if isinstance(arguments, dict):
        arguments = {key: value for key, value in arguments.items() if key not in VOLATILE_ARGUMENTS}
    return hashlib.sha256((name + json.dumps(arguments, sort_keys=True, default=str)).encode()).hexdigest()


def categorize(name: str, arguments: object) -> str:
    """Coarse action category; a shell command is classified here and then discarded."""
    lowered = name.lower()
    if lowered.startswith(("mcp__", "mcp:")):
        return "mcp"
    if lowered in SHELL_TOOLS or any(word in lowered for word in ("shell", "bash", "terminal")):
        command = arguments.get("command", arguments.get("cmd", "")) if isinstance(arguments, dict) else arguments
        if isinstance(command, list):
            command = " ".join(map(str, command))
        command = str(command or "")
        if PATCH_FILE.search(command) or "apply_patch" in command:
            return "edit"
        return _command_category(command)
    return CATEGORY_BY_TOOL.get(lowered, "other")


# Commands that only set up context (location, echo) and say nothing about what the call is for.
NEUTRAL_COMMAND = re.compile(r"^\s*(cd|pushd|popd|Set-Location|Get-Location|pwd|echo|Write-Output|Write-Host|clear|cls)\b", re.I)
LOOKUP_CATEGORIES = {"search", "read", "vcs"}


def _command_category(command: str) -> str:
    """Classify a possibly compound command by the program each segment runs, not by words in its arguments.

    `Get-Location; rg --files -g '*test*' -g pytest.ini` is a search, even though "pytest" appears in an argument.
    """
    segments = [s for s in re.split(r"\s*(?:;|&&|\|\||\n)\s*", command) if s.strip() and not NEUTRAL_COMMAND.match(s)]
    first_lookup = None
    for segment in segments:
        head = next((category for category, pattern in COMMAND_CATEGORIES
                     if category in LOOKUP_CATEGORIES and pattern.search(segment)), None)
        if head:
            first_lookup = first_lookup or head
            continue  # a search or read never becomes a test just because its arguments mention one
        for category, pattern in COMMAND_CATEGORIES:
            if category not in LOOKUP_CATEGORIES and pattern.search(segment):
                return category
    return first_lookup or "shell"


def shows_exit_code(arguments: object) -> bool:
    """Whether a shell command's exit code is that of the check it runs, not of a pipe, a later command or `|| true`."""
    command = arguments.get("command", arguments.get("cmd", "")) if isinstance(arguments, dict) else arguments
    command = " ".join(map(str, command)) if isinstance(command, list) else str(command or "")
    bare = re.sub(r"\"[^\"]*\"|'[^']*'", "''", command).strip("; \n")
    *earlier, last = re.split(r"[;\n]|\|\||(?<![&>])&(?![&>])", bare)
    return "|" not in last and _command_category(last) in VERIFICATION \
        and not any(_command_category(part) in VERIFICATION for part in earlier)


def error_signature(error: str | None) -> str | None:
    """A short, low-cardinality error signature: the failed test, or the last meaningful line, with volatile tokens masked."""
    if not error:
        return None
    if len(error) > 8000:  # runners sum up at the end, most other tools fail at the start
        error = error[:2000] + "\n" + error[-6000:]
    # Strip pytest's "E   " / "F   " gutters and CLI "error: " style prefixes are kept as meaningful text.
    stripped = [re.sub(r"^[EF]\s{2,}", "", line.strip()) for line in redact(error, 10_000).splitlines()]
    tests = [line for line in stripped if FAILED_TEST.match(line)]
    lines = [line for line in stripped if not NOISE_LINE.match(line)]
    # Python/JS put the exception last; most CLIs put it first. Prefer a line that names an error.
    named = [line for line in lines if re.search(r"(?i)error|exception|fail|denied|not found|cannot", line)]
    # A test runner's closing tally ("2 failed in 0.03s") says less than the failing test line above it.
    named = tests or [line for line in named if not RUN_SUMMARY.search(line)] or named
    line = (named or lines or [""])[-1 if named else 0]
    if len(line) < 4:
        return None
    # Relative paths stay: they are stored anyway, and test_get in one file is not test_get in another.
    line = re.sub(r"(?<![\w.~\-])(?:[A-Za-z]:)?[\\/][^\s:'\"]+", "<path>", line)
    line = re.sub(r"0x[0-9a-fA-F]+|\b\d+(?:\.\d+)?(?:ms|s)?\b", "<n>", line)
    line = re.sub(r"(['\"]).{1,80}?\1", "<str>", line)[:160]
    if tests:  # with others failing too it is another state of the work: five failures, then four, is progress
        counts = [int(next(filter(None, match))) for match in FAILED_COUNT.findall("\n".join(stripped))]
        others = max([len(set(tests)), *counts[-1:]]) - 1
        line += f" (and {others} more)" if others > 0 else ""
    return line


SHELL_WORD = re.compile(r"\"([^\"\n]*)\"|'([^'\n]*)'|([^\s\"'|&;<>()]+)")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1.*?^\s*\2\s*$", re.MULTILINE | re.DOTALL)
CHANGE_DIRECTORY = {"cd", "pushd", "set-location"}


def _native(word: str) -> str:
    """Git Bash writes D:\\work as /d/work."""
    return re.sub(r"^/([A-Za-z])(?=/|$)", r"\1:/", word) if os.name == "nt" else word


def shell_files(command: str, cwd: Path, folders: bool = False) -> Iterator[Path]:
    """Existing files a shell command names as whole words, following any `cd` in it. The command is not kept.

    With folders, also the ones it changes into."""
    base, moving = cwd, False
    for match in list(SHELL_WORD.finditer(HEREDOC.sub(" ", command[:20_000])))[:300]:
        word = next(group for group in match.groups() if group is not None)
        if word.lower() in CHANGE_DIRECTORY:
            moving = True
            continue
        if word.startswith("-"):
            word = word.partition("=")[2]  # --config=a.toml
        # A network path is never looked up: only asking whether it exists would contact that machine.
        if not word or word.startswith(("//", "\\\\")):
            continue
        path = base / _native(word if moving else re.sub(r"(:\d+)+$", "", word))  # a.py:12
        if moving:
            base, moving = path, False
            if folders:
                yield path
            continue
        try:
            if path.is_file():
                yield path
        except (OSError, ValueError):
            continue


def named_files(arguments: object, base: Path, cwd: Path | None = None, folders: bool = False) -> Iterator[Path]:
    """Every file a tool call names, inside the project or not; callers keep only what they may."""
    def visit(value: object, depth: int = 0) -> Iterator[Path]:
        if depth > 8:
            return
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"file_path", "filePath", "path", "filename", "notebook_path"} and isinstance(item, str):
                    yield base / item
                elif isinstance(item, str) and key in {"input", "patch", "command", "cmd"}:
                    for match in PATCH_FILE.finditer(item[:200_000]):
                        yield base / match.group(1).strip()
                    if key in {"command", "cmd"}:
                        yield from shell_files(item, cwd or base, folders)
                elif isinstance(item, (dict, list)):
                    yield from visit(item, depth + 1)
        elif isinstance(value, list):
            for item in value[:100]:
                yield from visit(item, depth + 1)

    yield from visit(arguments)


def file_paths(arguments: object, project: Path, cwd: Path | None = None) -> list[str]:
    """Project-relative paths a tool call names; anything outside the project is dropped entirely."""
    found: set[str] = set()
    root = project.resolve()
    for path in named_files(arguments, project, cwd):
        try:
            relative = path.resolve().relative_to(root)
        except (ValueError, OSError):
            continue
        if relative.parts:
            found.add(redact(relative.as_posix(), 300))
    return sorted(found)[:100]
