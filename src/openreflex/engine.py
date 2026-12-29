"""The engine: lifecycle events become local execution memory and explainable decisions."""

import hashlib
import math
import re
import time
from collections import Counter
from pathlib import Path

from . import control, detect, learning
from .decision import DecisionSnapshot, make_snapshot, render_paths, render_recap, render_trace, render_why
from .models import (HARNESS_MESSAGE, VERIFIED_LEVELS, CandidatePath, Context, Execution, Experience, Lesson, Outcome,
                     ProjectReflex, Status, Task, ToolCall, ambient_text, evidence_level_of, is_harness_message, uid)
from .policy import load_policy
from .privacy import LOOKUP_CATEGORIES, PROGRESS, VERIFICATION, categorize, error_signature, file_paths, fingerprint, redact
from .project import is_repository
from .routing import Budget, Limits, budget_for, candidates, classify, embed, limits_from_env, similarity, task_mode
from .reflexes import compile_for_experience, families_for_experience, match_reflex, recompile_families
from .store import Store, database_path

FOLLOW_UP = re.compile(r"^\s*(yes|no|ok(ay)?|thanks|thank you|continue|go on|go ahead|proceed|sure|lgtm|do it|"
                       r"looks good|try again|retry|again|next|y|n)\b", re.IGNORECASE)
CONTEXTUAL_CONTINUATION = re.compile(
    r"\b(implementation plan|the plan|this plan|that plan|where is|where's|same branch|same task|"
    r"this change|that change|the change|above|previous task|previous change|what we just|what was just)\b",
    re.IGNORECASE,
)
UNTRACKED = "(task started without a captured prompt)"
# Harness messages delivered as prompts: a subagent hand-back or a background-task notification
# returns work to the current task rather than starting a new one.
# Lessons about a concrete failure seen in this project; the other kinds are generic advice.
UNCHANGING = {"read", "search", "web", "plan"}  # calls that cannot change a file
SPECIFIC_LESSONS = {"resolution", "failure-loop"}
# Execution.alerts markers that are not alert kinds.
MARKERS = ("retry:", "fix:", "pointer:")


def is_substantial(prompt: str) -> bool:
    text = prompt.strip()
    if not text or text.startswith("/") or HARNESS_MESSAGE.match(text):
        return False
    words = re.findall(r"\w+", text)
    if len(words) < 5:
        return False
    return not (len(words) < 10 and FOLLOW_UP.match(text))


def is_contextual_continuation(prompt: str) -> bool:
    """True when a substantial prompt explicitly depends on the immediately preceding task."""
    return bool(CONTEXTUAL_CONTINUATION.search(prompt))


class Engine:
    def __init__(self, project: Path, store: Store | None = None, clock=time.time):
        self.project = project
        self.store = store or Store(database_path(project))
        self.clock = clock
        self.policy = load_policy(project)

    def close(self):
        self.store.close()

    # ------------------------------------------------------------------ lifecycle events

    def prompt(self, agent: str, session: str, prompt: str, can_inject: bool = True) -> str | None:
        now = self.clock()
        with self.store.transaction():
            current = self.store.latest(agent, session)
            if current is not None and not is_substantial(prompt):
                self._reopen(current)
                return None
            if current is not None and current.waiting_for_future_work:
                current.waiting_for_future_work = False
                current.last_progress_at = now
                self.store.put(current)
                return None
            if current is not None and now - current.started_at < self.policy.number("engine.duplicate_prompt_window_seconds") and \
                    self._task(current).description == redact(prompt, 1000):
                return None
            if current is not None and self._task(current).description == UNTRACKED and current.ended_at is None:
                context = self._describe(current, prompt, now)
                execution = current
            else:
                family_hints: set[str] | None = None
                if current is not None:
                    if current.ended_at is None:
                        self._finalize(current)
                    if is_contextual_continuation(prompt):
                        previous = next(iter(self.store.find("Experience", execution_id=current.id, limit=1)), None)
                        if previous is not None:
                            family_hints = set(families_for_experience(previous))
                execution, context = self._start(
                    agent, session, prompt, now, substantial=is_substantial(prompt), family_hints=family_hints
                )
            execution.pending_context = context.injected and not can_inject
            self.store.put(execution)
        return ambient_text(context) if context.injected and can_inject else None

    def _deliver(self, execution: Execution, message: str | None, deliverable: bool) -> str | None:
        """Hold context/alerts raised on events the agent cannot display; release them at the next one that can."""
        if execution.holdout:
            return None  # the comparison group: everything is recorded, nothing is shown
        if not deliverable:
            if message and message not in (execution.pending_alert or ""):
                execution.pending_alert = "\n\n".join(part for part in (execution.pending_alert, message) if part)
                self.store.put(execution)
            return None
        parts = []
        if execution.pending_context:
            context = next(iter(self.store.list("Context", "task_id", execution.task_id, limit=1)), None)
            if context is not None and context.injected:
                parts.append(ambient_text(context))
        if execution.pending_alert:
            parts.append(execution.pending_alert)
        if execution.pending_context or execution.pending_alert:
            execution.pending_context, execution.pending_alert = False, None
            self.store.put(execution)
        return "\n\n".join(parts + ([message] if message else [])) or None

    def take_notice(self, agent: str, session: str) -> str | None:
        """Return the newest visible recap/intervention once, advancing past ambient snapshots too."""
        with self.store.transaction():
            execution = self.store.latest(agent, session)
            if execution is None or execution.visible_decisions >= len(execution.decision_history):
                return None
            pending = execution.decision_history[execution.visible_decisions:]
            previous = DecisionSnapshot.from_dict(execution.decision_history[execution.visible_decisions - 1]) \
                if execution.visible_decisions else None
            execution.visible_decisions = len(execution.decision_history)
            self.store.put(execution)
            visible = [DecisionSnapshot.from_dict(item) for item in pending if item.get("visibility") != "ambient"]
            if not visible:
                return None
            return render_recap(visible[-1], previous)

    def tool_start(self, agent: str, session: str, tool_id: str | None, name: str, arguments: object,
                   deliverable: bool = True, cwd: str | None = None) -> str | None:
        now = self.clock()
        with self.store.transaction():
            execution = self._execution_for(agent, session, now)
            fp = fingerprint(name, arguments)
            if tool_id and self._find_call(execution.id, tool_id, fp, running_only=False) is not None:
                return None
            call = ToolCall(execution_id=execution.id, external_id=tool_id or f"fp:{fp[:16]}:{now:.3f}", name=name[:100],
                            category=categorize(name, arguments), fingerprint=fp,
                            files=file_paths(arguments, self.project, Path(cwd) if cwd else None), started_at=now)
            self.store.put(call)
            self.store.link(execution.id, "used", call.id)
            return self._deliver(execution, self._retry_warning(execution, call.name, fp, exclude=call.id), deliverable)

    def blocked_retry(self, agent: str, session: str, name: str, arguments: object) -> str | None:
        """Why a call should be refused before it runs: it already failed the same way and nothing changed since."""
        with self.store.transaction():
            execution = self.store.latest(agent, session)
            if execution is None or execution.holdout:
                return None
            reason = self._retry_warning(execution, name[:100], fingerprint(name, arguments))
            if reason:
                self.store.increment_meta_int("blocked_retries")
            return reason

    def tool_end(self, agent: str, session: str, tool_id: str | None, name: str, arguments: object,
                 success: bool, error: str | None = None, output_chars: int = 0,
                 deliverable: bool = True, cwd: str | None = None) -> str | None:
        now = self.clock()
        with self.store.transaction():
            execution = self._execution_for(agent, session, now)
            fp = fingerprint(name, arguments)
            call = self._find_call(execution.id, tool_id, fp, running_only=not tool_id)
            if call is None:
                call = ToolCall(execution_id=execution.id, external_id=tool_id or f"fp:{fp[:16]}:{now:.3f}",
                                name=name[:100], category=categorize(name, arguments), fingerprint=fp,
                                files=file_paths(arguments, self.project, Path(cwd) if cwd else None), started_at=now)
            elif call.status != "running":
                return None
            divisor = self.policy.number("context.chars_per_token")
            tokens = max(0, round(int(output_chars) / divisor))
            call.ended_at, call.status = now, "success" if success else "failure"
            call.duration_ms = round((now - call.started_at) * 1000, 1)
            call.output_tokens_estimate = tokens
            call.error_signature = None if success else (error_signature(error) or f"{call.category} failed")
            self.store.put(call)
            self.store.link(execution.id, "used", call.id)
            execution.output_tokens_estimate += tokens
            if success and call.category in PROGRESS:
                execution.last_progress_at = now
            calls = self._calls(execution.id)
            if not success:
                self.store.link(execution.id, "failed_with", call.id)
            else:
                for failed, resolver in learning.resolutions(calls):
                    self.store.link(failed.id, "resolved_by", resolver.id)
            notes = (self._pointer(execution, call, arguments) if success else self._known_fix(execution, call),
                     self._alert(execution, calls, now))
            message = self._deliver(execution, " ".join(note for note in notes if note) or None, deliverable)
            self.store.put(execution)
            return message

    def compaction(self, agent: str, session: str) -> None:
        with self.store.transaction():
            execution = self.store.active(agent, session)
            if execution is not None:
                execution.compactions += 1
                self.store.put(execution)

    def stop(self, agent: str, session: str, *, assistant_completed: bool = False,
             transcript: str = "") -> Outcome | None:
        with self.store.transaction():
            execution = self.store.active(agent, session)
            if execution is None:
                return None
            self._read_usage(execution, transcript)
            return self._finalize(execution, assistant_completed=assistant_completed)

    def wait(self, agent: str, session: str, transcript: str = "") -> Execution | None:
        """Keep an execution open when Claude reports scheduled/background work still pending."""
        with self.store.transaction():
            execution = self.store.active(agent, session)
            if execution is None:
                return None
            self._read_usage(execution, transcript)
            execution.waiting_for_future_work = True
            self.store.put(execution)
            return execution

    def context_reset_hint(self, agent: str, session: str, prompt: str) -> str | None:
        """A user-facing nudge to clear a large, unrelated history before a new task. The model never sees it.

        Every API call re-reads the whole conversation, so history from finished, unrelated work is the largest
        avoidable token cost in long sessions.
        """
        if not is_substantial(prompt) or is_contextual_continuation(prompt):
            return None
        with self.store.transaction():
            carried = int(self.store.get_meta(f"session_context_tokens:{session}", "0") or 0)
            shown = int(self.store.get_meta(f"reset_hint_shown:{session}", "0") or 0)
            if carried < max(self.policy.number("context.reset_hint_tokens"), 2 * shown):
                return None
            current = self.store.latest(agent, session)
            previous = self._task(current).description if current is not None else UNTRACKED
            description = redact(prompt, 1000)
            if previous == UNTRACKED or self._held_out(session, description) or \
                    similarity(embed(description), embed(previous)) >= self.policy.number("novelty.similarity_threshold"):
                return None
            self.store.set_meta(f"reset_hint_shown:{session}", str(carried))
            self.store.increment_meta_int("reset_hints")
        return (f"↺ OpenReflex · CONTEXT\n~{carried // 1000}k tokens of earlier work are re-read on every call. "
                "If this is a new task, run /clear first; OpenReflex hands the new session a short summary.")

    def leave(self, agent: str, session: str) -> str | None:
        """Close this session's task because its work is in another project; returns the task to continue there."""
        with self.store.transaction():
            execution = self.store.active(agent, session)
            if execution is None:
                return None
            description = self._task(execution).description
            self._finalize(execution)
            worked = bool(self._calls(execution.id))
        if not worked and self.store.exists("exp-" + execution.id):
            self.forget_experience("exp-" + execution.id)  # nothing of the task happened here
        return None if description == UNTRACKED else description

    def recovery(self, agent: str, session: str, limit: int = 8) -> str | None:
        """After a compaction: the files this session worked with and its last check, from the record of its calls.

        Most-touched files over the whole session: on 66 real compactions 56% of them were used again soon after,
        against 49% for the most recent files and 36% for edited files first. Outside a repository (a home folder)
        it was 17%, mostly temporary files, so nothing is said there.
        """
        if not is_repository(self.project):
            return None
        with self.store.transaction():
            execution = self.store.latest(agent, session)
            if execution is None or execution.holdout:
                return None
            calls = sorted((call for run in self.store.find("Execution", session_id=session) if run.agent == agent
                            for call in self._calls(run.id)), key=lambda call: call.started_at)
            touched: Counter[str] = Counter()
            for call in reversed(calls):  # equal counts keep this order: most recent first
                touched.update(call.files)
            files = [path for path, _ in touched.most_common() if self._exists(path)][:limit]
            if not files:
                return None
            note = f"[OpenReflex] Context was compacted. Files this session worked with most: {', '.join(files)}."
            check = next((c for c in reversed(calls) if c.category in VERIFICATION and c.status != "running"), None)
            if check is not None:
                note += f" Last {check.category}: " + ("passed" if check.status == "success" else "failed")
                if check.status == "failure" and not learning.GENERIC_ERROR.fullmatch(check.error_signature or "failed"):
                    note += f" ({check.error_signature})"
                if any(c.category == "edit" and c.status == "success" and c.started_at > check.started_at for c in calls):
                    note += ", before the latest edit"
                note += "."
            execution.context_tokens = (execution.context_tokens or 0) + round(
                len(note) / self.policy.number("context.chars_per_token"))
            self.store.put(execution)
            return note

    def handoff(self, agent: str) -> str | None:
        """After /clear: a short summary of the task just cleared away, from OpenReflex's own record of it."""
        now = self.clock()
        max_age = self.policy.number("engine.recent_execution_max_age_seconds")
        for experience in sorted(self.store.list("Experience", limit=self.policy.integer("engine.recent_execution_limit")),
                                 key=lambda item: -item.created_at):
            if now - experience.created_at > max_age:
                return None
            if is_harness_message(experience.description):
                continue
            task = self.store.get(experience.task_id) if self.store.exists(experience.task_id) else None
            if experience.agent != agent or task is None or not task.substantial:
                continue
            outcome = self.store.get(experience.outcome_id) if self.store.exists(experience.outcome_id) else None
            lines = [f"[OpenReflex] Context was cleared. Previous task: \"{redact(experience.description, 200)}\"",
                     f"Outcome: {experience.status}" + (f" ({outcome.evidence})" if outcome and outcome.evidence else "") + "."]
            if experience.files:
                lines.append("Files involved: " + ", ".join(experience.files[:6]) + ".")
            return "\n".join(lines)
        return None

    # ------------------------------------------------------------------ explicit agent-facing operations

    def current_execution(self, agent: str | None = None, session: str | None = None,
                          max_age: float | None = None):
        if agent and session:
            execution = self.store.latest(agent, session)
            if execution is not None:
                return execution
        now = self.clock()
        age = max_age if max_age is not None else self.policy.number("engine.recent_execution_max_age_seconds")
        limit = self.policy.integer("engine.recent_execution_limit")
        recent = [e for e in self.store.list("Execution", limit=limit) if now - e.started_at < age]
        return max(recent, key=lambda e: (e.ended_at is None, e.started_at), default=None)

    def context_for(self, description: str, agent: str = "mcp", session: str | None = None,
                    limits: Limits | None = None) -> tuple[Execution, Context]:
        now = self.clock()
        with self.store.transaction():
            current = self.current_execution(agent if session else None, session,
                                             max_age=self.policy.number("engine.mcp_current_max_age_seconds"))
            if current is not None and current.ended_at is None:
                task = self._task(current)
                if task.description == UNTRACKED or not task.substantial or limits is not None:
                    keep = task.description if task.description != UNTRACKED and task.substantial else description
                    self._describe(current, keep, now, limits)
                context = self.store.list("Context", "task_id", current.task_id, limit=1)[0]
                return current, context
            return self._start(agent, session or f"mcp-{int(now)}", description, now, substantial=True, limits=limits)

    def runtime_status(self, agent: str, session: str) -> dict | None:
        """Budget use and whether a pivot/stop was just advised, for the live status line. Read-only, no write lock."""
        execution = self.store.active(agent, session)
        if execution is None:
            return None
        calls, now = self._calls(execution.id), self.clock()
        used = self._budget(execution).usage(learning.active_seconds(execution, calls, now), len(calls),
                                             execution.output_tokens_estimate)
        verdict, _, at = (execution.verdicts[-1] if execution.verdicts else "continue@0").rpartition("@")
        recent = len(calls) - int(at or 0) < self.policy.integer("detectors.recent_repeat_window")
        return {"budget_used": round(used, 3), "advice": verdict.partition(":")[0] if recent else "continue"}

    def progress(self, agent: str | None = None, session: str | None = None):
        with self.store.transaction():
            execution = self.current_execution(agent if session else None, session)
            if execution is None:
                raise ValueError("No current execution; request an execution context first")
            calls, now = self._calls(execution.id), self.clock()
            budget, active = self._budget(execution), learning.active_seconds(execution, calls, now)
            problems = detect.detect(execution, calls, budget, now, active, self.policy)
            return execution, self._verdict(execution, calls, budget, active), problems, budget

    def choose_path(self, strategy: str, steps: list[str] | None = None,
                    execution_id: str | None = None) -> CandidatePath:
        with self.store.transaction():
            execution = self.store.get(execution_id) if execution_id else self.current_execution()
            if execution is None:
                raise ValueError("No current execution; request an execution context first")
            paths = self.store.list("CandidatePath", "task_id", execution.task_id)
            path = next((p for p in paths if p.strategy == strategy), None)
            if path is None:
                recommended = self.store.get(execution.recommended_path_id)
                path = recommended.model_copy(update={
                    "id": uid(), "strategy": redact(strategy, 60),
                    "steps": [redact(s, 200) for s in (steps or [])][:8], "evidence_count": 0, "uncertainty": 1.0})
                self.store.put(path)
            execution.chosen_path_id, execution.chosen_inferred = path.id, False
            limit = self._budget(execution) if execution.budget_source == "limit" else None
            configured = Limits(limit.seconds, limit.tool_calls, limit.context_tokens) if limit else limits_from_env()
            self._set_budget(execution, budget_for(path, configured, self.policy))
            self.store.put(execution)
            self.store.link(execution.id, "used", path.id)
            return path

    def record_outcome(self, status: Status, evidence: str, execution_id: str | None = None) -> Outcome:
        with self.store.transaction():
            execution = self.store.get(execution_id) if execution_id else self.current_execution()
            if execution is None:
                raise ValueError("No execution to record an outcome for")
            return self._finalize(execution, status=status, evidence=redact(evidence, 500))

    def forget_experience(self, experience_id: str) -> dict[str, int]:
        """Delete one past task and everything learned from it; returns how many nodes of each kind were removed.

        Derived memory is recomputed from what remains (ADR 0001, deletion): the Reflexes of the task's families,
        and other tasks' recall records that pointed at it. Forgetting an id that is already gone raises and
        changes nothing.
        """
        with self.store.transaction():
            experience = self.store.get(experience_id) if self.store.exists(experience_id) else None
            if not isinstance(experience, Experience):
                raise ValueError("Unknown experience id")
            removed: Counter = Counter()
            families: set[str] = set()
            forgotten: set[str] = set()

            def drop(node) -> None:
                removed[type(node).__name__] += 1
                self.store.delete(node.id)

            for execution in self.store.list("Execution", "task_id", experience.task_id):
                for call in self.store.list("ToolCall", "execution_id", execution.id, limit=5000):
                    drop(call)
                for outcome in self.store.find("Outcome", execution_id=execution.id):
                    drop(outcome)
                for item in self.store.find("Experience", execution_id=execution.id):
                    families.update(families_for_experience(item))
                    forgotten.add(item.id)
                    for lesson in self.store.list("Lesson", "experience_id", item.id):
                        drop(lesson)
                    drop(item)
                self.store.forget_execution(execution.id)
                drop(execution)
            for kind in ("Context", "CandidatePath"):
                for node in self.store.list(kind, "task_id", experience.task_id):
                    drop(node)
            if self.store.exists(experience.task_id):
                drop(self.store.get(experience.task_id))
            # Later tasks that were shown this experience no longer point at it.
            for context in self.store.list("Context", limit=self.policy.integer("engine.max_store_scan")):
                if forgotten & set(context.experience_ids):
                    context.experience_ids = [i for i in context.experience_ids if i not in forgotten]
                    self.store.put(context)
            dropped = recompile_families(self.store, families, self.clock())["reflexes_dropped"]
            if dropped:
                removed["ProjectReflex"] += dropped
        return dict(removed)

    def preview(self, description: str) -> str:
        task_class = classify(description)
        task = Task(description=redact(description, 1000), task_class=task_class, session_id="preview",
                    agent="preview", started_at=self.clock(), task_mode=task_mode(task_class))
        retrieved, task.novelty = self._recall(task)
        limits = limits_from_env()
        paths = candidates(task.id, task.task_class, self._evidence(task.task_class, task.description), limits,
                           self.policy, task_mode_name=task.task_mode)
        return render_context(task, paths, retrieved, self.lessons([x for x, _ in retrieved]),
                              self._widened(budget_for(paths[0], limits, self.policy), task.novelty), self.policy)

    def decision_snapshots(self, execution_id: str | None = None) -> list[DecisionSnapshot]:
        """Snapshots of the given execution, or of the most recent one that made decisions. Activity without a
        captured prompt (a resumed session, a tool call before any prompt) must not hide the latest explanation."""
        if execution_id:
            execution = self.store.get(execution_id)
        else:
            decided = [e for e in self.store.list("Execution", limit=200) if e.decision_history]
            execution = max(decided, key=lambda e: e.started_at, default=None)
        if execution is None:
            return []
        return [DecisionSnapshot.from_dict(item) for item in execution.decision_history]

    def why(self, execution_id: str | None = None) -> str:
        snapshots = self.decision_snapshots(execution_id)
        if not snapshots:
            return "OPENREFLEX / WHY\n\nNo decision snapshot recorded yet."
        return render_why(snapshots[-1])

    def trace(self, execution_id: str | None = None) -> str:
        return render_trace(self.decision_snapshots(execution_id))

    def candidate_paths(self, execution_id: str | None = None) -> tuple[Execution, Task, list[CandidatePath]] | None:
        execution = self.store.get(execution_id) if execution_id else self.current_execution()
        if execution is None:
            return None
        task = self._task(execution)
        paths = self.store.list("CandidatePath", "task_id", task.id)
        paths.sort(key=lambda p: (p.dominated_by is not None, not p.within_limits, -p.score, p.strategy))
        return execution, task, paths

    def paths(self, execution_id: str | None = None) -> str:
        found = self.candidate_paths(execution_id)
        if found is None:
            return "OPENREFLEX / PATHS\n\nNo execution recorded yet."
        execution, task, paths = found
        if not paths:
            return "OPENREFLEX / PATHS\n\nNo candidate paths recorded for the current task."
        return render_paths(execution, task, paths)

    def retrieve(self, description: str, task_class: str | None = None,
                 k: int | None = None) -> list[tuple[Experience, float]]:
        limit = k if k is not None else self.policy.integer("retrieval.max_experiences")
        return self._scan(description, task_class)[0][:limit]

    def _recall(self, task: Task) -> tuple[list[tuple[Experience, float]], str]:
        """One store scan yields both the context to inject and how novel the task is for this project."""
        if not task.substantial:
            return [], "unknown"
        similar, sims = self._scan(task.description, task.task_class)
        close = sum(sim >= self.policy.number("novelty.similarity_threshold") for sim in sims)
        if len(sims) < self.policy.integer("novelty.min_history"):
            novelty = "unknown"
        elif not close:
            return [], "novel"  # anything retrieved sits in the lexical noise floor; don't present it as related work
        else:
            novelty = "routine" if close >= self.policy.integer("novelty.routine_count") else "familiar"
        return similar[:self.policy.integer("retrieval.max_experiences")], novelty

    def _widened(self, budget: Budget, novelty: str) -> Budget:
        if novelty != "novel" or budget.source != "estimated":
            return budget  # never widen past a limit the user set
        factor = self.policy.number("novelty.budget_multiplier")
        return Budget(budget.seconds * factor, budget.tool_calls * factor, budget.context_tokens * factor, budget.source)

    def _scan(self, description: str, task_class: str | None) -> tuple[list[tuple[Experience, float]], list[float]]:
        """Scored experiences above the retrieval threshold, plus the raw similarity of every experience scanned."""
        query = embed(description)
        now = self.clock()
        scored = []
        threshold = self.policy.number("retrieval.threshold")
        scan = self.policy.integer("engine.max_store_scan")
        sims = []
        for experience in self.store.list("Experience", limit=scan):
            if is_harness_message(experience.description):
                continue
            sim = similarity(query, experience.embedding)
            sims.append(sim)
            if sim < threshold:
                continue
            age_weeks = max(0.0, now - experience.created_at) / (7 * 24 * 60 * 60)
            score = (sim
                     + (self.policy.number("retrieval.task_class_bonus") if experience.task_class == task_class else 0)
                     + (self.policy.number("retrieval.success_bonus") if experience.status == "success" else 0)
                     - min(self.policy.number("retrieval.age_bonus_limit"),
                           self.policy.number("retrieval.age_decay_per_week") * age_weeks))
            scored.append((experience, round(score, 4)))
        return sorted(scored, key=lambda pair: -pair[1]), sims

    def lessons(self, experiences: list[Experience], limit: int | None = None) -> list[tuple[Lesson, float, int]]:
        grouped: dict[str, list[Lesson]] = {}
        for experience in experiences:
            for lesson in self.store.list("Lesson", "experience_id", experience.id):
                if learning.is_specific(lesson):  # older histories hold lessons that are not
                    grouped.setdefault(lesson.key, []).append(lesson)
        ranked = []
        for items in grouped.values():
            combined = 1 - math.prod(1 - lesson.confidence for lesson in items)
            ranked.append((items[0], round(min(combined, 0.99), 3), len(items)))
        order = {"resolution": 0, "failure-loop": 1, "strategy": 2, "context": 3, "repetition": 4, "files": 5}
        count = limit if limit is not None else self.policy.integer("context.max_lessons")
        return sorted(ranked, key=lambda r: (-r[1], order.get(r[0].kind, 9)))[:count]

    # ------------------------------------------------------------------ internals

    def _task(self, execution: Execution) -> Task:
        return self.store.get(execution.task_id)

    def _calls(self, execution_id: str) -> list[ToolCall]:
        return sorted(self.store.list("ToolCall", "execution_id", execution_id,
                                      limit=self.policy.integer("engine.max_store_scan")),
                      key=lambda c: (c.started_at, c.id))

    def _find_call(self, execution_id: str, tool_id: str | None, fp: str, running_only: bool) -> ToolCall | None:
        if tool_id:
            return next(iter(self.store.find("ToolCall", limit=1, execution_id=execution_id, external_id=tool_id)), None)
        matches = [c for c in self.store.find("ToolCall", execution_id=execution_id, fingerprint=fp)
                   if c.status == "running" or not running_only]
        return max(matches, key=lambda c: c.started_at, default=None)

    def _execution_for(self, agent: str, session: str, now: float) -> Execution:
        execution = self.store.latest(agent, session)
        if execution is None:
            execution, _ = self._start(agent, session, UNTRACKED, now, substantial=False)
        self._reopen(execution)
        return execution

    def _reopen(self, execution: Execution) -> None:
        if execution.ended_at is not None:
            execution.ended_at = None
            self.store.put(execution)

    def _evidence(self, task_class: str, description: str, exclude: str | None = None) -> list[Experience]:
        query = embed(description)
        scan = self.policy.integer("engine.max_store_scan")
        same = [e for e in self.store.list("Experience", "task_class", task_class, limit=scan)
                if e.execution_id != exclude and e.description != UNTRACKED and not is_harness_message(e.description)]
        threshold = self.policy.number("retrieval.threshold")
        similar = [e for e in same if similarity(query, e.embedding) >= threshold]
        minimum = self.policy.integer("retrieval.minimum_similar_evidence")
        return similar if len(similar) >= minimum else same

    def _start(self, agent: str, session: str, description: str, now: float,
               substantial: bool, limits: Limits | None = None,
               family_hints: set[str] | None = None) -> tuple[Execution, Context]:
        task_class = classify(description)
        task = Task(description=redact(description, 1000), task_class=task_class, session_id=session,
                    agent=agent, started_at=now, substantial=substantial, task_mode=task_mode(task_class))
        limits = limits or limits_from_env()
        matched = match_reflex(
            self.store, task.description, task.task_mode, task.task_class, family_hints=family_hints
        )
        reflex = matched[0] if matched else None
        paths = candidates(task.id, task.task_class, self._evidence(task.task_class, task.description), limits,
                           self.policy, task_mode_name=task.task_mode)
        execution = Execution(task_id=task.id, agent=agent, session_id=session, recommended_path_id=paths[0].id,
                              started_at=now, last_progress_at=now, reflex_id=reflex.id if reflex else None,
                              holdout=substantial and self._held_out(session, task.description))
        retrieved, task.novelty = self._recall(task)
        self._set_budget(execution, self._widened(budget_for(paths[0], limits, self.policy), task.novelty))
        self.store.put(task)
        for path in paths:
            self.store.put(path)
            self.store.link(path.id, "recommended_for", task.id)
        self.store.put(execution)
        self.store.link(task.id, "caused", execution.id)
        context = self._write_context(task, paths, self._budget(execution), reflex, retrieved, execution.holdout)
        self.store.link(execution.id, "used", context.id)
        execution.context_tokens = self._injected_context_tokens(context)
        if substantial:
            self._record_decision(execution, "start", "recommend", paths[0], paths, now,
                                  context_tokens=execution.context_tokens, experiences=retrieved,
                                  note=self._fix_note(context, paths[0]))
        self.store.put(execution)
        self.store.bind_session(agent, session, execution.id)
        return execution, context

    def _describe(self, execution: Execution, description: str, now: float, limits: Limits | None = None) -> Context:
        task = self._task(execution)
        task.description, task.task_class = redact(description, 1000), classify(description)
        task.task_mode = task_mode(task.task_class)
        task.substantial = is_substantial(description) or task.substantial
        retrieved, task.novelty = self._recall(task)
        self.store.put(task)
        for node in self.store.list("CandidatePath", "task_id", task.id) + self.store.list("Context", "task_id", task.id):
            self.store.delete(node.id)
        limits = limits or limits_from_env()
        matched = match_reflex(self.store, task.description, task.task_mode, task.task_class)
        reflex = matched[0] if matched else None
        paths = candidates(task.id, task.task_class, self._evidence(task.task_class, task.description), limits,
                           self.policy, task_mode_name=task.task_mode)
        for path in paths:
            self.store.put(path)
            self.store.link(path.id, "recommended_for", task.id)
        execution.recommended_path_id = paths[0].id
        execution.chosen_path_id, execution.chosen_inferred = None, False
        execution.reflex_id = reflex.id if reflex else None
        execution.holdout = task.substantial and self._held_out(execution.session_id, task.description)
        self._set_budget(execution, self._widened(budget_for(paths[0], limits, self.policy), task.novelty))
        context = self._write_context(task, paths, self._budget(execution), reflex, retrieved, execution.holdout)
        execution.context_tokens = self._injected_context_tokens(context)
        if task.substantial:
            self._record_decision(execution, "start", "recommend", paths[0], paths, now,
                                  context_tokens=execution.context_tokens, experiences=retrieved,
                                  note=self._fix_note(context, paths[0]))
        self.store.put(execution)
        self.store.link(execution.id, "used", context.id)
        return context

    def _write_context(self, task: Task, paths: list[CandidatePath], budget: Budget | None = None,
                       reflex: ProjectReflex | None = None,
                       retrieved: list[tuple[Experience, float]] | None = None, holdout: bool = False) -> Context:
        if retrieved is None:
            retrieved = self.retrieve(task.description, task.task_class) if task.substantial else []
        experiences = [e for e, _ in retrieved]
        lessons = self.lessons(experiences)
        # Injected text is re-read on every later API call, so inject only what is specific to this task: a lesson
        # about a failure seen here. A matched Reflex stays internal (ADR 0001, Phase B): its procedure is a generic
        # sequence of tool categories, and recall by prompt wording named the wrong files on real projects.
        text = render_context(task, paths, retrieved, lessons, budget, self.policy, reflex)
        injected_text = render_context(task, paths, retrieved, lessons, budget, self.policy, procedure=False)
        specific = task.substantial and any(lesson.kind in SPECIFIC_LESSONS for lesson, _, _ in lessons)
        context = Context(task_id=task.id, text=text, injected_text=injected_text,
                          experience_ids=[e.id for e in experiences],
                          lesson_ids=[lesson.id for lesson, _, _ in lessons],
                          reflex_id=reflex.id if reflex else None,
                          injected=specific and not holdout, held_out=specific and holdout)
        self.store.put(context)
        for experience in experiences:
            self.store.link(context.id, "used", experience.id)
        if context.injected:
            for lesson, _, _ in lessons:
                self.store.link(lesson.id, "recommended_for", task.id)
        return context

    def _injected_context_tokens(self, context: Context) -> int:
        if not context.injected:
            return 0
        return round(len(ambient_text(context)) / self.policy.number("context.chars_per_token"))

    def _record_decision(self, execution: Execution, phase: str, action: str, best: CandidatePath | None,
                         paths: list[CandidatePath], now: float, *, context_tokens: int = 0,
                         budget_used: float = 0.0, event: str = "", actual_tool_calls: int | None = None,
                         actual_tokens: int | None = None, elapsed_seconds: float | None = None,
                         outcome: str | None = None, expected_regret: float | None = None,
                         model_tokens: int | None = None,
                         token_usage: dict[str, int | float] | None = None,
                         experiences: list[tuple[Experience, float]] | None = None,
                         note: str = "") -> DecisionSnapshot:
        task = self._task(execution)
        if experiences is None:  # task start passes what it just retrieved instead of scanning the store again
            experiences = self.retrieve(task.description, task.task_class) if task.substantial else []
        reflex_name = None
        if execution.reflex_id:
            try:
                reflex_name = self.store.get_reflex(execution.reflex_id).name
            except ValueError:
                pass
        snapshot = make_snapshot(now=now, phase=phase, action=action, best=best, paths=paths,
                                 experiences=experiences, policy=self.policy, context_tokens=context_tokens,
                                 budget_used=budget_used, event=event, actual_tool_calls=actual_tool_calls,
                                 actual_tokens=actual_tokens, elapsed_seconds=elapsed_seconds, outcome=outcome,
                                 expected_regret=expected_regret, model_tokens=model_tokens, token_usage=token_usage,
                                 reflex_name=reflex_name)
        if note:
            snapshot = DecisionSnapshot.from_dict({**snapshot.as_dict(), "note": note})
        if not task.substantial or (phase == "complete" and outcome == "unknown"):
            # Trivial activity and completion without observable evidence remain available in
            # trace/status, but must not become alarming ambient user-facing recaps.
            snapshot = DecisionSnapshot.from_dict({**snapshot.as_dict(), "visibility": "ambient"})
        execution.decision_history.append(snapshot.as_dict())
        self.store.put(execution)
        return snapshot

    def _retry_warning(self, execution: Execution, name: str, fp: str, exclude: str | None = None) -> str | None:
        """An identical call that keeps failing, with no edit or passing check since its last failure, will fail again."""
        same = sorted((c for c in self.store.find("ToolCall", execution_id=execution.id, fingerprint=fp)
                       if c.id != exclude), key=lambda c: c.started_at)
        failures = [c for c in same if c.status == "failure"]
        if len(failures) < self.policy.integer("detectors.retry_warning_failures") \
                or any(c.status == "success" for c in same) \
                or (failures[-1].ended_at or failures[-1].started_at) < execution.last_progress_at:
            return None
        # Files are often changed by a script, which is not seen as an edit, so anything but a lookup may have been one.
        if any(c.started_at > failures[-1].started_at and c.fingerprint != fp and c.category not in UNCHANGING
               for c in self._calls(execution.id)):
            return None
        marker = "retry:" + fp[:12]
        if marker not in execution.alerts:
            execution.alerts.append(marker)
            self.store.put(execution)
        signature = failures[-1].error_signature or "an error"
        return (f"OpenReflex: this exact {name} call already failed {len(failures)}x with \"{signature}\" and nothing "
                "has changed since. Change the input or approach before retrying.")

    def _known_fix(self, execution: Execution, call: ToolCall) -> str | None:
        """On the first failure with an error this project has resolved before, say what resolved it."""
        signature = call.error_signature
        if not signature or signature in {f"{call.category} failed", "no completion observed"}:
            return None  # generic fallbacks match every failure of a kind, not this error
        marker = "fix:" + hashlib.sha256(signature.encode()).hexdigest()[:12]
        if marker in execution.alerts:
            return None
        known = next((item for item in self.store.list("Lesson", "kind", "resolution",
                                                       limit=self.policy.integer("engine.max_store_scan"))
                      if f"\"{signature}\"" in item.text and learning.is_specific(item)), None)
        if known is None:
            return None
        execution.alerts.append(marker)
        return f"OpenReflex: this error was resolved before in this project: {known.text}"

    def _pointer(self, execution: Execution, call: ToolCall, arguments: object = None) -> str | None:
        """After the first file a task touches, the files earlier tasks worked on together with it (ADR 0001, Phase B).

        A situation trigger: on real projects these hit 4 of 7 times where pointers recalled by prompt wording hit
        0 of 11. A first search with no file yet anchors on the past file its pattern names, so the hint lands when
        rediscovery starts. Files gone from disk are never pointed at (drift). Fires once per task; the marker
        records what was pointed at, so use can be measured.
        """
        if any(a.startswith("pointer:") for a in execution.alerts):
            return None
        if not call.files and call.category != "search":
            return None
        task = self._task(execution)
        if not task.substantial:
            return None
        history = [x for x in self.store.list("Experience", limit=self.policy.integer("engine.max_store_scan"))
                   if x.execution_id != execution.id and not is_harness_message(x.description)]
        searched = not call.files
        first = call.files[0] if call.files else self._searched_file(history, arguments)
        if first is None:
            return None  # a search naming no known file: wait for the first file instead
        with_first = [x for x in history if first in x.files]
        together: Counter = Counter()
        for experience in with_first:
            together.update(f for f in set(experience.files) if f != first)
        pointed = [(path, count) for path, count in together.most_common() if self._exists(path)][:3]
        if searched:
            pointed = [(first, len(with_first))] + pointed[:2]
        execution.alerts.append("pointer:" + "|".join(path for path, _ in pointed))
        if not pointed:
            return None
        listed = ", ".join(f"{path} ({count} task{'s' if count != 1 else ''})" for path, count in pointed)
        lead = ("Earlier tasks matching this search worked on" if searched
                else f"Earlier tasks that touched {first} also worked on")
        return f"[OpenReflex] {lead}: {listed}.{self._checks_note(with_first)}"

    def _exists(self, path: str) -> bool:
        return (self.project / path).is_file()  # a folder is not something to open

    def _searched_file(self, history: list[Experience], arguments: object) -> str | None:
        """The past file a search pattern names (by file name), the most worked on first. The pattern is not stored."""
        pattern = arguments.get("pattern") if isinstance(arguments, dict) else None
        terms = {t.lower() for t in re.findall(r"[A-Za-z0-9]{4,}", pattern or "")}
        if not terms:
            return None
        counts = Counter(f for x in history for f in set(x.files)
                         if any(t in Path(f).name.lower() for t in terms))
        return next((path for path, _ in counts.most_common() if self._exists(path)), None)

    def _checks_note(self, experiences: list[Experience]) -> str:
        """What only execution history knows: how often a check failed and was then fixed in those tasks."""
        caught = 0
        for experience in experiences[:50]:
            checks = [c for c in self._calls(experience.execution_id) if c.category in VERIFICATION]
            failed = next((i for i, c in enumerate(checks) if c.status == "failure"), None)
            caught += failed is not None and any(c.status == "success" for c in checks[failed + 1:])
        if not caught:
            return ""
        return (f" A test, lint or build check failed and was then fixed in {caught} of those"
                f" task{'s' if caught != 1 else ''}: run the checks after editing.")

    def _held_out(self, session: str, description: str) -> bool:
        """A stable share of tasks where OpenReflex records but stays silent: the comparison group for its effect."""
        digest = hashlib.sha256(f"{session}|{description}".encode()).digest()
        return int.from_bytes(digest[:4], "little") % 100 < self.policy.number("evaluation.holdout_percent")

    def _read_usage(self, execution: Execution, transcript: str) -> None:
        if transcript:
            from .usage import ingest_transcript
            ingest_transcript(self.store, execution, transcript)

    def _set_budget(self, execution: Execution, budget: Budget) -> None:
        execution.budget_seconds, execution.budget_tool_calls = round(budget.seconds, 1), round(budget.tool_calls, 1)
        execution.budget_tokens, execution.budget_source = round(budget.context_tokens), budget.source

    def _budget(self, execution: Execution) -> Budget:
        if execution.budget_tool_calls is not None:
            return Budget(execution.budget_seconds, execution.budget_tool_calls, execution.budget_tokens,
                          execution.budget_source or "estimated")
        recommended = self.store.get(execution.recommended_path_id) if self.store.exists(execution.recommended_path_id) else None
        if recommended:
            return budget_for(recommended, policy=self.policy)
        values = self.policy.table("routing.budget")
        return Budget(float(values["minimum_seconds"]), float(values["minimum_tool_calls"]),
                      float(values["minimum_context_tokens"]), "estimated")

    def _verdict(self, execution: Execution, calls: list[ToolCall], budget: Budget, active: float) -> control.Verdict:
        paths = self.store.list("CandidatePath", "task_id", execution.task_id)
        by_strategy = {p.strategy: p for p in paths}
        history = control.pivots(execution)
        declared = self.store.get(execution.chosen_path_id) if execution.chosen_path_id and not execution.chosen_inferred \
            and self.store.exists(execution.chosen_path_id) else None
        recommended = next((p for p in paths if p.id == execution.recommended_path_id), None)
        task = self._task(execution)
        inferred = learning.infer_strategy(calls, task.task_mode)
        if task.task_mode == "build" and not inferred and any(c.category == "test" for c in calls):
            inferred = "test-first"
        elif task.task_mode == "build" and not inferred and calls and all(c.category in LOOKUP_CATEGORIES for c in calls):
            inferred = "inspect-first"  # reading before any test or edit is the inspect-first path, live
        current =(by_strategy.get(history[-1][1]) if history else None) or declared or by_strategy.get(inferred or "") or recommended
        tried = {name for source, target, _ in history for name in (source, target)}
        since = max(execution.last_progress_at, control.switch_time(execution, calls))
        return control.assess(execution, calls, current, paths, budget, active, since, tried, self.policy)

    def _alert(self, execution: Execution, calls: list[ToolCall], now: float) -> str | None:
        if now - execution.last_alert_at < self.policy.number("detectors.cooldown_seconds"):
            return None
        budget, active = self._budget(execution), learning.active_seconds(execution, calls, now)
        problems = detect.detect(execution, calls, budget, now, active, self.policy,
                                 known_fix=self._has_known_fix(execution))
        if not problems:
            return None
        verdict = self._verdict(execution, calls, budget, active)
        key = {"pivot": f"pivot:{verdict.current or 'unplanned'}>{verdict.alternative.strategy}" if verdict.alternative else None,
               "stop": "stop"}.get(verdict.action)
        fresh_verdict = key is not None and key not in {v.rpartition("@")[0] for v in execution.verdicts}
        alert = detect.select(execution, problems, now, self.policy)
        stopped = "stop" in {v.rpartition("@")[0] for v in execution.verdicts}
        if alert is not None and alert.kind == "over_budget" and alert.level and stopped:
            alert = None  # a stop is the final escalation; later budget tiers would only repeat it
        if alert is None and not fresh_verdict:
            return None
        if alert is not None:
            execution.alerts.append(alert.kind)
        alert = alert or max(problems, key=lambda a: a.severity)
        execution.last_alert_at = now
        execution.verdicts.append(f"{key or verdict.action}@{len(calls)}")
        advice = {
            "failure_loop": "Don't retry the same fix: re-read the error and question the assumption behind it",
            "repeated_action": "Reuse the earlier result instead of re-running the same call",
            "stagnation": "Progress has stalled; re-plan before continuing",
            "context_growth": "Prefer targeted reads (line ranges, filtered or tail'ed command output) over full dumps",
            "over_budget": ("This is past the execution budget; re-plan before continuing",
                            "This is well past the budget; re-scope with the user before continuing",
                            "This is double the budget; weigh the recommendation below seriously")[min(alert.level, 2)],
        }[alert.kind]
        parts = [f"OpenReflex: {alert.detail}."]
        if verdict.action == "stop":
            parts.append(f"Recommendation: stop. More work is unlikely to pay off ({verdict.summary()}). "
                         "Summarize what was tried and what failed, and ask the user how to proceed.")
        elif verdict.action == "pivot":
            path = verdict.alternative
            parts.append(f"{advice}. Recommendation: pivot to {path.strategy} - {' -> '.join(path.steps)} "
                         f"({verdict.summary()}).")
        else:
            parts.append(f"{advice}. Recommendation: continue on this path ({verdict.summary()}).")

        paths = self.store.list("CandidatePath", "task_id", execution.task_id)
        by_strategy = {path.strategy: path for path in paths}
        best = verdict.alternative if verdict.action == "pivot" else by_strategy.get(verdict.current or "")
        best = best or next((path for path in paths if path.id == execution.recommended_path_id), None)
        event = verdict.action if verdict.action in {"pivot", "stop"} else alert.kind
        self._record_decision(execution, "runtime", verdict.action, best, paths, now,
                              context_tokens=execution.context_tokens or 0, budget_used=verdict.budget_used,
                              event=event, actual_tool_calls=len(calls))
        return " ".join(parts)

    def _finalize(self, execution: Execution, status: Status | None = None, evidence: str | None = None,
                  assistant_completed: bool = False) -> Outcome:
        """Record the outcome. An explicit status is the agent's own report (record_outcome); without one, the
        status is inferred from the calls seen, at check_passed when a check passed after the last edit."""
        now = self.clock()
        calls = self._calls(execution.id)
        stale = self.policy.number("engine.stale_running_call_seconds")
        for call in calls:
            if call.status == "running" and now - call.started_at > stale:
                call.status, call.ended_at, call.error_signature = "failure", call.started_at, "no completion observed"
                self.store.put(call)
        execution.ended_at = execution.ended_at or now
        execution.waiting_for_future_work = False
        task = self._task(execution)
        outcome_id = "out-" + execution.id
        existing = self.store.get(outcome_id) if self.store.exists(outcome_id) else None
        kept = evidence_level_of(existing) if existing is not None else None
        if status is None:
            status, evidence = learning.infer_status(calls, task.task_mode, assistant_completed)
            level = learning.observed_level(calls, task.task_mode)
            # A later Stop keeps an explicit report, unless a check then passed for the success it reported. An
            # inferred check_passed is recomputed instead: an edit after the check means it no longer covers the work.
            upgraded = kept == "agent_reported" and level == "check_passed" and existing.status == status == "success"
            if kept in {"agent_reported", "independently_verified"} and not upgraded:
                status, evidence, level = existing.status, existing.evidence, kept
        else:
            level = "agent_reported"
            # An agent report agreeing with stronger evidence keeps it; one that disagrees (the check passed but the
            # agent says the task failed) wins, because a passing check does not prove the task is done.
            if kept in VERIFIED_LEVELS and status == existing.status:
                level, evidence = kept, existing.evidence
        paths = self.store.list("CandidatePath", "task_id", task.id)
        chosen = self.store.get(execution.chosen_path_id) if execution.chosen_path_id and not execution.chosen_inferred else None
        if chosen is None:
            strategy = learning.infer_strategy(calls, task.task_mode)
            chosen = next((p for p in paths if p.strategy == strategy), None)
            execution.chosen_path_id, execution.chosen_inferred = (chosen.id if chosen else None), True
        from .usage import usage_totals
        usage = usage_totals(self.store, execution.id)
        outcome = Outcome(id=outcome_id, execution_id=execution.id, status=status, evidence=evidence or "",
                          verified=level in VERIFIED_LEVELS, evidence_level=level,
                          elapsed_seconds=round(learning.active_seconds(execution, calls, now), 1),
                          tool_calls=len(calls), failures=sum(c.status == "failure" for c in calls),
                          output_tokens_estimate=execution.output_tokens_estimate,
                          chosen_strategy=chosen.strategy if chosen else None,
                          input_tokens=usage["input"], output_tokens=usage["output"],
                          cache_read_tokens=usage["cache_read"], cache_creation_tokens=usage["cache_creation"],
                          estimated_cost_usd=usage["cost_usd"])
        alternatives = candidates(task.id, task.task_class,
                                  self._evidence(task.task_class, task.description, execution.id), policy=self.policy,
                                  task_mode_name=task.task_mode)
        outcome.estimated_regret, outcome.best_alternative, outcome.regret_basis = learning.regret(outcome, chosen, alternatives)
        self.store.put(outcome)
        self.store.link(execution.id, "caused", outcome.id)
        if chosen is not None:
            self.store.link(execution.id, "used", chosen.id)

        completions = [item for item in execution.decision_history if item.get("phase") == "complete"]
        last_completion = completions[-1] if completions else None
        # An unverified Stop can legitimately reopen for verification. Emit a new completion snapshot when the
        # outcome later changes so the final recap reflects the closed evidence instead of the earlier unknown state.
        if last_completion is None or last_completion.get("outcome") != outcome.status:
            budget = self._budget(execution)
            used = budget.usage(outcome.elapsed_seconds, outcome.tool_calls, outcome.output_tokens_estimate)
            comparison_path = next((p for p in alternatives if p.strategy == outcome.best_alternative), None)
            completion_paths = [p for p in (chosen, comparison_path) if p is not None]
            self._record_decision(execution, "complete", "complete", chosen, completion_paths,
                                  now, context_tokens=execution.context_tokens or 0, budget_used=used,
                                  event="complete", actual_tool_calls=outcome.tool_calls,
                                  actual_tokens=outcome.output_tokens_estimate, elapsed_seconds=outcome.elapsed_seconds,
                                  outcome=outcome.status, expected_regret=outcome.estimated_regret,
                                  model_tokens=outcome.model_tokens or None,
                                  token_usage={"input": outcome.input_tokens, "output": outcome.output_tokens,
                                               "cache_read": outcome.cache_read_tokens,
                                               "cache_creation": outcome.cache_creation_tokens})
        self.store.put(execution)

        if not task.substantial and not calls:
            return outcome

        context = next(iter(self.store.list("Context", "task_id", task.id, limit=1)), None)
        edited = Counter(f for c in calls if c.category == "edit" and c.status == "success" for f in c.files)
        touched = Counter(f for c in calls for f in c.files)
        files = [f for f, _ in edited.most_common(10)] + [f for f, _ in touched.most_common(20) if f not in edited]
        experience = Experience(
            id="exp-" + execution.id, task_id=task.id, execution_id=execution.id, outcome_id=outcome.id,
            agent=execution.agent, description=task.description, task_class=task.task_class,
            strategy=outcome.chosen_strategy, status=status, elapsed_seconds=outcome.elapsed_seconds,
            tool_calls=outcome.tool_calls, output_tokens_estimate=outcome.output_tokens_estimate, files=files[:20],
            benefited=bool(context and context.injected and (context.experience_ids or context.reflex_id)),
            estimated_regret=outcome.estimated_regret,
            alerts=[a for a in execution.alerts if not a.startswith(MARKERS)], verdicts=list(execution.verdicts),
            embedding=embed(task.description), created_at=now, task_mode=task.task_mode, novelty=task.novelty,
            input_tokens=outcome.input_tokens, output_tokens=outcome.output_tokens,
            cache_read_tokens=outcome.cache_read_tokens, cache_creation_tokens=outcome.cache_creation_tokens,
            estimated_cost_usd=outcome.estimated_cost_usd)
        self.store.put(experience)
        self.store.link(outcome.id, "caused", experience.id)
        for old in self.store.list("Lesson", "experience_id", experience.id):
            self.store.delete(old.id)
        pairs = learning.resolutions(calls)
        for failed, resolver in pairs:
            self.store.link(failed.id, "resolved_by", resolver.id)
        learned = []
        for lesson in learning.extract_lessons(experience, calls, pairs, execution.alerts):
            self.store.put(lesson)
            self.store.link(experience.id, "caused", lesson.id)
            if lesson.kind == "resolution":
                learned.append(lesson.text)
        last = execution.decision_history[-1] if execution.decision_history else None
        if learned and last and last.get("phase") == "complete":
            last["note"] = "learned → " + learned[0].rstrip(".")
            self.store.put(execution)
        compile_for_experience(self.store, experience, now)
        return outcome

    def _has_known_fix(self, execution: Execution) -> bool:
        context = next(iter(self.store.list("Context", "task_id", execution.task_id, limit=1)), None)
        return bool(context and context.injected and any(
            self.store.exists(i) and self.store.get(i).kind == "resolution" for i in context.lesson_ids))

    def _fix_note(self, context: Context, best: CandidatePath) -> str:
        """The start recap's pointer: files a known fix was made in, from a lesson the model was actually given."""
        if not context.injected:
            return ""
        files: list[str] = []
        for lesson_id in context.lesson_ids:
            lesson = self.store.get(lesson_id) if self.store.exists(lesson_id) else None
            if lesson is None or lesson.kind != "resolution" or len(lesson.evidence_ids) < 2:
                continue
            fixer = lesson.evidence_ids[-1]  # evidence is [experience, failed call, fixing call]
            if self.store.exists(fixer):
                files += [f for f in self.store.get(fixer).files if f not in files and self._exists(f)]
        if not files:
            return ""
        return f"OpenReflex context → likely {', '.join(files[:2])} · {best.strategy} recommended"


def render_context(task: Task, paths: list[CandidatePath], retrieved: list[tuple[Experience, float]],
                   lessons: list[tuple[Lesson, float, int]], budget: Budget | None = None, policy=None,
                   reflex: ProjectReflex | None = None, procedure: bool = True) -> str:
    """The context text. procedure=False leaves out the generic working approach (what the model is handed)."""
    cfg = policy or load_policy()
    experiences = [e for e, _ in retrieved]
    succeeded = sum(e.status == "success" for e in experiences)
    best = paths[0]
    if reflex is not None:
        lines = [f"[OpenReflex] Reflex: {reflex.name} · {reflex.state}."]
        if reflex.family.startswith("area:"):
            lines.append("Project-area memory: related work in this component has been seen across task types.")
        elif reflex.procedure:
            lines.append("Procedure: " + " -> ".join(reflex.procedure))
            spine = [signal for signal in reflex.credit_graph if signal.get("spine")]
            if spine:
                lines.append(
                    "Attribution: comparative execution evidence retained "
                    + " -> ".join(str(signal["action"]) for signal in spine[:5])
                    + "."
                )
        lines.append(f"Evidence: {reflex.success_count} successful / {reflex.verified_count} with a check seen passing.")
        text = "\n".join(lines)
        max_chars = cfg.integer("context.reflex_max_chars")
        return text if len(text) <= max_chars else text[: max_chars - 1] + "..."
    else:
        recall = ("Novel task for this project: no similar past work. Explore before editing; budget widened."
                  if task.novelty == "novel" else
                  f"{len(experiences)} similar past task(s) here, {succeeded} succeeded.")
        lines = [f"[OpenReflex] {task.task_mode.upper()} · {task.task_class} | {recall}"]
        if procedure:
            lines.append("Working approach: " + " -> ".join(best.steps))
    if budget is not None:
        lines.append(f"Budget: ~{budget.tool_calls:.0f} tool calls, ~{budget.seconds / 60:.0f} min, "
                     f"~{budget.context_tokens / 1000:.0f}k tokens of tool output"
                     + (" (your limit)." if budget.source == "limit" else "."))
    # No "likely files": on real sessions 5% of suggested files were ever opened, and every line is re-read per call.
    # Strategy lessons remain internal routing evidence. Normal context presents project Reflexes,
    # not bootstrap strategy names such as inspect-first/test-first.
    shown = [item for item in lessons if item[0].kind not in {"files", "strategy"}]
    if shown:
        lines.append("Lessons:")
        lines += [f"- {lesson.text}" + (f" (seen {support}x)" if support > 1 else "") for lesson, _, support in shown]
    lines.append("Advisory; choose_path records deviations.")
    text = "\n".join(lines)
    max_chars = cfg.integer("context.max_chars")
    return text if len(text) <= max_chars else text[: max_chars - 1] + "..."
