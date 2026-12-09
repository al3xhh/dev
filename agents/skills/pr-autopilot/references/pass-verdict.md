# Technical PASS verdict

A pull request has a technical PASS only when every required condition below is satisfied for the same current remote head commit.

## Required conditions

1. **Revision identity**
   - The recorded head equals the pull request's current remote head.
   - Local verification and integration evidence identify the revision or immutable artifact tested.

2. **Local verification**
   - Repository-required formatting is clean.
   - Focused tests for the changed behavior pass.
   - Required build or static checks pass.
   - A proportionate blast-radius check passes.
   - Implementation/remediation coverage is recorded for the exact candidate using `remediation-model.md`; relevant invariants and neighboring cases have sufficient evidence. A large passing-test count or a clear review alone does not close required coverage gaps.

3. **Remote checks**
   - Every required check is successful.
   - A skipped check counts only when the repository marks it non-applicable; Autopilot must not skip it.
   - No required check is pending, cancelled, stale, or missing.

4. **Review state**
   - Every actionable finding is fixed or explicitly accepted by an authorized human.
   - Every addressed thread has a direct explanatory reply; a push, top-level summary, outdated status, or bot autoresolution is not a substitute.
   - Addressed threads are resolved when the platform supports resolution, and replies/resolutions are verified by re-fetching the full thread list, including duplicate and outdated threads.
   - The current head's post-push thread checkpoint is recorded when a fix was pushed; any disclosed unsupported operation is assessed against the repository's required review policy, never silently counted as complete.
   - Required automated review has a passing verdict when configured.
   - Required human approval may remain outstanding; report it separately as a merge requirement, not a technical failure.

5. **Acceptance criteria**
   - Every criterion has a verdict of `passed`.
   - `blocked`, `failed`, `inconclusive`, or missing evidence prevents technical PASS.

6. **Integration verification**
   - The authorization contract explicitly records whether integration is required and names its recipe.
   - If required, the approved recipe passes against the recorded revision or immutable artifact; `not_required` is invalid.
   - Semantic outcome assertions pass; process completion alone is insufficient unless the recipe says otherwise.
   - Required post-test health and cleanup assertions pass.

7. **Repository integrity**
   - No unrelated changes are included.
   - No test, hook, review, or policy was bypassed.
   - No unapproved mutation remains to be reconciled.

## Evidence statuses

Use exactly these criterion statuses:

- `passed`: sufficient evidence proves the criterion.
- `failed`: evidence disproves the criterion.
- `blocked`: a named external prerequisite prevents evaluation.
- `inconclusive`: evaluation ran but evidence cannot prove or disprove the criterion.

Missing evidence is `inconclusive`, never `passed`.

## Final report

Report:

- pull request and current head;
- contract scope;
- local and remote checks;
- review verdicts and unresolved merge requirements;
- acceptance criteria with evidence references;
- integration revision, environment, and verdict when applicable;
- residual risks;
- explicit statement that Autopilot did not merge the pull request.

Recording technical PASS expires general mutation authorization. Any further repository or environment mutation requires a newly approved contract. If the final contract explicitly enabled a PASS notification, only the digest-bound one-shot notification claim remains authorized.
