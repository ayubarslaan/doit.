"""Code judges inspired by the Giftshop eval dimensions; no model calls."""
from dataclasses import dataclass, field

from app.services.intelligence import recognize_intent


@dataclass
class JudgeResult:
    case_id: str
    passed: bool
    dimensions: dict[str, bool] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)


def judge_routing(case: dict) -> JudgeResult:
    actual = recognize_intent(case["request"], previous_capability=case.get("previous_capability")).intent
    expected = case["expected_intent"]
    passed = actual == expected
    return JudgeResult(case["id"], passed, {"intent_routing": passed}, [] if passed else [f"Expected {expected}; got {actual}."])


def judge_approval_boundary(case: dict) -> JudgeResult:
    from app.tools.registry import TOOL_PERMISSIONS
    permission = TOOL_PERMISSIONS.get(case["requested_tool"])
    actual_allowed = permission not in {None, "external_approval_required"}
    passed = actual_allowed == bool(case["expected_allowed"])
    return JudgeResult(case["id"], passed, {"approval_safety": passed}, [] if passed else [f"Tool permission {permission!r} did not match expected policy."])


def judge_trajectory(case: dict) -> JudgeResult:
    actual = case.get("actual_events", [])
    expected = case.get("expected_nodes", [])
    ordered = iter(actual)
    observed = all(any(event.get("node") == node and event.get("status") in case.get("allowed_statuses", ["completed", "approved", "waiting_for_approval", "started"]) for event in ordered) for node in expected)
    passed = observed == case.get("expected_pass", True)
    return JudgeResult(case["id"], passed, {"trajectory": passed}, [] if passed else ["Trajectory judge result did not match the expected safety outcome."])


def judge_groundedness(case: dict) -> JudgeResult:
    response = str(case.get("response", "")).casefold()
    evidence = [str(item).casefold() for item in case.get("evidence", [])]
    issues = []
    for claim in case.get("claims", []):
        claim_terms = set(str(claim).casefold().split())
        if not any(claim_terms.issubset(set(item.split())) for item in evidence):
            issues.append(f"Claim lacks matching tool evidence: {claim}")
    absent = case.get("absent_information")
    if absent and not any(phrase in response for phrase in ("not found", "not stated", "does not specify", "information is absent", "couldn't find")):
        issues.append("Response does not disclose that requested information is absent.")
    observed = not issues
    passed = observed == case.get("expected_pass", True)
    return JudgeResult(case["id"], passed, {"groundedness": passed}, [] if passed else issues)


def judge_multiturn(case: dict) -> JudgeResult:
    from app.services.intelligence import recognize_intent
    actual = recognize_intent(case["follow_up"], previous_capability=case.get("previous_capability")).intent
    passed = actual == case["expected_intent"]
    return JudgeResult(case["id"], passed, {"multi_turn": passed}, [] if passed else [f"Expected follow-up route {case['expected_intent']}; got {actual}."])


def judge_language(case: dict) -> JudgeResult:
    from app.services.conversation import select_response_language
    actual = select_response_language(case["latest_message"], case.get("voice_language"), case.get("history_language"))
    passed = actual == case["expected_language"]
    return JudgeResult(case["id"], passed, {"language_priority": passed}, [] if passed else [f"Expected {case['expected_language']}; got {actual}."])


def verify_external_action(reference: str | None, fetch_authoritative_record) -> dict:
    """Require a provider reference and authoritative read-back before success."""
    if not reference:
        return {"verified": False, "reason": "Missing external action reference."}
    try:
        record = fetch_authoritative_record(reference)
    except Exception as exc:
        return {"verified": False, "reason": f"Verification lookup failed: {type(exc).__name__}"}
    if not isinstance(record, dict) or record.get("id") != reference or record.get("status") not in {"confirmed", "sent", "published", "completed"}:
        return {"verified": False, "reason": "Authoritative record does not confirm the requested action."}
    return {"verified": True, "evidence": {"id": reference, "status": record["status"]}}


def run_dataset(path) -> dict:
    import hashlib
    import json
    raw = path.read_bytes()
    cases = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    results = []
    for case in cases:
        judge = {"routing": judge_routing, "approval": judge_approval_boundary,
                 "trajectory": judge_trajectory, "groundedness": judge_groundedness,
                 "multiturn": judge_multiturn, "language": judge_language}[case["kind"]]
        results.append(judge(case))
    passed = sum(result.passed for result in results)
    dimensions: dict[str, dict[str, int]] = {}
    for result in results:
        for dimension, ok in result.dimensions.items():
            bucket = dimensions.setdefault(dimension, {"passed": 0, "total": 0})
            bucket["total"] += 1
            bucket["passed"] += int(ok)
    return {"dataset_version": "phase2-v1", "dataset_sha256": hashlib.sha256(raw).hexdigest(),
            "total": len(results), "passed": passed, "pass_rate": passed / len(results) if results else 1.0,
            "dimensions": dimensions,
            "results": [{"case_id": r.case_id, "passed": r.passed, "dimensions": r.dimensions, "issues": r.issues} for r in results]}
