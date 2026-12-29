"""Cached counts for the status line and pane, and the project facts given once per session."""

from __future__ import annotations

import time
from pathlib import Path

from .engine import Engine
from .models import VERIFIED_LEVELS
from .project_memory import load_snapshot, read_state, update_state
from .reflexes import reflex_summary

# Evidence scans the whole history, so Stop recomputes it at most this often.
EVIDENCE_REFRESH_SECONDS = 300


def sync_counts(project: Path, evidence_every: float = 0) -> dict[str, object]:
    """Refresh the cached counts from the local Experience Graph."""
    from .metrics import evidence  # metrics imports the reflex modules; import late to keep the graph acyclic

    now = time.time()
    engine = Engine(project)
    try:
        outcomes = engine.store.count("Outcome")
        reflexes = reflex_summary(engine.store)
        counts: dict[str, object] = {
            "experiences": engine.store.count("Experience"),
            # Rows written before evidence levels have none, so an agent's old self-report is not counted here.
            "verified": sum(engine.store.count("Outcome", "evidence_level", level) for level in sorted(VERIFIED_LEVELS)),
            "known_outcomes": outcomes - engine.store.count("Outcome", "status", "unknown"),
            "lessons": engine.store.count("Lesson"),
            "project_reflex_state": reflexes["project_state"],
            "project_reflex_support": reflexes["project_support"],
            "reflexes_learning": reflexes["learning"],
            "reflexes_learned": reflexes["learned"],
            "reflexes_proven": reflexes["proven"],
        }
        if now - float(read_state(project).get("evidence_at") or 0) >= evidence_every:
            counts.update(evidence=evidence(engine), evidence_at=round(now, 3))
        update_state(project, **counts)
        return counts
    finally:
        engine.close()


def session_facts(project: Path, max_commands: int = 4) -> str | None:
    """What is worth knowing once per session: the kind of project and how it is verified. File guesses are
    left out; matched by prompt words, 5% of them were ever opened on real sessions."""
    snapshot = load_snapshot(project)
    commands = [item["command"] for item in (snapshot or {}).get("commands", []) if item.get("state") == "active"]
    if not commands:
        return None
    return (f"[OpenReflex] Project memory: {snapshot.get('project_kind', 'software repository')}. "
            f"Observed project verification: {', '.join(commands[:max_commands])}.")
