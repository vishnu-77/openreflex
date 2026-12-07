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


def active_associations(history, root, anchor: str, now: float, max_age_days: int = 90):
    """Consolidate the active view without deleting audit evidence.

    Fingerprints are checked once per unique path per invocation. Old, failed,
    duplicate and stale observations do not contribute to candidate support.
    """
    cache = {}
    unique = set()
    counts = {}
    support = 0
    def valid(item, path):
        if path not in cache:
            cache[path] = file_digest(root, path)
        return cache[path] is not None and cache[path] == item.file_digests.get(path)

    for item in history:
        if item.execution_id in unique or item.status != "success":
            continue
        unique.add(item.execution_id)
        if now - item.created_at > max_age_days * 86400:
            continue
        if anchor not in item.files or not valid(item, anchor):
            continue
        support += 1
        for path in set(item.files) - {anchor}:
            if valid(item, path):
                counts[path] = counts.get(path, 0) + 1
    return counts, support


def comparative_utility(pairs, minimum_pairs: int = 5):
    """Summarise externally matched trials; never infer causal savings from recall.

    Each pair must have independently verified correctness and observed tokens
    for both arms. Failed or missing outcomes prevent promotion.
    """
    from statistics import median

    rows = list(pairs)
    if len(rows) < minimum_pairs:
        return {"state": "insufficient", "pairs": len(rows)}
    if any(not row.get("baseline_correct") or not row.get("treatment_correct")
           or row.get("baseline_tokens", 0) <= 0 or row.get("treatment_tokens", 0) <= 0
           or row.get("baseline_seconds", 0) <= 0 or row.get("treatment_seconds", 0) <= 0
           for row in rows):
        return {"state": "unqualified", "pairs": len(rows)}
    token_delta = median((row["baseline_tokens"] - row["treatment_tokens"]) /
                         row["baseline_tokens"] for row in rows)
    time_delta = median((row["baseline_seconds"] - row["treatment_seconds"]) /
                        row["baseline_seconds"] for row in rows)
    return {"state": "positive_pilot" if time_delta >= 0 and token_delta > 0 else "nonpositive",
            "pairs": len(rows), "median_token_reduction": token_delta,
            "median_time_reduction": time_delta}
