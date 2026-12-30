from __future__ import annotations
from copy import deepcopy
from datetime import datetime, timezone
import sys
from typing import Any, Optional
import json
import math
from learning_module import (
    find_learning_candidates,
    extract_lessons,
    learn_from_experience,
    recommend_strategy,
)
from problem_interface import receive_problem

# ---------------------------------------------------------------------------
# EVOLVE's shared memory
# ---------------------------------------------------------------------------

experiences = []

knowledge = {
    "operations": {},
    "patterns": {},
}

# ---------------------------------------------------------------------------
# Utility functions
# ---------------------------------------------------------------------------

def current_timestamp() -> str:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


def safe_number(value: Any) -> Optional[float]:
    """Convert a value to float when possible; otherwise return None."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    if not math.isfinite(number):
        return None

    return number


def safe_dict(value: Any) -> dict[str, Any]:
    """Return a dictionary when possible; otherwise return an empty one."""
    return value if isinstance(value, dict) else {}


def get_problem_type(problem: Any) -> str:
    """Classify a simple problem without assuming every task is arithmetic."""
    if isinstance(problem, (int, float)):
        return "numeric"

    if isinstance(problem, str):
        stripped = problem.strip()
        if any(symbol in stripped for symbol in ("+", "-", "*", "/")):
            return "arithmetic"
        return "text"

    if isinstance(problem, dict):
        return "structured"

    return type(problem).__name__


# ---------------------------------------------------------------------------
# Experience creation and recording
# ---------------------------------------------------------------------------

def create_experience(
    experience_id: str,
    problem: Any,
    operation: dict[str, Any],
    context: Optional[dict[str, Any]] = None,
    strategy: Optional[dict[str, Any]] = None,
    process: Optional[list[Any]] = None,
    result: Any = None,
    success: Optional[bool] = False,
    performance: Optional[dict[str, Any]] = None,
    evaluation: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """
    Build an experience using the agreed Day 4 structure.

    The operation is deliberately top-level, outside context.
    The nine schema fields retain their agreed order; operation is an
    additional top-level field.
    """
    experience = {
        "id": experience_id,
        "problem": problem,
        "context": context if context is not None else {},
        "strategy": strategy if strategy is not None else {},
        "process": process if process is not None else [],
        "result": result,
        "success": success,
        "performance": performance if performance is not None else {},
        "evaluation": evaluation if evaluation is not None else {},
        "operation": operation,
    }
    return experience


def record_experience(experience: dict[str, Any]) -> dict[str, Any]:
    """Add a deep copy of an experience to EVOLVE's experience history."""
    required_fields = {
        "id", "problem", "context", "strategy", "process", "result",
        "success", "performance", "evaluation", "operation",
    }
    missing = required_fields.difference(experience)

    if missing:
        raise ValueError(
            "Cannot record experience; missing fields: "
            + ", ".join(sorted(missing))
        )

    if any(item.get("id") == experience["id"] for item in experiences):
        raise ValueError(f"Experience ID already exists: {experience['id']}")

    stored = deepcopy(experience)
    experiences.append(stored)
    return stored


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------

def evaluate_experience(experience: dict[str, Any]) -> dict[str, Any]:
    """
    Evaluate the recorded outcome and return a compact evaluation.

    This evaluates the evidence stored in the experience. It does not claim
    to independently execute the original task.
    """
    recorded_steps = len(experience.get("process", []))
    performance = experience.get("performance", {})
    reported_steps = performance.get("steps")

    step_count_matches = (
        reported_steps is None or reported_steps == recorded_steps
    )

    result = {
        "evaluated": True,
        "outcome_accepted": bool(experience.get("success")),
        "recorded_steps": recorded_steps,
        "reported_steps": reported_steps,
        "step_count_matches": step_count_matches,
        "notes": [],
    }

    if not experience.get("success"):
        result["notes"].append("The experience is recorded as unsuccessful.")

    if not step_count_matches:
        result["notes"].append(
            "The number of process entries differs from performance.steps."
        )

    if experience.get("result") is None:
        result["notes"].append("No result was recorded.")

    return result


# ---------------------------------------------------------------------------
# Similarity and experience retrieval
# ---------------------------------------------------------------------------

def _normalise(value: Any) -> Any:
    """Create a comparable representation for nested strategy values."""
    if isinstance(value, dict):
        return tuple(
            (key, _normalise(value[key]))
            for key in sorted(value)
        )
    if isinstance(value, list):
        return tuple(_normalise(item) for item in value)
    if isinstance(value, str):
        return value.strip().lower()
    return value


def compare_experiences(
    first: dict[str, Any],
    second: dict[str, Any],
    time_tolerance: float = 0.10,
) -> dict[str, Any]:
    """
    Compare two experiences using the configured similarity dimensions.

    Performance time is considered close when the absolute difference is
    within time_tolerance seconds. If either time is absent, that dimension
    is not treated as a match.
    """
    first_operation = safe_dict(first.get("operation"))
    second_operation = safe_dict(second.get("operation"))

    first_problem = first.get("problem")
    second_problem = second.get("problem")

    first_type = get_problem_type(first_problem)
    second_type = get_problem_type(second_problem)

    first_performance = safe_dict(first.get("performance"))
    second_performance = safe_dict(second.get("performance"))

    first_strategy = first.get("strategy", {})
    second_strategy = second.get("strategy", {})

    first_steps = first_performance.get("steps")
    second_steps = second_performance.get("steps")

    first_time = safe_number(
        first_performance.get("time_taken")
    )
    second_time = safe_number(
        second_performance.get("time_taken")
    )

    time_match: Optional[bool]
    if first_time is None or second_time is None:
        time_match = None
    else:
        time_match = abs(first_time - second_time) <= time_tolerance

    first_operation_name = first_operation.get("name")
    second_operation_name = second_operation.get("name")

    checks = {
        "problem_type": (
            first_type == second_type
            if (
                first_problem is not None
                and first_problem != ""
                and second_problem is not None
                and second_problem != ""
                )
            else None
            ),
        "operation": (
            first_operation_name == second_operation_name
            if (
                isinstance(first_operation_name, str)
                and first_operation_name.strip()
                and isinstance(second_operation_name, str)
                and second_operation_name.strip()
                )
            else None
            ),
        "strategy": (
                _normalise(first_strategy) == _normalise(second_strategy)
                if (
                    isinstance(first_strategy, dict)
                    and bool(first_strategy)
                    and isinstance(second_strategy, dict)
                    and bool(second_strategy)
                )
                else None
        ),
        "steps": (
            first_steps == second_steps
            if (
                isinstance(first_steps, int)
                and not isinstance(first_steps, bool)
                and first_steps >= 0
                and isinstance(second_steps, int)
                and not isinstance(second_steps, bool)
                and second_steps >= 0
                )
                else None
                ),
        "success": (
            False if (
                first.get("success") is False
                or second.get("success") is False
                )
            else True if (
                first.get("success") is True
                and second.get("success") is True
                )
            else None
                    ),
        "performance": time_match,
    }

    comparable_checks = [
        value for value in checks.values() if value is not None
    ]
    matches = sum(comparable_checks)
    total = len(comparable_checks)
    similarity = matches / total if total else 0.0

    return {
        "similar": (
            False if any(value is False for value in checks.values())
            else None if any(value is None for value in checks.values())
            else True),
        "similarity": round(similarity, 3),
        "checks": checks,
        "matches": matches,
        "comparable_dimensions": total,
    }


def find_similar_experiences(
    target: dict[str, Any],
    threshold: float = 0.80,
    time_tolerance: float = 0.10,
) -> list[dict[str, Any]]:
    """Return recorded experiences meeting the similarity threshold."""
    matches = []

    for known_experience in experiences:
        if known_experience.get("id") == target.get("id"):
            continue

        comparison = compare_experiences(
            target,
            known_experience,
            time_tolerance=time_tolerance,
        )

        if (comparison["similar"] is True
        and comparison["similarity"] >= threshold):
            matches.append({
                "experience": known_experience,
                "comparison": comparison,
            })

    matches.sort(
        key=lambda item: item["comparison"]["similarity"],
        reverse=True,
    )
    return matches


# ---------------------------------------------------------------------------
# Consistency checking
# ---------------------------------------------------------------------------

def check_experience_consistency(
    experience: dict[str, Any],
    actual_steps: Optional[int] = None,
    evaluated_steps: Optional[int] = None,
) -> dict[str, Any]:
    """
    Compare three sources of step-count evidence:
      1. performance.steps (recorded steps)
      2. actual_steps (observed/executed steps, if supplied)
      3. evaluated_steps (steps determined during evaluation, if supplied)

    If evidence is missing, or the supplied values conflict, EVOLVE does
    not force a conclusion. It reports that it cannot pick conclusively.
    """
    recorded_steps = experience.get("performance", {}).get("steps")

    evidence = {
        "recorded_steps": recorded_steps,
        "actual_steps": actual_steps,
        "evaluated_steps": evaluated_steps,
    }

    available = {
        key: value
        for key, value in evidence.items()
        if isinstance(value, int) and not isinstance(value, bool)
    }

    if len(available) < 2:
        return {
            "consistent": None,
            "status": "inconclusive",
            "message": (
                "EVOLVE cannot pick conclusively because there is not "
                "enough step-count evidence to compare."
            ),
            "evidence": evidence,
            "step_difference": None,
        }

    values = list(available.values())
    minimum = min(values)
    maximum = max(values)
    step_difference = maximum - minimum

    if minimum == maximum:
        return {
            "consistent": True,
            "status": "consistent",
            "message": "The available step-count evidence agrees.",
            "evidence": evidence,
            "step_difference": 0,
        }

    return {
        "consistent": False,
        "status": "inconsistent",
        "message": (
            "The step-count evidence conflicts. EVOLVE cannot pick "
            "one value as correct without further evidence."
        ),
        "evidence": evidence,
        "step_difference": step_difference,
    }


# ---------------------------------------------------------------------------
# Knowledge updates
# ---------------------------------------------------------------------------

def update_knowledge(experience: dict[str, Any]) -> None:
    """
    Store a basic observation in the knowledge dictionary.

    This is deliberately modest: it records what an experience says,
    rather than claiming that one example proves a universal rule.
    """
    operation_name = experience.get("operation", {}).get("name")

    if operation_name:
        operation_entry = knowledge["operations"].setdefault(
            operation_name,
            {
                "type": experience.get("operation", {}).get(
                    "type", "unknown"
                ),
                "description": "",
            },
        )

        operation_entry["last_seen"] = experience.get("id")

    knowledge["patterns"][experience["id"]] = {
        "operation": operation_name,
        "success": experience.get("success"),
        "steps": experience.get("performance", {}).get("steps"),
        "time_taken": experience.get("performance", {}).get(
            "time_taken"
        ),
    }


# ---------------------------------------------------------------------------
# Known Day 4 experiment
# ---------------------------------------------------------------------------

def load_known_experiment() -> dict[str, Any]:
    """
    Recreate EXP-0001 using the details preserved in the project history.

    The four process entries represent the recorded step count. They are
    a transparent reconstruction of the example's process, not a claim
    that the original wording of every step has been recovered.
    """
    exp_0001 = create_experience(
        experience_id="EXP-0001",
        problem="25 + 17",
        operation={
            "name": "addition",
            "type": "arithmetic",
        },
        context={
            "source": "Day 4 test experiment",
            "description": "A basic arithmetic task.",
        },
        strategy={
            "name": "direct_addition",
            "approach": "Add the two numbers directly.",
        },
        process=[
            "Identify the first operand: 25.",
            "Identify the second operand: 17.",
            "Add the operands: 25 + 17.",
            "Record the calculated result: 42.",
        ],
        result=42,
        success=True,
        performance={
            "time_taken": 0.20,
            "steps": 4,
        },
        evaluation={
            "evaluated": True,
            "outcome_accepted": True,
            "notes": [
                "The recorded result is 42.",
                "The operation is addition.",
            ],
        },
    )
    return exp_0001


# ---------------------------------------------------------------------------
# Display helpers
# ---------------------------------------------------------------------------

def print_section(title: str) -> None:
    print("\n" + "=" * 68)
    print(title)
    print("=" * 68)


def display_experience(experience: dict[str, Any]) -> None:
    print(json.dumps(experience, indent=4, ensure_ascii=False))


# ---------------------------------------------------------------------------
# Main demonstration
# ---------------------------------------------------------------------------

def main() -> None:
    print_section("PROJECT EVOLVE")
    print("Initialising core structures...")

    exp_0001 = load_known_experiment()
    record_experience(exp_0001)
    update_knowledge(exp_0001)

    print_section("STRATEGY RECOMMENDATION TEST")

    test_learning_results = [
        {
            "experience_id": "EXP-0001",
            "similarity": 1.0,
            "outcome": "successful",
            "lesson": {
                "strategy": deepcopy(exp_0001["strategy"]),
            },
        }
    ]

    recommendation = recommend_strategy(
        test_learning_results,
        normalise_fn=_normalise,
    )

    print(json.dumps(recommendation, indent=4, ensure_ascii=False))

    print_section("CONFLICTING EVIDENCE TEST")

    conflicting_results = [
        {
            "experience_id": "EXP-SUCCESS",
            "similarity": 1.0,
            "outcome": "successful",
            "lesson": {
                "strategy": deepcopy(exp_0001["strategy"]),
            },
        },
        {
            "experience_id": "EXP-FAILED",
            "similarity": 0.9,
            "outcome": "failed",
            "lesson": {
                "strategy": deepcopy(exp_0001["strategy"]),
            },
        },
    ]

    conflict_recommendation = recommend_strategy(
        conflicting_results,
        normalise_fn=_normalise,
    )

    print(json.dumps(
        conflict_recommendation,
        indent=4,
        ensure_ascii=False,
    ))

    print_section("NO SUCCESSFUL PRECEDENT TEST")

    unsuccessful_results = [
        {
            "experience_id": "EXP-FAILED-002",
            "similarity": 0.9,
            "outcome": "failed",
            "lesson": {
                "strategy": deepcopy(exp_0001["strategy"]),
            },
        },
        {
            "experience_id": "EXP-UNCERTAIN-001",
            "similarity": 0.85,
            "outcome": "inconclusive",
            "lesson": {
                "strategy": deepcopy(exp_0001["strategy"]),
            },
        },
    ]

    no_precedent = recommend_strategy(
        unsuccessful_results,
        normalise_fn=_normalise,
    )

    print(json.dumps(
        no_precedent,
        indent=4,
        ensure_ascii=False,
    ))

    print_section("ONLY INCONCLUSIVE EXPERIENCES TEST")

    inconclusive_results = [
        {
            "experience_id": "EXP-UNCERTAIN-002",
            "similarity": 0.88,
            "outcome": "inconclusive",
            "lesson": {
                "strategy": deepcopy(exp_0001["strategy"]),
            },
        },
    ]

    only_inconclusive = recommend_strategy(
        inconclusive_results,
        normalise_fn=_normalise,
    )

    print(json.dumps(
        only_inconclusive,
        indent=4,
        ensure_ascii=False,
    ))

    print_section("EMPTY LEARNING HISTORY TEST")

    empty_recommendation = recommend_strategy(
        [],
        normalise_fn=_normalise,
    )

    print(json.dumps(
        empty_recommendation,
        indent=4,
        ensure_ascii=False,
    ))

    print("\nExperience recorded:")
    display_experience(exp_0001)

    print_section("EXPERIENCE EVALUATION")
    evaluation = evaluate_experience(exp_0001)
    print(json.dumps(evaluation, indent=4))

    print_section("CONSISTENCY CHECK")
    consistency = check_experience_consistency(
        exp_0001,
        actual_steps=4,
        evaluated_steps=4,
    )
    print(json.dumps(consistency, indent=4))

    print_section("SIMILARITY CHECK")
    comparison_target = deepcopy(exp_0001)
    comparison_target["id"] = "TEMP-COMPARISON"
    comparison_target["problem"] = "30 + 12"
    comparison = compare_experiences(exp_0001, comparison_target)
    print(json.dumps(comparison, indent=4))

    print_section("KNOWLEDGE")
    print(json.dumps(knowledge, indent=4, ensure_ascii=False))

    print_section("PROJECT STATUS")
    print(f"Experiences recorded: {len(experiences)}")
    print("Known experiment restored: EXP-0001")
    print("Day 5: STARTED, IN PROGRESS")

def run_security_pipeline(apply_patches: bool = False) -> dict[str, Any]:
    """
    Run the Day 5 security arm (search -> understand -> verify -> patch ->
    report) and fold its findings into this module's shared `experiences`
    and `knowledge` structures.
    """
    if __name__ == "__main__":
        sys.modules["evolve"] = sys.modules[__name__]

    import security_module

    return security_module.run_pipeline(
        apply_patches=apply_patches,
        limit_packages=3,
    )


if __name__ == "__main__":
    if "--security" in sys.argv:
        run_security_pipeline(apply_patches="--apply-patches" in sys.argv)
    else:
        main()