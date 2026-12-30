
from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable


def find_learning_candidates(
    target: dict[str, Any],
    experience_history: list[dict[str, Any]],
    get_problem_type_fn: Callable[[Any], str],
    normalise_fn: Callable[[Any], Any],
    threshold: float = 0.75,
    minimum_dimensions: int = 2,
    time_tolerance: float = 0.10,
) -> list[dict[str, Any]]:
    """
    Find relevant past experiences that may guide a new problem.

    Similarity is evaluated independently of whether the past
    experience succeeded or failed.
    """

    weights = {
        "problem_type": 3,
        "operation": 3,
        "strategy": 2,
        "steps": 1,
        "performance": 1,
    }

    candidates = []

    for known in experience_history:
        if known.get("id") == target.get("id"):
            continue

        checks = {}

        # 1. Compare problem types.
        target_problem = target.get("problem")
        known_problem = known.get("problem")

        if target_problem not in (None, "") and known_problem not in (None, ""):
            checks["problem_type"] = (
                get_problem_type_fn(target_problem)
                == get_problem_type_fn(known_problem)
            )

        # 2. Compare operation names.
        target_operation = target.get("operation")
        known_operation = known.get("operation")

        if isinstance(target_operation, dict) and isinstance(known_operation, dict):
            target_name = target_operation.get("name")
            known_name = known_operation.get("name")

            if (
                isinstance(target_name, str) and target_name.strip()
                and isinstance(known_name, str) and known_name.strip()
            ):
                checks["operation"] = target_name.strip().lower() == known_name.strip().lower()

        # 3. Compare strategies.
        target_strategy = target.get("strategy")
        known_strategy = known.get("strategy")

        if (
            isinstance(target_strategy, dict) and target_strategy
            and isinstance(known_strategy, dict) and known_strategy
        ):
            checks["strategy"] = (
                normalise_fn(target_strategy) == normalise_fn(known_strategy)
            )

        # 4. Compare process step counts.
        target_performance = target.get("performance")
        known_performance = known.get("performance")

        if isinstance(target_performance, dict) and isinstance(known_performance, dict):
            target_steps = target_performance.get("steps")
            known_steps = known_performance.get("steps")

            if (
                isinstance(target_steps, int) and not isinstance(target_steps, bool)
                and target_steps >= 0
                and isinstance(known_steps, int) and not isinstance(known_steps, bool)
                and known_steps >= 0
            ):
                checks["steps"] = target_steps == known_steps

        # 5. Compare performance time using a relative tolerance.
        if isinstance(target_performance, dict) and isinstance(known_performance, dict):
            target_time = target_performance.get("time_taken")
            known_time = known_performance.get("time_taken")

            valid_times = (
                isinstance(target_time, (int, float)) and not isinstance(target_time, bool)
                and isinstance(known_time, (int, float)) and not isinstance(known_time, bool)
            )

            if valid_times:
                scale = max(abs(target_time), abs(known_time), 1)
                checks["performance"] = (
                    abs(target_time - known_time) <= scale * time_tolerance
                )

        # Ignore experiences with too little comparable information.
        comparable_dimensions = len(checks)

        if comparable_dimensions < minimum_dimensions:
            continue

        total_weight = sum(weights[name] for name in checks)
        matched_weight = sum(
            weights[name] for name, matched in checks.items() if matched
        )

        similarity = matched_weight / total_weight

        if similarity < threshold:
            continue

        # Only inspect the outcome after similarity qualifies.
        success = known.get("success")

        if success is True:
            outcome = "successful"
            outcome_priority = 0
        elif success is False:
            outcome = "failed"
            outcome_priority = 2
        else:
            outcome = "inconclusive"
            outcome_priority = 1

        candidates.append({
            "experience": deepcopy(known),
            "similarity": round(similarity, 3),
            "checks": checks,
            "comparable_dimensions": comparable_dimensions,
            "outcome": outcome,
            "outcome_priority": outcome_priority,
        })

    # Successful lessons first, then inconclusive, then failed warnings.
    # Within each group, the most similar experience comes first.
    candidates.sort(
        key=lambda item: (
            item["outcome_priority"],
            -item["similarity"],
        )
    )

    return candidates

def extract_lessons(candidate: dict[str, Any]) -> dict[str, Any]:
    """
    Extract useful lessons from a retrieved past experience.

    Lessons are observations, not guaranteed universal rules.
    """

    experience = candidate.get("experience", {})
    outcome = candidate.get("outcome")

    lesson = {
        "experience_id": experience.get("id"),
        "outcome": outcome,
        "strategy": deepcopy(experience.get("strategy", {})),
        "result": deepcopy(experience.get("result")),
        "observations": [],
        "recommendation": None,
    }

    if outcome == "successful":
        lesson["observations"].append(
            "This strategy produced a successful recorded outcome."
        )
        lesson["recommendation"] = (
            "Consider this strategy when solving a sufficiently similar problem."
        )

    elif outcome == "failed":
        lesson["observations"].append(
            "This strategy produced an unsuccessful recorded outcome."
        )
        lesson["recommendation"] = (
            "Treat this strategy as a warning and investigate alternatives "
            "before reusing it."
        )

    else:
        lesson["observations"].append(
            "The outcome of this experience is inconclusive."
        )
        lesson["recommendation"] = (
            "Use this experience as reference information, not as proof "
            "that the strategy works or fails."
        )

    return lesson

def learn_from_experience(
    target: dict[str, Any],
    experience_history: list[dict[str, Any]],
    get_problem_type_fn: Callable[[Any], str],
    normalise_fn: Callable[[Any], Any],
    threshold: float = 0.75,
    minimum_dimensions: int = 2,
    time_tolerance: float = 0.10,
) -> list[dict[str, Any]]:
    """
    Retrieve relevant past experiences and extract lessons from them.
    """

    candidates = find_learning_candidates(
        target=target,
        experience_history=experience_history,
        get_problem_type_fn=get_problem_type_fn,
        normalise_fn=normalise_fn,
        threshold=threshold,
        minimum_dimensions=minimum_dimensions,
        time_tolerance=time_tolerance,
    )

    learning_results = []

    for candidate in candidates:
        lesson = extract_lessons(candidate)

        learning_results.append({
            "experience_id": candidate["experience"]["id"],
            "similarity": candidate["similarity"],
            "outcome": candidate["outcome"],
            "checks": candidate["checks"],
            "lesson": lesson,
        })

    return learning_results

def recommend_strategy(
    learning_results: list[dict[str, Any]],
    normalise_fn: Callable[[Any], Any],
) -> dict[str, Any]:
    """
    Recommend a strategy using lessons from relevant past experiences.

    Conflicting outcomes are treated cautiously.
    """

    successful = [
        item for item in learning_results
        if item.get("outcome") == "successful"
        and isinstance(item.get("lesson", {}).get("strategy"), dict)
        and item["lesson"]["strategy"]
    ]

    failed = [
        item for item in learning_results
        if item.get("outcome") == "failed"
    ]

    if not successful:
        return {
            "status": "no_successful_precedent",
            "strategy": None,
            "based_on": None,
            "warnings": [
                item["experience_id"] for item in failed
            ],
            "message": (
                "No successful relevant experience was found. "
                "A new strategy or further evaluation is required."
            ),
        }

    best_candidate = max(
        successful,
        key=lambda item: item["similarity"],
    )

    proposed_strategy = deepcopy(
        best_candidate["lesson"]["strategy"]
    )

    conflicting_failures = [
        item for item in failed
        if (
            isinstance(item.get("lesson", {}).get("strategy"), dict)
            and normalise_fn(
                item["lesson"]["strategy"]
            ) == normalise_fn(proposed_strategy)
        )
    ]

    if conflicting_failures:
        return {
            "status": "conflicting_evidence",
            "strategy": proposed_strategy,
            "based_on": best_candidate["experience_id"],
            "warnings": [
                item["experience_id"]
                for item in conflicting_failures
            ],
            "message": (
                "This strategy has both successful and failed "
                "historical outcomes. Further evaluation is required."
            ),
        }

    return {
        "status": "recommended",
        "strategy": proposed_strategy,
        "based_on": best_candidate["experience_id"],
        "similarity": best_candidate["similarity"],
        "warnings": [
            item["experience_id"] for item in failed
        ],
        "message": (
            "A strategy from a relevant successful experience "
            "is recommended for consideration."
        ),
    }