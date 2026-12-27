"""Constrained repair policy. This module never changes or executes a plan."""
from dataclasses import dataclass

from app.execution.diagnosis import FailureDiagnosis
from app.execution.recovery import RecoveryPolicy


@dataclass(frozen=True)
class HealingDecision:
    action: str
    reason: str
    requires_replan_and_approval: bool


def decide_healing(diagnosis: FailureDiagnosis, *, retry_attempt: int = 0,
                   outcome_verified_absent: bool = False) -> HealingDecision:
    decision = RecoveryPolicy().decide(diagnosis, retry_attempt, outcome_verified_absent)
    if decision.allowed:
        return HealingDecision("retry_read_only", decision.reason, False)
    if diagnosis.outcome_uncertain:
        return HealingDecision("stop_uncertain", "Outcome is uncertain; reconcile before any retry.", False)
    if diagnosis.category == "VALIDATION":
        return HealingDecision("request_replan", "Arguments need correction; a changed plan requires fresh approval.", True)
    return HealingDecision("stop", decision.reason, False)
