"""The tablets of all centres come back at the same moment, and every answer is lost once."""

from sqlalchemy import Engine

from app.identity.access import Access, FixedRoles
from app.patients.keys import PatientKeys
from tools.demo.people import ISSUER
from tools.scale.burst import burst


def verify(admin: Engine, runtime: Engine) -> None:
    access = Access(
        runtime, ISSUER, (), FixedRoles(), from_database=True,
        patients=PatientKeys(synthetic=True),
    )  # fmt: skip
    # More than one batch each. The service itself lets fewer in at a time.
    found = burst(admin, access, tablets=2, kept=55, workers=4)
    assert (found["tablets"], found["events"]) == (10, 550), found
    # Each one has one effect and one final answer, although it was sent twice.
    assert found["accepted"] == 550 and found["stored"] == (550, 550, 550), found
    print(
        f"Verified 550 readings of ten tablets at five centres, sent twice at the same"
        f" time in {found['seconds']} seconds, without a loss or a second effect."
    )
