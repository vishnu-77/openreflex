"""Caller-owned sandbox experiments. Never replay captured commands automatically."""
from dataclasses import dataclass
from typing import Callable, Sequence
import math
import random
from .execution_utility import comparative_utility


@dataclass(frozen=True)
class Trial:
    correct: bool
    tokens: int
    seconds: float


def paired_trials(task_ids: Sequence[str], run: Callable[[str, str], Trial], seed: int = 0):
    """Run independent arms. Caller must reset state, pin model and verify outputs.
    IDs identify independent held-out tasks; duplicates are rejected.
    """
    if len(set(task_ids)) != len(task_ids):
        raise ValueError("duplicate task identifiers")
    rng = random.Random(seed)
    pairs = []
    for task in task_ids:
        arms = ["baseline", "treatment"]
        rng.shuffle(arms)
        results = {arm: run(task, arm) for arm in arms}
        for result in results.values():
            if (type(result.correct) is not bool or type(result.tokens) is not int
                    or result.tokens <= 0 or not math.isfinite(result.seconds) or result.seconds <= 0):
                raise ValueError("invalid trial measurement")
        b, t = results["baseline"], results["treatment"]
        pairs.append(dict(pair_id=task, baseline_correct=b.correct, treatment_correct=t.correct,
                          baseline_tokens=b.tokens, treatment_tokens=t.tokens,
                          baseline_seconds=b.seconds, treatment_seconds=t.seconds))
    return pairs


def minimise_trajectory(actions: Sequence[str], verify: Callable[[tuple[str, ...]], bool],
                        protected: frozenset[str] = frozenset(), max_trials: int = 100):
    """Greedy deletion ablation using a caller-provided independent sandbox verifier.
    Returns a locally reduced trajectory, not proof of global minimality.
    Action IDs are opaque; this function never executes commands.
    """
    current = tuple(actions)
    if max_trials < 1 or not verify(current):
        raise ValueError("a verified baseline and positive trial budget are required")
    trials = 1
    changed = True
    while changed and trials < max_trials:
        changed = False
        for i, action in enumerate(current):
            if action in protected:
                continue
            if trials >= max_trials:
                break
            candidate = current[:i] + current[i+1:]
            trials += 1
            if verify(candidate):
                current = candidate
                changed = True
                break
    return {"actions": list(current), "trials": trials, "removed": len(actions) - len(current),
            "locally_minimal": not changed and trials < max_trials,
            "method": "greedy-deletion"}


def evaluate(pairs):
    rows = list(pairs)
    ids = [row.get("pair_id") for row in rows]
    if any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("unique nonempty pair IDs required")
    return comparative_utility(rows)
