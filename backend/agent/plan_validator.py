"""Plan Validator for verifying structural integrity, dependencies, and safety of a Plan before execution."""

from __future__ import annotations

from backend.agent.plan_model import Plan
from backend.tools.permission_manager import PermissionLevel
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_validator import ToolValidator


class PlanValidationResult:
    """Outcome of plan validation containing status and any identified errors/issues."""

    def __init__(self, valid: bool, error: str | None = None, issues: list[str] | None = None) -> None:
        self.valid = valid
        self.error = error
        self.issues = issues or []


class PlanValidator:
    """Validates a multi-step Plan against tool schemas, dependencies, step limits, and security rules."""

    def __init__(
        self,
        tool_registry: ToolRegistry | None = None,
        tool_validator: ToolValidator | None = None,
        max_steps: int = 10,
    ) -> None:
        from backend.tools.tools import register_default_tools
        self._registry = tool_registry or register_default_tools(ToolRegistry())
        self._tool_validator = tool_validator or ToolValidator()
        self.max_steps = max_steps

    def validate_plan(self, plan: Plan) -> PlanValidationResult:
        """Performs comprehensive validation on a Plan before execution is permitted."""
        issues: list[str] = []

        # 1. Step Count Limit Check
        if not plan.steps:
            return PlanValidationResult(valid=False, error="Plan contains no steps.", issues=["Empty plan"])

        if len(plan.steps) > self.max_steps:
            return PlanValidationResult(
                valid=False,
                error=f"Plan step count ({len(plan.steps)}) exceeds maximum limit of {self.max_steps}.",
                issues=[f"Exceeds max steps ({self.max_steps})"],
            )

        step_ids = {s.id for s in plan.steps}

        # 2. Step-by-Step Tool, Argument, and Security Check
        for step in plan.steps:
            # Check Tool Existence
            if not self._registry.has_tool(step.tool_name):
                issues.append(f"Step '{step.id}' requests unknown tool '{step.tool_name}'.")
                continue

            registered_tool = self._registry.get(step.tool_name)
            schema = registered_tool.schema

            # Check High-Risk Tool Rejection
            if schema.permission_level == PermissionLevel.HIGH_RISK:
                issues.append(f"Step '{step.id}' attempts high-risk operation '{step.tool_name}'.")

            # Check Argument Types & Allowlist Constraints
            val_result = self._tool_validator.validate(schema, step.arguments)
            if not val_result.valid:
                issues.append(f"Step '{step.id}' invalid arguments: {val_result.error}")
            elif hasattr(self._tool_validator, "validate_transactional_context"):
                tx_val = self._tool_validator.validate_transactional_context(schema, step.arguments)
                if not tx_val.valid:
                    issues.append(f"Step '{step.id}' blocked: {tx_val.error}")

            # Check Dependencies Existence
            for dep_id in step.dependencies:
                if dep_id not in step_ids:
                    issues.append(f"Step '{step.id}' references non-existent dependency '{dep_id}'.")

        # 3. Circular Dependency Detection (Cycle Detection)
        cycle_found, cycle_error = self._detect_circular_dependencies(plan)
        if cycle_found:
            issues.append(cycle_error)

        if issues:
            return PlanValidationResult(
                valid=False,
                error=f"Plan validation failed with {len(issues)} issue(s): " + "; ".join(issues),
                issues=issues,
            )

        return PlanValidationResult(valid=True)

    def _detect_circular_dependencies(self, plan: Plan) -> tuple[bool, str]:
        """Detects cycles in the plan step dependency graph using DFS depth traversal."""
        adj: dict[str, list[str]] = {s.id: s.dependencies for s in plan.steps}

        visited: set[str] = set()
        rec_stack: set[str] = set()

        def dfs(node: str) -> bool:
            visited.add(node)
            rec_stack.add(node)

            for neighbor in adj.get(node, []):
                if neighbor not in visited:
                    if dfs(neighbor):
                        return True
                elif neighbor in rec_stack:
                    return True

            rec_stack.remove(node)
            return False

        for step in plan.steps:
            if step.id not in visited:
                if dfs(step.id):
                    return True, f"Circular dependency cycle detected involving step '{step.id}'."

        return False, ""
