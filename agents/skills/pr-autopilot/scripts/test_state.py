#!/usr/bin/env python3

import copy
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = Path(__file__).with_name("state.py")
PR = "https://github.com/owner/repository/pull/123"
PASS_CATEGORIES = (
    "revision_identity",
    "local_verification",
    "remote_checks",
    "review_state",
    "acceptance_criteria",
    "integration_verification",
    "repository_integrity",
)


class StateTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.environment = {**os.environ, "XDG_STATE_HOME": self.temporary.name}
        self.file_counter = 0

    def run_state(self, *arguments, succeeds=True):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *arguments],
            env=self.environment,
            text=True,
            capture_output=True,
            check=False,
        )
        if succeeds and result.returncode != 0:
            self.fail(f"command failed: {result.stderr}")
        return result

    def write_json(self, name, value):
        self.file_counter += 1
        path = Path(self.temporary.name) / f"{self.file_counter}-{name}"
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def state(self):
        result = self.run_state("show", "--pr", PR)
        return json.loads(result.stdout)

    def digest(self, value):
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(encoded).hexdigest()

    def contract(self, integration_required=False):
        return {
            "pull_request": PR,
            "expected_head_branch": "owner/topic",
            "ownership": {
                "pull_request_author_is_authenticated_user": True,
                "head_branch_controlled_by_authenticated_user": True,
            },
            "scope": {"summary": "A focused fix.", "allowed_paths": ["src/"]},
            "acceptance_criteria": [
                {"id": "AC-1", "outcome": "Tests pass.", "evidence": "Focused test output."}
            ],
            "permissions": {
                "edit_in_scope": True,
                "create_commits": True,
                "normal_push": True,
                "reply_to_reviews": True,
                "resolve_addressed_threads": True,
                "request_rereview": True,
                "post_pass_notification": False,
                "run_integration_tests": integration_required,
                "mutate_test_environment": False,
                "force_push": False,
                "merge": False,
                "enqueue": False,
                "auto_merge": False,
            },
            "budgets": {
                "attempts_per_root_cause": 3,
                "total_fix_commits": 6,
                "wall_clock_deadline": None,
            },
            "integration": {
                "required": integration_required,
                "recipe": "recipes/integration.md" if integration_required else None,
            },
            "always_escalate": ["scope changes"],
        }

    def verdict(self, integration_required=False):
        verdict = {"head": "abc123"}
        for category in PASS_CATEGORIES:
            status = "passed"
            evidence = [f"evidence://{category}"]
            if category == "integration_verification" and not integration_required:
                status = "not_required"
                evidence = []
            verdict[category] = {"status": status, "evidence": evidence}
        return verdict

    def initialize(self):
        self.run_state("init", "--pr", PR, "--head", "abc123")

    def await_authorization(self):
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "AWAITING_AUTHORIZATION",
            "--next-action",
            "Wait for approval.",
        )

    def authorize(self, contract=None):
        selected = contract or self.contract()
        path = self.write_json("contract.json", selected)
        self.run_state("approve", "--pr", PR, "--contract", str(path))
        return selected

    def enter_final_verify(self, contract=None):
        self.initialize()
        self.await_authorization()
        selected = self.authorize(contract)
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Run repository checks.",
        )
        self.run_state(
            "criterion",
            "--pr",
            PR,
            "--id",
            "AC-1",
            "--status",
            "passed",
            "--summary",
            "Acceptance test passed.",
            "--evidence",
            "file:///tmp/acceptance.log",
            "--head",
            "abc123",
        )
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "CI_CONVERGENCE",
            "--next-action",
            "Observe remote checks.",
        )
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "FINAL_VERIFY",
            "--next-action",
            "Reconcile evidence.",
        )
        return selected

    def test_initializes_and_records_verdicts_atomically(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        self.run_state(
            "transition", "--pr", PR, "--state", "LOCAL_VERIFY", "--next-action", "Run checks."
        )
        self.run_state(
            "check",
            "--pr",
            PR,
            "--id",
            "unit-tests",
            "--status",
            "passed",
            "--summary",
            "Focused tests passed.",
            "--evidence",
            "file:///tmp/test.log",
        )

        value = self.state()
        self.assertEqual("LOCAL_VERIFY", value["state"])
        self.assertEqual("abc123", value["head"])
        self.assertEqual("passed", value["checks"]["unit-tests"]["status"])
        self.assertEqual(["file:///tmp/test.log"], value["checks"]["unit-tests"]["evidence"])

    def test_passed_verdict_requires_evidence(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        self.run_state(
            "transition", "--pr", PR, "--state", "LOCAL_VERIFY", "--next-action", "Run checks."
        )
        rejected = self.run_state(
            "check",
            "--pr",
            PR,
            "--id",
            "unit-tests",
            "--status",
            "passed",
            "--summary",
            "No evidence supplied.",
            succeeds=False,
        )
        self.assertIn("must be a nonempty evidence list", rejected.stderr)

    def test_requires_active_authorization_before_work(self):
        self.initialize()
        direct = self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Run tests.",
            succeeds=False,
        )
        self.assertIn("invalid transition", direct.stderr)

        self.await_authorization()
        rejected = self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Run tests.",
            succeeds=False,
        )
        self.assertIn("requires an active contract", rejected.stderr)

    def test_rejects_malformed_or_unsafe_contracts(self):
        self.initialize()
        self.await_authorization()
        cases = []

        missing_branch = self.contract()
        del missing_branch["expected_head_branch"]
        cases.append((missing_branch, "missing fields"))

        typed_url = self.contract()
        typed_url["pull_request"] = 123
        cases.append((typed_url, "pull request URL must be a nonempty string"))

        wrong_owner = self.contract()
        wrong_owner["ownership"]["pull_request_author_is_authenticated_user"] = False
        cases.append((wrong_owner, "must be true"))

        merge_enabled = self.contract()
        merge_enabled["permissions"]["merge"] = True
        cases.append((merge_enabled, "permissions.merge must be false"))

        empty_criteria = self.contract()
        empty_criteria["acceptance_criteria"] = []
        cases.append((empty_criteria, "must be a nonempty list"))

        duplicate_criteria = self.contract()
        duplicate_criteria["acceptance_criteria"].append(
            {"id": "AC-1", "outcome": "Another outcome.", "evidence": "Another test."}
        )
        cases.append((duplicate_criteria, "duplicate acceptance criterion id"))

        required_without_permission = self.contract(integration_required=True)
        required_without_permission["permissions"]["run_integration_tests"] = False
        cases.append((required_without_permission, "needs run_integration_tests permission"))

        unknown_permission = self.contract()
        unknown_permission["permissions"]["publish_release"] = True
        cases.append((unknown_permission, "unknown fields"))

        for invalid_value in ("tomorrow", "2026-01-01 00:00:00+00:00", "2026-01-01T00:00:00+0000"):
            invalid_deadline = self.contract()
            invalid_deadline["budgets"]["wall_clock_deadline"] = invalid_value
            cases.append((invalid_deadline, "must be an RFC 3339 timestamp"))

        for contract, message in cases:
            with self.subTest(message=message):
                path = self.write_json("invalid-contract.json", contract)
                result = self.run_state(
                    "approve", "--pr", PR, "--contract", str(path), succeeds=False
                )
                self.assertIn(message, result.stderr)

    def test_records_contract_and_reaches_local_verification(self):
        self.initialize()
        self.await_authorization()
        contract = self.authorize()
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Run repository checks.",
        )

        value = self.state()
        self.assertEqual("LOCAL_VERIFY", value["state"])
        self.assertEqual("active", value["authorization"]["status"])
        self.assertEqual(contract, value["authorization"]["contract"])

    def test_technical_review_cycle_preserves_authorization_and_evidence(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        original_authorization = self.state()["authorization"]
        for state in ("LOCAL_VERIFY", "REVIEW_CONVERGENCE"):
            self.run_state(
                "transition",
                "--pr",
                PR,
                "--state",
                state,
                "--next-action",
                "Evaluate an in-scope technical fix.",
            )
        self.run_state(
            "check",
            "--pr",
            PR,
            "--id",
            "technical-decision",
            "--status",
            "passed",
            "--head",
            "abc123",
            "--summary",
            "Independent review supports the smallest in-scope design.",
            "--evidence",
            "evidence://independent-review",
        )
        decision = self.state()["checks"]["technical-decision"]
        for state in ("LOCAL_VERIFY", "CI_CONVERGENCE"):
            self.run_state(
                "transition",
                "--pr",
                PR,
                "--state",
                state,
                "--next-action",
                "Validate the selected technical fix.",
            )

        value = self.state()
        self.assertEqual("CI_CONVERGENCE", value["state"])
        self.assertEqual(original_authorization, value["authorization"])
        self.assertEqual("active", value["authorization"]["status"])
        self.assertEqual([], value["authorization_history"])
        self.assertEqual([], value["blockers"])
        self.assertEqual(decision, value["checks"]["technical-decision"])
        self.assertEqual(["evidence://independent-review"], decision["evidence"])
        self.assertEqual("abc123", decision["head"])
        self.assertEqual(
            original_authorization["contract_digest"], decision["authorization_digest"]
        )

    def test_rejects_repeated_approval_for_one_request(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        second_contract = self.contract()
        second_contract["scope"]["summary"] = "A replacement contract."
        second_path = self.write_json("second-contract.json", second_contract)
        rejected = self.run_state(
            "approve", "--pr", PR, "--contract", str(second_path), succeeds=False
        )
        self.assertIn("already been recorded", rejected.stderr)
        self.assertEqual([], self.state()["authorization_history"])

    def test_rejects_authorization_contract_digest_mismatch(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        state_path = Path(self.run_state("path", "--pr", PR).stdout.strip())
        value = self.state()
        value["authorization"]["contract"]["scope"]["summary"] = "Tampered after approval."
        state_path.write_text(json.dumps(value), encoding="utf-8")
        rejected = self.run_state("show", "--pr", PR, succeeds=False)
        self.assertIn("contract_digest does not match", rejected.stderr)

    def test_rejects_unknown_authorization_digests_in_bound_records(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        self.run_state(
            "transition", "--pr", PR, "--state", "LOCAL_VERIFY", "--next-action", "Verify."
        )
        self.run_state(
            "check",
            "--pr",
            PR,
            "--id",
            "unit-tests",
            "--status",
            "passed",
            "--summary",
            "Passed.",
            "--evidence",
            "evidence://check",
        )
        self.run_state(
            "attempt",
            "--pr",
            PR,
            "--key",
            "test-failure",
            "--classification",
            "test",
            "--outcome",
            "Fixed.",
            "--evidence",
            "evidence://attempt",
        )
        self.run_state(
            "criterion",
            "--pr",
            PR,
            "--id",
            "AC-1",
            "--status",
            "passed",
            "--summary",
            "Passed.",
            "--evidence",
            "evidence://criterion",
        )
        self.run_state(
            "commit", "--pr", PR, "--sha", "def456", "--summary", "Apply the fix."
        )
        self.run_state(
            "block",
            "--pr",
            PR,
            "--kind",
            "BLOCKED",
            "--reason",
            "Wait for an external dependency.",
            "--evidence",
            "evidence://dependency",
            "--option",
            "Wait.",
            "--recommendation",
            "Wait.",
            "--next-action",
            "Wait.",
        )
        state_path = Path(self.run_state("path", "--pr", PR).stdout.strip())
        valid = self.state()
        mutations = (
            lambda value: value["acceptance_criteria"]["AC-1"].update(authorization_digest="unknown"),
            lambda value: value["checks"]["unit-tests"].update(authorization_digest="unknown"),
            lambda value: value["attempts"]["test-failure"][0].update(authorization_digest="unknown"),
            lambda value: value["fix_commits"][0].update(authorization_digest="unknown"),
            lambda value: value["blockers"][0].update(authorization_digest="unknown"),
        )
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                corrupted = copy.deepcopy(valid)
                mutate(corrupted)
                state_path.write_text(json.dumps(corrupted), encoding="utf-8")
                rejected = self.run_state("show", "--pr", PR, succeeds=False)
                self.assertTrue(
                    "does not match current authorization" in rejected.stderr
                    or "authorization_digest is unknown" in rejected.stderr
                )

    def test_init_refuses_to_overwrite_existing_state(self):
        self.initialize()
        rejected = self.run_state(
            "init", "--pr", PR, "--head", "def456", succeeds=False
        )
        self.assertIn("state already exists", rejected.stderr)
        self.assertEqual("abc123", self.state()["head"])

    def test_rejects_malformed_state_roots_and_fields(self):
        self.initialize()
        state_path = Path(self.run_state("path", "--pr", PR).stdout.strip())
        valid = self.state()
        invalid_field = copy.deepcopy(valid)
        invalid_field["checks"] = []
        invalid_authorization = copy.deepcopy(valid)
        invalid_authorization["authorization"] = {
            "status": [],
            "approved_at": "now",
            "approved_for_request_at": "now",
            "contract_digest": "digest",
            "contract": self.contract(),
        }
        invalid_attempt = copy.deepcopy(valid)
        invalid_attempt["attempts"] = {"failure": ["not-an-object"]}
        invalid_commit = copy.deepcopy(valid)
        invalid_commit["fix_commits"] = ["not-an-object"]
        invalid_criterion = copy.deepcopy(valid)
        invalid_criterion["acceptance_criteria"] = {"AC-1": "not-an-object"}
        invalid_final = copy.deepcopy(valid)
        invalid_final["final_verdict"] = {"head": "abc123"}
        invalid_final_history_type = copy.deepcopy(valid)
        invalid_final_history_type["final_verdict_history"] = {}
        invalid_final_history_entry = copy.deepcopy(valid)
        invalid_final_history_entry["final_verdict_history"] = [{"head": "abc123"}]
        malformed_values = (
            None,
            [],
            "text",
            42,
            {"schema_version": 1},
            invalid_field,
            invalid_authorization,
            invalid_attempt,
            invalid_commit,
            invalid_criterion,
            invalid_final,
            invalid_final_history_type,
            invalid_final_history_entry,
        )
        for value in malformed_values:
            with self.subTest(value=value):
                state_path.write_text(json.dumps(value), encoding="utf-8")
                rejected = self.run_state("show", "--pr", PR, succeeds=False)
                self.assertTrue(
                    "run state must be a JSON object" in rejected.stderr
                    or "run state is missing required field" in rejected.stderr
                    or "has an invalid type" in rejected.stderr
                    or "must be a nonempty string" in rejected.stderr
                    or "must be an object" in rejected.stderr
                    or "invalid PASS verdict" in rejected.stderr
                    or "invalid final_verdict" in rejected.stderr
                    or "final_verdict_history must be a list" in rejected.stderr
                    or "invalid final_verdict_history" in rejected.stderr
                )

    def test_rejects_malformed_pass_verdict_roots(self):
        for value in (None, [], "text", 42):
            with self.subTest(value=value):
                verdict_path = self.write_json("malformed-verdict.json", value)
                rejected = self.run_state(
                    "pass",
                    "--pr",
                    PR,
                    "--head",
                    "abc123",
                    "--verdict",
                    str(verdict_path),
                    succeeds=False,
                )
                self.assertIn("PASS verdict must be a JSON object", rejected.stderr)

    def test_persisted_technical_pass_requires_bound_verdict_and_expired_authorization(self):
        self.enter_final_verify()
        verdict_path = self.write_json("verdict.json", self.verdict())
        self.run_state("pass", "--pr", PR, "--head", "abc123", "--verdict", str(verdict_path))
        state_path = Path(self.run_state("path", "--pr", PR).stdout.strip())
        valid = self.state()

        missing_verdict = copy.deepcopy(valid)
        del missing_verdict["final_verdict"]
        mismatched_head = copy.deepcopy(valid)
        mismatched_head["final_verdict"]["verdict"]["head"] = "other-head"
        tampered_verdict = copy.deepcopy(valid)
        tampered_verdict["final_verdict"]["verdict"]["remote_checks"]["evidence"] = [
            "evidence://tampered"
        ]
        active_authorization = copy.deepcopy(valid)
        active_authorization["authorization"]["status"] = "active"
        unknown_verdict_digest = copy.deepcopy(valid)
        unknown_verdict_digest["final_verdict"]["authorization_digest"] = "unknown"
        unknown_history_digest = copy.deepcopy(valid)
        history_record = copy.deepcopy(valid["final_verdict"])
        history_record["authorization_digest"] = "unknown"
        unknown_history_digest["final_verdict_history"] = [history_record]
        failed_criterion = copy.deepcopy(valid)
        failed_criterion["acceptance_criteria"]["AC-1"]["status"] = "failed"
        unresolved_blocker = copy.deepcopy(valid)
        unresolved_blocker["blockers"].append(
            {
                "kind": "BLOCKED",
                "reason": "A blocker was reintroduced.",
                "evidence": ["evidence://blocker"],
                "options": ["Resolve it."],
                "recommendation": "Resolve it.",
                "head": "abc123",
                "authorization_digest": valid["authorization"]["contract_digest"],
                "recorded_at": "2026-01-01T00:00:00Z",
            }
        )
        for value, message in (
            (missing_verdict, "requires a final_verdict"),
            (mismatched_head, "verdict head does not match"),
            (tampered_verdict, "verdict_digest does not match"),
            (active_authorization, "requires expired authorization"),
            (unknown_verdict_digest, "final_verdict.authorization_digest is unknown"),
            (unknown_history_digest, "authorization_digest is unknown"),
            (failed_criterion, "acceptance criterion AC-1 is not passed"),
            (unresolved_blocker, "unresolved blockers are only valid"),
        ):
            with self.subTest(message=message):
                state_path.write_text(json.dumps(value), encoding="utf-8")
                rejected = self.run_state("show", "--pr", PR, succeeds=False)
                self.assertIn(message, rejected.stderr)

    def test_persisted_pass_revalidates_required_integration(self):
        self.initialize()
        self.await_authorization()
        contract = self.contract()
        contract["permissions"]["run_integration_tests"] = True
        contract["integration"] = {"required": True, "recipe": "test-recipe"}
        self.authorize(contract)
        self.run_state(
            "transition", "--pr", PR, "--state", "LOCAL_VERIFY", "--next-action", "Verify."
        )
        self.run_state(
            "criterion",
            "--pr",
            PR,
            "--id",
            "AC-1",
            "--status",
            "passed",
            "--summary",
            "Passed.",
            "--evidence",
            "evidence://criterion",
        )
        self.run_state(
            "transition", "--pr", PR, "--state", "CI_CONVERGENCE", "--next-action", "Wait."
        )
        self.run_state(
            "transition", "--pr", PR, "--state", "FINAL_VERIFY", "--next-action", "Reconcile."
        )
        verdict = self.verdict()
        verdict["integration_verification"] = {
            "status": "passed",
            "evidence": ["evidence://integration"],
        }
        verdict_path = self.write_json("verdict.json", verdict)
        self.run_state("pass", "--pr", PR, "--head", "abc123", "--verdict", str(verdict_path))
        state_path = Path(self.run_state("path", "--pr", PR).stdout.strip())
        value = self.state()
        value["final_verdict"]["verdict"]["integration_verification"] = {
            "status": "not_required",
            "evidence": [],
        }
        value["final_verdict"]["verdict_digest"] = self.digest(value["final_verdict"]["verdict"])
        state_path.write_text(json.dumps(value), encoding="utf-8")
        rejected = self.run_state("show", "--pr", PR, succeeds=False)
        self.assertIn("required integration verification is not passed", rejected.stderr)

    def test_pass_requires_complete_verdict(self):
        self.initialize()
        verdict_path = self.write_json("verdict.json", {"head": "abc123"})
        result = self.run_state(
            "pass",
            "--pr",
            PR,
            "--head",
            "abc123",
            "--verdict",
            str(verdict_path),
            succeeds=False,
        )
        self.assertIn("missing categories", result.stderr)

    def test_records_pass_and_expires_authorization(self):
        self.enter_final_verify()
        verdict = self.verdict()
        verdict_path = self.write_json("verdict.json", verdict)

        self.run_state(
            "pass",
            "--pr",
            PR,
            "--head",
            "abc123",
            "--verdict",
            str(verdict_path),
        )

        value = self.state()
        self.assertEqual("TECHNICAL_PASS", value["state"])
        self.assertEqual("expired", value["authorization"]["status"])
        self.assertEqual(verdict, value["final_verdict"]["verdict"])
        self.assertEqual(self.digest(verdict), value["final_verdict"]["verdict_digest"])
        self.assertEqual(
            value["authorization"]["contract_digest"], value["final_verdict"]["authorization_digest"]
        )

        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "PREFLIGHT",
            "--head",
            "def456",
            "--next-action",
            "Reconcile a changed head.",
        )
        reconciled = self.state()
        self.assertEqual("def456", reconciled["head"])
        self.assertNotIn("final_verdict", reconciled)
        self.assertEqual(1, len(reconciled["final_verdict_history"]))
        self.await_authorization()
        rejected = self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Attempt to reuse authorization.",
            succeeds=False,
        )
        self.assertIn("requires an active contract", rejected.stderr)

    def test_rejects_not_required_when_integration_is_required(self):
        self.enter_final_verify(self.contract(integration_required=True))
        verdict = self.verdict(integration_required=False)
        verdict_path = self.write_json("verdict.json", verdict)
        rejected = self.run_state(
            "pass",
            "--pr",
            PR,
            "--head",
            "abc123",
            "--verdict",
            str(verdict_path),
            succeeds=False,
        )
        self.assertIn("required integration verification is not passed", rejected.stderr)

    def test_rejects_pass_for_a_different_head(self):
        self.enter_final_verify()
        verdict = self.verdict()
        verdict["head"] = "def456"
        verdict_path = self.write_json("verdict.json", verdict)
        rejected = self.run_state(
            "pass",
            "--pr",
            PR,
            "--head",
            "def456",
            "--verdict",
            str(verdict_path),
            succeeds=False,
        )
        self.assertIn("stored final-verification head does not match", rejected.stderr)

    def test_cancellation_expires_authorization(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Run repository checks.",
        )
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "CANCELLED",
            "--next-action",
            "Stop.",
        )
        value = self.state()
        self.assertEqual("expired", value["authorization"]["status"])
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "PREFLIGHT",
            "--next-action",
            "Start read-only reconciliation.",
        )
        self.assertEqual("PREFLIGHT", self.state()["state"])

    def test_reauthorization_invalidates_old_criterion_evidence(self):
        self.enter_final_verify()
        self.run_state(
            "check",
            "--pr",
            PR,
            "--id",
            "remote-ci",
            "--status",
            "passed",
            "--summary",
            "Remote CI passed.",
            "--evidence",
            "evidence://remote-ci",
        )
        self.run_state(
            "block",
            "--pr",
            PR,
            "--kind",
            "ESCALATED",
            "--reason",
            "Acceptance criterion changed.",
            "--evidence",
            "evidence://contract-change",
            "--option",
            "Approve a revised contract.",
            "--recommendation",
            "Reconcile and request authorization again.",
            "--next-action",
            "Wait for a decision.",
        )
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "PREFLIGHT",
            "--next-action",
            "Reconcile the new contract.",
        )
        self.await_authorization()
        awaiting = self.state()
        self.assertEqual({}, awaiting["checks"])
        self.assertEqual(1, len(awaiting["check_history"]))
        changed = self.contract()
        changed["acceptance_criteria"][0]["outcome"] = "A materially different outcome."
        self.authorize(changed)
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Verify the changed criterion.",
        )
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "CI_CONVERGENCE",
            "--next-action",
            "Observe remote checks.",
        )
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "FINAL_VERIFY",
            "--next-action",
            "Reconcile evidence.",
        )
        verdict_path = self.write_json("verdict.json", self.verdict())
        rejected = self.run_state(
            "pass",
            "--pr",
            PR,
            "--head",
            "abc123",
            "--verdict",
            str(verdict_path),
            succeeds=False,
        )
        self.assertIn("acceptance criterion AC-1 is not passed", rejected.stderr)
        state = self.state()
        self.assertEqual(1, len(state["criterion_history"]))
        blocker = state["blockers"][0]
        self.assertEqual("evidence://contract-change", blocker["evidence"][0])
        self.assertEqual(["Approve a revised contract."], blocker["options"])
        self.assertEqual("Reconcile and request authorization again.", blocker["recommendation"])
        self.assertIn("resumed_at", blocker)

    def test_background_worker_lease_is_single_owner_and_resumable(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        self.run_state(
            "worker-claim",
            "--pr",
            PR,
            "--worker-id",
            "worker-1",
            "--worktree",
            "/tmp/pr-worktree",
            "--lease-seconds",
            "300",
        )
        duplicate = self.run_state(
            "worker-claim",
            "--pr",
            PR,
            "--worker-id",
            "worker-2",
            "--worktree",
            "/tmp/other-worktree",
            "--lease-seconds",
            "300",
            succeeds=False,
        )
        self.assertIn("already owns this run", duplicate.stderr)
        self.run_state(
            "worker-attach",
            "--pr",
            PR,
            "--worker-id",
            "worker-1",
            "--run-id",
            "run-123",
        )
        self.run_state(
            "worker-heartbeat",
            "--pr",
            PR,
            "--worker-id",
            "worker-1",
            "--lease-seconds",
            "600",
        )
        active = self.state()["worker_claim"]
        self.assertEqual("run-123", active["run_id"])
        self.assertEqual("/tmp/pr-worktree", active["worktree"])
        self.run_state(
            "worker-release",
            "--pr",
            PR,
            "--worker-id",
            "worker-1",
            "--reason",
            "Run stopped.",
        )
        released = self.state()
        self.assertIsNone(released["worker_claim"])
        self.assertEqual("released", released["worker_history"][0]["status"])

    def test_expired_unattached_worker_claim_requires_explicit_release(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        self.run_state(
            "worker-claim",
            "--pr",
            PR,
            "--worker-id",
            "worker-1",
            "--worktree",
            "/tmp/pr-worktree",
            "--lease-seconds",
            "300",
        )
        state_path = Path(self.run_state("path", "--pr", PR).stdout.strip())
        value = self.state()
        value["worker_claim"]["expires_at"] = "2000-01-01T00:00:00Z"
        state_path.write_text(json.dumps(value), encoding="utf-8")
        rejected = self.run_state(
            "worker-claim",
            "--pr",
            PR,
            "--worker-id",
            "worker-2",
            "--worktree",
            "/tmp/other-worktree",
            "--lease-seconds",
            "300",
            succeeds=False,
        )
        self.assertIn("verify the run is not live", rejected.stderr)
        self.run_state(
            "worker-release",
            "--pr",
            PR,
            "--worker-id",
            "worker-1",
            "--reason",
            "Verified no background run is live.",
        )
        self.run_state(
            "worker-claim",
            "--pr",
            PR,
            "--worker-id",
            "worker-2",
            "--worktree",
            "/tmp/other-worktree",
            "--lease-seconds",
            "300",
        )
        self.assertEqual("worker-2", self.state()["worker_claim"]["worker_id"])

    def test_resume_plan_reconciles_head_before_entering_approved_work(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        matching = json.loads(
            self.run_state("resume-plan", "--pr", PR, "--observed-head", "abc123").stdout
        )
        changed = json.loads(
            self.run_state("resume-plan", "--pr", PR, "--observed-head", "def456").stdout
        )
        self.assertEqual(
            {"owner": "parent", "action": "enter_local_verify"},
            {key: matching[key] for key in ("owner", "action")},
        )
        self.assertEqual(
            {
                "owner": "parent",
                "action": "reconcile_changed_head",
                "stored_head": "abc123",
                "observed_head": "def456",
            },
            {key: changed[key] for key in ("owner", "action", "stored_head", "observed_head")},
        )

    def test_resume_plan_launches_worker_without_human_interruption(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Run repository checks.",
        )
        result = self.run_state("resume-plan", "--pr", PR, "--observed-head", "abc123")
        plan = json.loads(result.stdout)
        self.assertEqual("parent", plan["owner"])
        self.assertEqual("claim_and_launch_worker", plan["action"])
        self.assertTrue(plan["authorization_active"])

    def test_resume_plan_reconciles_a_changed_remote_head_first(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Run repository checks.",
        )
        result = self.run_state("resume-plan", "--pr", PR, "--observed-head", "def456")
        plan = json.loads(result.stdout)
        self.assertEqual("parent", plan["owner"])
        self.assertEqual("reconcile_changed_head", plan["action"])

    def test_resume_plan_reuses_a_live_attached_worker(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Run repository checks.",
        )
        self.run_state(
            "worker-claim",
            "--pr",
            PR,
            "--worker-id",
            "worker-1",
            "--worktree",
            "/tmp/worktree",
            "--lease-seconds",
            "300",
        )
        self.run_state(
            "worker-attach",
            "--pr",
            PR,
            "--worker-id",
            "worker-1",
            "--run-id",
            "run-1",
        )
        result = self.run_state(
            "resume-plan",
            "--pr",
            PR,
            "--observed-head",
            "abc123",
            "--worker-status",
            "running",
        )
        plan = json.loads(result.stdout)
        self.assertEqual("parent", plan["owner"])
        self.assertEqual("resume_or_wait_existing_worker", plan["action"])
        self.assertEqual("worker-1", plan["worker"]["worker_id"])

    def test_resume_plan_assigns_changed_head_to_live_worker(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Run repository checks.",
        )
        self.run_state(
            "worker-claim",
            "--pr",
            PR,
            "--worker-id",
            "worker-1",
            "--worktree",
            "/tmp/worktree",
            "--lease-seconds",
            "300",
        )
        self.run_state(
            "worker-attach",
            "--pr",
            PR,
            "--worker-id",
            "worker-1",
            "--run-id",
            "run-1",
        )
        result = self.run_state(
            "resume-plan",
            "--pr",
            PR,
            "--observed-head",
            "def456",
            "--worker-status",
            "running",
        )
        plan = json.loads(result.stdout)
        self.assertEqual("parent", plan["owner"])
        self.assertEqual("resume_worker_for_changed_head", plan["action"])

    def test_resume_plan_requests_human_only_without_authorization(self):
        self.initialize()
        result = self.run_state("resume-plan", "--pr", PR, "--observed-head", "abc123")
        plan = json.loads(result.stdout)
        self.assertEqual(
            {"owner": "human", "action": "request_authorization", "authorization_active": False},
            {key: plan[key] for key in ("owner", "action", "authorization_active")},
        )

    def test_resume_plan_never_reports_pass_for_a_changed_head(self):
        self.enter_final_verify()
        verdict_path = self.write_json("verdict.json", self.verdict())
        self.run_state("pass", "--pr", PR, "--head", "abc123", "--verdict", str(verdict_path))

        matching = json.loads(
            self.run_state("resume-plan", "--pr", PR, "--observed-head", "abc123").stdout
        )
        changed = json.loads(
            self.run_state("resume-plan", "--pr", PR, "--observed-head", "def456").stdout
        )
        self.assertEqual(
            {"owner": "parent", "action": "report_technical_pass", "stored_head": "abc123"},
            {key: matching[key] for key in ("owner", "action", "stored_head")},
        )
        self.assertEqual(
            {
                "owner": "parent",
                "action": "reconcile_terminal_changed_head",
                "stored_head": "abc123",
                "observed_head": "def456",
            },
            {key: changed[key] for key in ("owner", "action", "stored_head", "observed_head")},
        )

    def test_resume_plan_preserves_explicit_stop_states(self):
        for index, state in enumerate(("BLOCKED", "ESCALATED", "CANCELLED"), start=200):
            pr = f"https://github.com/owner/repository/pull/{index}"
            self.run_state("init", "--pr", pr, "--head", "abc123")
            if state == "CANCELLED":
                self.run_state(
                    "transition",
                    "--pr",
                    pr,
                    "--state",
                    state,
                    "--next-action",
                    "Stop.",
                )
            else:
                self.run_state(
                    "block",
                    "--pr",
                    pr,
                    "--kind",
                    state,
                    "--reason",
                    "A decision is required.",
                    "--evidence",
                    "evidence://stop",
                    "--option",
                    "Keep stopped.",
                    "--recommendation",
                    "Review the stop record.",
                    "--next-action",
                    "Wait for a decision.",
                )
            plan = json.loads(
                self.run_state("resume-plan", "--pr", pr, "--observed-head", "abc123").stdout
            )
            self.assertEqual(
                {"state": state, "owner": "human", "action": "review_stop_record"},
                {key: plan[key] for key in ("state", "owner", "action")},
            )

    def test_resume_plan_detects_an_elapsed_contract_deadline(self):
        self.initialize()
        self.await_authorization()
        contract = self.contract()
        contract["budgets"]["wall_clock_deadline"] = "2000-01-01T00:00:00Z"
        self.authorize(contract)
        plan = json.loads(
            self.run_state("resume-plan", "--pr", PR, "--observed-head", "abc123").stdout
        )
        self.assertEqual(
            {"owner": "human", "action": "request_authorization", "authorization_active": False},
            {key: plan[key] for key in ("owner", "action", "authorization_active")},
        )
        self.assertIn("deadline", plan["reason"])

    def test_resume_plan_covers_worker_recovery_states(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Run repository checks.",
        )
        self.run_state(
            "worker-claim",
            "--pr",
            PR,
            "--worker-id",
            "worker-1",
            "--worktree",
            "/tmp/worktree",
            "--lease-seconds",
            "300",
        )
        unattached = json.loads(
            self.run_state("resume-plan", "--pr", PR, "--observed-head", "abc123").stdout
        )
        self.assertEqual("inspect_subagent_fleet", unattached["action"])

        self.run_state(
            "worker-attach",
            "--pr",
            PR,
            "--worker-id",
            "worker-1",
            "--run-id",
            "run-1",
        )
        unknown = json.loads(
            self.run_state("resume-plan", "--pr", PR, "--observed-head", "abc123").stdout
        )
        self.assertEqual("inspect_worker_status", unknown["action"])
        for status in ("finished", "failed", "not_found"):
            plan = json.loads(
                self.run_state(
                    "resume-plan",
                    "--pr",
                    PR,
                    "--observed-head",
                    "abc123",
                    "--worker-status",
                    status,
                ).stdout
            )
            self.assertEqual(
                {"owner": "parent", "action": "reconcile_finished_worker"},
                {key: plan[key] for key in ("owner", "action")},
            )
            self.assertIn(status, plan["reason"])

        path = Path(self.run_state("path", "--pr", PR).stdout.strip())
        value = json.loads(path.read_text(encoding="utf-8"))
        value["worker_claim"]["expires_at"] = "2000-01-01T00:00:00Z"
        path.write_text(json.dumps(value), encoding="utf-8")
        running = json.loads(
            self.run_state(
                "resume-plan",
                "--pr",
                PR,
                "--observed-head",
                "abc123",
                "--worker-status",
                "running",
            ).stdout
        )
        self.assertEqual("resume_or_wait_existing_worker", running["action"])
        self.assertTrue(running["worker_lease_expired"])

    def test_new_contracts_cannot_enable_external_pass_notifications(self):
        self.initialize()
        self.await_authorization()
        contract = self.contract()
        contract["permissions"]["post_pass_notification"] = True
        path = self.write_json("contract.json", contract)
        rejected = self.run_state(
            "approve", "--pr", PR, "--contract", str(path), succeeds=False
        )
        self.assertIn("post_pass_notification is disabled", rejected.stderr)
        value = self.state()
        self.assertIsNone(value["authorization"])
        self.assertEqual("AWAITING_AUTHORIZATION", value["state"])

    def test_pass_notification_claim_is_disabled(self):
        self.enter_final_verify()
        verdict_path = self.write_json("verdict.json", self.verdict())
        self.run_state("pass", "--pr", PR, "--head", "abc123", "--verdict", str(verdict_path))
        rejected = self.run_state(
            "notification-claim",
            "--pr",
            PR,
            "--claim-id",
            "notification-1",
            succeeds=False,
        )
        self.assertIn("report technical PASS in the invoking chat", rejected.stderr)
        self.assertIsNone(self.state()["pass_notification"])

        completion = self.run_state(
            "notification-complete",
            "--pr",
            PR,
            "--claim-id",
            "notification-1",
            "--status",
            "sent",
            "--summary",
            "Do not record an external send.",
            succeeds=False,
        )
        self.assertIn("historical notification state is read-only", completion.stderr)
        self.assertIsNone(self.state()["pass_notification"])

    def test_rejects_blank_evidence(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Run repository checks.",
        )
        criterion = self.run_state(
            "criterion",
            "--pr",
            PR,
            "--id",
            "AC-1",
            "--status",
            "passed",
            "--summary",
            "Blank evidence.",
            "--evidence",
            "   ",
            succeeds=False,
        )
        self.assertIn("nonempty strings", criterion.stderr)

        self.run_state(
            "criterion",
            "--pr",
            PR,
            "--id",
            "AC-1",
            "--status",
            "passed",
            "--summary",
            "Real evidence.",
            "--evidence",
            "evidence://criterion",
        )
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "CI_CONVERGENCE",
            "--next-action",
            "Observe remote checks.",
        )
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "FINAL_VERIFY",
            "--next-action",
            "Reconcile evidence.",
        )
        verdict = self.verdict()
        verdict["remote_checks"]["evidence"] = [" "]
        verdict_path = self.write_json("verdict.json", verdict)
        final = self.run_state(
            "pass",
            "--pr",
            PR,
            "--head",
            "abc123",
            "--verdict",
            str(verdict_path),
            succeeds=False,
        )
        self.assertIn("must contain nonempty strings", final.stderr)

    def test_attempt_requires_nonblank_evidence(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Investigate a failure.",
        )
        rejected = self.run_state(
            "attempt",
            "--pr",
            PR,
            "--key",
            "unit-test-failure",
            "--classification",
            "test",
            "--outcome",
            "The test failed.",
            "--evidence",
            "   ",
            succeeds=False,
        )
        self.assertIn("must contain nonempty strings", rejected.stderr)

    def test_stopped_state_rejects_mutation_bookkeeping(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Start work.",
        )
        self.run_state(
            "block",
            "--pr",
            PR,
            "--kind",
            "BLOCKED",
            "--reason",
            "An external dependency is unavailable.",
            "--evidence",
            "evidence://dependency",
            "--option",
            "Wait for the dependency.",
            "--recommendation",
            "Wait and resume from preflight.",
            "--next-action",
            "Wait for a dependency.",
        )
        rejected = self.run_state(
            "commit",
            "--pr",
            PR,
            "--sha",
            "def456",
            "--summary",
            "Must not be recorded.",
            succeeds=False,
        )
        self.assertIn("not allowed in state BLOCKED", rejected.stderr)
        blocked = self.state()
        self.assertEqual("expired", blocked["authorization"]["status"])
        duplicate = copy.deepcopy(blocked["blockers"][0])
        duplicate["recorded_at"] = "2026-01-02T00:00:00Z"
        blocked["blockers"].append(duplicate)
        state_path = Path(self.run_state("path", "--pr", PR).stdout.strip())
        state_path.write_text(json.dumps(blocked), encoding="utf-8")
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "CANCELLED",
            "--next-action",
            "Stop the run.",
        )
        stopped = self.state()
        self.assertEqual("CANCELLED", stopped["state"])
        self.assertEqual(2, len(stopped["blockers"]))
        self.assertTrue(all("resumed_at" in blocker for blocker in stopped["blockers"]))

    def test_stopped_state_requires_unresolved_matching_blocker(self):
        self.initialize()
        state_path = Path(self.run_state("path", "--pr", PR).stdout.strip())
        value = self.state()
        value["state"] = "BLOCKED"
        state_path.write_text(json.dumps(value), encoding="utf-8")
        rejected = self.run_state("show", "--pr", PR, succeeds=False)
        self.assertIn("requires only unresolved matching blockers", rejected.stderr)

        mismatched = copy.deepcopy(value)
        mismatched["blockers"] = [
            {
                "kind": "ESCALATED",
                "reason": "Wrong blocker kind.",
                "evidence": ["evidence://wrong-kind"],
                "options": ["Fix it."],
                "recommendation": "Fix it.",
                "head": "abc123",
                "authorization_digest": None,
                "recorded_at": "2026-01-01T00:00:00Z",
            }
        ]
        state_path.write_text(json.dumps(mismatched), encoding="utf-8")
        rejected = self.run_state("show", "--pr", PR, succeeds=False)
        self.assertIn("requires only unresolved matching blockers", rejected.stderr)

    def start_retry_run(self, mode="advisory", deadline_seconds=3600):
        self.initialize()
        self.await_authorization()
        contract = self.contract()
        contract["budgets"].update(
            attempts_per_root_cause=1,
            total_fix_commits=1,
            attempt_limit_mode=mode,
            wall_clock_deadline=(
                (
                    dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=deadline_seconds)
                ).isoformat()
                if mode == "advisory"
                else None
            ),
        )
        self.authorize(contract)
        self.run_state(
            "transition", "--pr", PR, "--state", "LOCAL_VERIFY", "--next-action", "Fix the failure."
        )
        return contract

    def retry_attempt(self, key="parser", succeeds=True):
        return self.run_state(
            "attempt",
            "--pr",
            PR,
            "--key",
            key,
            "--classification",
            "implementation",
            "--outcome",
            "Apply the evidence-backed approach.",
            "--evidence",
            "evidence://failure",
            succeeds=succeeds,
        )

    def retry_review(self, number=2, key="parser", status="passed", head="abc123"):
        return self.run_state(
            "check",
            "--pr",
            PR,
            "--id",
            f"retry-strategy-{key}-{number}",
            "--status",
            status,
            "--head",
            head,
            "--summary",
            "Reassessed the invariant and selected a different bounded approach.",
            "--evidence",
            "evidence://strategy-model",
        )

    def test_advisory_threshold_requests_internal_review_without_expiring_authorization(self):
        self.start_retry_run()
        result = self.retry_attempt()
        self.assertEqual(
            {
                "action": "strategy_review",
                "root_cause": "parser",
                "next_attempt": 2,
                "check_id": "retry-strategy-parser-2",
            },
            json.loads(result.stdout),
        )
        original = self.state()
        rejected = self.retry_attempt(succeeds=False)
        self.assertIn("internal strategy review required", rejected.stderr)
        self.assertEqual(original, self.state())
        self.assertEqual("active", original["authorization"]["status"])
        self.assertEqual("LOCAL_VERIFY", original["state"])

        for status in ("pending", "failed", "blocked", "inconclusive"):
            with self.subTest(status=status):
                self.retry_review(status=status)
                self.assertIn(
                    "internal strategy review required", self.retry_attempt(succeeds=False).stderr
                )
                self.assertEqual(original["attempts"], self.state()["attempts"])
        self.retry_review(head="another-head")
        self.assertIn(
            "internal strategy review required", self.retry_attempt(succeeds=False).stderr
        )
        self.retry_review()
        review = self.state()["checks"]["retry-strategy-parser-2"]
        self.retry_attempt()
        value = self.state()
        self.assertEqual([1, 2], [a["number"] for a in value["attempts"]["parser"]])
        self.assertEqual(
            {"check_id": "retry-strategy-parser-2", "check": review},
            value["attempts"]["parser"][1]["strategy_review"],
        )
        self.retry_review(status="failed")
        self.assertEqual(review, self.state()["attempts"]["parser"][1]["strategy_review"]["check"])
        self.assertIn("retry-strategy-parser-3", self.retry_attempt(succeeds=False).stderr)
        self.retry_review(number=3)
        self.retry_attempt()
        self.assertEqual([1, 2, 3], [a["number"] for a in self.state()["attempts"]["parser"]])
        self.retry_attempt(key="another-root")
        self.assertIn(
            "retry-strategy-another-root-2",
            self.retry_attempt(key="another-root", succeeds=False).stderr,
        )

    def test_advisory_review_cannot_be_preapproved_or_reused(self):
        self.start_retry_run()
        self.retry_review()
        self.retry_attempt()
        rejected = self.retry_attempt(succeeds=False)
        self.assertIn("internal strategy review required", rejected.stderr)
        self.retry_review()
        self.retry_review(number=3)
        self.retry_attempt()
        self.assertIn(
            "internal strategy review required", self.retry_attempt(succeeds=False).stderr
        )
        self.assertEqual(2, len(self.state()["attempts"]["parser"]))

    def test_advisory_review_is_bound_to_root_head_and_contract(self):
        contract = self.start_retry_run()
        self.retry_attempt()
        self.retry_review(key="another-root")
        self.assertIn(
            "internal strategy review required", self.retry_attempt(succeeds=False).stderr
        )
        self.retry_review()
        old_digest = self.state()["authorization"]["contract_digest"]
        self.run_state(
            "block",
            "--pr",
            PR,
            "--kind",
            "ESCALATED",
            "--reason",
            "Scope decision.",
            "--evidence",
            "evidence://decision",
            "--option",
            "Renew.",
            "--recommendation",
            "Renew within the same bounds.",
            "--next-action",
            "Wait.",
        )
        self.run_state(
            "transition", "--pr", PR, "--state", "PREFLIGHT", "--next-action", "Reconcile."
        )
        self.await_authorization()
        contract["scope"]["summary"] = "Renewed focused fix."
        self.authorize(contract)
        self.run_state("transition", "--pr", PR, "--state", "LOCAL_VERIFY", "--next-action", "Fix.")
        self.assertIn(
            "internal strategy review required", self.retry_attempt(succeeds=False).stderr
        )
        self.retry_review()
        self.retry_attempt()
        attempts = self.state()["attempts"]["parser"]
        self.assertEqual(old_digest, attempts[0]["authorization_digest"])
        self.assertNotEqual(old_digest, attempts[1]["authorization_digest"])
        self.assertEqual(2, attempts[1]["number"])

    def test_advisory_review_cannot_override_the_current_run_head(self):
        self.start_retry_run()
        self.retry_attempt()
        self.retry_review()
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "CI_CONVERGENCE",
            "--head",
            "def456",
            "--next-action",
            "Check the new head.",
        )
        rejected = self.run_state(
            "attempt",
            "--pr",
            PR,
            "--key",
            "parser",
            "--classification",
            "implementation",
            "--head",
            "abc123",
            "--outcome",
            "Use the stale head.",
            "--evidence",
            "evidence://stale",
            succeeds=False,
        )
        self.assertIn("internal strategy review required", rejected.stderr)
        self.assertEqual(1, len(self.state()["attempts"]["parser"]))

    def test_advisory_mode_preserves_deadline_on_reviewed_attempt(self):
        contract = self.start_retry_run(deadline_seconds=2)
        self.retry_attempt()
        self.retry_review()
        deadline = dt.datetime.fromisoformat(contract["budgets"]["wall_clock_deadline"])
        time.sleep(max(0, (deadline - dt.datetime.now(dt.timezone.utc)).total_seconds()) + 0.05)
        rejected = self.retry_attempt(succeeds=False)
        self.assertIn("deadline has passed", rejected.stderr)
        value = self.state()
        self.assertEqual("expired", value["authorization"]["status"])
        self.assertEqual(1, len(value["attempts"]["parser"]))

    def test_concurrent_advisory_attempts_cannot_reuse_one_review(self):
        self.start_retry_run()
        self.retry_attempt()
        self.retry_review()
        arguments = [
            sys.executable,
            str(SCRIPT),
            "attempt",
            "--pr",
            PR,
            "--key",
            "parser",
            "--classification",
            "implementation",
            "--outcome",
            "Apply the new approach.",
            "--evidence",
            "evidence://strategy",
        ]
        processes = [
            subprocess.Popen(
                arguments,
                env=self.environment,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            for _ in range(2)
        ]
        results = [process.communicate(timeout=10) for process in processes]
        self.assertEqual([0, 2], sorted(process.returncode for process in processes))
        self.assertTrue(any("retry-strategy-parser-3" in stderr for _, stderr in results))
        self.assertEqual([1, 2], [a["number"] for a in self.state()["attempts"]["parser"]])

    def test_explicit_hard_mode_still_rejects_reviewed_extra_attempt(self):
        self.start_retry_run(mode="hard")
        self.retry_attempt()
        self.retry_review()
        self.assertIn("attempt budget exhausted", self.retry_attempt(succeeds=False).stderr)
        self.assertEqual(1, len(self.state()["attempts"]["parser"]))

    def test_advisory_mode_preserves_commit_limit(self):
        self.start_retry_run()
        self.retry_attempt()
        self.retry_review()
        self.retry_attempt()
        self.run_state("commit", "--pr", PR, "--sha", "def456", "--summary", "Fix.")
        rejected = self.run_state(
            "commit", "--pr", PR, "--sha", "def789", "--summary", "Another fix.", succeeds=False
        )
        self.assertIn("fix-commit budget exhausted", rejected.stderr)
        self.assertEqual(["def456"], [c["sha"] for c in self.state()["fix_commits"]])

    def test_rejects_invalid_retry_mode_and_unbounded_advisory_contract(self):
        self.initialize()
        self.await_authorization()
        original = self.state()
        cases = [None, True, 1, "soft", [], {}]
        for mode in cases:
            with self.subTest(mode=mode):
                contract = self.contract()
                contract["budgets"]["attempt_limit_mode"] = mode
                path = self.write_json("invalid-contract.json", contract)
                rejected = self.run_state(
                    "approve", "--pr", PR, "--contract", str(path), succeeds=False
                )
                self.assertIn("attempt_limit_mode", rejected.stderr)
                self.assertNotIn("Traceback", rejected.stderr)
                self.assertEqual(original, self.state())
        contract = self.contract()
        contract["budgets"]["attempt_limit_mode"] = "advisory"
        path = self.write_json("unbounded-contract.json", contract)
        rejected = self.run_state("approve", "--pr", PR, "--contract", str(path), succeeds=False)
        self.assertIn("requires a wall-clock deadline", rejected.stderr)
        self.assertEqual(original, self.state())

    def test_requires_snapshot_under_each_attempts_historical_contract(self):
        self.start_retry_run()
        self.retry_attempt()
        self.retry_review()
        self.retry_attempt()
        state_path = Path(self.run_state("path", "--pr", PR).stdout.strip())
        for context in ("current", "archived"):
            with self.subTest(context=context):
                clean = self.state()
                try:
                    value = copy.deepcopy(clean)
                    del value["attempts"]["parser"][1]["strategy_review"]
                    state_path.write_text(json.dumps(value), encoding="utf-8")
                    rejected = self.run_state("show", "--pr", PR, succeeds=False)
                    self.assertIn("requires a retry strategy review snapshot", rejected.stderr)
                    value["attempts"]["parser"][1]["number"] = 1
                    state_path.write_text(json.dumps(value), encoding="utf-8")
                    rejected = self.run_state("show", "--pr", PR, succeeds=False)
                    self.assertIn("cumulative ordinal", rejected.stderr)
                finally:
                    state_path.write_text(json.dumps(clean), encoding="utf-8")
                self.assertEqual(clean, self.state())
            if context == "current":
                self.run_state(
                    "block",
                    "--pr",
                    PR,
                    "--kind",
                    "ESCALATED",
                    "--reason",
                    "Scope decision.",
                    "--evidence",
                    "evidence://decision",
                    "--option",
                    "Renew.",
                    "--recommendation",
                    "Renew.",
                    "--next-action",
                    "Wait.",
                )
                self.run_state(
                    "transition", "--pr", PR, "--state", "PREFLIGHT", "--next-action", "Reconcile."
                )
                self.await_authorization()
                contract = self.contract()
                contract["budgets"]["attempts_per_root_cause"] = 20
                self.authorize(contract)
        self.assertNotIn("attempt_limit_mode", self.state()["authorization"]["contract"]["budgets"])
        self.assertNotIn("strategy_review", self.state()["attempts"]["parser"][0])

    def test_advisory_renewal_preserves_snapshot_free_legacy_attempts(self):
        self.initialize()
        self.await_authorization()
        self.authorize()
        self.run_state("transition", "--pr", PR, "--state", "LOCAL_VERIFY", "--next-action", "Fix.")
        self.retry_attempt()
        self.retry_attempt()
        original_attempts = self.state()["attempts"]
        self.run_state(
            "block",
            "--pr",
            PR,
            "--kind",
            "ESCALATED",
            "--reason",
            "Policy decision.",
            "--evidence",
            "evidence://decision",
            "--option",
            "Renew.",
            "--recommendation",
            "Renew.",
            "--next-action",
            "Wait.",
        )
        self.run_state(
            "transition", "--pr", PR, "--state", "PREFLIGHT", "--next-action", "Reconcile."
        )
        self.await_authorization()
        contract = self.contract()
        contract["budgets"].update(
            attempt_limit_mode="advisory",
            attempts_per_root_cause=1,
            wall_clock_deadline=(
                dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)
            ).isoformat(),
        )
        self.authorize(contract)
        self.run_state("transition", "--pr", PR, "--state", "LOCAL_VERIFY", "--next-action", "Fix.")
        self.assertEqual(original_attempts, self.state()["attempts"])
        self.retry_review(number=3)
        self.retry_attempt()
        self.assertEqual([1, 2, 3], [a["number"] for a in self.state()["attempts"]["parser"]])

    def test_strategy_review_must_not_follow_its_consuming_attempt(self):
        self.start_retry_run()
        self.retry_attempt()
        self.retry_review()
        self.retry_attempt()
        clean = self.state()
        state_path = Path(self.run_state("path", "--pr", PR).stdout.strip())
        attempt = clean["attempts"]["parser"][1]
        consuming_at = dt.datetime.fromisoformat(attempt["recorded_at"].replace("Z", "+00:00"))
        for stamp in (
            (consuming_at + dt.timedelta(microseconds=1)).isoformat(),
            "2999-01-01T00:00:00Z",
        ):
            with self.subTest(stamp=stamp):
                value = copy.deepcopy(clean)
                value["attempts"]["parser"][1]["strategy_review"]["check"]["recorded_at"] = stamp
                state_path.write_text(json.dumps(value), encoding="utf-8")
                rejected = self.run_state("show", "--pr", PR, succeeds=False)
                self.assertIn("between the previous and consuming attempts", rejected.stderr)
        value = copy.deepcopy(clean)
        value["attempts"]["parser"][1]["strategy_review"]["check"]["recorded_at"] = attempt[
            "recorded_at"
        ]
        state_path.write_text(json.dumps(value), encoding="utf-8")
        self.assertEqual(value, self.state())

    def test_future_dated_strategy_check_cannot_authorize_an_attempt(self):
        self.start_retry_run()
        self.retry_attempt()
        self.retry_review()
        value = self.state()
        value["checks"]["retry-strategy-parser-2"]["recorded_at"] = "2999-01-01T00:00:00Z"
        state_path = Path(self.run_state("path", "--pr", PR).stdout.strip())
        state_path.write_text(json.dumps(value), encoding="utf-8")
        self.assertIn(
            "internal strategy review required", self.retry_attempt(succeeds=False).stderr
        )
        self.assertEqual(value, self.state())

    def test_rejects_corrupted_strategy_review_snapshots(self):
        self.start_retry_run()
        self.retry_attempt()
        self.retry_review()
        self.retry_attempt()
        clean = self.state()
        state_path = Path(self.run_state("path", "--pr", PR).stdout.strip())
        for field, replacement in (
            ("check_id", "retry-strategy-another-root-2"),
            ("status", "failed"),
            ("head", "wrong-head"),
            ("authorization_digest", "wrong-digest"),
            ("evidence", []),
            ("recorded_at", clean["attempts"]["parser"][0]["recorded_at"]),
        ):
            with self.subTest(field=field):
                value = copy.deepcopy(clean)
                snapshot = value["attempts"]["parser"][1]["strategy_review"]
                if field == "check_id":
                    snapshot[field] = replacement
                else:
                    snapshot["check"][field] = replacement
                state_path.write_text(json.dumps(value), encoding="utf-8")
                self.assertNotEqual(
                    0, self.run_state("show", "--pr", PR, succeeds=False).returncode
                )
        state_path.write_text(json.dumps(clean), encoding="utf-8")
        self.assertEqual(clean, self.state())

    def test_enforces_attempt_and_commit_budgets(self):
        self.initialize()
        self.await_authorization()
        contract = self.contract()
        contract["budgets"]["attempts_per_root_cause"] = 1
        contract["budgets"]["total_fix_commits"] = 1
        self.authorize(contract)
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Apply a fix.",
        )
        self.run_state(
            "attempt",
            "--pr",
            PR,
            "--key",
            "unit-test-failure",
            "--classification",
            "implementation",
            "--outcome",
            "First fix failed.",
            "--evidence",
            "evidence://first-attempt",
        )
        attempt = self.run_state(
            "attempt",
            "--pr",
            PR,
            "--key",
            "unit-test-failure",
            "--classification",
            "implementation",
            "--outcome",
            "Second fix failed.",
            "--evidence",
            "evidence://second-attempt",
            succeeds=False,
        )
        self.assertIn("attempt budget exhausted", attempt.stderr)

        self.run_state(
            "commit",
            "--pr",
            PR,
            "--sha",
            "def456",
            "--summary",
            "Fix the implementation.",
        )
        commit = self.run_state(
            "commit",
            "--pr",
            PR,
            "--sha",
            "def789",
            "--summary",
            "Another fix.",
            succeeds=False,
        )
        self.assertIn("fix-commit budget exhausted", commit.stderr)

    def test_enforces_deadline_during_active_work(self):
        self.initialize()
        self.await_authorization()
        contract = self.contract()
        deadline = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=1)
        contract["budgets"]["wall_clock_deadline"] = deadline.isoformat().replace("+00:00", "Z")
        self.authorize(contract)
        self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Start before the deadline.",
        )
        time.sleep(1.1)
        rejected = self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "CI_CONVERGENCE",
            "--next-action",
            "Continue after the deadline.",
            succeeds=False,
        )
        self.assertIn("deadline has passed", rejected.stderr)
        self.assertEqual("expired", self.state()["authorization"]["status"])

    def test_enforces_wall_clock_deadline(self):
        self.initialize()
        self.await_authorization()
        contract = self.contract()
        contract["budgets"]["wall_clock_deadline"] = "2000-01-01T00:00:00Z"
        self.authorize(contract)
        rejected = self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "LOCAL_VERIFY",
            "--next-action",
            "Start expired work.",
            succeeds=False,
        )
        self.assertIn("deadline has passed", rejected.stderr)
        self.assertEqual("expired", self.state()["authorization"]["status"])

    def test_rejects_credential_bearing_url(self):
        result = self.run_state(
            "path",
            "--pr",
            "https://user:secret@github.com/owner/repository/pull/123",
            succeeds=False,
        )
        self.assertIn("must not contain credentials", result.stderr)

    def test_rejects_blank_next_actions(self):
        self.initialize()
        transition = self.run_state(
            "transition",
            "--pr",
            PR,
            "--state",
            "AWAITING_AUTHORIZATION",
            "--next-action",
            "   ",
            succeeds=False,
        )
        self.assertIn("next action must be a nonempty string", transition.stderr)
        verdict_path = self.write_json("verdict.json", self.verdict())
        final = self.run_state(
            "pass",
            "--pr",
            PR,
            "--head",
            "abc123",
            "--verdict",
            str(verdict_path),
            "--next-action",
            "   ",
            succeeds=False,
        )
        self.assertIn("next action must be a nonempty string", final.stderr)

    def test_rejects_blank_pass_head(self):
        verdict = self.verdict()
        verdict["head"] = "   "
        verdict_path = self.write_json("verdict.json", verdict)
        rejected = self.run_state(
            "pass",
            "--pr",
            PR,
            "--head",
            "   ",
            "--verdict",
            str(verdict_path),
            succeeds=False,
        )
        self.assertIn("head revision must be a nonempty string", rejected.stderr)

    def test_rejects_query_and_fragment_urls(self):
        for suffix in ("?access_token=secret", "#token=secret"):
            with self.subTest(suffix=suffix):
                result = self.run_state("path", "--pr", f"{PR}{suffix}", succeeds=False)
                self.assertIn("must not contain parameters, a query, or a fragment", result.stderr)

    def test_canonicalizes_equivalent_pull_request_urls(self):
        canonical = self.run_state("path", "--pr", PR).stdout.strip()
        uppercase = self.run_state(
            "path", "--pr", "HTTPS://GITHUB.COM/OWNER/REPOSITORY/pull/123"
        ).stdout.strip()
        default_port = self.run_state(
            "path", "--pr", "https://github.com:443/owner/repository/pull/123/"
        ).stdout.strip()
        www_alias = self.run_state(
            "path", "--pr", "https://www.github.com/owner/repository/pull/123"
        ).stdout.strip()
        trailing_dot = self.run_state(
            "path", "--pr", "https://github.com./owner/repository/pull/123"
        ).stdout.strip()
        github = self.run_state(
            "path", "--pr", "https://github.com/owner/repository/pull/123"
        ).stdout.strip()
        self.assertEqual(canonical, uppercase)
        self.assertEqual(canonical, default_port)
        self.assertEqual(github, www_alias)
        self.assertEqual(github, trailing_dot)

        self.initialize()
        alias_init = self.run_state(
            "init",
            "--pr",
            "https://GITHUB.COM/OWNER/REPOSITORY/pull/123/",
            "--head",
            "def456",
            succeeds=False,
        )
        self.assertIn("state already exists", alias_init.stderr)

    def test_rejects_insecure_pull_request_url(self):
        rejected = self.run_state(
            "path",
            "--pr",
            "http://github.com/owner/repository/pull/123",
            succeeds=False,
        )
        self.assertIn("absolute HTTPS GitHub URL", rejected.stderr)

    def test_rejects_unsupported_host_and_encoded_path(self):
        cases = (
            ("https://example.com/owner/repository/pull/123", "host must be github.com"),
            ("https://github.com/own%65r/repository/pull/123", "must not use percent encoding"),
            ("https://github.com:8443/owner/repository/pull/123", "default HTTPS port"),
        )
        for url, message in cases:
            with self.subTest(url=url):
                rejected = self.run_state("path", "--pr", url, succeeds=False)
                self.assertIn(message, rejected.stderr)

    def test_separates_pull_request_urls(self):
        canonical = self.run_state("path", "--pr", PR).stdout.strip()
        other = self.run_state("path", "--pr", "https://github.com/owner/repository/pull/124").stdout.strip()
        self.assertNotEqual(canonical, other)


if __name__ == "__main__":
    unittest.main()
