# OpenReflex

<!-- mcp-name: io.github.vishnu-77/openreflex -->

**Stop making your agent think twice about the same work.**

OpenReflex gives coding agents local memory of how work gets done. It records what the agent tried and what actually passed, then brings relevant evidence into the next related task.

Without that memory, a new session can repeat the same investigation, retry the same failing command, or rebuild a plan that already worked. Those extra tool calls and model turns can use more tokens, take longer, and cost more on usage-based plans.

[Quick start](#quick-start) · [Recorded walkthrough](docs/walkthrough.md) · [Evaluation](#what-weve-measured) · [Docs](https://openreflex.cc/docs)

[![PyPI](https://img.shields.io/pypi/v/openreflex)](https://pypi.org/project/openreflex/) [![PyPI downloads](https://api.pepy.tech/personalized-badge/openreflex?period=total&units=none&left_text=PyPI%20downloads)](https://pepy.tech/projects/openreflex) [![CI](https://img.shields.io/github/actions/workflow/status/vishnu-77/openreflex/ci.yml?branch=main)](https://github.com/vishnu-77/openreflex/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

## What your agent can reuse

| When your agent is… | What OpenReflex can bring back |
| --- | --- |
| Fixing a related bug | The file involved in a previous fix and the check that passed. |
| Investigating a recurring failure | An earlier error match and the step that resolved it. |
| Planning a familiar kind of change | A project-specific procedure from comparable work. |
| Carrying on after its context was compacted (Claude Code) | The files this session worked with most, and the last check with its result. |

**For example:** Last time a build failed with a particular error, changing a fixture and running a focused test resolved it. When the same error shows up again, OpenReflex can point to that earlier resolution. The agent still checks whether it applies and runs the test on the current change.

OpenReflex also watches for repeated failures and stalled progress during a task. It can suggest a different approach instead of letting the same attempt run again. Guidance depends on the host: Claude Code can block an identical call after two failures if there has been no edit or passing check in between. Other integrations flag the retry.

## Quick start

Requires Python 3.11 or newer. Set up OpenReflex in the project where you want it to learn.

| Agent | Setup | Integration evidence |
| --- | --- | --- |
| [Claude Code](https://openreflex.cc/claude-code) | Install the plugin using the commands below. | Live-session tests |
| [Codex](https://openreflex.cc/codex) | `openreflex install codex`, then trust the entries in Codex under `/hooks`. | Live-session tests |
| [Cursor](https://openreflex.cc/cursor) | `openreflex install cursor` | Hook protocol and fuzz tests |
| [OpenCode](https://openreflex.cc/opencode) | `openreflex install opencode` | Hook protocol and fuzz tests |

<details>
<summary>Install in Claude Code</summary>

Run these commands in Claude Code from your project:

```text
/plugin marketplace add vishnu-77/openreflex
/plugin install openreflex@openreflex
/reload-plugins
/openreflex
/openreflex approve
```

`/openreflex` shows the current state. `approve` enables memory for this project. If Claude Code shows the longer command name, use `/openreflex:openreflex` instead.

</details>

<details>
<summary>Install the standalone CLI and project hooks</summary>

```sh
pipx install openreflex             # or: uv tool install openreflex
cd /path/to/your-project
openreflex install codex           # or: cursor, opencode, claude-code
openreflex doctor
```

The standalone `install` command enables memory for the current project. Codex hooks run only after you trust them in `/hooks`.

</details>

## Try it on two related tasks

[![Recorded OpenReflex session showing an agent fixing a bug and running a verification check](docs/screenshots/claude-code-session.gif)](docs/walkthrough.md)

1. Finish a real task and verify it. For a code change, run the focused test or build check rather than stopping after the edit.
2. Start a fresh session in the same project and give the agent a related task. Look for a specific file, check, or previous resolution instead of a generic project summary.
3. Inspect what OpenReflex captured and what it can recall. If the project has no relevant lesson yet, there may be nothing useful to surface.

```sh
openreflex status
openreflex context "investigate the recurring login redirect failure"
openreflex why
```

With the Claude Code plugin, use `/openreflex status` and `/openreflex why` to inspect the project. `context` is a CLI preview, not proof the model saw or used the hint. Use the [recorded walkthrough](docs/walkthrough.md) to see an actual integration in use.

## How it works

1. **Record evidence.** Agent hooks capture tool activity and outcomes, such as a passing test after an edit or an error that a later step resolved.
2. **Recall a relevant lesson.** When a task matches prior work, OpenReflex can supply a small amount of context instead of replaying the old session. A *Reflex* is a reusable project procedure learned from repeated work.
3. **Watch for wasted work.** During execution, OpenReflex can flag a failure loop or stalled progress and suggest whether to continue, change approach, or check in with the user.

Supported agents working in the same local project can share its memory. Day-to-day capture and recall run through the integrations; the model doesn't have to remember to call a tool. [MCP diagnostics](https://openreflex.cc/docs#mcp) are separate from this default path.

## What we’ve measured

The goal is to maintain task correctness while reducing elapsed time, then token use. A memory hint adds input context, and the hooks take time to run. For OpenReflex to improve efficiency, it needs to avoid more work than it adds.

- **Integration behaviour:** Claude Code and Codex have live-session integration tests. Cursor and OpenCode have hook protocol and fuzz tests. These tests establish integration behaviour, not savings.
- **Speed and tokens:** A [small live comparison on v0.11.0](https://github.com/vishnu-77/openreflex/actions/runs/45177542087) did not show a speedup with primed memory: nine valid pairs, six graded successes in each arm, and mean elapsed time of 12.69 seconds for baseline versus 19.93 seconds for primed. This is not a general estimate of product overhead or a claim of token savings.
- **Current limitations:** Fresh projects need relevant experience to recall. Long histories can make older lessons harder to retrieve. Prior evidence can go stale, so rerun important checks on the current task.

See the [evaluation protocol](docs/evaluation.md) for how results are measured. The simulated benchmark (`openreflex benchmark`) is separate from live-agent comparisons.

## Privacy and controls

OpenReflex stores project memory in a local SQLite database. There is no OpenReflex account or hosted service. Memory is off until you enable it for a project. A session started outside any repository, such as in your home folder, is recorded in the enabled repository whose files it works on.

It retains redacted task descriptions, project-relative paths (including existing files named in a shell command, but never the command), tool metadata, outcomes, and short masked error signatures. It does not retain full file contents or full transcripts. It reads project files such as the README, package manifests and CI configuration to learn how the project is checked, and the local Claude Code transcript to extract token counts. An optional local telemetry receiver can estimate Claude Code cost. Relevant hints enter your agent’s context, so your agent provider’s normal data handling still applies.

- `openreflex revoke` stops capture for this project.
- `openreflex forget --yes` deletes this project’s OpenReflex data.
- `OPENREFLEX_DISABLE=1` disables OpenReflex for processes started with that variable.

## Contributing

OpenReflex is listed in the [MCP Registry](https://registry.modelcontextprotocol.io/) as `io.github.vishnu-77/openreflex`.

Found an unhelpful hint, a missed recall, or an integration issue? [Open an issue](https://github.com/vishnu-77/openreflex/issues) with your agent, OpenReflex version, expected behaviour, and a minimal example with secrets removed.

```sh
python -m pip install -e '.[dev]'
pytest
ruff check src tests scripts
```

[Release notes](CHANGELOG.md) · [PyPI](https://pypi.org/project/openreflex/) · [MIT License](LICENSE)
