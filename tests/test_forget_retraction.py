"""ADR 0001, decision 2 (memory lifecycle, "deleted"): forgetting an experience removes everything learned from it.
Forgetting again changes nothing.
"""
import pytest

from openreflex.engine import Engine
from openreflex.store import database_path

from .conftest import run_task
from .test_engine import FIX_SCRIPT

PROMPT = "Fix the login bug where expired tokens are accepted"


def task(project, clock, session, prompt=PROMPT):
    engine = Engine(project, clock=clock)
    try:
        outcome, _ = run_task(engine, clock, session, prompt, FIX_SCRIPT)
        clock.advance(600)
        return engine.store.find("Experience", execution_id=outcome.execution_id)[0]
    finally:
        engine.close()


def forget(project, clock, experience_id):
    engine = Engine(project, clock=clock)
    try:
        return engine.forget_experience(experience_id)
    finally:
        engine.close()


def fixes(project, clock) -> list[int]:
    """In how many tasks each known fix was made."""
    engine = Engine(project, clock=clock)
    try:
        return [tasks for _, tasks in engine.known_fixes()]
    finally:
        engine.close()


def test_forgetting_a_task_takes_its_known_fix_with_it(project, clock):
    first, second = task(project, clock, "s1"), task(project, clock, "s2")
    assert fixes(project, clock) == [2]
    forget(project, clock, first.id)
    assert fixes(project, clock) == [1], "the remaining task still proves it"
    forget(project, clock, second.id)
    assert fixes(project, clock) == []


def test_later_recall_records_stop_pointing_at_a_forgotten_experience(project, clock):
    first = task(project, clock, "s1")
    task(project, clock, "s2")
    forget(project, clock, first.id)
    engine = Engine(project, clock=clock)
    try:
        assert not [c for c in engine.store.list("Context") if first.id in c.experience_ids]
    finally:
        engine.close()


def test_forgetting_twice_changes_nothing_the_second_time(project, clock):
    first = task(project, clock, "s1")
    task(project, clock, "s2")
    forget(project, clock, first.id)
    with pytest.raises(ValueError):
        forget(project, clock, first.id)
    assert fixes(project, clock) == [1]


def test_nothing_of_a_forgotten_task_stays_readable_on_disk(project, clock):
    first = task(project, clock, "s1", "Fix the UNIQUEWORD login bug where expired tokens are accepted")
    task(project, clock, "s2", "Fix the login bug where expired tokens are accepted again")
    forget(project, clock, first.id)
    folder = database_path(project).parent
    assert not [f.name for f in folder.iterdir() if f.name.startswith("experience") and b"UNIQUEWORD" in f.read_bytes()]
    engine = Engine(project, clock=clock)
    try:  # the later task was shown the first one's fix
        assert engine.store.list("Context") and not [c for c in engine.store.list("Context") if c.text or c.injected_text]
        assert not [d for e in engine.store.list("Execution") for d in e.decision_history if d.get("note")]
    finally:
        engine.close()
