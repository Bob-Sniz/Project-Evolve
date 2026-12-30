from typing import Any
from uuid import uuid4


def receive_problem() -> dict[str, Any] | None:
    """
    Receive a new problem from the user through the terminal.
    """

    print("\nEVOLVE is ready to receive a problem.")
    problem = input("Enter a problem (or type 'exit' to quit): ").strip()

    if problem.lower() == "exit":
        return None

    if not problem:
        print("No problem was entered.")
        return {}

    return {
        "id": f"NEW-{uuid4().hex[:8].upper()}",
        "problem": problem,
        "context": {},
    }
