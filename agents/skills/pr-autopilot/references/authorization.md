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
  summary: Fix the documented behavior without changing public contracts.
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
  total_fix_commits: 6
  wall_clock_deadline: null
integration:
  required: false
  recipe: null
always_escalate:
  - scope or design changes
  - security, privacy, or authorization decisions
  - production or destructive mutations
  - changes to test expectations or required checks
  - new dependencies or public contracts
```

The state helper accepts the equivalent JSON object and rejects missing, unknown, empty, or incorrectly typed fields. Every acceptance criterion needs a unique ID, outcome, and evidence definition.

## Ownership check

Before presenting the contract, verify through GitHub that the authenticated user is the pull request author and controls its head branch. Both conditions are required. If either cannot be established, do not run Autopilot. Use the normal read-only review workflow instead.

## Approval rules

- Approval must be explicit and refer to the presented contract.
- Record the approved contract and its approval time in the run state.
- A changed pull request number, repository, head branch, ownership, or material scope requires a new contract.
- Requesting new authorization expires and archives the previous contract and criterion evidence before a new approval can be recorded.
- A new head commit produced by the approved convergence loop does not require reapproval by itself.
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
