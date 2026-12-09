# Class-level remediation

Fix the failure class, not just the reported example. Use this protocol before the first implementation or remediation round and update the same artifact as findings arrive. It complements, rather than replaces, the authorization, validation, independent-review, and post-push thread requirements in `../SKILL.md`.

## Keep the model proportionate

For a small behavioral fix, a few bullets and paired positive/negative cases are enough. Docs-only or mechanical changes can cite applicable content/structure checks instead. For parsing, routing, state machines, or other interacting behavior, use a compact matrix. Do not demand a full Cartesian product, a separate design document, or an extra reviewing agent for every change. Select relevant combinations and explain material exclusions.

Store the artifact outside the source repository with the run's evidence. Include no credentials, customer payloads, or raw sensitive logs. Record:

```text
Candidate: base/head SHA, uncommitted diff SHA256 when applicable, contract digest
Findings: root-cause keys, linked comments, prior attempts and counterexamples
Supported behavior: accepted inputs, authoritative semantics, unsupported boundaries
Invariants: what must hold across the affected component, not just the changed lines
Matrix: input dimensions | expected behavior/oracle | test | observed result
Work bounds: expensive operations, reuse, aggregate budget, runtime constraints
Compatibility: unchanged behavior, legacy states/version gates, evidence limitations
Remaining gaps: missing evidence, residual risks, architecture/scope decisions
```

Retain failed counterexamples and existing root keys; do not split or rename the same cause to reset attempts. A genuinely different cause needs its own explanation. Planning and reviewing the matrix never extends a hard retry limit, overall commit/runtime budget, or scope. Under an explicitly approved advisory retry policy, reassess this model for each automatic strategy review described in `failure-handling.md`; retain all prior attempts and counterexamples.

## Build the matrix from invariants

Use only the lenses relevant to the change:

| Lens | Questions and neighboring cases |
| --- | --- |
| Effective configuration | What does the authoritative consumer actually interpret? Cover applicable aliases, scalar types, merged/defaulted values, and override precedence. Do not trust a raw declaration when effective values differ. Explicitly reject unsupported semantics rather than silently approximate them. |
| Identity and uniqueness | Define the full identity and collision namespace first. Exercise relevant provider, target, region, tenant, and explicit/inferred selection combinations; include same-namespace collisions and legitimately separate namespaces. Any prefilter must be a proved necessary condition, not a naming guess. |
| Recognition versus approval | Normalize supported input forms before classification; keep family recognition separate from version or policy approval. Cover relevant aliases, optional components, ordering, and neighboring/untrusted forms. A recognizable but unapproved declaration must not silently disappear from a uniqueness or safety check. |
| Bounded work | Account for parsing, decoding, evaluation, traversal, and repeated work across the whole operation, including empty outputs and nonmatches. Parse once and reuse when appropriate. Test work counts or aggregate budgets and representative near-limit valid inputs against the actual runtime constraints; byte/result limits alone do not bound CPU. |
| Compatibility | Enumerate affected states explicitly. Check old and new paths, explicit and inferred values, and relevant feature/version gates. Distinguish asserted activity sequences from actual historical replay. |

Do not broaden an allowlist or authorization policy to make an input work. A defensive rejection must target the unsupported condition without unnecessarily disabling unrelated supported behavior. Use existing authoritative representations where available; do not replace a narrow fix with a general interpreter or unrelated refactor.

## Test the real semantics

- Add the reported counterexample and relevant neighboring positive, negative, collision, and legacy cases. Reproduce the defect before the fix when feasible; otherwise state why the available evidence is sufficient and what remains unproven.
- Assert the actual constructed input, including default enums, inferred values, and flags, when those determine the branch under test. A test named "unspecified" must really pass an unspecified value.
- Assert actual returned values with structural equality where appropriate, plus relevant calls, side effects, and rejected cases. Do not substitute a lookalike comparison value or rely on length alone.
- Derive expected results from an authoritative specification, implementation, or verified oracle. For configuration interpreters, prefer fixtures/golden values checked against the real consumer's pinned semantics; do not duplicate the same unverified assumption in production code and the test.
- Record which matrix rows each test proves. Large green suites, two agreeing models, and absence of comments do not establish completeness. Keep untested, failed, blocked, and inconclusive rows explicit.

Oracle checks that require infrastructure or data mutations still follow the existing integration-verification authorization and recipe gates. A recommendation to verify consumer semantics does not authorize a live apply, deployment, or new test environment.

## Record candidate-bound coverage

Use the existing helper; no new command or schema is required. Set `PR`, `HEAD`, and `MODEL` to the exact pull request, recorded current revision, and evidence artifact path. Set `CANDIDATE` to the full head SHA, or the base SHA plus uncommitted diff SHA256 before publication; include the same identity in the artifact:

```sh
python3 scripts/state.py check --pr "$PR" --id remediation-model --status passed --head "$HEAD" --summary "Coverage verified for $CANDIDATE; evidence and limitations recorded." --evidence "$MODEL"
```

Use `pending`, `failed`, `blocked`, or `inconclusive` instead when warranted. Mark this check `passed` only when relevant obligations have sufficient evidence; merely writing the artifact is not a pass. A source change invalidates affected rows and the prior candidate's clearance. Update and revalidate them before seeking clearance again. After publishing, bind the record to the pushed head only after confirming it contains the exact reviewed candidate.

The helper stores caller-supplied evidence; it does not validate matrix completeness or attest semantic correctness. The worker and parent must inspect the artifact and evidence. Unresolved required gaps prevent technical PASS under `pass-verdict.md`; an honest limitation is not permission to claim coverage.

## Independent-review brief

When independent review is required by the applicable instructions or risk, give the reviewer the exact candidate, this model, all current findings in the affected failure classes, and validation evidence. Keep the existing one-writer/build-owner and candidate-bound supervisor gate. Require the reviewer to:

1. Challenge each affected invariant against the surrounding implementation, including interactions with earlier fixes, rather than reviewing only the newest diff.
2. Seek a reachable counterexample: alternate valid spellings, effective configuration changes, namespace collisions, unaccounted expensive work, and legacy states. Check relevant neighboring cases and unsupported boundaries in the matrix.
3. Verify fixtures reach the intended branch and expected values come from a sound oracle. Distinguish personally inspected evidence from supplied results, and activity-array tests from historical replay.
4. Check minimality and the applicable common review patterns. Report concrete findings, coverage gaps, and residual risks with candidate identity; do not equate "no issues found" with exhaustive proof, current-head CI success, technical PASS, or merge authorization.

If a later review exposes a sibling defect after clearance, update the model and broaden the next review of that invariant. Do not just add another example or automatically spawn more reviewers. If closing the class requires unsupported language semantics or a different source of truth, reassess a conservative rejection or authoritative representation. Choose an in-scope technical solution autonomously; escalate only for a genuine contract boundary or unresolved evidence after bounded investigation, never silently expand scope or reset budgets.
