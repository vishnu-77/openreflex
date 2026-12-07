"""Deterministic, conservative navigation interventions.

Support is a heuristic, not evidence of net token savings. No model calls.
"""
from collections.abc import Callable, Mapping


def select_pointer(
    counts: Mapping[str, int],
    support: int,
    already_seen: set[str],
    exists: Callable[[str], bool],
) -> str | None:
    """Abstain on weak, ambiguous, stale or redundant candidates."""
    if support < 2:
        return None
    eligible = sorted(
        ((path, count) for path, count in counts.items()
         if count >= 2 and count / support >= 0.75
         and path not in already_seen and len(path) <= 160
         and not any(ord(c) < 32 for c in path) and exists(path)),
        key=lambda item: (-item[1], item[0]),
    )
    if not eligible:
        return None
    if len(eligible) > 1 and eligible[0][1] == eligible[1][1]:
        return None
    return eligible[0][0]
