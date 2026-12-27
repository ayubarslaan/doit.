from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ExecutionStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_name: str = Field(min_length=1, max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)
    expected_result: dict[str, Any] | None = None


class ExecutionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    execution_id: str = Field(default_factory=lambda: str(uuid4()))
    steps: list[ExecutionStep] = Field(min_length=1, max_length=10)

    @field_validator("steps")
    @classmethod
    def validate_steps(cls, steps):
        tool_names = [step.tool_name for step in steps]

        if any(not name.strip() for name in tool_names):
            raise ValueError("Tool names cannot be empty.")

        return steps


class StepResult(BaseModel):
    step_index: int
    tool_name: str
    success: bool
    result: dict[str, Any] | None = None
    error: str | None = None
    error_type: str | None = None
    verification_status: str = "not_verified"
    verification_evidence: dict[str, Any] | None = None


class ExecutionResult(BaseModel):
    execution_id: str
    status: str
    total_steps: int
    completed_steps: int
    failed_steps: int
    step_results: list[StepResult] = Field(default_factory=list)
