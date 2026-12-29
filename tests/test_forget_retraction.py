"""ADR 0001, decision 2 (memory lifecycle, "deleted"): forgetting an experience removes its influence from every
derived Reflex, ranking and index, by recomputing from the evidence that remains. Forgetting again changes nothing.
"""
import pytest

from openreflex.engine import Engine
from openreflex.metrics import evidence

from .conftest import run_task
from .test_engine import FIX_SCRIPT

PROMPT = "Fix the login bug where expired tokens are accepted"


def task(project, clock, session, prompt=PROMPT):
    engine = Engine(project, clock=clock)
    try:
        outcome, _ = run_task(engine, clock, session, prompt, FIX_SCRIPT)
        experience = engine.store.find("Experience", execution_id=outcome.execution_id)[0]
    finally:
        engine.close()
    clock.advance(600)
    return experience


def forget(project, clock, experience_id):
    engine = Engine(project, clock=clock)
    try:
        return engine.forget_experience(experience_id)
    finally:
        engine.close()


def reflexes(project, clock):
    engine = Engine(project, clock=clock)
    try:
        return engine.store.list_reflexes()
    finally:
        engine.close()


def test_forgetting_removes_the_experience_from_every_reflex(project, clock):
    first, second = task(project, clock, "s1"), task(project, clock, "s2")
    before = {r.id: r for r in reflexes(project, clock)}
    assert before and all(r.support_count == 2 for r in before.values() if first.id in r.evidence_ids)

    forget(project, clock, first.id)
    after = reflexes(project, clock)
    assert after, "the remaining experience still supports its Reflexes"
    for reflex in after:
        assert first.id not in reflex.evidence_ids
        assert reflex.support_count == 1 and reflex.success_count == 1 and reflex.verified_count == 1
        assert second.id in reflex.evidence_ids


def test_forgetting_the_last_experience_of_a_family_removes_its_reflex(project, clock):
    only = task(project, clock, "s1")
    assert reflexes(project, clock)
    forget(project, clock, only.id)
    assert reflexes(project, clock) == []


def test_later_recall_records_stop_pointing_at_a_forgotten_experience(project, clock):
    seed = task(project, clock, "s1")
    task(project, clock, "s2")  # recalls the seed
    engine = Engine(project, clock=clock)
    try:
        assert any(seed.id in c.experience_ids for c in engine.store.list("Context"))
    finally:
        engine.close()
    forget(project, clock, seed.id)
    engine = Engine(project, clock=clock)
    try:
        assert not any(seed.id in c.experience_ids for c in engine.store.list("Context"))
        assert evidence(engine)["recall"]["shown"] == 0
    finally:
        engine.close()


def test_forgetting_twice_changes_nothing_the_second_time(project, clock):
    first = task(project, clock, "s1")
    task(project, clock, "s2")
    forget(project, clock, first.id)
    state = [(r.id, r.support_count) for r in reflexes(project, clock)]
    with pytest.raises(ValueError):
        forget(project, clock, first.id)
    assert [(r.id, r.support_count) for r in reflexes(project, clock)] == state


def test_relearning_after_forgetting_starts_from_the_remaining_evidence(project, clock):
    first = task(project, clock, "s1")
    forget(project, clock, first.id)
    again = task(project, clock, "s2")
    for reflex in reflexes(project, clock):
        assert reflex.evidence_ids == [again.id] and reflex.support_count == 1
