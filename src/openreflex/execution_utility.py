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


def file_digest(root, path: str, max_bytes: int = 2_000_000) -> str | None:
    """Bounded content fingerprint; fail closed on drift, escape or I/O errors."""
    import hashlib
    from pathlib import Path

    try:
        root = Path(root).resolve()
        target = (root / path).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            return None
        with target.open("rb") as stream:
            data = stream.read(max_bytes + 1)
        if len(data) > max_bytes:
            return None
        return hashlib.sha256(data).hexdigest()
    except (OSError, RuntimeError, ValueError):
        return None


def fingerprints_match(root, recorded: Mapping[str, str], paths: list[str]) -> bool:
    """Legacy or incomplete observations cannot establish content validity."""
    return bool(paths) and all(recorded.get(p) and file_digest(root, p) == recorded[p] for p in paths)


def repeated_lookup_count(calls) -> int:
    """Count duplicate successful lookups without claiming they were unnecessary."""
    seen = set()
    repeats = 0
    for call in calls:
        if call.category not in {"read", "search"}:
            # Unknown side effects invalidate reuse, including failed operations.
            seen.clear()
        elif call.status == "success":
            key = (call.category, call.fingerprint)
            repeats += key in seen
            seen.add(key)
        else:
            seen.clear()
    return repeats
