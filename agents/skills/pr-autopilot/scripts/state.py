#!/usr/bin/env python3
"""Manage durable, local PR Autopilot run state using only the standard library."""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Iterator
from urllib.parse import urlparse

SCHEMA_VERSION = 1
STATES = {
    "PREFLIGHT",
    "AWAITING_AUTHORIZATION",
    "LOCAL_VERIFY",
    "REVIEW_CONVERGENCE",
    "CI_CONVERGENCE",
    "INTEGRATION_VERIFY",
    "FINAL_VERIFY",
    "TECHNICAL_PASS",
    "BLOCKED",
    "ESCALATED",
    "CANCELLED",
}
TRANSITIONS = {
    "PREFLIGHT": {"AWAITING_AUTHORIZATION", "BLOCKED", "ESCALATED", "CANCELLED"},
    "AWAITING_AUTHORIZATION": {"LOCAL_VERIFY", "CANCELLED"},
    "LOCAL_VERIFY": {"REVIEW_CONVERGENCE", "CI_CONVERGENCE", "BLOCKED", "ESCALATED", "CANCELLED"},
    "REVIEW_CONVERGENCE": {"LOCAL_VERIFY", "CI_CONVERGENCE", "BLOCKED", "ESCALATED", "CANCELLED"},
    "CI_CONVERGENCE": {
        "LOCAL_VERIFY",
        "REVIEW_CONVERGENCE",
        "INTEGRATION_VERIFY",
        "FINAL_VERIFY",
        "BLOCKED",
        "ESCALATED",
        "CANCELLED",
    },
    "INTEGRATION_VERIFY": {
        "LOCAL_VERIFY",
        "CI_CONVERGENCE",
        "FINAL_VERIFY",
        "BLOCKED",
        "ESCALATED",
        "CANCELLED",
    },
    "FINAL_VERIFY": {
        "LOCAL_VERIFY",
        "REVIEW_CONVERGENCE",
        "CI_CONVERGENCE",
        "INTEGRATION_VERIFY",
        "TECHNICAL_PASS",
        "BLOCKED",
        "ESCALATED",
        "CANCELLED",
    },
    "BLOCKED": {"PREFLIGHT", "CANCELLED"},
    "ESCALATED": {"PREFLIGHT", "CANCELLED"},
    "TECHNICAL_PASS": {"PREFLIGHT"},
    "CANCELLED": {"PREFLIGHT"},
}
VERDICTS = {"passed", "failed", "blocked", "inconclusive", "pending"}
WORKER_STATUSES = {"active", "released", "expired"}
NOTIFICATION_STATUSES = {"claimed", "sent", "failed"}
CLASSIFICATIONS = {
    "implementation",
    "test",
    "build_or_static",
    "infrastructure",
    "flaky",
    "dependency",
    "permission",
    "review",
    "unknown",
}
PASS_CATEGORIES = {
    "revision_identity",
    "local_verification",
    "remote_checks",
    "review_state",
    "acceptance_criteria",
    "integration_verification",
    "repository_integrity",
}
CONTRACT_FIELDS = {
    "pull_request",
    "expected_head_branch",
    "ownership",
    "scope",
    "acceptance_criteria",
    "permissions",
    "budgets",
    "integration",
    "always_escalate",
}
PERMISSION_FIELDS = {
    "edit_in_scope",
    "create_commits",
    "normal_push",
    "reply_to_reviews",
    "resolve_addressed_threads",
    "request_rereview",
    "post_pass_notification",
    "run_integration_tests",
    "mutate_test_environment",
    "force_push",
    "merge",
    "enqueue",
    "auto_merge",
}
BUDGET_FIELDS = {"attempts_per_root_cause", "total_fix_commits", "wall_clock_deadline"}
MUTATION_STATES = {"LOCAL_VERIFY", "REVIEW_CONVERGENCE", "CI_CONVERGENCE", "INTEGRATION_VERIFY"}
ACTIVE_WORK_STATES = MUTATION_STATES | {"FINAL_VERIFY"}
RFC3339_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)


def now_datetime() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def now() -> str:
    return now_datetime().isoformat().replace("+00:00", "Z")


def canonical_pr(value: str) -> str:
    value = require_nonempty_string(value, "pull request URL")
    parsed = urlparse(value)
    scheme = parsed.scheme.lower()
    if scheme != "https" or not parsed.netloc or not parsed.path:
        raise ValueError("pull request must be an absolute HTTPS GitHub URL")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("pull request URL must not contain credentials")
    if parsed.query or parsed.fragment or parsed.params:
        raise ValueError("pull request URL must not contain parameters, a query, or a fragment")
    host = parsed.hostname
    if host is None:
        raise ValueError("pull request URL must include a host")
    host = host.lower().rstrip(".")
    if host == "www.github.com":
        host = "github.com"
    if host != "github.com":
        raise ValueError("pull request URL host must be github.com")
    try:
        port = parsed.port
    except ValueError as error:
        raise ValueError("pull request URL has an invalid port") from error
    if port not in {None, 443}:
        raise ValueError("pull request URL must use the default HTTPS port")
    netloc = host
    if "%" in parsed.path:
        raise ValueError("pull request URL path must not use percent encoding")
    match = re.fullmatch(r"/([^/]+)/([^/]+)/pull/([1-9]\d*)/?", parsed.path)
    if match is None:
        raise ValueError("pull request URL must use /OWNER/REPOSITORY/pull/NUMBER")
    owner, repository, number = match.groups()
    path = f"/{owner.lower()}/{repository.lower()}/pull/{number}"
    return parsed._replace(scheme="https", netloc=netloc, path=path, params="").geturl()


def state_root() -> Path:
    base = os.environ.get("XDG_STATE_HOME")
    return Path(base).expanduser() / "pr-autopilot" if base else Path.home() / ".local/state/pr-autopilot"


def state_path(pr: str) -> Path:
    canonical = canonical_pr(pr)
    parsed = urlparse(canonical)
    readable = re.sub(r"[^A-Za-z0-9._-]+", "-", f"{parsed.netloc}{parsed.path}").strip("-")
    digest = hashlib.sha256(canonical.encode()).hexdigest()[:12]
    return state_root() / f"{readable[:100]}-{digest}.json"


@contextlib.contextmanager
def locked(path: Path) -> Iterator[None]:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = path.with_suffix(path.suffix + ".lock")
    with lock_path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
        fcntl.flock(handle, fcntl.LOCK_UN)


def load(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        value = json.load(handle)
    return validate_state(value)


def save(path: Path, value: dict[str, Any]) -> None:
    value["updated_at"] = now()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def append_history(value: dict[str, Any], event: str, details: dict[str, Any]) -> None:
    value.setdefault("history", []).append({"at": now(), "event": event, **details})


def require_exact_fields(
    value: Any, expected: set[str], label: str, optional: set[str] | None = None
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    missing = sorted(expected - value.keys())
    extra = sorted(value.keys() - expected - (optional or set()))
    if missing or extra:
        messages = []
        if missing:
            messages.append(f"missing fields: {', '.join(missing)}")
        if extra:
            messages.append(f"unknown fields: {', '.join(extra)}")
        raise ValueError(f"invalid {label}: " + "; ".join(messages))
    return value


def require_nonempty_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a nonempty string")
    return value


def require_evidence(value: Any, label: str) -> list[str]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"{label} must be a nonempty evidence list")
    if not all(isinstance(item, str) and item.strip() for item in value):
        raise ValueError(f"{label} must contain nonempty strings")
    return value


def parse_deadline(value: str, label: str = "budgets.wall_clock_deadline") -> dt.datetime:
    if not RFC3339_PATTERN.fullmatch(value):
        raise ValueError(f"{label} must be an RFC 3339 timestamp")
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{label} must be an RFC 3339 timestamp") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{label} must include a timezone")
    return parsed.astimezone(dt.timezone.utc)


def document_digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def contract_digest(contract: dict[str, Any]) -> str:
    return document_digest(contract)


def validate_contract(contract: Any, pr: str) -> dict[str, Any]:
    contract = require_exact_fields(contract, CONTRACT_FIELDS, "contract")
    if canonical_pr(contract["pull_request"]) != canonical_pr(pr):
        raise ValueError("contract pull request does not match run pull request")
    require_nonempty_string(contract["expected_head_branch"], "expected_head_branch")
    ownership = require_exact_fields(
        contract["ownership"],
        {"pull_request_author_is_authenticated_user", "head_branch_controlled_by_authenticated_user"},
        "ownership",
    )
    for name, owned in ownership.items():
        if owned is not True:
            raise ValueError(f"ownership.{name} must be true")

    scope = require_exact_fields(contract["scope"], {"summary", "allowed_paths"}, "scope")
    require_nonempty_string(scope["summary"], "scope.summary")
    allowed_paths = scope["allowed_paths"]
    if not isinstance(allowed_paths, list) or not allowed_paths:
        raise ValueError("scope.allowed_paths must be a nonempty list")
    if not all(isinstance(path, str) and path.strip() for path in allowed_paths):
        raise ValueError("scope.allowed_paths must contain nonempty strings")

    criteria = contract["acceptance_criteria"]
    if not isinstance(criteria, list) or not criteria:
        raise ValueError("acceptance_criteria must be a nonempty list")
    criterion_ids: set[str] = set()
    for index, raw_criterion in enumerate(criteria):
        criterion = require_exact_fields(raw_criterion, {"id", "outcome", "evidence"}, f"acceptance_criteria[{index}]")
        criterion_id = require_nonempty_string(criterion["id"], f"acceptance_criteria[{index}].id")
        require_nonempty_string(criterion["outcome"], f"acceptance_criteria[{index}].outcome")
        require_nonempty_string(criterion["evidence"], f"acceptance_criteria[{index}].evidence")
        if criterion_id in criterion_ids:
            raise ValueError(f"duplicate acceptance criterion id: {criterion_id}")
        criterion_ids.add(criterion_id)

    permissions = require_exact_fields(contract["permissions"], PERMISSION_FIELDS, "permissions")
    for name, permission in permissions.items():
        if not isinstance(permission, bool):
            raise ValueError(f"permissions.{name} must be a boolean")
    for prohibited in ("merge", "enqueue", "auto_merge"):
        if permissions[prohibited]:
            raise ValueError(f"permissions.{prohibited} must be false")
    if permissions["mutate_test_environment"] and not permissions["run_integration_tests"]:
        raise ValueError("mutate_test_environment requires run_integration_tests")

    budgets = require_exact_fields(
        contract["budgets"], BUDGET_FIELDS, "budgets", optional={"attempt_limit_mode"}
    )
    mode = budgets.get("attempt_limit_mode", "hard")
    if mode not in ("hard", "advisory"):
        raise ValueError("budgets.attempt_limit_mode must be hard or advisory")
    for name in ("attempts_per_root_cause", "total_fix_commits"):
        budget = budgets[name]
        if isinstance(budget, bool) or not isinstance(budget, int) or budget <= 0:
            raise ValueError(f"budgets.{name} must be a positive integer")
    deadline = budgets["wall_clock_deadline"]
    if mode == "advisory" and deadline is None:
        raise ValueError("advisory attempt_limit_mode requires a wall-clock deadline")
    if deadline is not None:
        require_nonempty_string(deadline, "budgets.wall_clock_deadline")
        parse_deadline(deadline)

    integration = require_exact_fields(contract["integration"], {"required", "recipe"}, "integration")
    if not isinstance(integration["required"], bool):
        raise ValueError("integration.required must be a boolean")
    if integration["required"]:
        require_nonempty_string(integration["recipe"], "integration.recipe")
        if not permissions["run_integration_tests"]:
            raise ValueError("required integration needs run_integration_tests permission")
    elif integration["recipe"] is not None:
        raise ValueError("integration.recipe must be null when integration is not required")

    escalations = contract["always_escalate"]
    if not isinstance(escalations, list) or not escalations:
        raise ValueError("always_escalate must be a nonempty list")
    if not all(isinstance(item, str) and item.strip() for item in escalations):
        raise ValueError("always_escalate must contain nonempty strings")
    return contract


def require_record(value: Any, label: str, fields: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    missing = sorted(fields - value.keys())
    if missing:
        raise ValueError(f"{label} is missing fields: {', '.join(missing)}")
    return value


def validate_authorization_record(value: Any, pr: str, label: str) -> dict[str, Any]:
    record = require_record(
        value,
        label,
        {"status", "approved_at", "approved_for_request_at", "contract_digest", "contract"},
    )
    status = require_nonempty_string(record["status"], f"{label}.status")
    if status not in {"active", "expired"}:
        raise ValueError(f"{label}.status is invalid")
    for field in ("approved_at", "approved_for_request_at", "contract_digest"):
        require_nonempty_string(record[field], f"{label}.{field}")
    if status == "expired":
        for field in ("expired_at", "expiration_reason"):
            require_nonempty_string(record.get(field), f"{label}.{field}")
    validate_contract(record["contract"], pr)
    if contract_digest(record["contract"]) != record["contract_digest"]:
        raise ValueError(f"{label}.contract_digest does not match the contract")
    return record


def validate_pass_verdict(verdict: Any, expected_head: str | None = None) -> dict[str, Any]:
    if not isinstance(verdict, dict):
        raise ValueError("PASS verdict must be a JSON object")
    missing = sorted(PASS_CATEGORIES - verdict.keys())
    extra = sorted(set(verdict) - PASS_CATEGORIES - {"head"})
    if missing or extra:
        messages = []
        if missing:
            messages.append(f"missing categories: {', '.join(missing)}")
        if extra:
            messages.append(f"unknown categories: {', '.join(extra)}")
        raise ValueError("invalid PASS verdict: " + "; ".join(messages))
    head = require_nonempty_string(verdict.get("head"), "PASS verdict head")
    if expected_head is not None and head != expected_head:
        raise ValueError("verdict head does not match --head")
    for category in sorted(PASS_CATEGORIES):
        entry = verdict[category]
        if not isinstance(entry, dict):
            raise ValueError(f"PASS category {category} must be an object")
        status = require_nonempty_string(entry.get("status"), f"PASS category {category} status")
        allowed = {"passed"}
        if category == "integration_verification":
            allowed.add("not_required")
        if status not in allowed:
            raise ValueError(f"PASS category {category} is not satisfied")
        evidence = entry.get("evidence")
        if status == "not_required" and evidence == []:
            continue
        require_evidence(evidence, f"PASS category {category}")
    return verdict


def validate_final_verdict_record(
    value: Any, label: str, known_authorization_digests: set[str], expected_head: str | None = None
) -> dict[str, Any]:
    record = require_exact_fields(
        value, {"authorization_digest", "verdict_digest", "verdict"}, label
    )
    authorization_digest = require_nonempty_string(
        record["authorization_digest"], f"{label}.authorization_digest"
    )
    if authorization_digest not in known_authorization_digests:
        raise ValueError(f"{label}.authorization_digest is unknown")
    validate_pass_verdict(record["verdict"], expected_head=expected_head)
    verdict_digest = require_nonempty_string(record["verdict_digest"], f"{label}.verdict_digest")
    if document_digest(record["verdict"]) != verdict_digest:
        raise ValueError(f"{label}.verdict_digest does not match the verdict")
    return record


def validate_pass_semantics(
    value: dict[str, Any], verdict: dict[str, Any], authorization: dict[str, Any]
) -> None:
    head = require_nonempty_string(value.get("head"), "run state head")
    contract = authorization["contract"]
    if contract["integration"]["required"] and verdict["integration_verification"]["status"] != "passed":
        raise ValueError("required integration verification is not passed")
    for criterion in contract["acceptance_criteria"]:
        criterion_id = criterion["id"]
        recorded = value["acceptance_criteria"].get(criterion_id)
        if not recorded or recorded.get("status") != "passed" or recorded.get("head") != head:
            raise ValueError(f"acceptance criterion {criterion_id} is not passed for the final head")
        if recorded.get("authorization_digest") != authorization["contract_digest"]:
            raise ValueError(f"acceptance criterion {criterion_id} belongs to another contract")
        require_evidence(recorded.get("evidence"), f"acceptance criterion {criterion_id}")
    if any("resumed_at" not in blocker for blocker in value["blockers"]):
        raise ValueError("TECHNICAL_PASS cannot retain unresolved blockers")


def validate_worker_record(value: Any, label: str) -> dict[str, Any]:
    record = require_record(
        value,
        label,
        {
            "worker_id",
            "worktree",
            "run_id",
            "status",
            "claimed_at",
            "heartbeat_at",
            "expires_at",
        },
    )
    for field in ("worker_id", "worktree", "claimed_at", "heartbeat_at", "expires_at"):
        require_nonempty_string(record[field], f"{label}.{field}")
    parse_deadline(record["heartbeat_at"], f"{label}.heartbeat_at")
    parse_deadline(record["expires_at"], f"{label}.expires_at")
    if record["run_id"] is not None:
        require_nonempty_string(record["run_id"], f"{label}.run_id")
    status = require_nonempty_string(record["status"], f"{label}.status")
    if status not in WORKER_STATUSES:
        raise ValueError(f"{label}.status is invalid")
    if status != "active":
        for field in ("released_at", "release_reason"):
            require_nonempty_string(record.get(field), f"{label}.{field}")
    return record


def validate_notification_record(
    value: Any,
    label: str,
    known_authorization_digests: set[str],
    known_verdict_digests: set[str],
) -> dict[str, Any]:
    record = require_record(
        value,
        label,
        {"claim_id", "status", "authorization_digest", "verdict_digest", "claimed_at"},
    )
    for field in ("claim_id", "authorization_digest", "verdict_digest", "claimed_at"):
        require_nonempty_string(record[field], f"{label}.{field}")
    if record["authorization_digest"] not in known_authorization_digests:
        raise ValueError(f"{label}.authorization_digest is unknown")
    if record["verdict_digest"] not in known_verdict_digests:
        raise ValueError(f"{label}.verdict_digest is unknown")
    status = require_nonempty_string(record["status"], f"{label}.status")
    if status not in NOTIFICATION_STATUSES:
        raise ValueError(f"{label}.status is invalid")
    if status != "claimed":
        require_nonempty_string(record.get("completed_at"), f"{label}.completed_at")
        require_nonempty_string(record.get("summary"), f"{label}.summary")
    return record


def validate_result_record(value: Any, label: str) -> None:
    record = require_record(
        value,
        label,
        {"status", "summary", "evidence", "head", "authorization_digest", "recorded_at"},
    )
    status = require_nonempty_string(record["status"], f"{label}.status")
    if status not in VERDICTS:
        raise ValueError(f"{label}.status is invalid")
    for field in ("summary", "head", "recorded_at"):
        require_nonempty_string(record[field], f"{label}.{field}")
    require_nonempty_string(record["authorization_digest"], f"{label}.authorization_digest")
    if not isinstance(record["evidence"], list) or not all(
        isinstance(item, str) and item.strip() for item in record["evidence"]
    ):
        raise ValueError(f"{label}.evidence must contain nonempty strings")
    if status == "passed":
        require_evidence(record["evidence"], f"{label}.evidence")


def retry_strategy_check_id(key: str, number: int) -> str:
    return f"retry-strategy-{key}-{number}"


def validate_retry_strategy(
    review: Any,
    key: str,
    number: int,
    head: str,
    digest: str,
    previous_attempt_at: str,
    consuming_attempt_at: str,
) -> None:
    label = "retry strategy review"
    review = require_exact_fields(review, {"check_id", "check"}, label)
    check = review["check"]
    validate_result_record(check, label)
    if (
        review["check_id"] != retry_strategy_check_id(key, number)
        or check["status"] != "passed"
        or check["head"] != head
        or check["authorization_digest"] != digest
        or parse_deadline(check["recorded_at"], f"{label}.recorded_at")
        <= parse_deadline(previous_attempt_at, "previous attempt recorded_at")
        or parse_deadline(check["recorded_at"], f"{label}.recorded_at")
        > parse_deadline(consuming_attempt_at, "consuming attempt recorded_at")
    ):
        raise ValueError(
            "retry strategy review must fall between the previous and consuming attempts "
            "and match root, number, head, and contract"
        )


def validate_state(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("run state must be a JSON object")
    if value.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"unsupported state schema: {value.get('schema_version')!r}")
    required_types: dict[str, type | tuple[type, ...]] = {
        "pull_request": str,
        "state": str,
        "head": (str, type(None)),
        "authorization": (dict, type(None)),
        "authorization_history": list,
        "authorization_requested_at": (str, type(None)),
        "acceptance_criteria": dict,
        "criterion_history": list,
        "checks": dict,
        "check_history": list,
        "attempts": dict,
        "fix_commits": list,
        "blockers": list,
        "worker_claim": (dict, type(None)),
        "worker_history": list,
        "pass_notification": (dict, type(None)),
        "notification_history": list,
        "next_action": str,
        "created_at": str,
        "updated_at": str,
        "history": list,
    }
    for field, expected_type in required_types.items():
        if field not in value:
            raise ValueError(f"run state is missing required field: {field}")
        if not isinstance(value[field], expected_type):
            raise ValueError(f"run state field {field} has an invalid type")
    pr = value["pull_request"]
    if canonical_pr(pr) != pr:
        raise ValueError("run state pull_request is not canonical")
    if value["state"] not in STATES:
        raise ValueError(f"run state has an unknown state: {value['state']!r}")
    if value["head"] is not None:
        require_nonempty_string(value["head"], "run state head")
    if value["authorization_requested_at"] is not None:
        require_nonempty_string(value["authorization_requested_at"], "authorization_requested_at")
    require_nonempty_string(value["next_action"], "run state next_action")
    for field in ("created_at", "updated_at"):
        require_nonempty_string(value[field], f"run state {field}")

    known_authorization_digests: set[str] = set()
    if value["authorization"] is not None:
        validate_authorization_record(value["authorization"], pr, "authorization")
        known_authorization_digests.add(value["authorization"]["contract_digest"])
    for index, record in enumerate(value["authorization_history"]):
        validate_authorization_record(record, pr, f"authorization_history[{index}]")
        known_authorization_digests.add(record["contract_digest"])
    current_digest = value["authorization"]["contract_digest"] if value["authorization"] else None
    if value["worker_claim"] is not None:
        worker = validate_worker_record(value["worker_claim"], "worker_claim")
        if worker["status"] != "active":
            raise ValueError("worker_claim must be active")
    for index, raw_worker in enumerate(value["worker_history"]):
        worker = validate_worker_record(raw_worker, f"worker_history[{index}]")
        if worker["status"] == "active":
            raise ValueError(f"worker_history[{index}] must be terminal")
    for label in ("acceptance_criteria", "checks"):
        for key, record in value[label].items():
            require_nonempty_string(key, f"{label} key")
            validate_result_record(record, f"{label}.{key}")
            digest = record["authorization_digest"]
            if digest != current_digest:
                raise ValueError(f"{label}.{key}.authorization_digest does not match current authorization")
            if digest not in known_authorization_digests:
                raise ValueError(f"{label}.{key}.authorization_digest is unknown")
    for history_name in ("criterion_history", "check_history"):
        for index, raw_archive in enumerate(value[history_name]):
            label = f"{history_name}[{index}]"
            archive = require_record(raw_archive, label, {"archived_at", "records"})
            require_nonempty_string(archive["archived_at"], f"{label}.archived_at")
            if not isinstance(archive["records"], dict):
                raise ValueError(f"{label}.records must be an object")
            for key, record in archive["records"].items():
                require_nonempty_string(key, f"{label}.records key")
                validate_result_record(record, f"{label}.records.{key}")
                if record["authorization_digest"] not in known_authorization_digests:
                    raise ValueError(f"{label}.records.{key}.authorization_digest is unknown")
    contracts_by_digest = {
        record["contract_digest"]: record["contract"]
        for record in value["authorization_history"]
        + ([value["authorization"]] if value["authorization"] is not None else [])
    }
    for key, records in value["attempts"].items():
        require_nonempty_string(key, "attempt key")
        if not isinstance(records, list):
            raise ValueError(f"attempts.{key} must be a list")
        for index, raw_record in enumerate(records):
            label = f"attempts.{key}[{index}]"
            record = require_record(
                raw_record,
                label,
                {
                    "number",
                    "classification",
                    "outcome",
                    "evidence",
                    "head",
                    "authorization_digest",
                    "recorded_at",
                },
            )
            if isinstance(record["number"], bool) or not isinstance(record["number"], int) or record["number"] <= 0:
                raise ValueError(f"{label}.number must be a positive integer")
            if record["number"] != index + 1:
                raise ValueError(f"{label}.number must match its cumulative ordinal")
            classification = require_nonempty_string(record["classification"], f"{label}.classification")
            if classification not in CLASSIFICATIONS:
                raise ValueError(f"{label}.classification is invalid")
            for field in ("outcome", "head", "authorization_digest", "recorded_at"):
                require_nonempty_string(record[field], f"{label}.{field}")
            if record["authorization_digest"] not in known_authorization_digests:
                raise ValueError(f"{label}.authorization_digest is unknown")
            require_evidence(record["evidence"], f"{label}.evidence")
            budgets = contracts_by_digest[record["authorization_digest"]]["budgets"]
            if (
                budgets.get("attempt_limit_mode", "hard") == "advisory"
                and record["number"] > budgets["attempts_per_root_cause"]
                and "strategy_review" not in record
            ):
                raise ValueError(f"{label} requires a retry strategy review snapshot")
            if "strategy_review" in record:
                if index == 0:
                    raise ValueError(f"{label}.strategy_review requires a previous attempt")
                validate_retry_strategy(
                    record["strategy_review"],
                    key,
                    record["number"],
                    record["head"],
                    record["authorization_digest"],
                    records[index - 1]["recorded_at"],
                    record["recorded_at"],
                )
    for index, raw_record in enumerate(value["fix_commits"]):
        label = f"fix_commits[{index}]"
        record = require_record(
            raw_record,
            label,
            {"number", "sha", "summary", "authorization_digest", "recorded_at"},
        )
        if isinstance(record["number"], bool) or not isinstance(record["number"], int) or record["number"] <= 0:
            raise ValueError(f"{label}.number must be a positive integer")
        for field in ("sha", "summary", "authorization_digest", "recorded_at"):
            require_nonempty_string(record[field], f"{label}.{field}")
        if record["authorization_digest"] not in known_authorization_digests:
            raise ValueError(f"{label}.authorization_digest is unknown")
    for index, raw_record in enumerate(value["blockers"]):
        label = f"blockers[{index}]"
        record = require_record(
            raw_record,
            label,
            {
                "kind",
                "reason",
                "evidence",
                "options",
                "recommendation",
                "head",
                "authorization_digest",
                "recorded_at",
            },
        )
        kind = require_nonempty_string(record["kind"], f"{label}.kind")
        if kind not in {"BLOCKED", "ESCALATED"}:
            raise ValueError(f"{label}.kind is invalid")
        for field in ("reason", "recommendation", "recorded_at"):
            require_nonempty_string(record[field], f"{label}.{field}")
        for field in ("head", "authorization_digest"):
            if record[field] is not None:
                require_nonempty_string(record[field], f"{label}.{field}")
        require_evidence(record["evidence"], f"{label}.evidence")
        require_evidence(record["options"], f"{label}.options")
        if record["authorization_digest"] is not None and record["authorization_digest"] not in known_authorization_digests:
            raise ValueError(f"{label}.authorization_digest is unknown")
        if "resumed_at" in record:
            require_nonempty_string(record["resumed_at"], f"{label}.resumed_at")
    unresolved_blockers = [blocker for blocker in value["blockers"] if "resumed_at" not in blocker]
    if value["state"] in {"BLOCKED", "ESCALATED"}:
        if not unresolved_blockers or any(
            blocker["kind"] != value["state"] for blocker in unresolved_blockers
        ):
            raise ValueError(f"run state {value['state']} requires only unresolved matching blockers")
    elif unresolved_blockers:
        raise ValueError("unresolved blockers are only valid in a matching stopped state")
    for index, record in enumerate(value["history"]):
        record = require_record(record, f"history[{index}]", {"at", "event"})
        require_nonempty_string(record["at"], f"history[{index}].at")
        require_nonempty_string(record["event"], f"history[{index}].event")
    known_verdict_digests: set[str] = set()
    current_final_record = None
    if value["state"] == "TECHNICAL_PASS":
        if value["head"] is None:
            raise ValueError("TECHNICAL_PASS requires a head revision")
        if "final_verdict" not in value:
            raise ValueError("TECHNICAL_PASS requires a final_verdict")
        current_final_record = validate_final_verdict_record(
            value["final_verdict"], "final_verdict", known_authorization_digests, expected_head=value["head"]
        )
        known_verdict_digests.add(current_final_record["verdict_digest"])
        if value["authorization"] is None or value["authorization"]["status"] != "expired":
            raise ValueError("TECHNICAL_PASS requires expired authorization")
        if current_final_record["authorization_digest"] != value["authorization"]["contract_digest"]:
            raise ValueError("final_verdict belongs to another authorization")
        validate_pass_semantics(value, current_final_record["verdict"], value["authorization"])
    elif "final_verdict" in value:
        current_final_record = validate_final_verdict_record(
            value["final_verdict"], "final_verdict", known_authorization_digests, expected_head=value["head"]
        )
        known_verdict_digests.add(current_final_record["verdict_digest"])
    if "final_verdict_history" in value:
        if not isinstance(value["final_verdict_history"], list):
            raise ValueError("final_verdict_history must be a list")
        for index, verdict in enumerate(value["final_verdict_history"]):
            try:
                record = validate_final_verdict_record(
                    verdict, f"final_verdict_history[{index}]", known_authorization_digests
                )
                known_verdict_digests.add(record["verdict_digest"])
            except ValueError as error:
                raise ValueError(f"invalid final_verdict_history[{index}]: {error}") from error
    for index, raw_notification in enumerate(value["notification_history"]):
        validate_notification_record(
            raw_notification,
            f"notification_history[{index}]",
            known_authorization_digests,
            known_verdict_digests,
        )
    if value["pass_notification"] is not None:
        notification = validate_notification_record(
            value["pass_notification"],
            "pass_notification",
            known_authorization_digests,
            known_verdict_digests,
        )
        if value["state"] != "TECHNICAL_PASS":
            raise ValueError("pass_notification is only valid for TECHNICAL_PASS")
        if value["authorization"] is None or notification["authorization_digest"] != value["authorization"]["contract_digest"]:
            raise ValueError("pass_notification belongs to another authorization")
        if current_final_record is None or notification["verdict_digest"] != current_final_record["verdict_digest"]:
            raise ValueError("pass_notification belongs to another final verdict")
        if not value["authorization"]["contract"]["permissions"]["post_pass_notification"]:
            raise ValueError("pass_notification is not authorized by the final contract")
    return value


def active_authorization(value: dict[str, Any]) -> dict[str, Any] | None:
    authorization = value.get("authorization")
    if isinstance(authorization, dict) and authorization.get("status") == "active":
        return authorization
    return None


def expire_authorization(value: dict[str, Any], reason: str) -> None:
    authorization = active_authorization(value)
    if authorization is not None:
        authorization["status"] = "expired"
        authorization["expired_at"] = now()
        authorization["expiration_reason"] = reason


def archive_authorization(value: dict[str, Any]) -> None:
    authorization = value.get("authorization")
    if authorization is not None:
        value.setdefault("authorization_history", []).append(authorization)
        value["authorization"] = None


def require_active_authorization(value: dict[str, Any], path: Path) -> dict[str, Any]:
    authorization = active_authorization(value)
    if authorization is None:
        raise ValueError("operation requires an active contract")
    deadline = authorization["contract"]["budgets"]["wall_clock_deadline"]
    if deadline is not None and now_datetime() >= parse_deadline(deadline):
        expire_authorization(value, "wall-clock deadline reached")
        append_history(value, "authorization_expired", {"reason": "wall-clock deadline reached"})
        save(path, value)
        raise ValueError("authorization wall-clock deadline has passed")
    return authorization


def lease_expiry(seconds: int) -> str:
    return (now_datetime() + dt.timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


def require_positive_seconds(value: int) -> int:
    if value <= 0:
        raise ValueError("lease seconds must be positive")
    return value


def command_worker_claim(args: argparse.Namespace) -> None:
    path = state_path(args.pr)
    worker_id = require_nonempty_string(args.worker_id, "worker id")
    worktree = require_nonempty_string(args.worktree, "worker worktree")
    seconds = require_positive_seconds(args.lease_seconds)
    with locked(path):
        value = load(path)
        require_active_authorization(value, path)
        existing = value["worker_claim"]
        if existing is not None:
            if now_datetime() < parse_deadline(existing["expires_at"], "worker_claim.expires_at"):
                raise ValueError("an active background worker already owns this run")
            raise ValueError(
                "the worker lease expired; verify the run is not live, then use worker-release before reclaiming"
            )
        timestamp = now()
        value["worker_claim"] = {
            "worker_id": worker_id,
            "worktree": worktree,
            "run_id": None,
            "status": "active",
            "claimed_at": timestamp,
            "heartbeat_at": timestamp,
            "expires_at": lease_expiry(seconds),
        }
        append_history(value, "worker_claimed", {"worker_id": worker_id})
        save(path, value)


def command_worker_attach(args: argparse.Namespace) -> None:
    path = state_path(args.pr)
    worker_id = require_nonempty_string(args.worker_id, "worker id")
    run_id = require_nonempty_string(args.run_id, "background run id")
    with locked(path):
        value = load(path)
        worker = value["worker_claim"]
        if worker is None or worker["worker_id"] != worker_id:
            raise ValueError("background worker claim does not match")
        if worker["run_id"] is not None:
            raise ValueError("background worker already has a run ID")
        worker["run_id"] = run_id
        append_history(value, "worker_attached", {"worker_id": worker_id, "run_id": run_id})
        save(path, value)


def command_worker_heartbeat(args: argparse.Namespace) -> None:
    path = state_path(args.pr)
    worker_id = require_nonempty_string(args.worker_id, "worker id")
    seconds = require_positive_seconds(args.lease_seconds)
    with locked(path):
        value = load(path)
        worker = value["worker_claim"]
        if worker is None or worker["worker_id"] != worker_id:
            raise ValueError("background worker claim does not match")
        timestamp = now()
        worker["heartbeat_at"] = timestamp
        worker["expires_at"] = lease_expiry(seconds)
        save(path, value)


def command_worker_release(args: argparse.Namespace) -> None:
    path = state_path(args.pr)
    worker_id = require_nonempty_string(args.worker_id, "worker id")
    reason = require_nonempty_string(args.reason, "worker release reason")
    with locked(path):
        value = load(path)
        worker = value["worker_claim"]
        if worker is None or worker["worker_id"] != worker_id:
            raise ValueError("background worker claim does not match")
        worker["status"] = "released"
        worker["released_at"] = now()
        worker["release_reason"] = reason
        value["worker_history"].append(worker)
        value["worker_claim"] = None
        append_history(value, "worker_released", {"worker_id": worker_id, "reason": reason})
        save(path, value)


def command_notification_claim(args: argparse.Namespace) -> None:
    raise ValueError(
        "PASS notifications are disabled; report technical PASS in the invoking chat"
    )


def command_notification_complete(args: argparse.Namespace) -> None:
    raise ValueError(
        "PASS notifications are disabled; historical notification state is read-only"
    )


def resume_plan(value: dict[str, Any], observed_head: str, worker_status: str) -> dict[str, Any]:
    timestamp = now_datetime()
    authorization = active_authorization(value)
    budget = authorization["contract"]["budgets"] if authorization else None
    deadline = budget["wall_clock_deadline"] if budget else None
    deadline_passed = deadline is not None and timestamp >= parse_deadline(deadline)
    worker = value["worker_claim"]
    result = {
        "state": value["state"],
        "stored_head": value.get("head"),
        "observed_head": observed_head,
        "authorization_active": authorization is not None and not deadline_passed,
        "authorization_digest": authorization["contract_digest"] if authorization else None,
        "deadline": deadline,
        "fix_commits_remaining": (
            max(0, budget["total_fix_commits"] - len(value["fix_commits"]))
            if budget
            else None
        ),
        "worker": worker,
        "worker_lease_expired": (
            timestamp >= parse_deadline(worker["expires_at"], "worker_claim.expires_at")
            if worker
            else None
        ),
    }

    def decision(owner: str, action: str, reason: str) -> dict[str, Any]:
        return {**result, "owner": owner, "action": action, "reason": reason}

    head_changed = value.get("head") != observed_head
    if value["state"] == "TECHNICAL_PASS":
        if head_changed:
            return decision(
                "parent",
                "reconcile_terminal_changed_head",
                "the remote head changed after technical PASS was recorded",
            )
        return decision("parent", "report_technical_pass", "technical PASS is already recorded")
    if value["state"] in {"BLOCKED", "ESCALATED", "CANCELLED"}:
        return decision("human", "review_stop_record", "the prior run stopped explicitly")
    if authorization is None:
        return decision("human", "request_authorization", "no active contract remains")
    if deadline_passed:
        return decision("human", "request_authorization", "the approved deadline elapsed")
    if worker is not None:
        if worker["run_id"] is None:
            return decision(
                "parent",
                "inspect_subagent_fleet",
                "a worker was claimed but its launch result was not attached",
            )
        if worker_status == "running":
            if head_changed:
                return decision(
                    "parent",
                    "resume_worker_for_changed_head",
                    "the live retained worker must reconcile the changed remote head",
                )
            return decision(
                "parent", "resume_or_wait_existing_worker", "the retained worker is still live"
            )
        if worker_status == "unknown":
            return decision(
                "parent",
                "inspect_worker_status",
                "worker liveness must be established before recovery",
            )
        return decision(
            "parent",
            "reconcile_finished_worker",
            f"the attached worker is {worker_status}; inspect partial work before releasing its claim",
        )
    if head_changed:
        return decision(
            "parent",
            "reconcile_changed_head",
            "the authoritative remote head differs from the stored candidate",
        )
    if value["state"] == "AWAITING_AUTHORIZATION":
        return decision(
            "parent",
            "enter_local_verify",
            "the contract is active but the convergence state has not started",
        )
    return decision("parent", "claim_and_launch_worker", "no worker owns the active run")


def command_resume_plan(args: argparse.Namespace) -> None:
    path = state_path(args.pr)
    observed_head = require_nonempty_string(args.observed_head, "observed head")
    with locked(path):
        value = load(path)
        print(
            json.dumps(
                resume_plan(value, observed_head, args.worker_status),
                indent=2,
                sort_keys=True,
            )
        )


def command_path(args: argparse.Namespace) -> None:
    print(state_path(args.pr))


def command_init(args: argparse.Namespace) -> None:
    pr = canonical_pr(args.pr)
    path = state_path(pr)
    with locked(path):
        if path.exists():
            raise ValueError(f"state already exists: {path}")
        timestamp = now()
        head = require_nonempty_string(args.head, "head revision") if args.head is not None else None
        value: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "pull_request": pr,
            "state": "PREFLIGHT",
            "head": head,
            "authorization": None,
            "authorization_history": [],
            "authorization_requested_at": None,
            "acceptance_criteria": {},
            "criterion_history": [],
            "checks": {},
            "check_history": [],
            "attempts": {},
            "fix_commits": [],
            "blockers": [],
            "worker_claim": None,
            "worker_history": [],
            "pass_notification": None,
            "notification_history": [],
            "next_action": "Reconcile authoritative pull request state.",
            "created_at": timestamp,
            "updated_at": timestamp,
            "history": [],
        }
        append_history(value, "initialized", {"head": head})
        save(path, value)
    print(path)


def command_show(args: argparse.Namespace) -> None:
    path = state_path(args.pr)
    with locked(path):
        print(json.dumps(load(path), indent=2, sort_keys=True))


def command_approve(args: argparse.Namespace) -> None:
    path = state_path(args.pr)
    contract_path = Path(args.contract).expanduser()
    with contract_path.open(encoding="utf-8") as handle:
        contract = validate_contract(json.load(handle), args.pr)
    if contract["permissions"]["post_pass_notification"]:
        raise ValueError(
            "post_pass_notification is disabled; Autopilot reports only in the invoking chat"
        )
    with locked(path):
        value = load(path)
        if value["state"] != "AWAITING_AUTHORIZATION":
            raise ValueError("authorization can only be recorded from AWAITING_AUTHORIZATION")
        if value.get("authorization") is not None:
            raise ValueError("authorization has already been recorded for this request")
        requested_at = value.get("authorization_requested_at")
        if not requested_at:
            raise ValueError("authorization approval has no matching request")
        digest = contract_digest(contract)
        value["authorization"] = {
            "status": "active",
            "approved_at": now(),
            "approved_for_request_at": requested_at,
            "contract_digest": digest,
            "contract": contract,
        }
        append_history(value, "authorization_approved", {"contract_digest": digest})
        save(path, value)


def command_transition(args: argparse.Namespace) -> None:
    path = state_path(args.pr)
    next_action = require_nonempty_string(args.next_action, "next action")
    with locked(path):
        value = load(path)
        current = value["state"]
        target = args.state
        if target not in STATES:
            raise ValueError(f"unknown state: {target}")
        if target not in TRANSITIONS[current]:
            raise ValueError(f"invalid transition: {current} -> {target}")
        if target in {"BLOCKED", "ESCALATED"}:
            raise ValueError("record BLOCKED or ESCALATED with the block command")
        if target in ACTIVE_WORK_STATES:
            authorization = require_active_authorization(value, path)
            if authorization.get("approved_for_request_at") != value.get("authorization_requested_at"):
                raise ValueError("active contract does not match the latest authorization request")
        if target == "TECHNICAL_PASS":
            raise ValueError("record TECHNICAL_PASS with the pass command")
        old_head = value.get("head")
        if args.head is not None:
            value["head"] = require_nonempty_string(args.head, "head revision")
        if current == "TECHNICAL_PASS":
            if value.get("final_verdict") is not None:
                value.setdefault("final_verdict_history", []).append(value.pop("final_verdict"))
            if value.get("pass_notification") is not None:
                value["notification_history"].append(value["pass_notification"])
                value["pass_notification"] = None
        if target == "AWAITING_AUTHORIZATION":
            expire_authorization(value, "new authorization requested")
            archive_authorization(value)
            for collection, history_name in (
                ("acceptance_criteria", "criterion_history"),
                ("checks", "check_history"),
            ):
                if value[collection]:
                    value[history_name].append({"archived_at": now(), "records": value[collection]})
                    value[collection] = {}
            value["authorization_requested_at"] = now()
        elif target == "CANCELLED":
            expire_authorization(value, "run cancelled")
        if current in {"BLOCKED", "ESCALATED"}:
            resumed_at = now()
            for blocker in value["blockers"]:
                if "resumed_at" not in blocker:
                    blocker["resumed_at"] = resumed_at
        value["state"] = target
        value["next_action"] = next_action
        append_history(
            value,
            "transition",
            {"from": current, "to": target, "head_before": old_head, "head_after": value.get("head")},
        )
        save(path, value)


def command_block(args: argparse.Namespace) -> None:
    path = state_path(args.pr)
    reason = require_nonempty_string(args.reason, "blocker reason")
    evidence = require_evidence(args.evidence, "blocker evidence")
    options = require_evidence(args.option, "blocker options")
    recommendation = require_nonempty_string(args.recommendation, "blocker recommendation")
    next_action = require_nonempty_string(args.next_action, "next action")
    with locked(path):
        value = load(path)
        current = value["state"]
        target = args.kind
        if target not in TRANSITIONS[current]:
            raise ValueError(f"invalid transition: {current} -> {target}")
        authorization = active_authorization(value)
        head = value.get("head")
        value["blockers"].append(
            {
                "kind": target,
                "reason": reason,
                "evidence": evidence,
                "options": options,
                "recommendation": recommendation,
                "head": head,
                "authorization_digest": authorization["contract_digest"] if authorization else None,
                "recorded_at": now(),
            }
        )
        expire_authorization(value, f"run entered {target}")
        value["state"] = target
        value["next_action"] = next_action
        append_history(value, "blocker_recorded", {"from": current, "to": target})
        save(path, value)


def record_verdict(args: argparse.Namespace, collection: str) -> None:
    path = state_path(args.pr)
    record_id = require_nonempty_string(args.id, "verdict id")
    summary = require_nonempty_string(args.summary, "verdict summary")
    with locked(path):
        value = load(path)
        head = args.head if args.head is not None else value.get("head")
        if head is None:
            raise ValueError("a verdict requires a head revision")
        head = require_nonempty_string(head, "head revision")
        evidence = args.evidence
        if evidence and not all(item.strip() for item in evidence):
            raise ValueError("evidence references must be nonempty strings")
        authorization = require_active_authorization(value, path)
        authorization_digest = authorization["contract_digest"]
        if args.status == "passed":
            require_evidence(evidence, "passed verdict evidence")
        item = {
            "status": args.status,
            "summary": summary,
            "evidence": evidence,
            "head": head,
            "authorization_digest": authorization_digest,
            "recorded_at": now(),
        }
        value[collection][record_id] = item
        append_history(value, f"{collection}_recorded", {"id": record_id, "status": args.status})
        save(path, value)


def command_attempt(args: argparse.Namespace) -> None:
    path = state_path(args.pr)
    with locked(path):
        value = load(path)
        if value["state"] not in MUTATION_STATES:
            raise ValueError(f"remediation attempts are not allowed in state {value['state']}")
        authorization = require_active_authorization(value, path)
        key = require_nonempty_string(args.key, "attempt key")
        outcome = require_nonempty_string(args.outcome, "attempt outcome")
        evidence = require_evidence(args.evidence, "attempt evidence")
        attempts = value["attempts"].setdefault(key, [])
        budgets = authorization["contract"]["budgets"]
        limit = budgets["attempts_per_root_cause"]
        mode = budgets.get("attempt_limit_mode", "hard")
        head = require_nonempty_string(
            args.head if args.head is not None else value.get("head"), "head revision"
        )
        attempt_at = now()
        review = None
        if len(attempts) >= limit:
            if mode == "hard":
                raise ValueError(f"attempt budget exhausted for root cause: {key}")
            check_id = retry_strategy_check_id(key, len(attempts) + 1)
            review = {"check_id": check_id, "check": value["checks"].get(check_id)}
            try:
                if head != value.get("head"):
                    raise ValueError("retry strategy review requires the current run head")
                validate_retry_strategy(
                    review,
                    key,
                    len(attempts) + 1,
                    head,
                    authorization["contract_digest"],
                    attempts[-1]["recorded_at"],
                    attempt_at,
                )
            except ValueError as error:
                raise ValueError(
                    f"internal strategy review required: record a fresh passed check {check_id} "
                    "for this head and contract; parent handles this gate without human reapproval"
                ) from error
        record = {
            "number": len(attempts) + 1,
            "classification": args.classification,
            "outcome": outcome,
            "evidence": evidence,
            "head": head,
            "authorization_digest": authorization["contract_digest"],
            "recorded_at": attempt_at,
        }
        if review is not None:
            record["strategy_review"] = review
        attempts.append(record)
        append_history(value, "attempt_recorded", {"key": key, "number": len(attempts)})
        save(path, value)
        if mode == "advisory" and len(attempts) >= limit:
            print(
                json.dumps(
                    {
                        "action": "strategy_review",
                        "root_cause": key,
                        "next_attempt": len(attempts) + 1,
                        "check_id": retry_strategy_check_id(key, len(attempts) + 1),
                    }
                )
            )


def command_commit(args: argparse.Namespace) -> None:
    path = state_path(args.pr)
    with locked(path):
        value = load(path)
        if value["state"] not in MUTATION_STATES:
            raise ValueError(f"fix commits are not allowed in state {value['state']}")
        authorization = require_active_authorization(value, path)
        if not authorization["contract"]["permissions"]["create_commits"]:
            raise ValueError("the active contract does not authorize commits")
        commits = value["fix_commits"]
        if any(commit["sha"] == args.sha for commit in commits):
            raise ValueError(f"fix commit is already recorded: {args.sha}")
        limit = authorization["contract"]["budgets"]["total_fix_commits"]
        if len(commits) >= limit:
            raise ValueError("total fix-commit budget exhausted")
        commits.append(
            {
                "number": len(commits) + 1,
                "sha": require_nonempty_string(args.sha, "commit sha"),
                "summary": require_nonempty_string(args.summary, "commit summary"),
                "authorization_digest": authorization["contract_digest"],
                "recorded_at": now(),
            }
        )
        append_history(value, "fix_commit_recorded", {"sha": args.sha, "number": len(commits)})
        save(path, value)


def command_pass(args: argparse.Namespace) -> None:
    path = state_path(args.pr)
    head = require_nonempty_string(args.head, "head revision")
    next_action = require_nonempty_string(args.next_action, "next action")
    verdict_path = Path(args.verdict).expanduser()
    with verdict_path.open(encoding="utf-8") as handle:
        verdict = validate_pass_verdict(json.load(handle), expected_head=head)
    with locked(path):
        value = load(path)
        if value["state"] != "FINAL_VERIFY":
            raise ValueError("TECHNICAL_PASS can only be recorded from FINAL_VERIFY")
        authorization = require_active_authorization(value, path)
        if value.get("head") != head:
            raise ValueError("stored final-verification head does not match --head")
        validate_pass_semantics(value, verdict, authorization)
        value["state"] = "TECHNICAL_PASS"
        value["next_action"] = next_action
        value["final_verdict"] = {
            "authorization_digest": authorization["contract_digest"],
            "verdict_digest": document_digest(verdict),
            "verdict": verdict,
        }
        expire_authorization(value, "technical PASS reached")
        append_history(value, "technical_pass_recorded", {"head": head})
        save(path, value)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    path_parser = subparsers.add_parser("path", help="print the state path for a pull request")
    path_parser.add_argument("--pr", required=True)
    path_parser.set_defaults(func=command_path)

    init_parser = subparsers.add_parser("init", help="initialize a run")
    init_parser.add_argument("--pr", required=True)
    init_parser.add_argument("--head")
    init_parser.set_defaults(func=command_init)

    show_parser = subparsers.add_parser("show", help="show a run")
    show_parser.add_argument("--pr", required=True)
    show_parser.set_defaults(func=command_show)

    resume_parser = subparsers.add_parser(
        "resume-plan", help="report the safe owner and next recovery action without mutation"
    )
    resume_parser.add_argument("--pr", required=True)
    resume_parser.add_argument(
        "--observed-head",
        required=True,
        help="current remote head fetched from GitHub by the caller",
    )
    resume_parser.add_argument(
        "--worker-status",
        choices=("unknown", "running", "finished", "failed", "not_found"),
        default="unknown",
        help="authoritative attached subagent status, when known",
    )
    resume_parser.set_defaults(func=command_resume_plan)

    approve_parser = subparsers.add_parser("approve", help="record an approved JSON contract")
    approve_parser.add_argument("--pr", required=True)
    approve_parser.add_argument("--contract", required=True)
    approve_parser.set_defaults(func=command_approve)

    worker_claim_parser = subparsers.add_parser("worker-claim", help="claim the background worker lease")
    worker_claim_parser.add_argument("--pr", required=True)
    worker_claim_parser.add_argument("--worker-id", required=True)
    worker_claim_parser.add_argument("--worktree", required=True)
    worker_claim_parser.add_argument("--lease-seconds", required=True, type=int)
    worker_claim_parser.set_defaults(func=command_worker_claim)

    worker_attach_parser = subparsers.add_parser("worker-attach", help="attach a background run ID")
    worker_attach_parser.add_argument("--pr", required=True)
    worker_attach_parser.add_argument("--worker-id", required=True)
    worker_attach_parser.add_argument("--run-id", required=True)
    worker_attach_parser.set_defaults(func=command_worker_attach)

    worker_heartbeat_parser = subparsers.add_parser("worker-heartbeat", help="renew the worker lease")
    worker_heartbeat_parser.add_argument("--pr", required=True)
    worker_heartbeat_parser.add_argument("--worker-id", required=True)
    worker_heartbeat_parser.add_argument("--lease-seconds", required=True, type=int)
    worker_heartbeat_parser.set_defaults(func=command_worker_heartbeat)

    worker_release_parser = subparsers.add_parser("worker-release", help="release the worker lease")
    worker_release_parser.add_argument("--pr", required=True)
    worker_release_parser.add_argument("--worker-id", required=True)
    worker_release_parser.add_argument("--reason", required=True)
    worker_release_parser.set_defaults(func=command_worker_release)

    notification_claim_parser = subparsers.add_parser(
        "notification-claim", help="reject legacy external PASS notifications"
    )
    notification_claim_parser.add_argument("--pr", required=True)
    notification_claim_parser.add_argument("--claim-id", required=True)
    notification_claim_parser.set_defaults(func=command_notification_claim)

    notification_complete_parser = subparsers.add_parser(
        "notification-complete", help="reject legacy external PASS notification updates"
    )
    notification_complete_parser.add_argument("--pr", required=True)
    notification_complete_parser.add_argument("--claim-id", required=True)
    notification_complete_parser.add_argument("--status", required=True, choices=("sent", "failed"))
    notification_complete_parser.add_argument("--summary", required=True)
    notification_complete_parser.set_defaults(func=command_notification_complete)

    transition_parser = subparsers.add_parser("transition", help="move a run to another state")
    transition_parser.add_argument("--pr", required=True)
    transition_parser.add_argument("--state", required=True, choices=sorted(STATES))
    transition_parser.add_argument("--head")
    transition_parser.add_argument("--next-action", required=True)
    transition_parser.set_defaults(func=command_transition)

    block_parser = subparsers.add_parser("block", help="record evidence and stop a run")
    block_parser.add_argument("--pr", required=True)
    block_parser.add_argument("--kind", required=True, choices=("BLOCKED", "ESCALATED"))
    block_parser.add_argument("--reason", required=True)
    block_parser.add_argument("--evidence", action="append", required=True)
    block_parser.add_argument("--option", action="append", required=True)
    block_parser.add_argument("--recommendation", required=True)
    block_parser.add_argument("--next-action", required=True)
    block_parser.set_defaults(func=command_block)

    for name, collection, help_text in (
        ("check", "checks", "record a check verdict"),
        ("criterion", "acceptance_criteria", "record an acceptance-criterion verdict"),
    ):
        verdict_parser = subparsers.add_parser(name, help=help_text)
        verdict_parser.add_argument("--pr", required=True)
        verdict_parser.add_argument("--id", required=True)
        verdict_parser.add_argument("--status", required=True, choices=sorted(VERDICTS))
        verdict_parser.add_argument("--summary", required=True)
        verdict_parser.add_argument("--evidence", action="append", default=[])
        verdict_parser.add_argument("--head")
        verdict_parser.set_defaults(func=lambda args, selected=collection: record_verdict(args, selected))

    attempt_parser = subparsers.add_parser("attempt", help="record a remediation attempt")
    attempt_parser.add_argument("--pr", required=True)
    attempt_parser.add_argument("--key", required=True)
    attempt_parser.add_argument("--classification", required=True, choices=sorted(CLASSIFICATIONS))
    attempt_parser.add_argument("--outcome", required=True)
    attempt_parser.add_argument("--evidence", action="append", required=True)
    attempt_parser.add_argument("--head")
    attempt_parser.set_defaults(func=command_attempt)

    commit_parser = subparsers.add_parser("commit", help="record an authorized fix commit")
    commit_parser.add_argument("--pr", required=True)
    commit_parser.add_argument("--sha", required=True)
    commit_parser.add_argument("--summary", required=True)
    commit_parser.set_defaults(func=command_commit)

    pass_parser = subparsers.add_parser("pass", help="record a complete technical PASS verdict")
    pass_parser.add_argument("--pr", required=True)
    pass_parser.add_argument("--head", required=True)
    pass_parser.add_argument("--verdict", required=True)
    pass_parser.add_argument("--next-action", default="Return control for the merge decision.")
    pass_parser.set_defaults(func=command_pass)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        args.func(args)
    except (FileNotFoundError, json.JSONDecodeError, KeyError, ValueError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
