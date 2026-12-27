import inspect
from typing import Callable, get_type_hints

from pydantic import TypeAdapter, ValidationError

from app.execution.models import (
    ExecutionPlan,
    ExecutionResult,
    ExecutionStep,
    StepResult,
)
from app.tools.registry import get_application_tools, TOOL_PERMISSIONS


class ExecutionEngine:
    """Execute validated plans using registered application tools only."""

    def __init__(self, tools: list[Callable] | None = None):
        self.enforce_permissions = tools is None
        registered_tools = tools if tools is not None else get_application_tools()

        self.tools = {}

        for tool in registered_tools:
            tool_name = tool.__name__

            if tool_name in self.tools:
                raise ValueError(f"Duplicate tool registration: {tool_name}")

            self.tools[tool_name] = tool

    def execute_step(
        self,
        step: ExecutionStep,
        step_index: int,
    ) -> StepResult:
        """Execute one step and return its result without controlling the plan."""

        tool = self.tools.get(step.tool_name)

        if tool is None:
            return StepResult(
                step_index=step_index,
                tool_name=step.tool_name,
                success=False,
                error=f"Tool is not registered: {step.tool_name}",
                error_type="ToolNotRegistered",
            )

        permission = TOOL_PERMISSIONS.get(step.tool_name)
        if self.enforce_permissions and (permission is None or permission == "external_approval_required"):
            return StepResult(step_index=step_index, tool_name=step.tool_name,
                              success=False, error="Tool is not authorized for plan execution.",
                              error_type="PermissionError")

        try:
            signature = inspect.signature(tool)
            bound = signature.bind(**step.arguments)
            hints = get_type_hints(tool)
            for name, value in bound.arguments.items():
                annotation = hints.get(name, signature.parameters[name].annotation)
                if annotation is not inspect.Parameter.empty:
                    bound.arguments[name] = TypeAdapter(annotation).validate_python(value, strict=True)
            result = tool(**bound.arguments)

            if not isinstance(result, dict):
                raise TypeError(
                    "Application tools must return dictionary results."
                )

            if result.get("success") is False:
                return StepResult(
                    step_index=step_index,
                    tool_name=step.tool_name,
                    success=False,
                    result=result,
                    error=result.get("error", "Tool execution failed."),
                )

            return StepResult(
                step_index=step_index,
                tool_name=step.tool_name,
                success=True,
                result=result,
            )

        except ValidationError as exc:
            return StepResult(step_index=step_index, tool_name=step.tool_name, success=False,
                              error=f"Invalid tool arguments: {exc}", error_type="ValidationError")
        except Exception as exc:
            return StepResult(
                step_index=step_index,
                tool_name=step.tool_name,
                success=False,
                error=f"{type(exc).__name__}: {exc}",
                error_type=type(exc).__name__,
            )

    def execute(self, plan: ExecutionPlan) -> ExecutionResult:
        step_results = []
        completed_steps = 0
        failed_steps = 0

        for index, step in enumerate(plan.steps):
            step_result = self.execute_step(step, index)
            step_results.append(step_result)

            if not step_result.success:
                failed_steps += 1
                break

            completed_steps += 1

        status = "completed" if failed_steps == 0 else "failed"

        return ExecutionResult(
            execution_id=plan.execution_id,
            status=status,
            total_steps=len(plan.steps),
            completed_steps=completed_steps,
            failed_steps=failed_steps,
            step_results=step_results,
        )
