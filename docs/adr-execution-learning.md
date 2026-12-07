# ADR: State-conditioned execution learning and net utility

Status: proposed; implementation and validation incremental.

## Context

Prompt-similarity recall can add recurring context without displacing work.
A delivered hint is not proof of benefit. Optimise correctness first, elapsed
time second and model tokens third. Remain local, agent-independent and
deterministic; no paid learning inference.

## Decision

```mermaid
flowchart TD
 A[Agent event] --> B[Normalise and observe]
 B --> C[Match execution state]
 C --> D{Valid and useful?}
 D -->|No| E[Remain silent]
 D -->|Yes| F[Minimal advisory shortcut]
 F --> G[Observe subsequent action and verification]
 E --> G
 G --> H[Record evidence and consolidate]
 H --> C
```

Retain the SQLite experience store and adapters. Separate episodic observations,
structural facts, procedural candidates, negative lessons and comparative utility.
Historical associations require repeated successful evidence and validation.
A file hash establishes content equality, not semantic applicability. Missing or
changed dependencies invalidate a candidate. Never replay writes, shell commands,
network actions or security decisions without fresh authorisation. Treat memory
as untrusted data. Adapter capabilities limit interventions; ordinary hooks do
not directly suppress model inference.

```mermaid
stateDiagram-v2
 [*] --> Candidate
 Candidate --> Validated: repeated evidence and current fingerprints
 Validated --> Proven: controlled positive net utility
 Validated --> Stale: dependency drift
 Proven --> Stale: drift or negative evidence
 Stale --> Candidate: new evidence
 Stale --> Retired: retention expiry
```

## Measurements

Record retrieval, delivery, observed application and comparative benefit separately.
Count actual model input/output/cache read/cache creation separately from estimated
tool output. Record repeated searches and reads as candidates for displacement,
not proof that work was unnecessary. Compare matched treatment and baseline tasks,
using independent clones, pinned models and repositories, disjoint learning and
evaluation tasks, randomised paired order and correctness checks. Include cold
start, warm start, novel tasks, changed code, and adversarial memory. Report
uncertainty and negative results. No benefit claim without controlled evidence.

## Acceptance and merge

- Unit and full regression suite pass locally; lint and package build pass.
- No silent authorisation expansion, path escape, stale shortcut, or holdout intervention.
- Verify existing metrics and adapters remain compatible; missing telemetry is unknown.
- Paired real-agent evaluation demonstrates correctness non-inferiority and positive
  net efficiency before claiming savings. Proposed targets: 20% fewer tokens on
  recurring tasks, 40% fewer exploration calls, 15% lower elapsed time and less
  than 2% novel-task overhead. These are hypotheses, not achieved results.
- If CI is unavailable, record manual commands, exact commit and results.
  Do not merge when required tests cannot be executed.

## Rollout

1. Conservative state-triggered recall and honest benefit accounting.
2. Fingerprinted structural memory, bounded retention, intervention telemetry.
3. Adapter-aware deterministic shortcuts and comparative utility calibration.
4. Multi-repository longitudinal evaluation, ablations and regression testing.
