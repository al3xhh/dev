# State machine

Persist one explicit state for each run. Do not infer completion from the absence of work.

## States

- `PREFLIGHT`: Read-only discovery and reconciliation.
- `AWAITING_AUTHORIZATION`: A contract was presented but not approved.
- `LOCAL_VERIFY`: Formatting, focused tests, build checks, and blast-radius checks.
- `REVIEW_CONVERGENCE`: Automated or human review findings are being addressed.
- `CI_CONVERGENCE`: Remote checks are pending, failing, or being remediated.
- `INTEGRATION_VERIFY`: An approved integration recipe is running or being evaluated.
- `FINAL_VERIFY`: The current remote head is being reconciled against every PASS condition.
- `TECHNICAL_PASS`: Every technical PASS condition is satisfied for the recorded head. Authorization is expired.
- `BLOCKED`: Progress depends on an external prerequisite and no user judgment is currently required. Authorization is expired.
- `ESCALATED`: A human decision is required. Authorization is expired.
- `CANCELLED`: The user cancelled the run. Authorization is expired.

## Valid transitions

```text
PREFLIGHT -> AWAITING_AUTHORIZATION | BLOCKED | ESCALATED | CANCELLED
AWAITING_AUTHORIZATION -> LOCAL_VERIFY | CANCELLED
LOCAL_VERIFY -> REVIEW_CONVERGENCE | CI_CONVERGENCE | BLOCKED | ESCALATED | CANCELLED
REVIEW_CONVERGENCE -> LOCAL_VERIFY | CI_CONVERGENCE | BLOCKED | ESCALATED | CANCELLED
CI_CONVERGENCE -> LOCAL_VERIFY | REVIEW_CONVERGENCE | INTEGRATION_VERIFY | FINAL_VERIFY | BLOCKED | ESCALATED | CANCELLED
INTEGRATION_VERIFY -> LOCAL_VERIFY | CI_CONVERGENCE | FINAL_VERIFY | BLOCKED | ESCALATED | CANCELLED
FINAL_VERIFY -> LOCAL_VERIFY | REVIEW_CONVERGENCE | CI_CONVERGENCE | INTEGRATION_VERIFY | TECHNICAL_PASS | BLOCKED | ESCALATED | CANCELLED
BLOCKED -> PREFLIGHT | CANCELLED
ESCALATED -> PREFLIGHT | CANCELLED
TECHNICAL_PASS -> PREFLIGHT
CANCELLED -> PREFLIGHT
```

The helper records `TECHNICAL_PASS` only through its dedicated `pass` command with a complete verdict. Returning to `PREFLIGHT` starts read-only reconciliation; neither an expired authorization nor old criterion evidence can be reused. Every path from `PREFLIGHT` into work goes through a newly approved authorization request.

## Transition rules

Ordinary technical decisions and parent/independent-review consultations remain in `LOCAL_VERIFY`, `REVIEW_CONVERGENCE`, or `CI_CONVERGENCE`. Record the chosen approach and evidence with `scripts/state.py check`; do not use `block`, enter `ESCALATED`, expire authorization, or request reapproval solely for an in-scope design choice. `ESCALATED` is reserved for the human-controlled boundaries in `SKILL.md`, including a narrower active contract.

Normal CI/review waits and internal engineering gates keep their active convergence state and authorization. The worker uses a blocking supervisor request for an internal gate, and the parent dispatches review, evaluates the result, and releases the matching request automatically as described in `SKILL.md`. Neither a status message nor a user reply is required to advance those gates. Record pending work and candidate-bound evidence; do not misuse `BLOCKED` for ordinary asynchronous waiting.

Before each mutation:

1. Fetch authoritative pull request and Git state.
2. Confirm that repository, pull request, ownership, head branch, and scope still match the contract.
3. Confirm the authorization remains active and the action is allowed by the contract and applicable instructions.
4. Record the intended next action.

After each mutation or verdict:

1. Record the resulting head when it changes.
2. Record evidence references and bounded summaries.
3. Record attempts against their root-cause key.
4. Set the next state and action explicitly.

After a fix push, complete `SKILL.md`'s post-push thread checkpoint in `REVIEW_CONVERGENCE`, following the valid transitions above (through `LOCAL_VERIFY` when needed). Record the checkpoint with the existing `check` command, bound to the pushed head. A newly discovered finding does not excuse leaving already-fixed threads unanswered. Do not begin another fix or enter a CI/review wait until those direct replies and supported, authorized resolutions have been re-fetched and verified. Resume an interrupted checkpoint by reading remote replies and thread status before retrying actions. No new state or helper-schema field is needed.

Use `scripts/state.py block` to enter `BLOCKED` or `ESCALATED`; it requires and persists a reason, evidence, safe options, and a recommendation. Entering `BLOCKED`, `ESCALATED`, `CANCELLED`, or `TECHNICAL_PASS` expires the authorization. Entering `AWAITING_AUTHORIZATION` archives any prior authorization and criterion evidence. Criterion verdicts are bound to the approved contract digest and cannot satisfy another contract, even when IDs and head revisions match.

The helper enforces the contract's hard fix-commit limit and strict RFC 3339 wall-clock deadline. Per-root attempts use the approved `budgets.attempt_limit_mode`: omitted or `hard` preserves the hard cap; `advisory` requires a finite deadline and fresh internal strategy review before every attempt beyond the threshold. Those internal gates stay in the active convergence state; they do not expire approval or reset attempts. The passed `retry-strategy-<root-key>-<next-attempt-number>` check must fall after the previous attempt and no later than the consuming attempt, and match the attempted head and contract. Its snapshot is required on load according to that attempt's historical contract, not a later replacement's policy; cumulative ordinals cannot be reset to evade the threshold. See `failure-handling.md` for the automatic parent protocol. Its background-worker claim records one worker ID, worktree, attached run ID, and bounded renewable lease; a second invocation must resume that worker rather than launch another writer. The helper never replaces an expired claim automatically. Recover one only after checking that the attached run is no longer live; an unattached claim requires fleet inspection and escalation when liveness remains ambiguous, followed by an explicit release before reclaiming. Attempts require evidence, and each fix commit must be recorded with the `commit` command. It refuses to overwrite an existing run record or replace an approval for the same request. Expired authorization remains in history for auditability but cannot authorize another transition into work.

## Resume rules

On resume, treat local state as potentially stale:

1. Fetch the pull request and remote branch, verify ownership and head-branch control, and capture the authoritative remote head.
2. If a worker claim has a run ID, inspect that retained subagent. If launch may have happened without an attached run ID, inspect the subagent fleet. Do not infer liveness from the lease timestamp alone.
3. Run `scripts/state.py resume-plan --pr <url> --observed-head <sha> --worker-status <unknown|running|finished|failed|not_found>`. It is read-only and returns one owner/action: reuse a live worker, inspect ambiguous liveness, reconcile a changed head or finished worker, launch when no worker owns the run, report an existing PASS, or request human authorization only when the prior run stopped or authorization is absent/expired.
4. Follow that action before mutating state. For finished workers, inspect partial diffs, pushes, thread actions, and in-flight tools before explicitly releasing the claim. For changed heads, reconcile remote mutations and invalidate stale candidate-bound evidence before continuing.
5. Enumerate current checks and review threads, preserve prior attempts/evidence as history, and verify which evidence still applies to the current head.

Never repeat a mutation solely because the state record says it was planned. Verify whether it already happened. Compaction, a parent restart, a listener timeout, or a finished child does not by itself require another user prompt when the contract remains active.
