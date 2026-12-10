# Failure handling

Diagnose before editing. Similar-looking failures may have different root causes.

## Classification

Classify each failure as one of:

- `implementation`: the changed behavior is incorrect;
- `test`: a valid test exposes an implementation or fixture problem;
- `build_or_static`: compilation, formatting, generation, lint, or static analysis failed;
- `infrastructure`: the check environment or required service failed independently of the change;
- `flaky`: the same revision produces inconsistent outcomes without an implementation change;
- `dependency`: an external change or prerequisite is missing;
- `permission`: required access is absent;
- `review`: a reviewer identified an actionable defect or design issue;
- `unknown`: available evidence is insufficient.

Do not classify a failure as infrastructure or flaky from a truncated log, resemblance to an earlier incident, or a successful retry alone.

## Remediation loop

1. Retrieve complete logs, annotations, and available telemetry.
2. Identify the smallest root-cause key that groups genuinely equivalent failures.
3. Record the evidence and current attempt count.
4. Confirm the fix is within the authorization contract. Choose and record the technical approach autonomously; consult the parent or an independent reviewer when useful without entering `ESCALATED`.
5. Follow `remediation-model.md`: update the existing correctness model, map the finding to its invariant and relevant neighboring cases, then apply the smallest viable class-level fix. A sibling finding after independent clearance requires revisiting that invariant, not resetting its root key or only patching the latest example.
6. Run the directly affected check and one proportionate blast-radius check. Verify fixtures exercise the intended branch and record which matrix rows the evidence proves; use authoritative semantics rather than duplicating an unverified production assumption in the expected value.
7. Commit and push only when both pass and the contract permits it.
8. Complete `SKILL.md`'s mandatory post-push thread checkpoint: direct replies, explicit resolution where supported and authorized, re-fetch verification, and durable evidence for every finding fixed by that push. Do this before another fix or external wait, even if a new finding has arrived.
9. Once all findings in the current round are addressed, explicitly request the repository's documented rereview, then observe the new remote result before declaring remediation successful.

## Retry budget

Record every attempt and fix commit with the state helper. A retry without a code change still counts when it consumes a remote or integration run. Total fix commits and the approved RFC 3339 deadline remain hard limits.

`budgets.attempt_limit_mode` selects the per-root policy:

- `hard` (also the default when omitted): `attempts_per_root_cause` is a hard limit; an additional attempt requires human approval of a replacement contract.
- `advisory`: that number is a strategy-review threshold. Reaching it does NOT expire authorization or require human approval. A finite overall deadline is required. Before every further attempt on that root, the parent automatically reassesses the evidence, rejected approaches, invariant/matrix gaps, and a materially improved in-scope approach. Repeating the same ineffective patch is not a strategy review. Independent review remains proportionate to risk; no extra agent is required merely to satisfy this gate.

The advisory `attempt` command emits a JSON next action with the required check ID, `retry-strategy-<root-key>-<next-attempt-number>`. The parent uses the existing `check` command after inspecting the strategy artifact:

```sh
python3 scripts/state.py check --pr "$PR" --id "$CHECK_ID" --status passed --head "$HEAD" --summary "Reassessed the failure class and selected the evidence-backed next approach." --evidence "$STRATEGY_ARTIFACT"
```

The artifact records the root, next attempt number, head/candidate, contract digest, failed approaches, counterexamples, selected change and validation plan. The check must follow the previous attempt, occur no later than its consuming attempt, and match the next root/attempt ID, current attempt head, and active contract. Then retry `attempt` with the original root key. The helper snapshots the passed check into the attempt so later check updates cannot erase the decision's evidence. Loading state requires that snapshot whenever the attempt's own historical contract required one, even after a replacement contract changes the threshold or mode. A missing or stale check requests an **internal** review, not a human budget escalation; keep the active convergence state, refresh the lease, and complete that gate automatically. Caller-supplied evidence is not automated attestation that a strategy is sound.

Escalate when:

- another attempt would exceed a hard per-root limit, the fix-commit limit is exhausted, or the approved deadline has elapsed;
- the root cause remains `unknown` after reasonable evidence collection;
- the proposed fix changes user intent, approved scope/allowed paths, acceptance criteria, dependencies, public contracts, security/privacy/authorization policy, or required checks, or weakens a valid assertion;
- the failure requires an unapproved environment mutation;
- evidence from authoritative sources conflicts.

## Asynchronous waits and handoffs

A pending CI check, pending automated review, internal engineering gate, or bounded listener timeout is not by itself a failure, missing prerequisite, or reason to involve the user. Continue through bounded event waits and authoritative reconciliation while authorization and budgets remain valid. Use the parent-owned gate protocol in `SKILL.md`; never leave an informational progress update waiting for the user to trigger an internal review.

On a child runtime failure, the parent captures the exact failure and partial-work state, confirms writer/tool liveness, and follows the harness's permitted recovery rules automatically within the active contract. Preserve attempts and evidence; inspect in-flight mutations before retrying. Do not switch execution mechanisms, grant new permissions, extend a contract deadline, or loop through unlimited restarts. An actual stop condition still requires a truthful escalation.

## Tests and checks

Never make a pull request pass by:

- weakening or deleting a valid assertion;
- adding sleeps or retries without a demonstrated timing contract;
- marking a new failure flaky without evidence;
- disabling a hook, linter, check, or required test;
- special-casing test inputs in production code;
- changing CI configuration to hide an implementation failure.

Correct a genuinely incorrect fixture or test expectation autonomously only when source/specification evidence proves the approved behavior is unchanged; record that evidence and preserve or strengthen coverage. If the intended behavior is unclear, investigate within budget, then escalate rather than choosing a new product requirement. Changes to required checks or CI policy still require approval.

## Review findings

Address every actionable finding. A pushed fix is not a completed thread disposition: duplicate and outdated threads still need direct replies and verified resolution where supported and authorized. New findings remain separate and open until addressed; they do not delay closing already-fixed threads. Follow the post-push checkpoint in `SKILL.md`, including reconciliation after an interrupted reply or resolution.

For a suspected false positive:

1. verify the relevant behavior from source and tests;
2. record the evidence;
3. when evidence demonstrates a false positive, explain it and respond if the contract permits review replies; ordinary technical disagreement does not require human approval;
4. escalate only when disposition requires judgment outside the approved contract or evidence remains inconclusive after bounded investigation.

Never silently ignore, dismiss, or resolve an unfixed actionable finding.
