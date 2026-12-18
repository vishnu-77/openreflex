"""Explicitly imported evaluation evidence; no promotion from delivery alone."""
import hashlib
import json
import math
from .experiments import evaluate


def scope_key(agent: str, anchor: str, target: str, anchor_digest: str, target_digest: str) -> str:
    payload = json.dumps([agent, anchor, target, anchor_digest, target_digest], separators=(",", ":"))
    return "execution-utility:" + hashlib.sha256(payload.encode()).hexdigest()


def record_pilot(store, scope: str, pairs, now: float):
    if not scope.startswith("execution-utility:") or len(scope) != len("execution-utility:") + 64:
        raise ValueError("invalid utility scope")
    result = evaluate(pairs)
    store.set_meta(scope, json.dumps({**result, "evaluated_at": now}, allow_nan=False))
    return result


def pilot_state(store, scope: str, now: float) -> str:
    raw = store.get_meta(scope)
    if not raw:
        return "candidate"
    try:
        data = json.loads(raw)
        age = now - float(data["evaluated_at"])
        if not math.isfinite(age) or not 0 <= age <= 30 * 86400:
            return "candidate"
        if data["state"] == "positive_pilot":
            return "pilot-positive"
        if data["state"] in {"nonpositive", "unqualified"}:
            return "suspended"
    except (TypeError, ValueError, KeyError):
        return "candidate"
    return "candidate"
