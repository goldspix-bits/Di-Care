"""Give the labels of patients to their sessions, as far as the lots go."""

from collections import Counter
from collections.abc import Hashable, Mapping
from typing import TypeVar

P = TypeVar("P", bound=Hashable)
L = TypeVar("L", bound=Hashable)


def served(
    need: Mapping[P, int],
    labels: Mapping[P, Mapping[L, int]],
    room: Mapping[L, int],
) -> int:
    """The most sessions that can have a dialyzer.

    A patient has labels in some lots, and each lot has only so many units left. Whoever
    came first moves to another of their lots if somebody else needs this one.
    """
    given: dict[P, Counter[L]] = {patient: Counter() for patient in need}

    def place(patient: P, seen: set[L]) -> bool:
        for lot, count in labels.get(patient, {}).items():
            if lot in seen or given[patient][lot] >= count:
                continue
            seen.add(lot)
            if sum(held[lot] for held in given.values()) < room.get(lot, 0):
                given[patient][lot] += 1
                return True
            for other, held in given.items():
                if other != patient and held[lot] and place(other, seen):
                    held[lot] -= 1
                    given[patient][lot] += 1
                    return True
        return False

    return sum(place(patient, set()) for patient in need for _ in range(need[patient]))
