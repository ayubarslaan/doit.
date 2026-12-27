import pytest

from app.execution.diagnosis import FailureDiagnosis
from app.execution.recovery import RecoveryPolicy


@pytest.fixture
def policy():
    return RecoveryPolicy(max_retries=2)


def make_diagnosis(
    tool_name="list_tasks_tool",
    category="TRANSIENT_SERVICE",
    retryable=True,
    outcome_uncertain=False,
):
    return FailureDiagnosis(
        execution_id="execution-001",
        step_index=0,
        tool_name=tool_name,
        category=category,
        reason="Test failure",
        retryable=retryable,
        outcome_uncertain=outcome_uncertain,
    )


def test_allows_safe_read_only_retry(policy):
    decision = policy.decide(make_diagnosis())

    assert decision.allowed is True
    assert decision.retry_attempt == 0


def test_allows_second_retry(policy):
    decision = policy.decide(
        make_diagnosis(),
        retry_attempt=1,
    )

    assert decision.allowed is True


def test_rejects_retry_after_limit(policy):
    decision = policy.decide(
        make_diagnosis(),
        retry_attempt=2,
    )

    assert decision.allowed is False
    assert "Maximum retry limit" in decision.reason


@pytest.mark.parametrize(
    "category",
    [
        "VALIDATION",
        "AUTHENTICATION",
        "PERMISSION",
        "RESOURCE_NOT_FOUND",
        "EXECUTION",
        "PROVIDER_RESPONSE",
        "UNKNOWN",
    ],
)
def test_rejects_non_retryable_categories(policy, category):
    decision = policy.decide(
        make_diagnosis(category=category)
    )

    assert decision.allowed is False


def test_rejects_diagnosis_not_marked_retryable(policy):
    decision = policy.decide(
        make_diagnosis(retryable=False)
    )

    assert decision.allowed is False


def test_allows_uncertain_read_only_operation(policy):
    decision = policy.decide(
        make_diagnosis(outcome_uncertain=True)
    )

    assert decision.allowed is True
    assert decision.requires_outcome_verification is False


def test_rejects_task_creation(policy):
    decision = policy.decide(
        make_diagnosis(tool_name="create_task_tool")
    )

    assert decision.allowed is False


def test_rejects_reminder_creation(policy):
    decision = policy.decide(
        make_diagnosis(tool_name="create_reminder_tool")
    )

    assert decision.allowed is False


def test_rejects_social_draft_edit(policy):
    decision = policy.decide(
        make_diagnosis(tool_name="edit_social_draft")
    )

    assert decision.allowed is False


def test_allows_social_draft_evaluation(policy):
    decision = policy.decide(
        make_diagnosis(tool_name="evaluate_social_draft")
    )

    assert decision.allowed is True


def test_rejects_invalid_step_index(policy):
    invalid = make_diagnosis()
    invalid.step_index = -1

    assert policy.decide(invalid).allowed is False
    


def test_rejects_negative_retry_attempt(policy):
    decision = policy.decide(
        make_diagnosis(),
        retry_attempt=-1,
    )

    assert decision.allowed is False


def test_validates_retry_limit():
    with pytest.raises(ValueError):
        RecoveryPolicy(max_retries=6)


def test_zero_retry_limit():
    policy = RecoveryPolicy(max_retries=0)

    decision = policy.decide(make_diagnosis())

    assert decision.allowed is False
