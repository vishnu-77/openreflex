"""Managed project memory for cold-start reduction.

Project memory is intentionally separate from execution memory. It is built from
local repository structure and configuration, carries provenance + freshness, and
never claims that a route worked until execution/outcome evidence says so.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .project import atomic_write_text
from .store import database_path

SNAPSHOT_SCHEMA = "project-memory.v2"  # v1 also held the Project Map; an old file is rebuilt without it
STATE_SCHEMA = "openreflex-ui.v1"
FRESHNESS_CHECK_SECONDS = 15
STALE_LOCK_SECONDS = 180
# Stale must be well under the default timeout, or a lock abandoned by a crashed process is
# never reclaimed before a default caller times out instead.
STATE_LOCK_TIMEOUT_SECONDS = 2.0
STATE_LOCK_STALE_SECONDS = 1.0
IGNORE_DIRS = {
    ".git", ".hg", ".svn", ".idea", ".vscode", ".next", ".venv", "venv", "node_modules", "vendor",
    "dist", "build", "target", "coverage", ".terraform", ".tox", ".nox", "__pycache__",
}
SOURCE_NAMES = {
    "README.md", "README.rst", "AGENTS.md", "CLAUDE.md", "Makefile", "justfile", "package.json", "pyproject.toml",
    "go.mod", "Cargo.toml", "Chart.yaml", "values.yaml", "values.schema.json", "requirements.txt", "tox.ini",
    "pytest.ini", ".pre-commit-config.yaml", "Taskfile.yml", "Taskfile.yaml",
}
COMMAND_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("helm lint", "lint", re.compile(r"\bhelm\s+lint\b", re.I)),
    ("helm template", "build", re.compile(r"\bhelm\s+template\b", re.I)),
    ("helm test", "test", re.compile(r"\bhelm\s+(?:test|unittest)\b", re.I)),
    ("helm dry-run", "build", re.compile(r"\bhelm\s+(?:install|upgrade)\b[^\n]{0,180}--dry-run\b", re.I)),
    ("ct lint", "lint", re.compile(r"\bct\s+lint\b", re.I)),
    ("ct install", "test", re.compile(r"\bct\s+install\b", re.I)),
    ("kubeconform", "lint", re.compile(r"\bkubeconform\b", re.I)),
    ("kubeval", "lint", re.compile(r"\bkubeval\b", re.I)),
    ("yamllint", "lint", re.compile(r"\byamllint\b", re.I)),
    ("pytest", "test", re.compile(r"\b(?:python\s+-m\s+)?pytest\b", re.I)),
    ("ruff", "lint", re.compile(r"\bruff\b", re.I)),
    ("npm test", "test", re.compile(r"\b(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test\b", re.I)),
    ("npm lint", "lint", re.compile(r"\b(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:lint|typecheck)\b", re.I)),
    ("npm build", "build", re.compile(r"\b(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?build\b", re.I)),
    ("go test", "test", re.compile(r"\bgo\s+test\b", re.I)),
    ("cargo test", "test", re.compile(r"\bcargo\s+test\b", re.I)),
    ("cargo build", "build", re.compile(r"\bcargo\s+build\b", re.I)),
)


def memory_dir(project: Path) -> Path:
    return database_path(project).parent


def snapshot_path(project: Path) -> Path:
    return memory_dir(project) / "project-memory.json"


def state_path(project: Path) -> Path:
    return memory_dir(project) / "state.json"


def state_lock_path(project: Path) -> Path:
    return memory_dir(project) / "state.lock"


def lock_path(project: Path) -> Path:
    return memory_dir(project) / "primer.lock"


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def read_state(project: Path) -> dict:
    state = read_json(state_path(project))
    return state if state.get("schema_version") == STATE_SCHEMA else {}


def _acquire_state_lock(project: Path, timeout: float = STATE_LOCK_TIMEOUT_SECONDS) -> Path:
    """Serialize the tiny UI-cache read/modify/write across parallel hook processes."""
    path = state_lock_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(f"{os.getpid()} {time.time()}\n")
            return path
        except (FileExistsError, PermissionError) as error:
            # Windows can transiently report access denied rather than FileExistsError while another process
            # owns or is deleting the lock file. Treat it as bounded contention, never as a silent success.
            try:
                if path.exists() and time.time() - path.stat().st_mtime >= STATE_LOCK_STALE_SECONDS:
                    path.unlink(missing_ok=True)
                    continue
            except FileNotFoundError:
                continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise TimeoutError(f"timed out waiting for OpenReflex state lock: {path}") from error
            time.sleep(0.005)


def _release_state_lock(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def update_state(project: Path, phase: str | None = None, *, lock_timeout: float = STATE_LOCK_TIMEOUT_SECONDS,
                 **fields) -> dict:
    lock = _acquire_state_lock(project, lock_timeout)
    try:
        state = read_state(project)
        state.setdefault("schema_version", STATE_SCHEMA)
        state.setdefault("project", project.name)
        if phase and phase != state.get("phase"):
            state["phase"] = phase
            state["phase_changed_at"] = round(time.time(), 3)
        state.update({key: value for key, value in fields.items() if value is not None})
        state["updated_at"] = round(time.time(), 3)
        atomic_write_text(state_path(project), json.dumps(state, indent=2, sort_keys=True))
        return state
    finally:
        _release_state_lock(lock)


def load_snapshot(project: Path) -> dict:
    snapshot = read_json(snapshot_path(project))
    return snapshot if snapshot.get("schema_version") == SNAPSHOT_SCHEMA else {}


def _git_head(project: Path) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(project), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=0.35, check=False,
        )
        value = result.stdout.strip()
        return value if result.returncode == 0 and re.fullmatch(r"[0-9a-fA-F]{40}", value) else None
    except (OSError, subprocess.SubprocessError):
        return None


def _walk(project: Path, limit: int = 2500) -> list[Path]:
    result: list[Path] = []
    for root, dirs, files in os.walk(project):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS and not d.startswith(".cache")]
        base = Path(root)
        for name in files:
            path = base / name
            try:
                rel = path.relative_to(project)
            except ValueError:
                continue
            if len(rel.parts) > 12:
                continue
            result.append(path)
            if len(result) >= limit:
                return result
    return result


def _source_candidate(path: Path, project: Path) -> bool:
    rel = path.relative_to(project).as_posix()
    return path.name in SOURCE_NAMES or rel.startswith(".github/workflows/") or rel.startswith(".gitlab/")


def _hash_file(path: Path, max_bytes: int = 512_000) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            digest.update(handle.read(max_bytes))
    except OSError:
        return ""
    return digest.hexdigest()


def _read_source(path: Path, max_chars: int = 120_000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:max_chars]
    except OSError:
        return ""


def _project_kind(paths: list[Path]) -> tuple[str, list[str]]:
    names = {path.name for path in paths}
    suffixes = {path.suffix for path in paths}
    tech: list[str] = []
    if "Chart.yaml" in names:
        tech += ["Helm", "Kubernetes"]
    if "pyproject.toml" in names or "requirements.txt" in names:
        tech.append("Python")
    if "package.json" in names:
        tech.append("Node.js")
    if "go.mod" in names:
        tech.append("Go")
    if "Cargo.toml" in names:
        tech.append("Rust")
    if ".tf" in suffixes:
        tech.append("Terraform")
    unique = list(dict.fromkeys(tech))
    return (" / ".join(unique) if unique else "software repository", unique)


def _fact_key(kind: str, value: str, source: str) -> str:
    return hashlib.sha256(f"{kind}\0{value}\0{source}".encode()).hexdigest()[:20]


def build_snapshot(project: Path, *, now: float | None = None) -> dict:
    """Build a bounded, local, provenance-aware project-memory snapshot."""
    built_at = time.time() if now is None else now
    paths = _walk(project)
    project_kind, technologies = _project_kind(paths)
    old = load_snapshot(project)
    source_records: list[dict] = []
    facts: list[dict] = []
    commands: dict[str, dict] = {}

    for path in paths:
        if not _source_candidate(path, project):
            continue
        rel = path.relative_to(project).as_posix()
        source_hash = _hash_file(path)
        try:
            stat = path.stat()
            source_size, source_mtime = stat.st_size, stat.st_mtime_ns
        except OSError:
            source_size, source_mtime = 0, 0
        text = _read_source(path)
        source_records.append({"path": rel, "source_hash": source_hash,
                               "size": source_size, "mtime_ns": source_mtime})
        for command, category, pattern in COMMAND_PATTERNS:
            if pattern.search(text):
                commands.setdefault(command, {"command": command, "category": category, "source": rel,
                                              "source_hash": source_hash, "confidence": 0.95, "state": "active"})

    for technology in technologies:
        facts.append({"id": _fact_key("technology", technology, "repository-structure"), "kind": "technology",
                      "value": technology, "source": "repository-structure", "source_hash": "", "confidence": 0.9,
                      "state": "active", "last_seen_at": round(built_at, 3)})
    for item in commands.values():
        facts.append({"id": _fact_key("verification", item["command"], item["source"]), "kind": "verification",
                      "value": item["command"], "source": item["source"], "source_hash": item["source_hash"],
                      "confidence": item["confidence"], "state": "active", "last_seen_at": round(built_at, 3)})

    active_ids = {fact["id"] for fact in facts}
    for previous in old.get("facts", []):
        if previous.get("id") not in active_ids and previous.get("state") == "active":
            stale = dict(previous)
            stale["state"] = "stale"
            stale["confidence"] = round(float(stale.get("confidence", 0.5)) * 0.5, 3)
            stale["stale_at"] = round(built_at, 3)
            facts.append(stale)

    head = _git_head(project)
    digest = hashlib.sha256()
    for item in sorted(source_records, key=lambda x: x["path"]):
        digest.update(f"{item['path']}:{item['source_hash']}\n".encode())
    snapshot = {
        "schema_version": SNAPSHOT_SCHEMA,
        "generation": int(old.get("generation", 0)) + 1,
        "project": project.name,
        "project_kind": project_kind,
        "technologies": technologies,
        "git_head": head,
        "source_fingerprint": digest.hexdigest(),
        "built_at": round(built_at, 3),
        "files_seen": len(paths),
        "sources": source_records,
        "commands": sorted(commands.values(), key=lambda item: (item["category"], item["command"])),
        "facts": facts,
    }
    atomic_write_text(snapshot_path(project), json.dumps(snapshot, indent=2, sort_keys=True))
    update_state(project, "ready", memory="ready", project_kind=project_kind,
                 facts=sum(fact.get("state") == "active" for fact in facts),
                 refresh_checked_at=round(built_at, 3), last_known_head=head)
    return snapshot


def _sources_unchanged(project: Path, snapshot: dict) -> bool:
    for item in snapshot.get("sources", []):
        rel = item.get("path")
        if not isinstance(rel, str) or not rel:
            continue
        try:
            stat = (project / rel).stat()
        except OSError:
            return False
        if stat.st_size != item.get("size") or stat.st_mtime_ns != item.get("mtime_ns"):
            return False
    return True


def snapshot_is_fresh(project: Path, snapshot: dict | None = None) -> bool:
    snapshot = snapshot or load_snapshot(project)
    if not snapshot:
        return False
    state = read_state(project)
    now = time.time()
    checked = float(state.get("refresh_checked_at") or 0)
    if state.get("memory") == "ready" and now - checked < FRESHNESS_CHECK_SECONDS:
        return True
    current_head = _git_head(project)
    source_ok = _sources_unchanged(project, snapshot)
    head_ok = not (current_head and snapshot.get("git_head")) or current_head == snapshot.get("git_head")
    update_state(project, refresh_checked_at=round(now, 3), last_known_head=current_head)
    return source_ok and head_ok


def _claim_lock(project: Path, stale_after: float = STALE_LOCK_SECONDS) -> bool:
    path = lock_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.exists() and time.time() - path.stat().st_mtime < stale_after:
            return False
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(f"{os.getpid()} {time.time()}\n")
        return True
    except FileExistsError:
        try:
            if time.time() - path.stat().st_mtime >= stale_after:
                path.unlink(missing_ok=True)
                return _claim_lock(project, stale_after)
        except OSError:
            pass
        return False
    except OSError:
        return False


def run_worker(project: Path) -> dict:
    path = lock_path(project)
    if not path.exists() and not _claim_lock(project):
        return load_snapshot(project)
    try:
        phase = "refreshing" if load_snapshot(project) else "reflexing"
        update_state(project, phase, memory="building")
        return build_snapshot(project)
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def ensure_background_refresh(project: Path) -> str:
    """Return immediately; start a detached local primer only when memory is absent/stale."""
    snapshot = load_snapshot(project)
    state = read_state(project)
    if snapshot_is_fresh(project, snapshot):
        if state.get("memory") != "ready":
            update_state(project, "ready", memory="ready", project_kind=snapshot.get("project_kind"),
                         facts=sum(f.get("state") == "active" for f in snapshot.get("facts", [])))
        return "ready"
    if not _claim_lock(project):
        return "refreshing" if snapshot else "reflexing"
    phase = "refreshing" if snapshot else "reflexing"
    update_state(project, phase, memory="building")
    command = [sys.executable, "-m", "openreflex", "primer-worker", "--project", str(project)]
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                    "close_fds": True}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(command, **kwargs)  # noqa: S603 - fixed local executable + arguments
    except OSError:
        lock_path(project).unlink(missing_ok=True)
        update_state(project, "cold", memory="unavailable")
        return "cold"
    return phase
