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
5. Apply the smallest viable fix.
6. Run the directly affected check and one proportionate blast-radius check.
7. Commit and push only when both pass and the contract permits it.
8. Observe the new remote result before declaring remediation successful.

## Retry budget

The authorization contract sets positive limits for attempts per root-cause key and total fix commits, plus an optional timezone-qualified RFC 3339 deadline. Record every attempt and fix commit with the state helper; it rejects actions beyond those budgets. A retry without a code change still counts when it consumes a remote or integration run.

Escalate when:

- the limit is reached;
- the root cause remains `unknown` after reasonable evidence collection;
- the proposed fix changes user intent, approved scope/allowed paths, acceptance criteria, dependencies, public contracts, security/privacy/authorization policy, or required checks, or weakens a valid assertion;
- the failure requires an unapproved environment mutation;
- evidence from authoritative sources conflicts.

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

Address every actionable finding. For a suspected false positive:

1. verify the relevant behavior from source and tests;
2. record the evidence;
3. when evidence demonstrates a false positive, explain it and respond if the contract permits review replies; ordinary technical disagreement does not require human approval;
4. escalate only when disposition requires judgment outside the approved contract or evidence remains inconclusive after bounded investigation.

Never silently ignore, dismiss, or resolve an unfixed actionable finding.
