"""Exercises of the specification, with made-up money."""

from datetime import date
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.finance.rehearsal.contracts import PackageExercise, ShareExercise
from app.finance.rehearsal.routes import exercise_router
from app.finance.rehearsal.sums import package, part, share
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused

DAY = date(2026, 12, 1)
BILL = {"ref": "BILL-1", "service_date": DAY, "amount_minor": 300_000}
PAID = {"ref": "PAY-1", "charge_ref": "BILL-1", "amount_minor": 270_000}
RATE = {"share_bp": 2_000, "valid_from": date(2026, 1, 1)}


def exercise(**changes: Any) -> ShareExercise:
    given: dict[str, Any] = dict(
        basis="billed", rates=[RATE], charges=[BILL], collections=[PAID]
    )
    return ShareExercise.model_validate(given | changes)


def test_the_example_of_the_specification() -> None:
    billed, collected = share(exercise()), share(exercise(basis="collected"))
    assert (billed.share_minor, collected.share_minor) == (60_000, 54_000)
    assert billed.unresolved_minor == collected.unresolved_minor == 30_000
    assert not billed.complete
    known = {"ref": "D-1", "charge_ref": "BILL-1", "kind": "deduction"}
    done = share(exercise(differences=[known | {"amount_minor": 30_000}]))
    assert (done.unresolved_minor, done.complete) == (0, True)
    assert done.collected_share_minor == 54_000


def test_a_partial_collection_and_a_repeated_import() -> None:
    half = PAID | {"amount_minor": 100_000}
    more = PAID | {"ref": "PAY-2", "amount_minor": 50_000}
    found = share(
        exercise(
            basis="collected",
            charges=[BILL, BILL],
            collections=[half, more, half],
        )
    )
    assert (found.share_minor, found.unresolved_minor, found.repeated) == (
        30_000,
        150_000,
        2,
    )


def test_an_amended_charge_replaces_the_first() -> None:
    amended = BILL | {"revision": 2, "amount_minor": 280_000}
    found = share(exercise(charges=[amended, BILL]))
    assert (found.billed_minor, found.share_minor) == (280_000, 56_000)
    assert found.lines[0].revision == 2
    low = share(exercise(charges=[BILL | {"amount_minor": 200_000}]))
    assert low.lines[0].problem == "more_than_billed"
    assert (low.share_minor, low.complete) == (0, False)


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        (
            {"rates": [RATE, RATE | {"valid_from": date(2026, 6, 1)}]},
            "rate_overlap",
        ),
        (
            {"rates": [RATE | {"valid_to": date(2025, 1, 1)}]},
            "rate_ends_before_it_starts",
        ),
        (
            {"charges": [BILL, BILL | {"amount_minor": 1}]},
            "same_ref_other_content",
        ),
        ({"collections": [PAID | {"charge_ref": "OTHER"}]}, "unknown_charge"),
    ],
)
def test_no_result_from_wrong_input(changes: dict[str, Any], code: str) -> None:
    with pytest.raises(Refused) as caught:
        share(exercise(**changes))
    assert caught.value.code == code


def test_the_rate_of_the_day_counts() -> None:
    rates = [
        RATE | {"valid_to": date(2026, 11, 30)},
        {"share_bp": 1_000, "valid_from": DAY},
    ]
    assert share(exercise(rates=rates)).share_minor == 30_000
    without = share(exercise(rates=rates[:1]))
    assert (without.lines[0].problem, without.share_minor) == ("no_rate", 0)
    assert [part(n, 1, 2) for n in (1, 2, 3)] == [1, 1, 2]


def moves(*given: tuple[str, str, int, int | None]) -> PackageExercise:
    return PackageExercise.model_validate(
        dict(
            sessions=10,
            price_minor=2_000_000,
            sold_on=DAY,
            expires_on=date(2026, 12, 20),
            as_of=date(2026, 12, 15),
            moves=[
                dict(ref=r, kind=k, on=date(2026, 12, d), amount_minor=a)
                for r, k, d, a in given
            ],
        )
    )


def test_a_package_with_part_payment_and_refund() -> None:
    found = package(
        moves(
            ("P-1", "payment", 1, 1_000_000),
            ("S-1", "session", 2, None),
            ("S-2", "session", 4, None),
            ("S-2", "session", 4, None),
            ("R-1", "refund", 5, 700_000),
            ("R-2", "refund", 6, 600_000),
        )
    )
    assert (found.used, found.left, found.expired, found.repeated) == (2, 8, 0, 1)
    assert (found.paid_minor, found.refunded_minor) == (1_000_000, 600_000)
    assert (found.deposit_minor, found.owed_minor) == (0, 0)
    assert [(p.ref, p.problem) for p in found.problems] == [("R-1", "more_than_unused")]
    owed = package(moves(("S-1", "session", 2, None)))
    assert (owed.deposit_minor, owed.owed_minor) == (0, 200_000)


def test_a_package_expires() -> None:
    late = moves(
        ("P-1", "payment", 1, 2_000_000),
        ("S-1", "session", 2, None),
        ("S-2", "session", 21, None),
        ("S-0", "session", 20, None),
        ("S-9", "session", 28, None),
    ).model_copy(update={"as_of": date(2026, 12, 22)})
    found = package(late)
    assert (found.used, found.left, found.expired) == (2, 0, 8)
    # What happens to the rest is for the contract. It is shown, never taken.
    assert found.deposit_minor == 1_600_000
    assert [(p.ref, p.problem) for p in found.problems] == [("S-2", "after_expiry")]


def test_only_finance_rehearses_and_the_answer_says_synthetic() -> None:
    def client(role: str) -> TestClient:
        binding = Binding(
            subject="s", role=role, scope=Scope(*(UUID(int=i) for i in range(1, 6)))
        )

        class Known(Access):
            def read(self, subject: str, binding: Binding, action: str) -> str:
                if not self.policy.allows(binding, action):
                    raise Refused(403, "permission_denied")
                return "place"

        def writer(request: Request) -> tuple[str, Binding]:
            return "s", binding

        app = FastAPI()
        app.add_exception_handler(Refused, refused)
        access = Known(create_engine("sqlite://"), "", (), FixedRoles())
        app.include_router(exercise_router(access, writer))
        return TestClient(app)

    body = exercise().model_dump(mode="json")
    for role, status in (("billing", 200), ("approver", 200), ("capture", 403)):
        answer = client(role).post("/api/v1/exercises/share", json=body)
        assert answer.status_code == status, role
    answer = client("billing").post("/api/v1/exercises/share", json=body)
    assert answer.json()["synthetic"] is True
    body = moves().model_dump(mode="json")
    answer = client("billing").post("/api/v1/exercises/package", json=body)
    assert answer.json()["left"] == 10
