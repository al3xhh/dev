# PR Autopilot

A personal [Pi](https://github.com/badlogic/pi-mono) skill, using the [Agent Skills](https://agentskills.io/) directory format, that drives one user-owned GitHub pull request through local verification, review, CI, and optional integration testing to a technical PASS under an explicitly approved authorization contract.

It never merges the pull request.

## Install

Link the skill into the portable user skill directory:

```sh
mkdir -p ~/.agents/skills
ln -s ~/Documents/dev/agents/skills/pr-autopilot ~/.agents/skills/pr-autopilot
```

Install the required background-worker extension, then reload Pi:

```sh
pi install npm:pi-subagents
```

Version 0.90.0 or newer is required. Verify that Pi exposes `subagent` (or its `subagents_enable` loader), `contact_supervisor`, and `subagent_supervisor`; see [pi-subagents](https://github.com/nicobailon/pi-subagents). This skill uses Pi's `disable-model-invocation` field to require explicit invocation. Other harnesses are unsupported unless they provide equivalent asynchronous launch, retained-run resume, and supervisor-contact primitives.

## Use

Explicit invocation is required because the skill can authorize repository mutations:

```text
/skill:pr-autopilot https://github.com/owner/repository/pull/123
```

The skill first performs read-only discovery and presents an authorization contract. After explicit approval, it atomically reserves one worker/worktree lease, launches the convergence loop through `subagent(..., async: true)`, and returns the run ID so the main session remains available. It autonomously owns implementation choices, internal design decisions, regression coverage, and evidence-backed review responses within that contract, using parent consultation or independent review without new human approval. Initial PR-specific approval and narrower existing contracts remain binding. Merge stays forbidden; production changes, force-pushes, scope/intent changes, security-policy changes, and weakened checks remain human-controlled by default.

After that initial approval, internal review gates and routine convergence are unattended: the parent dispatches independent reviews, evaluates the candidate-bound verdict, and releases the worker automatically. The user does not need to ask for status, approve each technical gate, or reauthorize actions already permitted by the contract. Only actual authorization boundaries, exhausted budgets, or unresolved blockers require intervention; required human merge approval remains separate from technical PASS. This relies on the harness's native wake-up and supervisor-reply support, not a background listener invented by the skill.

New contracts should use advisory retry thresholds with a finite overall deadline: repeated failures trigger an automatic evidence-backed strategy review, not another user prompt to raise a retry cap. Each further attempt needs a fresh root/attempt/head/contract-bound check, retained with its history. Overall time/commit budgets remain hard. Existing contracts remain hard-capped unless the user explicitly approves a replacement. See [retry policy](references/authorization.md#retry-policy-and-overall-limits).

Before implementation or remediation, maintain a proportionate [correctness model and regression matrix](references/remediation-model.md): supported semantics, identity/collision rules, work bounds, compatibility, and neighboring cases. Required independent reviews challenge these invariants and surrounding code, not only the latest diff. Record candidate-bound coverage with the existing state helper; this is an evidence protocol, not an automated proof of completeness or permission to expand scope or budgets.

Every fix push has a mandatory thread checkpoint before another fix or CI/review wait: reply directly to each finding fixed by that revision, explicitly resolve it where supported and authorized, re-fetch to verify, and record head-bound evidence. Duplicate and outdated threads are included. New unfixed findings stay open but cannot postpone completing already-fixed threads. A fully addressed review round triggers an explicit repository-documented rereview request.

Convergence workers explicitly receive a two-hour runtime on launch and resume, with a best-effort checkpoint request five minutes before timeout. This avoids the harness's 30-minute fallback while preserving any earlier contract deadline, bounded waits, lease heartbeats, and retry/commit budgets; it does not authorize indefinite restarts.

## State

Run state is stored outside source repositories:

```text
${XDG_STATE_HOME:-~/.local/state}/pr-autopilot/
```

The included state helper uses atomic writes and file locking. Its read-only `resume-plan` command combines the current remote head, retained-worker status, authorization, and durable checkpoint into one deterministic recovery action so ordinary restarts do not become user approval gates:

```sh
python3 scripts/state.py init \
  --pr https://github.com/owner/repository/pull/123 \
  --head HEAD_COMMIT

python3 scripts/state.py show \
  --pr https://github.com/owner/repository/pull/123

python3 scripts/state.py resume-plan \
  --pr https://github.com/owner/repository/pull/123 \
  --observed-head HEAD_COMMIT \
  --worker-status unknown
```

Run `python3 scripts/state.py --help` for all commands. The helper records caller-supplied evidence and enforces local guards; it is not a scheduler or an automatic attestor of engineering judgment. Internal strategy reviews and supervisor-timeout recovery are owned by the parent/worker protocol, not a new background service.

State files may contain repository and pull-request metadata. They must not contain credentials, tokens, raw private logs, or sensitive payloads.

## Communication

PR Autopilot communicates with the user only in the invoking chat. It does not post progress, approval requests, blockers, or technical-PASS notifications to Slack, `#ahuertas-pi`, or another external messaging destination. The legacy notification state fields remain readable for backward compatibility, but new contracts cannot enable them and notification claims are rejected.

## Test

```sh
python3 -m unittest scripts/test_state.py
```

The skill and helper use no third-party Python dependencies.
