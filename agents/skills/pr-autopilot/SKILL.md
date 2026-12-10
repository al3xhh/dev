---
name: pr-autopilot
description: "Runs a user-owned GitHub pull request toward technical PASS in a background worker under one explicitly approved authorization contract. Use only when the user explicitly invokes PR Autopilot for a specific pull request."
disable-model-invocation: true
compatibility: "Requires Python 3.10+, POSIX, and Pi with pi-subagents 0.90.0+ exposing subagent, contact_supervisor, and subagent_supervisor."
---

# PR Autopilot

Drive one existing GitHub pull request to a technical PASS with minimal routine user involvement. Never merge the pull request.

## Start or resume

Require a canonical HTTPS GitHub pull request URL or an unambiguous GitHub repository and pull request number. Treat every invocation as scoped to that exact pull request. Autopilot applies only when the authenticated GitHub user both authored the pull request and controls its head branch; otherwise use the normal read-only review workflow.

1. Read the applicable user and repository instructions. They override this skill.
2. Read `references/authorization.md`, `references/state-machine.md`, `references/pass-verdict.md`, and `references/failure-handling.md`.
3. Locate this skill directory from the path supplied when the skill was loaded. Run `scripts/state.py` relative to it.
4. Inspect the pull request, ownership, branch, checks, review state, repository instructions, and existing run state read-only.
5. If ownership cannot be established, stop. If no active approved contract is recorded for the current head and scope, present the contract defined in `references/authorization.md` and wait for explicit approval. Approval of a plan or of another pull request does not count.
6. Initialize or resume the run record. Reconcile it against authoritative Git and GitHub state before taking a mutation; the record is a checkpoint, not proof. After fetching the current remote head and checking any retained subagent, run `scripts/state.py resume-plan --pr <url> --observed-head <sha> --worker-status <status>` and follow its owner/action. This read-only decision must happen before launching, reclaiming, or asking for approval. Compaction or session resumption alone does not invalidate an active approved contract or require repeating permission for its authorized actions. Honor any later instruction that narrows or withdraws that approval.

## Communication

Use only the invoking chat for user-facing questions, progress, blockers, and completion. Never post PR Autopilot updates or technical-PASS notifications to Slack, `#ahuertas-pi`, or another external messaging destination. External notification fields and commands remain only for historical state compatibility and must not be enabled or invoked.

## Run in the background

Keep contract presentation and approval in the main session. Once an active contract is recorded:

1. Generate a unique worker ID, select the isolated worktree, and atomically reserve it with `scripts/state.py worker-claim` before launch. If a nonexpired claim exists, use its attached run ID instead of launching another writer.
2. Launch exactly one Pi subagent asynchronously in that pre-created worktree with `subagent({agent: "worker", task: "...", async: true, cwd: "...", worktree: false, options: {timeoutMs: 7200000, checkpointBeforeDeadlineMs: 300000}})`. Give it the worker ID, exact pull request, repository, branch, state path, approved contract, applicable instructions, validation requirements, heartbeat command, and stop conditions.
3. Immediately persist the returned run ID with `scripts/state.py worker-attach`, then return control with that run ID and state path. Do not poll or sleep; native completion can wake the session.
4. The worker renews its bounded lease with `worker-heartbeat` before mutations and bounded waits. It may use `contact_supervisor` for engineering help or independent review without requesting human approval or expiring authorization. Only a stop condition below requires a human decision. Release the lease with `worker-release` before finishing.
5. Resume a retained worker with `subagent({action: "resume", id: "...", message: "...", options: {timeoutMs: 7200000, checkpointBeforeDeadlineMs: 300000}})`. Before recovering an expired or apparently stale claim, use `subagent({action: "status", id: "..."})` when a run ID exists and verify no worker is live. If launch may have occurred but no run ID was attached, inspect the subagent fleet with `subagent({action: "list"})`; if liveness remains ambiguous, escalate instead of reclaiming. Feed the authoritative result to `resume-plan`; only after it directs recovery and no writer is live may the parent inspect partial work, run `worker-release`, and create a new claim. Never create a second writer merely because a lease looks old.

Set both runtime options explicitly on every convergence-worker launch and resume: allow two hours for CI/review convergence and request a checkpoint five minutes before timeout rather than inheriting the harness's 30-minute fallback. At the checkpoint, start no new work; finish the current tool call and report changed files, validation results, PR/head state, and remaining work. This is a best-effort checkpoint, not a guarantee against interruption. The worker must honor any earlier contract deadline; neither a longer runtime nor a resume extends authorization, renews retry/commit budgets, or replaces bounded event waits and lease heartbeats. Follow the harness's failure-recovery rules after a timeout; do not silently restart indefinitely.

If `subagent`, `contact_supervisor`, or `subagent_supervisor` is unavailable, disclose that limitation and ask before running synchronously.

## Unattended orchestration

After initial PR-specific contract approval, the worker and parent are responsible for the entire authorized path to technical PASS. Do not make the user ask for status, notice a waiting child, choose an implementation, approve an internal review gate, or repeat permission for an authorized commit, push, review reply, thread resolution, or rereview request. Progress reports are informational, not approval gates.

When an independent review or parent engineering decision is needed:

1. The worker checkpoints the candidate diff, exact revision, validation evidence, and requested gate; renews its lease to cover the bounded consultation plus a margin; and uses `contact_supervisor` with `reason: "need_decision"` to wait for the parent. Clearly label it an internal engineering gate, not a human-approval request. A `progress_update` is informational and must not be followed by a sleep/poll loop awaiting a decision.
2. The parent handles the request automatically, launching a read-only reviewer when required and preserving one writer/build owner. It records the candidate identity so a review cannot clear a different or subsequently modified diff. Include the correctness model, regression matrix, and adversarial brief from `references/remediation-model.md`; require review of the affected invariants and surrounding implementation, not just the newest patch.
3. On the reviewer's native completion notice, the parent evaluates the verdict, records the evidence, and replies to the worker through `subagent_supervisor` using the matching request ID. Accepted findings return to the worker for fixes and proportionate revalidation/review; a clear gate releases the worker to continue under its existing contract. Never forward an ordinary technical gate to the user.
4. The worker verifies that approval still applies to its unchanged candidate, then continues immediately. Only a genuine stop condition below is a human gate. Do not enter `BLOCKED` or `ESCALATED` merely to wait for an internal review or normal CI/review completion.

If an internal supervisor request times out, preserve the frozen candidate and evidence, reconcile parent/reviewer progress, refresh the bounded lease, and open a new matching request when needed. The parent returns its decision to the live request ID. A timed-out internal request is not a reason to expire authorization or ask the user; never infer clearance from silence.

For pending external checks/reviews, use available bounded event listeners and re-fetch authoritative state after wake-up or timeout. A listener timeout alone is not failure or a reason to ask the user; continue within the approved budgets and deadline. If a child exits, times out, or fails, the parent must reconcile its status, lease, partial diff, and in-flight tools and apply permitted harness recovery without waiting for a user status request. Do not retry indefinitely, invent a listener, launch a competing writer, or revive expired authorization. If automatic wake-up/resumption is unavailable, disclose the limitation rather than promising unattended progress.

## Technical decision ownership

After initial contract approval, the worker and parent own ordinary technical decisions within the approved goal, allowed paths, acceptance criteria, permissions, and budgets. Choose implementations, internal designs, refactors needed for a fix, regression coverage, and evidence-backed responses to review findings without asking the user to select an approach. Prefer the smallest correct change; use independent review when repository instructions or risk warrant it.

Record the chosen approach, alternatives rejected, and supporting evidence in a concise `scripts/state.py check` entry. Engineering consultation or independent review stays in the current convergence loop; it is not `ESCALATED`, does not expire authorization, and does not require another contract. Do not turn a technical question into a human gate merely because several valid solutions exist.

This delegation does not expand allowed paths, authorize new product behavior, or override a narrower existing contract. Follow the stop conditions for actual authorization boundaries; do not silently relax an active contract.

For new contracts, recommend the advisory per-root policy with a finite deadline in `references/authorization.md`. Under that explicitly approved policy, reaching the attempt threshold triggers the automatic strategy-review protocol in `references/failure-handling.md`, not another user prompt. The helper requires fresh evidence for every subsequent attempt; overall time/commit limits and safety boundaries remain hard. Existing contracts without this mode retain their hard per-root caps.

## Execute the convergence loop

Read `references/remediation-model.md` before the first implementation or remediation round. Maintain one proportionate, candidate-bound correctness model and regression matrix across rounds. Address each failure class and its relevant neighboring cases, not only the reported example; record coverage evidence with the existing `check` command. This does not authorize broader scope, extra retries, or an additional agent for every small fix.

After contract approval, continue without requesting permission for each routine action that the contract explicitly allows:

1. Verify the exact repository, pull request, branch, base, and head before editing.
2. Use an isolated worktree. Preserve unrelated worktrees and uncommitted changes.
3. Run the repository's documented formatting, focused tests, build checks, and one proportionate blast-radius check.
4. Inspect automated and human review findings. Address every actionable finding or escalate disagreements that the contract does not authorize resolving.
5. Inspect complete CI output. Diagnose the root cause before changing code.
6. Apply the smallest in-scope fix that closes the identified failure class. Update the model's relevant neighboring cases and unsupported-input boundaries. Do not weaken tests, bypass hooks, suppress findings, or broaden scope to make a check green.
7. Re-run the affected checks and required blast-radius check. Verify the fixtures exercise the intended branch and the tests check actual behavior; a growing passing-test count is not evidence that the matrix is covered.
8. Commit atomically and push normally only when authorized. Record each fix commit with `scripts/state.py commit` before continuing. Never force-push unless the active contract explicitly authorizes it.
9. Complete the mandatory post-push thread checkpoint below before another edit, fix commit, or CI/review wait. Once every finding in the current round is addressed, use the repository-documented mechanism to request another review explicitly; a push alone is not a rereview request.
10. Watch the resulting checks with bounded waits only after that checkpoint passes. Do not busy-wait indefinitely.
11. Repeat until `references/pass-verdict.md` is satisfied or a stop condition is reached.

Persist state after each material transition, mutation, verdict, or blocker. Never store credentials, tokens, raw private logs, or sensitive payloads in the run record.

## Mandatory post-push thread checkpoint

After every successful fix push, and on resume after reconciling an interrupted push, finish the thread work for that pushed revision before starting another fix or waiting for CI/review. New findings do not postpone replies or resolution for fixes already published.

1. Confirm the remote head and enumerate all review threads, following pagination. Map each finding to its disposition and pushed fix/evidence. Include duplicate findings from different reviewers and outdated threads; `outdated` is not `resolved`. Never classify a thread as fixed from an unpushed working-tree change.
2. Reply directly to every thread fixed by that push with a concise explanation, the fix commit, and relevant validation. Each duplicate thread needs its own reply. Reconcile existing replies before posting so a resumed or ambiguous send does not create duplicates. A top-level summary, code push, or bot autoresolution does not replace a direct reply.
3. Resolve each genuinely addressed thread explicitly when the platform and contract permit it. Replying alone does not resolve a thread. Leave distinct unfixed or inconclusive findings open; never resolve them merely to clear this checkpoint.
4. Re-fetch the affected threads and verify both the direct replies and resolved status. Record a `scripts/state.py check` entry named `post-push-review-threads-<full-head-sha>` with the pushed head, thread IDs, reply links, verified resolution results, and any still-open findings. Mark it `passed` only when every finding fixed by that push has completed the supported, authorized thread actions; if there are no addressed threads, record that explicitly. Unsupported platform operations must be disclosed, not reported as completed. Missing required permissions or a failed action remains an unresolved checkpoint and follows the normal failure/stop rules.
5. Only then continue with any still-open findings or external waits. Once the whole current review round is addressed, explicitly request rereview using the repository's documented trigger, then observe fresh results. Do not wait for CI to finish or for the user to notice missing replies.

The parent checks this checkpoint on worker handoffs and completion; it must not treat "pushed" as a completed review-fix round. This protocol adds no permissions and never substitutes for current-head technical PASS verification.

## Integration verification

Run integration verification only when all of the following hold:

- the acceptance criteria require it;
- the active contract authorizes it;
- the repository or user provides a concrete recipe;
- the target environment and cleanup behavior are explicit;
- the exact candidate revision or immutable artifact can be identified.

Do not invent missing deployment, credential, validation, or cleanup steps. If a recipe is incomplete, mark the criterion blocked and escalate.

A process finishing successfully is not sufficient evidence unless the recipe defines process completion as the business assertion. Verify the semantic outcome described by the acceptance criterion.

## Stop conditions

Stop and ask for a decision when:

- user intent, approved scope/allowed paths, or acceptance criteria must change;
- security, privacy, or authorization policy would change, or a destructive-data or production action is needed;
- a valid test assertion would be weakened, or a required check or policy would change;
- a new dependency or public contract is required;
- a force-push, rebase, restack, deployment, or cleanup is not explicitly authorized;
- any merge, enqueue, or auto-merge action is proposed;
- another contributor's code would be changed outside the approved scope;
- a hard per-root retry limit, overall deadline, or mutation budget is exhausted (an advisory strategy-review threshold alone is not a stop);
- necessary evidence remains conflicting, missing, or inconclusive after bounded investigation;
- repository instructions require a fresh human decision.

Record the exact blocker, evidence gathered, safe options, and recommended option with `scripts/state.py block` before stopping.

## Finish

When the technical PASS definition is satisfied:

1. Reconcile the run record with the current remote head.
2. Present a concise report containing the tested commit, checks, reviews, integration verdicts, remaining human approvals, residual risks, and links or paths to evidence.
3. Set the state to `TECHNICAL_PASS`.
4. Report the result in the invoking chat, release the background worker lease, and stop. Do not send an external notification, merge, enable auto-merge, enqueue the pull request, or perform post-merge cleanup.
