# Authorization contract

PR Autopilot operates only on a GitHub pull request and head branch owned by the user, after explicit approval of a contract for that exact pull request. The contract is an authorization boundary, not a general instruction to make the pull request pass by any means.

## Required contract

Present a concise contract containing:

```yaml
pull_request: https://github.com/owner/repository/pull/123
expected_head_branch: owner/topic
ownership:
  pull_request_author_is_authenticated_user: true
  head_branch_controlled_by_authenticated_user: true
scope:
  summary: Fix the documented behavior with autonomous technical decisions, preserving public contracts.
  allowed_paths:
    - path/or/glob
acceptance_criteria:
  - id: AC-1
    outcome: The changed behavior is covered by a focused test.
    evidence: Repository test target or command.
permissions:
  edit_in_scope: true
  create_commits: true
  normal_push: true
  reply_to_reviews: true
  resolve_addressed_threads: true
  request_rereview: true
  post_pass_notification: false
  run_integration_tests: false
  mutate_test_environment: false
  force_push: false
  merge: false
  enqueue: false
  auto_merge: false
budgets:
  attempts_per_root_cause: 3
  attempt_limit_mode: advisory
  total_fix_commits: 6
  wall_clock_deadline: "USER_APPROVED_RFC3339_DEADLINE"
integration:
  required: false
  recipe: null
always_escalate:
  - changes to user intent, approved scope/allowed paths, or acceptance criteria
  - changes to security, privacy, or authorization policy
  - unapproved production, deployment, or destructive mutations
  - weakening valid test assertions or changing required checks or policy
  - new dependencies or public contracts
```

Replace the illustrative deadline with the user's approved future RFC 3339 timestamp before presenting the contract. The state helper accepts the equivalent JSON object and rejects missing, unknown, empty, or incorrectly typed fields. Every acceptance criterion needs a unique ID, outcome, and evidence definition.

## Retry policy and overall limits

For new contracts, recommend `budgets.attempt_limit_mode: advisory` with a finite `wall_clock_deadline`. `attempts_per_root_cause` is then an internal strategy-review threshold, not a reason to ask the user to raise a cap. Each further attempt requires a fresh, root/attempt/head/contract-bound strategy review handled by the parent under `failure-handling.md`. Keep recording all attempts; no root renaming or history reset.

`attempt_limit_mode: hard` retains a hard per-root limit. Omitting the field also means `hard`, preserving existing contracts and their digests without inserting a default. Hard mode still allows a null deadline for backward compatibility; advisory mode requires a finite RFC 3339 deadline to bound non-commit work. Total fix commits and any approved deadline remain hard limits in both modes. No strategy review can extend them or grant missing permissions.

Changing an existing contract from hard to advisory requires explicit approval of a replacement contract. Installing this feature does not silently relax an active run.

## Technical decisions included in approval

The default contract delegates ordinary technical decisions within its existing boundaries to the worker and parent: implementation choices, internal design changes, necessary refactoring, regression tests, and evidence-backed review responses. No separate permission field or state-schema change is needed; these are exercises of `edit_in_scope`, not additional powers. Choose allowed paths broad enough to cover the affected component and its tests without authorizing unrelated code.

Approval also delegates orchestration of those decisions: internal review dispatch and acceptance, engineering handoffs, routine authorized commits/pushes, review-thread handling, rereview requests, and bounded CI/review waits must not depend on another user prompt. The parent owns internal gates and replies to the worker automatically. A missing permission remains a boundary; this delegation does not turn a false permission into a true one.

Do not put blanket "design changes", "technical decisions", or "test expectations" in a new contract's escalation list. Distinguish internal engineering work from changes to user intent, public contracts, authorization policy, or required checks. An incorrect fixture or expectation may be corrected when source/specification evidence proves the intended behavior is unchanged; never weaken a valid assertion to obtain PASS.

Existing narrower contracts remain binding until the user explicitly approves a replacement. A skill update does not retroactively grant permissions or revive expired authorization. Initial approval is still required for each exact pull request; technical autonomy is not blanket approval for other pull requests.

## Ownership check

Before presenting the contract, verify through GitHub that the authenticated user is the pull request author and controls its head branch. Both conditions are required. If either cannot be established, do not run Autopilot. Use the normal read-only review workflow instead.

## Approval rules

- Approval must be explicit and refer to the presented contract.
- Record the approved contract and its approval time in the run state.
- A changed pull request number, repository, head branch, ownership, or material scope requires a new contract.
- Requesting new authorization expires and archives the previous contract and criterion evidence before a new approval can be recorded.
- A new head commit or in-scope technical design choice produced by the approved convergence loop does not require reapproval by itself.
- Repository and user instructions can require narrower permissions or fresh approval at any time.
- Silence, prior routine approvals, or approval of an implementation plan are not Autopilot approval.
- Blocking, escalation, cancellation, and technical PASS expire general mutation authorization. Resuming repository work afterward requires a new contract approval.
- When `post_pass_notification` is true, the expired final contract retains only a one-shot terminal notification capability bound to its final-verdict digest. The state helper's atomic claim is required; it authorizes no repository or environment mutation.

## Unconditional prohibitions

PR Autopilot never:

- merges, enqueues, or enables auto-merge;
- operates unless the authenticated user both authored the pull request and controls its head branch;
- stores credentials, authenticated URLs, tokens, or raw sensitive data in state.

A contract that attempts to enable one of these actions is invalid. The only post-PASS exception is the digest-bound, at-most-once notification claim described above.

## Default prohibitions

Unless the contract explicitly says otherwise, never:

- force-push, rewrite history, rebase, or restack;
- deploy or mutate shared test or production environments;
- delete branches, worktrees, artifacts, or test data;
- modify files outside the allowed scope;
- change dependencies, public interfaces, security policy, or CI policy;
- publish comments unrelated to addressing the pull request;
- post a technical-PASS notification unless `post_pass_notification` is true and a local destination is configured.

## Expiration

Treat the contract as expired when:

- the run becomes blocked or escalates for a decision;
- technical PASS is reached;
- the user cancels Autopilot;
- the pull request closes or merges;
- its repository, ownership, or head branch changes;
- the approved scope or acceptance criteria change materially;
- an applicable instruction requires renewed approval.
