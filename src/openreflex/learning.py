"""Post-execution analysis: infer what happened, estimate Execution Regret, extract lessons.

Everything here is deterministic and works only from minimized telemetry (categories, statuses,
project-relative paths, error signatures) - never from prompts' surrounding transcript or file contents.
"""

import hashlib
import re
from collections import Counter

from .models import CandidatePath, Execution, Experience, Lesson, Outcome, Status, ToolCall
from .privacy import VERIFICATION
from .routing import utility

IDLE_GAP_CAP = 300  # waiting on the user between turns is not execution time


def active_seconds(execution: Execution, calls: list[ToolCall], now: float) -> float:
    stamps = sorted([execution.started_at] + [c.started_at for c in calls] + [c.ended_at for c in calls if c.ended_at])
    end = execution.ended_at or now
    if not calls:
        return max(0.0, min(end - execution.started_at, IDLE_GAP_CAP))
    return sum(min(b - a, IDLE_GAP_CAP) for a, b in zip(stamps, stamps[1:])) + min(max(0.0, end - stamps[-1]), 60)


def infer_status(calls: list[ToolCall], task_mode: str = "build",
                 assistant_completed: bool = False) -> tuple[Status, str]:
    """Infer completion using evidence appropriate to the kind of work."""
    completed = [c for c in calls if c.status != "running"]
    if task_mode == "think":
        if assistant_completed:
            return "success", "reasoning response completed (inferred)"
        return "unknown", "no completed response observed"
    if task_mode == "investigate":
        failed = [c for c in completed if c.status == "failure"]
        evidence_calls = [c for c in completed if c.category in {"read", "search", "web", "mcp", "shell", "vcs"}]
        if assistant_completed and evidence_calls and not failed:
            return "success", f"analysis completed after {len(evidence_calls)} successful evidence-gathering calls (inferred)"
        if assistant_completed and not calls:
            return "success", "analysis response completed without external tool evidence (inferred)"
        if failed and not any(c.status == "success" for c in completed):
            return "failure", "evidence gathering failed (inferred)"
        return "unknown", "analysis ended without enough observable completion evidence"

    last = _last_check(calls)
    if last is None:
        return "unknown", "no verification observed after the last edit"
    if last.status == "success":
        return "success", f"{last.category} passed after the last edit (inferred)"
    return "failure", f"last {last.category} after the last edit failed (inferred)"


def _last_check(calls: list[ToolCall]) -> ToolCall | None:
    """The last finished test, lint or build call after the last successful edit, if any."""
    last_edit = max((i for i, c in enumerate(calls) if c.category == "edit" and c.status == "success"), default=-1)
    checks = [c for c in calls[last_edit + 1:] if c.category in VERIFICATION and c.status != "running"]
    return checks[-1] if checks else None


def observed_level(calls: list[ToolCall], task_mode: str = "build") -> str:
    """Evidence level of an inferred outcome: check_passed when a check passed after the last edit of build work."""
    if task_mode != "build":
        return "observed"
    last = _last_check(calls)
    return "check_passed" if last is not None and last.status == "success" else "observed"


def infer_strategy(calls: list[ToolCall], task_mode: str = "build") -> str | None:
    categories = [c.category for c in calls]
    if task_mode == "think":
        return "reason-first" if not calls else ("evidence-first" if any(c in {"web", "search", "mcp", "read"} for c in categories)
                                                 else "reason-first")
    if task_mode == "investigate":
        evidence_categories = [c for c in categories if c in {"read", "search", "web", "mcp", "vcs", "shell"}]
        if len(calls) >= 9:
            return "broad-then-deep"
        if len(set(evidence_categories)) >= 2 or len(evidence_categories) >= 4:
            return "cross-check"
        return "source-first" if evidence_categories else None
    if "edit" not in categories:
        return None
    first_edit = categories.index("edit")
    if any(c in {"test"} for c in categories[:first_edit]):
        return "test-first"
    # Several edit bursts separated by *passing* checks means the work was sliced; edits after a failing
    # check are fix iterations within one slice, not new slices.
    bursts, in_edit = 0, False
    for call in calls:
        if call.category == "edit" and not in_edit:
            bursts += 1
            in_edit = True
        elif call.category in VERIFICATION and call.status == "success":
            in_edit = False
    return "incremental" if bursts >= 3 else "inspect-first"


def realized_utility(status: Status, seconds: float, calls: int, tokens: int, path: CandidatePath | None) -> float:
    risk = path.risk if path else 0.15
    reversibility = path.reversibility if path else 0.9
    return utility(1.0 if status == "success" else 0.0, seconds, calls, tokens, risk, 0, reversibility)


def regret(outcome: Outcome, chosen: CandidatePath | None, alternatives: list[CandidatePath]) -> tuple[float | None, str | None, str]:
    """Execution Regret = best plausible alternative's expected utility − the chosen path's realized utility.

    Returns (regret, best_alternative, basis). Regret is withheld when the outcome is unknown, because a
    guessed outcome would make the number look precise while meaning nothing.
    """
    if chosen is None:
        return None, None, "unavailable: no chosen path (declared or inferred)"
    if outcome.status == "unknown":
        return None, None, "unavailable: outcome not verified"
    realized = realized_utility(outcome.status, outcome.elapsed_seconds, outcome.tool_calls,
                                outcome.output_tokens_estimate, chosen)
    others = [p for p in alternatives if p.strategy != chosen.strategy]
    if not others:
        return None, None, "unavailable: no alternative paths"
    evidenced = [p for p in others if p.evidence_count > 0]
    if not evidenced:
        return None, None, "unavailable: no proven better option from comparable past tasks"
    best = max(evidenced, key=lambda p: p.score)
    value = max(0.0, best.score - realized)
    basis = (f"used {chosen.strategy}; compared with {best.strategy} from "
             f"{best.evidence_count} comparable past task(s)")
    return round(value, 4), best.strategy, basis


def _key(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


# Says that something failed, not what: exit codes, fallbacks and a runner's closing totals.
GENERIC_ERROR = re.compile(r"exit code:? \S+|\w+ failed|no completion observed|"
                           r"(?:Found )?<n> (?:errors?|failed|passed|problems?)\b.*|[=!-]{2,} .* [=!-]{2,}|"
                           r"\[?ELIFECYCLE.*|.*Test failed\. See above.*|error: test failed.*|FAILED \(.*|npm (?:ERR!|error).*|"
                           r"AssertionError \[ERR_ASSERTION\]: Expected .*", re.I)
MAX_FIX_FILES = 3
MAY_CHANGE_FILES = {"shell", "mcp", "other", "delegate"}  # calls whose edits are not seen


def is_specific(lesson: Lesson) -> bool:
    """Whether a lesson about an error can be acted on. A fix needs the calls that prove it, which fixes recorded
    before 0.12 do not have; a loop needs an error that says more than "Exit code 1"."""
    if lesson.kind == "resolution":
        return len(lesson.evidence_ids) > 3
    error = re.search(r'"(.*)"', lesson.text)
    return lesson.kind != "failure-loop" or not (error and GENERIC_ERROR.fullmatch(error[1]))


def extract_lessons(experience: Experience, calls: list[ToolCall], fixes: list[tuple[ToolCall, ToolCall, list[ToolCall]]],
                    alerts: list[str]) -> list[Lesson]:
    lessons: list[Lesson] = []
    task_class = experience.task_class

    def add(kind: str, key_parts: tuple[str, ...], text: str, confidence: float, evidence: list[str]):
        lessons.append(Lesson(experience_id=experience.id, key=_key(kind, task_class, *key_parts), kind=kind,
                              task_class=task_class, text=text[:280], confidence=round(min(confidence, 0.95), 3),
                              evidence_ids=[experience.id, *evidence][:20]))

    if experience.strategy and experience.status != "unknown":
        verb = "worked" if experience.status == "success" else "did not work"
        add("strategy", (experience.strategy, experience.status),
            f"{experience.strategy} {verb} for a similar {task_class} task "
            f"({experience.tool_calls} tool calls, {experience.elapsed_seconds / 60:.0f} min).",
            0.6 if experience.status == "success" else 0.5, [])

    edited = sorted({f for c in calls if c.category == "edit" and c.status == "success" for f in c.files})
    if experience.status == "success" and edited:
        shown = ", ".join(edited[:5])
        add("files", tuple(edited[:5]), f"Changes for this kind of task landed in: {shown}.", 0.55, [])

    for failed, passed, edits in fixes:
        if failed.error_signature and not GENERIC_ERROR.fullmatch(failed.error_signature):
            where = ", ".join(sorted({f for edit in edits for f in edit.files}))
            add("resolution", (failed.error_signature,),
                f"\"{failed.error_signature}\" (from {failed.category}) was resolved by an edit in {where}; "
                "the same check then passed.", 0.6, [failed.id, passed.id, *(edit.id for edit in edits)])

    signatures = Counter(c.error_signature for c in calls if c.status == "failure" and c.error_signature)
    for signature, count in signatures.items():
        if count >= 3:
            add("failure-loop", (signature,),
                f"Retrying after \"{signature}\" looped {count}x; change approach after the second failure.", 0.55, [])

    if "repeated_action" in alerts:
        add("repetition", ("repeated_action",), "The same tool call was repeated verbatim; its result was reusable.",
            0.4, [])
    if "context_growth" in alerts and experience.output_tokens_estimate > 20000:
        add("context", ("context_growth",),
            "Large tool outputs dominated context; use targeted reads/searches and filtered command output.", 0.45, [])
    return [lesson for lesson in lessons if is_specific(lesson)]


def proven_fixes(calls: list[ToolCall]) -> list[tuple[ToolCall, ToolCall, list[ToolCall]]]:
    """Each failed check, the same check passing later, and the edits made in between.

    The same check is the same command, or one covering the same files: a pass on something else proves nothing.
    Edits across more than MAX_FIX_FILES files do not say which of them mattered, and neither does an edit when a
    script that may have changed other files ran as well.
    """
    fixes, open_failures, edits = [], {}, []
    for index, call in enumerate(calls):
        if call.category == "edit" and call.status == "success" and call.files:
            edits.append((index, call))
        elif call.category in VERIFICATION and call.status == "failure":
            open_failures[call.fingerprint] = (index, call)
        elif call.category in VERIFICATION and call.status == "success":
            for key, (failed_at, failed) in list(open_failures.items()):
                same_files = failed.files and set(failed.files) <= set(call.files)
                if failed.category != call.category or not (key == call.fingerprint or same_files):
                    continue
                del open_failures[key]
                between = [edit for at, edit in edits if at > failed_at]
                unseen = any(c.category in MAY_CHANGE_FILES for c in calls[failed_at + 1:index])
                if between and not unseen and len({f for edit in between for f in edit.files}) <= MAX_FIX_FILES:
                    fixes.append((failed, call, between))
    return fixes
