"""Live inefficiency detection driven by the versioned execution policy."""

from dataclasses import dataclass

from .models import Execution, ToolCall
from .policy import Policy, load_policy
from .privacy import PROGRESS, UNCHANGING
from .routing import Budget


@dataclass(frozen=True)
class Alert:
    kind: str
    severity: float
    detail: str
    level: int = 0


def detect(execution: Execution, calls: list[ToolCall], budget: Budget, now: float, active_seconds: float = 0,
           policy: Policy | None = None, known_fix: bool = False, edits_expected: bool = True) -> list[Alert]:
    cfg = policy or load_policy()
    values = cfg.table("detectors")
    severity = cfg.table("detectors.severity")
    alerts: list[Alert] = []
    finished = [c for c in calls if c.status != "running"]

    repeat_window = int(values["recent_repeat_window"])
    recent = calls[-repeat_window:]
    # Only the same call with the same result is a repeat, and only while nothing else could have changed the result.
    counts: dict[tuple, int] = {}
    for call in recent:
        if call.category not in UNCHANGING | PROGRESS or call.category == "edit":
            counts = {key: count for key, count in counts.items() if key[0] == call.fingerprint}
        key = (call.fingerprint, call.status, call.error_signature)
        counts[key] = counts.get(key, 0) + 1
    repeated = max(counts.values(), default=0)
    if repeated >= int(values["repeat_threshold"]):
        fp = next(key[0] for key, count in counts.items() if count == repeated)
        name = next(c.name for c in recent if c.fingerprint == fp)
        alerts.append(Alert("repeated_action", float(severity["repeated_action"]),
                            f"the same {name} call ran {repeated}x in the last {len(recent)} calls"))

    streak = 0
    for call in reversed(finished):
        if call.status != "failure":
            break
        streak += 1
    signature_window = int(values["failure_signature_window"])
    same_signature = [c.error_signature for c in finished[-signature_window:]
                      if c.status == "failure" and c.error_signature]
    top_signature = max(set(same_signature), key=same_signature.count, default=None)
    failure_threshold = int(values["failure_loop_threshold"])
    if streak >= failure_threshold:
        alerts.append(Alert("failure_loop", float(severity["failure_loop_streak"]),
                            f"{streak} consecutive tool failures"))
    elif top_signature and same_signature.count(top_signature) >= failure_threshold:
        alerts.append(Alert("failure_loop", float(severity["failure_loop_signature"]),
                            f"\"{top_signature}\" recurred {same_signature.count(top_signature)}x "
                            f"in {signature_window} calls"))

    since_progress = [c for c in calls if c.started_at > execution.last_progress_at]
    idle = now - execution.last_progress_at
    implementing = any(c.category in PROGRESS for c in calls)
    stagnation_calls = int(values["stagnation_calls"])
    # Exploring is slow by nature, so it gets more room, unless a known fix already says where the change goes.
    threshold = stagnation_calls if implementing or known_fix else round(
        float(values["exploration_stagnation_multiplier"]) * stagnation_calls)
    enough_for_time = len(since_progress) >= int(values["minimum_stagnation_calls_with_time"])
    if (len(since_progress) >= threshold and (edits_expected or implementing)) or (
        implementing and idle >= float(values["stagnation_seconds"]) and enough_for_time
    ):
        kinds = sorted({c.category for c in since_progress})
        alerts.append(Alert("stagnation", float(severity["stagnation"]),
                            f"{len(since_progress)} calls over {idle / 60:.0f} min without a successful edit or check "
                            f"(only {', '.join(kinds)})"))

    if execution.output_tokens_estimate > budget.context_tokens or execution.compactions:
        reason = "context was compacted" if execution.compactions else \
            f"~{execution.output_tokens_estimate // 1000}k tokens of tool output " \
            f"(budget ~{int(budget.context_tokens) // 1000}k)"
        alerts.append(Alert("context_growth", float(severity["context_growth"]), reason))

    # Budget.usage, as the verdict uses it; reading time only counts once implementing, since exploration is slow by
    # nature. Recent edits no longer mute it: an agent can be busy and still far past what the task was worth.
    used = budget.usage(active_seconds if implementing else 0, len(calls), execution.output_tokens_estimate)
    level = sum(used > float(tier) for tier in values["over_budget_tiers"]) - 1
    # First-tier overrun driven by tool output is exactly what context_growth reports, with more specific advice.
    token_driven = execution.output_tokens_estimate / budget.context_tokens >= used
    if level > 0 or (level == 0 and not (token_driven and any(a.kind == "context_growth" for a in alerts))):
        detail = (f"{used:.0%} of the execution budget ({len(calls)}/{budget.tool_calls:.0f} calls, "
                  f"{active_seconds / 60:.0f}/{budget.seconds / 60:.0f} min, "
                  f"~{execution.output_tokens_estimate // 1000}k/{budget.context_tokens / 1000:.0f}k tokens of tool output)")
        alerts.append(Alert("over_budget", float(severity["over_budget"]) + level * float(values["over_budget_escalation"]),
                            detail, level))
    return alerts


def select(execution: Execution, alerts: list[Alert], now: float, policy: Policy | None = None) -> Alert | None:
    cfg = policy or load_policy()
    if now - execution.last_alert_at < cfg.number("detectors.cooldown_seconds"):
        return None
    fresh = [a for a in alerts if a.kind not in execution.alerts or
             (a.kind == "context_growth" and execution.alerts.count(a.kind) < 1 + min(execution.compactions, 1)) or
             (a.kind == "over_budget" and execution.alerts.count(a.kind) <= a.level)]
    return max(fresh, key=lambda a: a.severity, default=None)
