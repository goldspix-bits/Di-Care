"""A camera beside the paper: compared, never used, under real grants."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError

from app.assist.camera.policy import Camera
from app.assist.camera.service import read_trials, take_image
from app.assist.gateway import Kind, StandIn, dot, hide
from app.centre.readings.contracts import ReadingRequest
from app.centre.readings.service import record_reading
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.patients.keys import PatientKeys
from app.sessions.lifecycle import Refused
from tools.ci.services.identity import BLAIR, PRIMARY

ASSET, METER = UUID(int=143_001), UUID(int=143_002)


class Counting(StandIn):
    def __init__(self) -> None:
        self.calls = 0

    def read(self, kind: Kind, content: bytes) -> object:
        self.calls += 1
        return super().read(kind, content)


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def display(value: str, unit: str = "ppm", confidence: float = 0.97) -> bytes:
    return hide(
        dot(), "meter", {"value": {"value": value, "confidence": confidence}, "unit": unit}
    )  # fmt: skip


def verify(admin: Engine, runtime: Engine) -> None:
    owner = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)
    people = {}
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("""GRANT SELECT, INSERT ON public.camera_image TO scope_reader;
               GRANT SELECT ON public.asset_meter, public.asset_reading,
                   public.loop_policy, public.loop_check
                   TO scope_reader""")
        run(
            """INSERT INTO asset_meter (operator_id,site_id,entity_id,id,asset_id,
                   asset_kind,kind,unit,revision,cumulative)
               VALUES (%s,%s,%s,%s,%s,'meter','tds','ppm',1,false)""",
            (*owner, METER, ASSET),
        )
        for n, (name, person, role) in enumerate(
            (
                ("nurse", PRIMARY.principal_id, "capture"),
                ("clerk", PRIMARY.principal_id, "billing"),
                ("manager", BLAIR, "manager"),
            )
        ):
            grant = UUID(int=143_060 + n)
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (owner[0], grant, person, *owner[1:], role),
            )
            people[name] = Binding(
                subject=str(person), role=role,
                scope=Scope(owner[0], person, *owner[1:], grant),
            )  # fmt: skip
    access = Access(
        runtime,
        "demo",
        tuple(people.values()),
        FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )
    reader = Counting()
    cameras = (
        Camera(
            name="ro-1", operator_id=owner[0], site_id=owner[1], entity_id=owner[2],
            meter_id=METER,
        ),
        # A camera of another place is unknown here.
        Camera(name="far", operator_id=owner[0], site_id=uuid4(), meter_id=METER),
    )  # fmt: skip
    nurse, manager = people["nurse"], people["manager"]

    def now() -> datetime:
        return datetime.now(UTC)

    def send(
        content: bytes, at: datetime, name: str = "ro-1", key: UUID | None = None,
        by: Binding = nurse,
    ) -> Any:  # fmt: skip
        return take_image(
            access, by.subject, by, reader, cameras, key or uuid4(), name, at, content
        )

    def readings() -> int:
        with admin.connect() as conn:
            found: int = conn.exec_driver_sql(
                "SELECT count(*) FROM asset_reading"
            ).scalar_one()
        return found

    before = readings()
    moment = now()
    key = uuid4()
    first = send(display("42.5"), moment, key=key)
    assert (first.result.outcome, first.created, reader.calls) == ("read", True, 1)
    again = send(display("42.5"), moment, key=key)
    assert (again.result, again.created, reader.calls) == (first.result, False, 1)

    # An old picture is not even read. A doubt or a wrong unit gives no value.
    assert send(display("42.5"), now() - timedelta(hours=1)).result.outcome == "stale"
    assert reader.calls == 1
    for content, outcome in (
        (display("42.5", confidence=0.5), "ambiguous"),
        (display("42.5", unit="psi"), "ambiguous"),
        (display("about 42"), "ambiguous"),
        (dot(), "unreadable"),
        (hide(dot(), "meter", {}, outage=True), "unavailable"),
    ):
        assert send(content, now()).result.outcome == outcome, outcome
    refused("unknown_file_type", lambda: send(b"plain", now()))
    refused("unknown_camera", lambda: send(display("1"), now(), "far"))
    refused("time_in_future", lambda: send(display("1"), now() + timedelta(minutes=10)))
    try:
        send(display("1"), now(), by=people["clerk"])
    except PermissionError:
        pass
    else:
        raise AssertionError("A clerk sent a picture")

    # The nearest reading of a person stands beside it, and the camera adds none.
    assert readings() == before
    for value, minutes in (("40", 25), ("42.50", 3)):
        at = moment - timedelta(minutes=minutes)
        record_reading(
            access, nurse.subject, nurse, uuid4(),
            ReadingRequest(meter_id=METER, value=value, unit="ppm", captured_at=at),
        )  # fmt: skip
    (trial,) = read_trials(access, manager.subject, manager, cameras).trials
    seen = {image.image_id: image for image in trial.images}[key]
    assert (seen.value, seen.by_hand, seen.same) == ("42.5", "42.5", True)
    assert (trial.compared, trial.exact, len(trial.images)) == (1, 1, 7)
    # 24 hours, of which pictures were taken in the last one or two.
    assert 22 <= len(trial.gaps) <= 23

    for engine, statement in (
        (runtime, "UPDATE camera_image SET value = 1"),
        (admin, "DELETE FROM camera_image"),
    ):
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(statement)
        except DBAPIError:
            continue
        raise AssertionError(f"Expected a refusal: {statement}")
    print("Verified a camera whose values are compared and never used.")
