# Changelog

All notable changes to OpenReflex are listed here. Versions follow [Semantic Versioning](https://semver.org/).

## Unreleased

- **Failed checks are no longer recorded as passed.** A test, lint or build piped through `tail` or `grep` exits 0
  even when it failed; its output is now read as well. On one real history 341 of 361 failing checks had been
  recorded as passed, so earlier "check passed" evidence can be wrong.
- A check counts as passed or failed only when its result was seen. The exit code is used when it is the check's own;
  behind a pipe, `|| true` or a later command, the check's own summary decides, now also for npm, pnpm, vitest, mocha and
  `node --test`. A check that was only started in the background, or whose output says nothing, counts as neither.
- A known fix needs an error that names the failing test, and is not kept when a script ran in between that may have
  made the fix. An exception such as `KeyError` alone could come from anywhere and led to the wrong file.
- `openreflex install claude-code` no longer removes the hooks it has just written.
- More secrets are masked before anything is stored: passwords in addresses, `--password X`, `Authorization` headers,
  AWS, Slack, GitLab, npm and Google keys, and web tokens.
- Forgetting a task also clears later tasks' texts that may quote it and overwrites the deleted rows on disk.
  `openreflex forget --yes` says so when files are in use and could not be deleted.
- Fewer false alarms: fewer failing tests after each edit is progress, not a loop; a repeated check after an edit is not
  a repeat; a task that only asks for reading does not "stall"; after a message from the user a retry is allowed again.
- A session started outside a repository is recorded once a command changes into an enabled one (`cd app && pytest`).
- **Removed Reflexes**, with the `get_project_reflexes` MCP tool and `openreflex reflexes`. Their steps had not been shown
  to the agent since 0.11.0, and of 275 stored on one real history only 2 named a file. Opening a project's database
  deletes its stored Reflexes, and versions before this one can no longer read that database.
- Known fixes are stricter: a check fails with a named error, files are edited, and the **same** check then passes. The
  hint names those files, and stops when one is gone or when three tasks were shown it and none used it. Fixes recorded
  by earlier versions are not shown, because nothing proves them. `openreflex fixes` lists what is known.
- The guard that refuses a repeated failing call now lets it through after any call that may have changed a file, not
  only after a recorded edit.
- Claude Code: after a compaction, the agent is told which files this session worked with most and how the last check
  went. Only in a repository, and never for held-out tasks.
- Files named in shell commands are recorded (existing project files only; the command itself is still not kept).
- A session started outside any repository is recorded in the enabled repository it works on, not in the start folder.
- "Known fix" hints no longer repeat errors that say only "Exit code 1", or fixes that name no file.
- Removed the Project Map (tracked files, symbols, dependencies, co-change links) and the per-file support counters.
  No hint has used them since 0.10.0; only the status screens counted them. The pane, dashboard and `openreflex memory`
  no longer show these rows, and an older project-memory file is rebuilt without them.
- Removed code nothing called: the unused execution-state module, the old prompt-word file matching, the cold-start
  benchmark of that matching, and several duplicate helpers.
- Claude Code: each hook starts Python once instead of twice. The plugin remembers that its runtime has the right
  version and asks again only after a failure.
- The live evaluation installs the plugin runtime once, before the timed runs, and from the checkout being evaluated.
  Earlier timings included that one-time install in every OpenReflex run.

## 0.11.1 (2026-12-03)

- Claude Code: the OpenReflex pane no longer opens by itself at session start, so it takes no room from the chat.
  The status line is the everyday view; `/openreflex-map` opens the pane when you want the details.

- The pane is compact by default: one line (the last hint, else the newest recap, else a helping/not-helping
  verdict, else a short summary), with the rest behind Details. Repeated failures fold into one row with ×N, and
  session-start project facts no longer show as "Last hint".

## 0.11.0 (2026-11-21)

- OpenReflex no longer writes into the session transcript: its recaps and notices (start, pivot, COMPLETE,
  REFRESHING, WAITING, OFF) are taken out of the hook output and kept in the project state, and the side pane shows
  them as the Flow. What the model is given (hints) and refusals of repeated failing calls are unchanged.

- The walkthrough flow: the start recap reads "N experiences · <path> <success> · ~N calls · +N context tokens" and,
  when a lesson the model was given names where a known fix was made, adds "OpenReflex context → likely <file> ·
  <path> recommended". Mid-task: "N calls · budget N% · pivot → <path>". Completion: "success · <path> · N calls ·
  regret N vs <path>" (regret only when evidence supports it) and "learned → <the fix this task taught>".
- With a known fix in hand, pure exploration counts as stalled at 15 calls (not 30), and reading before any test or
  edit is treated as the inspect-first path, so the pivot to test-first comes when exploration stalls.
- Hints never name folders.

- Hints fire at the first search too: a first Grep/Glob with no file yet anchors on the past file its pattern names
  (the pattern is not stored). Files gone from disk are never pointed at. A hint adds how often a test, lint or
  build check failed and was then fixed in those tasks.
- Hints are judged fairly: `evidence()["first_edit"]` compares tool calls before the first edit for tasks shown a
  hint against held-out tasks that would have got one, as medians with counts; `verdict` turns it into one line
  (too early / helping / not helping, needing 10 tasks per side). `openreflex status` prints it.
- The pane leads with that verdict and the last hint; the numbers move behind a Details button, and the feed shows
  only hints and failed calls.
- project_map no longer raises a `maxsplit` DeprecationWarning.

- Phase B (ADR 0001, revised by evidence): prompt-time context is injected only for specific lessons (known fixes,
  failure loops). A matched Reflex stays internal: its procedure was a generic sequence of tool categories. On the
  largest local project, ambient injection drops from 113 tasks to 9. MCP `get_execution_context` still returns
  the full plan.
- First-file pointers: after the first file a task touches, OpenReflex names up to 3 files earlier tasks worked on
  together with it, once per task, never for held-out tasks. In a replay these hit 4 of 7 times, against 0 of 11
  for pointers recalled by prompt wording (preliminary, small sample). The pane's new Pointers row shows how often
  they are used, against how often held-out tasks touched those files anyway.
- Evidence levels (ADR 0001, decision 1): every outcome records `observed`, `agent_reported`, `check_passed` or
  `independently_verified` (reserved, no source yet). A test, lint or build seen passing after the last edit is
  `check_passed`. That is now what "verified" means in `status`, Reflex maturity and file support. An agent's
  `record_outcome` report is `agent_reported` and is never verified on its own. It still survives later inference,
  keeps stronger evidence it agrees with, wins when it reports failure despite a passing check, and is upgraded
  when a check later passes for the success it reported.
- The pane's Checked row names each level: check passed, agent said, inferred, unknown.
- Memory hygiene (ADR 0001, decision 2): task notifications and subagent hand-backs that versions before 0.10.0
  stored as tasks no longer feed Reflexes, recall, routing evidence or the "previous task" note.
- Forgetting an experience now removes its influence everywhere (ADR 0001, decision 2): the Reflexes of its
  families are recomputed from what remains (a family with nothing left is dropped), other tasks' recall records
  stop pointing at it, and the Project Map's file support is rebuilt from the remaining executions. About 0.6 s on
  a 118-experience project. Recomputed Reflexes lose history marks such as "stale".

### Migration

- Nothing is rewritten. Outcomes stored before levels are read conservatively: `verified=true` from older versions
  only ever came from the agent's own report, so it now reads as `agent_reported`, not verified. Projects can show
  fewer verified outcomes and fewer proven Reflexes until checks are seen passing again. That is the intended
  correction, not data loss.
- The stored `verified` field is still written (as check passed or stronger) for anything reading it directly.
- Outcomes written by this version carry `evidence_level`. Older versions refuse unknown fields, so downgrading
  after upgrading is not supported (as with 0.10.0's token fields).
- Contexts written by this version carry `injected_text` (what was handed to the model); older rows fall back to
  `text`. As with `evidence_level`, downgrading after upgrading is not supported.
- MCP: `record_outcome` keeps its signature; its description now says it records the agent's report.
  `get_project_insights` `outcomes.verified` counts checks seen passing, not reports.

## 0.10.2 (2026-11-14)

- Claude Code: a live OpenReflex pane opens beside the chat (`/openreflex-map` reopens it). It shows the project's
  phase, memory, map, Reflexes, verification and current activity from the status-line cache, the latest recall, and
  each prompt and tool call OpenReflex captures. In a project OpenReflex is not enabled for, it says so and shows
  `openreflex approve`. Codex and Cursor are unaffected.
- CI: an informational `nexus-mcp-ci eval` job measures code-search fit on this repository.

## 0.10.1 (2026-10-27)

- The prompt hook no longer rebuilds the project Reflex from the whole history on every prompt (each new
  experience already updates it), and task start reuses the experiences it just retrieved. At 3,000 stored
  experiences a prompt now takes about 0.7 s instead of 2 to 2.5 s; replaying 13 real sessions, p50 fell from 83 ms to 27 ms.
- Status-line activity updates wait at most 0.2 s for the state lock and skip quietly when another hook holds it,
  instead of stalling the tool call for up to 2 s and logging an error. 64 parallel hook processes now log no errors.

## 0.10.0 (2026-10-26)

Measured on 2,880 real Claude Code API calls: 56% of context tokens were history carried over from earlier prompts,
25% the fixed system prompt and tools, 19% the current task. OpenReflex's own injected text cost 0.75% (it is re-read
by every later call), with no measurable saving. These changes measure the effect and move OpenReflex toward removing
tokens rather than adding them.

- Claude Code token counts are read from the session transcript at each Stop, including subagent transcripts, with no
  setup. Only counts are stored; each file is read incrementally from a saved offset. `tokens enable` now only adds
  estimated cost, and both paths never count the same call twice.
- Holdout: by default one substantial task in five (`evaluation.holdout_percent`) gets no OpenReflex output while still
  being recorded. `openreflex status` compares model tokens and tool calls per task with and without OpenReflex.
- Context is injected only when it is specific: a matched Reflex, or a lesson about a failure seen in this project. A
  similar-task count or a novelty note alone no longer triggers injection, and "Likely relevant files" was removed
  (5% of suggested files were ever opened).
- A Reflex no longer matches on one family keyword. It needs similar wording, the same project area, or a family
  carried over from the task being continued.
- Project facts (kind and verification commands) are given once per session start, not with every prompt; prompt-time
  file guesses were removed.
- Claude Code: when a new, unrelated task starts in a session carrying more than `context.reset_hint_tokens` (150k)
  of history, OpenReflex suggests `/clear` to the user (the model never sees it). After `/clear`, the new session
  receives a short summary of the cleared task.
- Claude Code: an identical tool call that already failed twice, with no edit or passing check since, is refused
  before it runs. The retry warning for other agents now also requires that nothing changed since the last failure,
  instead of firing after an edit that may have fixed the cause.
- The first failure with an error the project resolved before shows what resolved it, once per error per task.
- Over-budget alerts are off by default (`detectors.over_budget_tiers = []`): budgets come from strategy priors, and
  agents continued a median of 10 calls after them.
- Subagent hand-backs and background-task notifications continue the current task instead of starting a new one, and
  "token"/"tokens" no longer mark a prompt as authentication work.
- `tokens enable` writes the active Claude profile's settings (`CLAUDE_CONFIG_DIR`) instead of always `~/.claude`.
- `status` reports the context tax as injected text times the API calls of the same task (a lower bound), plus refused
  repeats, known fixes shown, and `/clear` suggestions.

## 0.9.10 (2026-09-24)

- Codex plugin hooks now run through the plugin-owned launcher and managed runtime (`runtime/launcher.cjs`), like the Claude plugin, instead of whatever `openreflex` is on PATH. They previously failed when no global install existed and could run a stale version when one did.
- Tool-call fingerprints ignore arguments that describe rather than change a call (`description`, `justification`, `timeout`, `timeout_ms`). Claude's Bash tool sends a new model-written description each time, so retried identical commands never triggered the retry warning or repeated-call detection in real sessions.

## 0.9.9 (2026-09-24)

- Alerts raised on events an agent cannot display (Cursor `preToolUse`/`postToolUseFailure`, OpenCode `tool.before`/`tool.error`) are held and delivered at the next event that can show them. Previously they were marked as shown, silently dropped, and the cooldown then suppressed the next alert, so failure-loop warnings never reached Cursor or OpenCode.
- The status line and TUI now show budget use and switch to the amber `PIVOT` state when a pivot or stop was just advised. `budget_used` was read but never written, so the budget always showed 0%.
- Over-budget alerts escalate at 100%, 150% and 200% of the execution budget, count tool-output tokens, and fire even while the agent is still editing. A stop recommendation remains the final escalation and is not repeated.
- New novelty detection: once a project has at least five recorded tasks, a prompt with no past work above `novelty.similarity_threshold` is flagged `Novel task for this project` and its budget is widened 1.5x (never past a user-set limit). Novelty (`unknown`/`novel`/`familiar`/`routine`) is stored on tasks and experiences, and `openreflex context` previews it.
- Repeated identical tool calls are now surfaced to the user as well as the agent; `check_progress` no longer masks a stop verdict as "no signs of trouble"; `detectors.retry_warning_failures` is honoured.
- Removed dead "Suggested path"/"Alternatives" parsing and unused policy keys (`recap.max_words`, `phases.ordered`); `docs/walkthrough.md` examples regenerated from the current output.

## 0.9.8 (2026-09-24)

- Write Claude settings and project approvals through a per-writer temp file. Every writer previously shared one `settings.json.tmp` / `approvals.tmp`, so overlapping writers failed on Windows and could publish a truncated file on POSIX.
- Retry a contended Windows file replace for up to ~1.6s with capped backoff instead of ~0.14s, well inside the agents' hook timeout.

## 0.9.7 (2026-09-24)

- Remove the plugin's user-level Claude status line once the OpenReflex plugin is uninstalled. Claude Code runs no plugin hook on uninstall, so the statusline command now removes its own runtime-managed entry when `installed_plugins.json` no longer lists OpenReflex; standalone and user-owned status lines are never touched.
- Recognise runtime-managed status lines under `OPENREFLEX_RUNTIME_ROOT` or `OPENREFLEX_HOME/runtime`, matching the plugin launcher.
- `doctor` plugin detection now honours `CLAUDE_CONFIG_DIR`.

## 0.9.6 (2026-09-23)

- Harden the Execution Credit Graph so a Reflex action enters the replay spine only with comparative presence-versus-absence evidence, sufficient support, positive outcome association, and minimum attribution confidence.
- Replace raw small-sample success ratios with Beta-smoothed estimates, preventing one or two lucky executions from looking definitive.
- Add explicit credit confidence, observational association, evidence mode, verification support, failure-resolution support, and redundancy penalties for every execution action signal.
- Cap presence-only attribution confidence and never promote presence-only correlation into the credit spine. Successful history alone is not treated as proof that every repeated step mattered.
- Compress specialised Reflex procedures only when at least two actions form a sufficiently supported credit spine; otherwise retain the ordinary observed procedure.
- Surface comparative attribution in injected Reflex context so agents can distinguish an evidence-compressed procedure from an uncompressed historical pattern.
- Expand regression coverage for absence evidence, failed comparison cohorts, redundant calls, sparse history, persistence, and procedure compression.


## 0.9.5 (2026-09-23)

- Add an Execution Credit Graph to every compiled Reflex. Action categories now carry transparent credit estimates derived from known outcomes, success when present versus absent, explicit verification, failure-resolution support, recurrence, and repeated-action penalties.
- Treat credit as observational attribution rather than proven causality: unknown outcomes do not train credit, sparse history is shrunk toward neutral, and no action can enter the compressed Reflex spine until it has repeated support.
- Compress specialised Reflex procedures toward their high-credit execution spine only after at least three known outcomes and repeated action support; otherwise preserve the existing observed procedure unchanged.
- Use absence evidence explicitly so actions frequently omitted by equally successful executions lose necessity credit instead of becoming cargo-cult project habits.
- Cache ToolCall and Outcome evidence once per Reflex compilation pass so project, area, and procedure credit graphs do not repeatedly rescan execution history.
- Surface credit-spine actions and scores in `openreflex reflexes` and MCP Reflex diagnostics, and expose aggregate credit-signal coverage in project metrics.
- Preserve existing Reflex JSON compatibility: pre-0.9.5 records load with an empty credit graph and are enriched on recompilation.


## 0.9.4 (2026-09-23)

- Add an always-present root Project Reflex: every captured experience reinforces one cross-task, cross-mode project-level memory while specialised Helm, Terraform, CI, area and procedure Reflexes remain children.
- Backfill the root Project Reflex from existing experience history when project status, summaries or Reflex diagnostics are read, so upgraded projects do not need a new task before project learning appears.
- Present candidate maturity as `learning` in user-facing surfaces. Once project evidence exists, OpenReflex no longer reports `0 Reflexes` or `none learned` as if nothing is happening.
- Update Claude overview, TUI, CLI metrics and diagnostics to show Project Reflex state and supporting experience count; specialised Reflexes remain separately visible with learning/learned/proven/stale maturity.
- Keep promotion evidence honest: project learning can be visible without claiming verification, and learned/proven thresholds still depend on observed outcomes and explicit verification.


## 0.9.3 (2026-09-23)

- Keep Claude plugin presentation user-scoped: OpenReflex now writes the status line only to the user's Claude
  settings and never creates repository-local Claude settings merely for the status line.
- Migrate legacy OpenReflex-owned project status-line and hook entries out of `.claude/settings.json` while
  preserving user-owned permissions, hooks, and other Claude configuration.
- Delete an empty project `.claude/settings.json` and empty `.claude/` directory when OpenReflex was their only
  owner, preventing stale project configuration and duplicate hook execution.
- Respect `CLAUDE_CONFIG_DIR`, preserve malformed or custom user settings instead of overwriting them, and keep
  plugin onboarding smoke tests isolated from the developer's real Claude configuration.
- Retain the quiet Stop behaviour from 0.9.2 so missing verification remains internal evidence rather than
  conversational hook feedback.


## 0.9.2 (2026-09-22)

- Make ambient completion messaging evidence-backed: successful verified work shows a compact `VERIFIED` recap and
  observed failed checks show `CHECK FAILED`.
- Keep unknown/unverified completion internal instead of showing `UNVERIFIED`, `unknown`, estimated tool-output
  tokens, elapsed time, or a Path check at Stop.
- Stop asking Claude for an extra verification pass purely because OpenReflex did not observe one. The execution is
  still stored truthfully as unknown and remains inspectable through status/trace.
- Add regression coverage for the real Claude Stop-hook path so edited-but-unverified work produces no user-facing
  Stop payload and can still upgrade to a later known successful completion.

## 0.9.1 (2026-09-22)

- Make the Claude OpenReflex skill a deterministic argument router: `approve`, `status`, `reflexes`, `memory`,
  `doctor`, `why`, `trace`, and `revoke` now map directly to the requested control action.
- Keep the default OpenReflex view compact and user-facing; the internal TUI/launcher implementation is no longer
  mentioned by the skill or normal control output.
- Treat explicit OpenReflex control turns as operational metadata rather than project work. They are not captured as
  tasks or experiences, do not increment execution history, and cannot trigger code-verification Stop-hook feedback.
- Require explicit `approve` to enable project memory from the control surface; viewing OpenReflex state is read-only.

## 0.9.0 (2026-09-22)

- Make the Claude plugin own an exact-version OpenReflex runtime under `~/.openreflex/runtime/vX.Y.Z` instead of
  executing whichever global `openreflex` happens to appear first on PATH.
- Add a cross-platform Node runtime supervisor that finds Python 3.11+, creates the managed environment on first
  SessionStart or explicit onboarding, installs the package version declared by the plugin manifest, and dispatches
  all Claude hooks through that runtime.
- Turn the user-invoked OpenReflex command into idempotent onboarding: enable only the current project, preserve any
  user-owned Claude status line, prime local project memory, and show the dashboard in one action.
- Pin the Claude status line to the plugin-managed runtime and automatically replace only older OpenReflex-owned
  status-line commands; custom user status lines are never replaced.
- Show runtime source and project-memory enablement in the dashboard, and give unapproved Claude projects one clear
  `/openreflex` onboarding instruction.
- Add a release-gating fresh-user smoke test on Linux, macOS and Windows. It puts a fake OpenReflex 0.3.2 first on
  PATH, onboards through the plugin launcher, runs a full prompt/edit/test/Stop lifecycle, and verifies that the
  stale global executable is never invoked.


## 0.8.1 (2026-09-22)

- Add a user-only OpenReflex Claude Code plugin command for displaying the current dashboard; Claude may expose the canonical namespaced form `/openreflex:openreflex`.
- Keep the command user-only with `disable-model-invocation: true`; normal ambient learning still uses lifecycle hooks and does not add MCP tools or automatic skill invocation.
- The command delegates to the installed OpenReflex runtime and does not inspect or modify repository files.


## 0.8.0 (2026-09-21)

- Let one execution reinforce multiple project scopes instead of forcing it into a single family. A runner change can
  now contribute separately to Terraform, Helm chart/template and a shared project-area Reflex.
- Add stable project-area scopes derived from meaningful compound paths, so
  `helm/bitbucket-runner/...` and `docs/bitbucket-runner-plan.md` reinforce the same
  `Bitbucket runner work` memory without merging their underlying procedures.
- Make project-area Reflexes work-mode agnostic: BUILD implementation, THINK/planning, INVESTIGATE and documentation
  work can reinforce the same project area while technology/procedure Reflexes remain mode-specific.
- Carry project-area scope hints across explicit contextual follow-ups in the same agent session, allowing prompts
  such as "Where is the implementation plan committed?" to reuse the project area learned by the immediately
  preceding task without requiring the user to repeat the component name.
- Fix the TUI/state parser for the current `Reflex: <name> · learned/proven.` context format and display Reflex
  maturity in CURRENT REFLEX.
- Add regression coverage using the real GCP Bitbucket runner → implementation plan → follow-up lifecycle, including
  an assertion that no backend strategy name such as `test-first` or `inspect-first` leaks into learned Reflex context.


## 0.7.0 (2026-09-21)

- Make OpenReflex ambient by default: normal operation is lifecycle hooks only, with no model-invocable OpenReflex
  skill and no automatically loaded MCP server.
- Remove the packaged `SKILL.md` and plugin `.mcp.json`; Codex and Cursor plugin manifests no longer advertise
  skills or MCP servers. The agent never has to remember to invoke OpenReflex for capture, retrieval or learning.
- Change project installers for Claude Code, Codex, Cursor and OpenCode to install hooks only. Re-running the default
  installer also removes legacy OpenReflex MCP entries from pre-0.7 project configuration.
- Add `openreflex diagnostics enable|disable <agent>` for explicit, project-scoped MCP introspection/admin access.
  The standalone MCP server and Registry listing remain available for deliberate MCP users.
- Keep learned Project Reflex injection under 900 characters (about 225 tokens at the default estimator) and remove
  routine Stop-hook instructions to call `record_outcome`.
- Add first-class overhead accounting: estimated injected context tokens, zero-injection substantial tasks,
  optional diagnostic MCP calls/result tokens, observed model tokens and estimated context tax.
- Count diagnostic MCP response overhead locally without storing prompts, tool arguments or response content.
- Align Python, runtime, Claude/Codex/Cursor plugin and MCP Registry metadata on version 0.7.0.


## 0.6.0 (2026-09-21)

- Make Project Reflexes reusable across heterogeneous work rather than requiring the same task to recur. Domain
  families such as authentication, database, CI, deployment, API, cache and configuration accumulate evidence
  across bug fixes, features and refactors within the same project.
- Replace task-class-gated Reflex matching with a multi-signal project resolver combining semantic intent,
  project-family compatibility, file/module locality, task-class compatibility and accumulated execution evidence.
- Learn common module scopes (for example `src/auth`) in addition to exact common files, allowing a new task in
  the same subsystem to reuse project procedure even when it touches a file OpenReflex has never seen before.
- Keep unrelated mature Reflexes out of context with a minimum relationship gate; project evidence alone is never
  enough to inject a Reflex.
- Count tasks that reused a Project Reflex as memory reuse even when no individual historical episode was injected.
- Align the Python package, runtime, Claude/Codex/Cursor plugin manifests and MCP Registry package metadata on
  version 0.6.0.


## 0.5.3 (2026-09-21)

- Improve cold-start retrieval ranking: broaden the query stopword list beyond bug-fixing jargon, and stem
  `-ing` suffixes so phrasing like "wrapping" matches a symbol named `wrap_text`. Verified against a real
  repository: 2 of 3 pilot tasks now rank the correct file first, up from 1 of 3.
- Add path visibility: `get_candidate_paths` (MCP) and the TUI dashboard now show every strategy OpenReflex
  considered for a task, which one was recommended, and which one was actually followed - explicit
  (`choose_path`) or inferred from tool-call evidence.
- Trim repeated static boilerplate from the context injected into every prompt (a fixed "Evidence: ..."
  sentence, an over-long advisory line, and oversized symbol listings).

## 0.5.2 (2026-09-20)

- Fix a `UnicodeEncodeError` that crashed `openreflex tui`, `openreflex statusline`, and bare `openreflex` on a
  Windows console using a legacy (non-UTF-8) codepage. `entrypoint.main()` dispatches several commands before
  ever reaching the CLI's UTF-8 stdio setup; it now configures stdout/stderr encoding itself, first.

## 0.5.1 (2026-09-18)

Fixes found by a local QA pass of the released 0.5.0 package.

- A WAITING execution now resumes on the next prompt for that session even when the text is not byte-identical to
  the original, instead of being silently finalized as unknown.
- A trivial zero-tool response (for example a single character) is no longer recorded as a completed, reusable
  THINK-mode experience.
- `openreflex tokens disable` now actually stops the local receiver instead of only rewriting Claude Code's
  telemetry settings.
- The receiver health check now verifies it is actually the OpenReflex token receiver on 127.0.0.1:4319, rather than
  treating any process on that port as one.
- The Windows UI-state lock's stale-lock reclaim can now actually trigger before a default caller times out.
- `openreflex tokens --help` and an unknown `tokens` action now print usage instead of an unhandled error, and the
  `tui`/`memory`/`tokens`/`statusline` commands are mentioned in `openreflex --help`.

## 0.5.0 (2026-09-18)

General agent work memory beyond edit/test coding loops, with truthful token accounting.

- Add three work modes: **BUILD**, **INVESTIGATE**, and **THINK**. Coding keeps inspect/test/incremental paths;
  investigation gets source-first/cross-check/broad-then-deep; reasoning gets reason-first/compare-options/evidence-first.
- Read Claude Code Stop metadata so active background work and /loop schedules remain **WAITING** instead of being
  incorrectly finalized as complete.
- Treat substantive zero-tool reasoning and investigation as real executions. Recommendations stay separate from
  observed paths, so OpenReflex never claims a suggested path was executed when it was not observed.
- Replace user-facing numeric path-comparison jargon with a plain **Path check**: either a better option supported by
  comparable completed tasks, or **none proven**.
- Add opt-in Claude Code model-token accounting through a loopback-only OTLP/HTTP receiver. Store input, output,
  cache-read, cache-creation counts, model/source labels and estimated cost; prompt, response, thinking, tool
  arguments and raw API bodies remain disabled.
- Show real model-token totals in the status line, TUI and observational efficiency metrics when available. Legacy
  tool-output estimates are labelled separately and zero tool calls are never presented as zero model usage.
- Harden Windows UI-state locking by treating transient access-denied errors as bounded lock contention.

## 0.4.1 (2026-09-17)

Truthful Claude Code runtime presentation and completion semantics.

- Unknown outcomes now render as `UNVERIFIED`, failures as `FAILED`, and only known successful outcomes render as
  `COMPLETE`. Unknown outcomes never display Execution Regret, including legacy snapshots that stored `0.00`.
- A task that stops unverified and then continues to verification now receives a fresh final completion snapshot;
  the first unknown Stop can no longer mask the later verified result.
- The Claude status line tracks `PreToolUse` and shows the current safe operation (`READ`, `SEARCH`, `EDIT`, `TEST`,
  `LINT`, `BUILD`, `GIT`, `WEB`, `MCP`, `RUN`, etc.) plus completed-call count. Raw shell commands are never echoed.
- A new task resets stale activity/call state, and a live task transitions from `RECALL` to `WATCH` rather than
  incorrectly appearing `READY` while work is still in progress.
- Runtime/version diagnostics distinguish the installed OpenReflex package, Claude plugin manifest and MCP runtime.
  Matching versions show `ALIGNED`; mixed plugin/runtime versions show `VERSION MISMATCH`.
- Claude plugin hooks carry `${CLAUDE_PLUGIN_ROOT}` so reloads can report the plugin version actually loaded by
  Claude without persisting the plugin cache path.

## 0.4.0 (2026-09-17)

Managed project memory and cold-start intelligence, while keeping normal agent startup non-blocking.

- Add a non-blocking Project Primer and managed project-memory snapshot with provenance, freshness and stale-fact
  handling. Claude can start working immediately while project understanding is built/refreshed locally.
- Add ReflexIndex reinforcement so structural project priors can be strengthened by observed and verified execution
  evidence without treating repository inference as proof that a route worked.
- Add Project Map indexing for tracked files, lightweight symbols, dependency names, Git hotspots, co-change
  relationships and nested Helm/Node/Python manifests. Source bodies are not persisted.
- Add compact hybrid retrieval that combines project structure with execution/lesson evidence and keeps verified
  outcomes stronger than structural/Git priors.
- Add the OpenReflex Claude status line and standalone TUI with the lifecycle
  `REFLEXING -> READY -> RECALL -> WATCH -> VERIFY -> REMEMBER`.
- Add one-shot outcome closure plus Helm/Kubernetes verification recognition so changed tasks can be closed against
  test/lint/build evidence instead of silently remaining unknown.
- Add a model-free cold-start localisation benchmark covering nested manifests and target-file retrieval.
- Add `openreflex update` / `openreflex update --check`, managed reinstall/self-uninstall commands, and fail-closed
  handling for editable, VCS/source, local-path, ephemeral `uvx`, and unidentified Python environments.

## 0.3.2 (2026-09-15)

Fixes found by an end-to-end test of the published 0.3.1 package.

- A hook event that names no tool (a malformed payload) is ignored. It used to be recorded as a nameless tool call
  inside a new, untracked task.
- `openreflex why`, `openreflex trace`, `explain_decision`, `get_execution_trace` and `get_reflex_score` explain the
  most recent task that made a decision. Activity without a captured prompt, such as a resumed session, used to hide
  the latest explanation behind "No decision snapshot recorded yet."
- The live Codex test harness reports why Codex refused a run (for example a usage limit) instead of an unrelated
  stderr line.

## 0.3.1 (2026-09-14)

- **`project_insights` is now `get_project_insights`**, so every tool name is a verb followed by what it acts on.
- **New MCP tool `forget_experience`** deletes one past task from the project's memory (its task, execution, tool
  calls, outcome, experience and lessons). Like `approve_project`, it only acts with `confirm=true` after the user
  explicitly asks; `openreflex forget --yes` still deletes the whole project.
- MCP tool descriptions are restructured into labelled lines (what it returns, when to use it and when not to,
  side effects, errors), and every parameter states its format, constraints and default. Terms such as Execution
  Regret and Reflex Score are defined where they appear.

## 0.3.0 (2026-09-14)

Observable, configurable execution policy: every recommendation is recorded with its evidence and can be
explained, and the numbers behind routing and alerts live in a versioned policy file.

- **Decision snapshots and Reflex Score.** Each recommendation is stored with the chosen route, the next-best
  route, confidence, evidence, budget pressure and context overhead. The Reflex Score (0-100) describes how strong
  the recommendation is, separately from the estimated chance of success, and breaks down into component signals.
- **Explain decisions.** New `openreflex why` and `openreflex trace` commands, and new MCP tools
  `explain_decision`, `get_execution_trace` and `get_reflex_score`, read the same stored snapshots.
- **Recaps in Claude Code.** Short recaps appear when a task starts, when OpenReflex recommends a pivot or stop or
  detects trouble, and when the task completes, with the outcome, the path taken, observed cost and the regret
  comparison.
- **Versioned policy.** Routing, scoring, budget, detection and recap settings moved from code into a TOML policy.
  The packaged defaults can be overridden in `~/.openreflex/config.toml` and per project in `.openreflex.toml`.
- **Project identity.** Hook events resolve to the nearest repository (or `.openreflex.json` marker) from the
  event's working directory; `OPENREFLEX_PROJECT` still overrides it, and agent workspace variables are only a
  fallback. Hook traces record metadata only.
- **`openreflex uninstall <agent>`** removes OpenReflex's project hooks and MCP entries and keeps captured memory.
  `doctor` now reports how the project was resolved, plugin installs, and recent hook activity.
- **MCP tool descriptions.** Every tool now documents its parameters, return value, when to use it instead of its
  siblings, and whether it reads or writes, with MCP read-only and idempotency annotations.
- Recaps stay quiet for prompts that are not tasks, such as a greeting that only triggered a memory read.
- `docs/walkthrough.md` shows two real Claude Code sessions end to end, with the exact context the model received.

## 0.2.0 (2026-09-14)

Budget-aware execution: OpenReflex now chooses between paths on several objectives, gives each task a budget,
and recommends whether more work is worth it.

- **Pareto-efficient routing.** Candidate strategies are estimated on success, time, tool calls, context, risk,
  uncertainty, reversibility and expected regret. A strategy that another beats on every measure is marked
  dominated and never recommended or offered as a pivot.
- **Execution budget.** Each task gets a budget for tool calls, active time and context, with more headroom while
  estimates are uncertain. Optional limits come from `OPENREFLEX_BUDGET` (for example `calls=40,minutes=20`) or
  the new `max_tool_calls`, `max_minutes` and `max_context_tokens` arguments of `get_execution_context`; the
  recommended path is the best one that fits them.
- **Continue, pivot or stop.** When a detector finds trouble, OpenReflex updates the current path's success
  estimate from calls that made no progress or failed, weighs the value of the remaining work against the best
  untried alternative, and ends the alert with a recommendation. A stop recommendation asks the agent to
  summarize and hand back to the user.
- **New MCP tool `check_progress`** returns the same estimate on demand.
- **Regret and detours feed back into routing.** A strategy's recorded Execution Regret, and how often it ran
  into a failure loop, stalled progress or a budget overrun, now lower its ranking for similar tasks.
- `openreflex status` and `project_insights` report verdicts and how many tasks finished within their tool-call
  budget.
- An empty `OPENREFLEX_HOME` is treated as unset instead of the working directory.

## 0.1.3 (2026-09-14)

Codex CLI fixes found by running OpenReflex in live `codex exec` sessions (`scripts/live_codex.py`).

- Codex reports shell results without an exit status, so failed commands were recorded as successes. Failures are now read from the output of test, lint and build commands, and from shell errors such as an unknown command.
- Compound commands are categorized by the programs they run, so a file search whose arguments mention `pytest` is no longer counted as a test run.
- `openreflex install codex` forwards `OPENREFLEX_HOME` to the MCP server, which Codex starts with a filtered environment.
- Error signatures name the failing test instead of the test runner's closing tally, and ignore run durations, so repeated failures match and lessons read clearly.
- Releases also list the MCP server in the official MCP Registry (`server.json`), and `glama.json` names the maintainer for Glama.

## 0.1.2 (2026-09-14)

- The project website moved to [openreflex.cc](https://openreflex.cc); the package homepage and README links point there.

## 0.1.1 (2026-09-13)

- Rewrote the README around what OpenReflex does, how to install it for each agent, and how data is handled.
- Removed planning targets from the `openreflex benchmark` report and its JSON output.
- Added light and dark logo assets and a funding link.

## 0.1.0 (2026-09-13)

First public release.

- Lifecycle-hook integrations for Claude Code, OpenAI Codex CLI, Cursor and OpenCode, with `openreflex install <agent>` and a plugin for Claude Code and Codex.
- A local Experience Graph in SQLite that records tasks, tool calls, outcomes, experiences and lessons, without storing file contents, commands, tool output or transcripts.
- Execution Context injected before similar tasks: a suggested approach with alternatives, likely relevant files and lessons.
- Live alerts for failure loops, repeated identical calls, stalled progress and context growth.
- Outcome inference from checks that pass or fail after the last edit, Execution Regret, and lesson extraction.
- An MCP server with `get_execution_context`, `choose_path`, `record_outcome`, `search_experience`, `explain_node`, `project_insights` and `approve_project`.
- CLI commands: `install`, `approve`, `revoke`, `context`, `status`, `doctor`, `forget`, `benchmark`.
- Hooks always exit cleanly and never block the agent; storage is hardened for parallel tool calls.
