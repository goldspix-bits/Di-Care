"""Three days without a connection at one full centre, sent by two tablets afterwards.

17 stations, three shifts a day: 153 treatments from numbered paper sheets, a scanned
dialyzer for each, and a reading of the water every hour. Every answer is lost once.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from time import perf_counter
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.patients.keys import PatientKeys
from app.sessions.downtime.contracts import PaperRequest
from app.sessions.downtime.service import enter_paper, list_paper
from app.sessions.service import commit_roster, read_roster
from app.stock.catalogue.service import Catalogue
from app.sync.contracts import DeviceRequest, SyncRequest
from app.sync.service import enrol_device, sync
from tools.ci.services.identity import PRIMARY, SITE

HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
STATIONS, SHIFTS, HOURS = 17, 9, 72
TREATMENTS = STATIONS * SHIFTS


def verify(admin: Engine, runtime: Engine) -> None:
    run, operator, entity = uuid4().hex[:6].upper(), PRIMARY.operator_id, uuid4()
    nurse_id, boss_id, loop, meter = PRIMARY.principal_id, uuid4(), uuid4(), uuid4()
    stations = [uuid4() for _ in range(STATIONS)]

    def binding(person: UUID, role: str) -> Binding:
        scope = Scope(operator, person, SITE, entity, uuid4())
        return Binding(subject=str(person), role=role, scope=scope)

    nurse, keeper = binding(nurse_id, "capture"), binding(nurse_id, "warehouse")
    boss = binding(boss_id, "manager")
    owner = (operator, SITE, entity)
    with admin.begin() as conn:
        sql = conn.exec_driver_sql
        sql("GRANT SELECT, INSERT ON public.downtime_entry TO scope_reader")
        sql("GRANT SELECT ON public.downtime_review TO scope_reader")
        sql(
            "INSERT INTO principal VALUES (%s,%s,'demo',%s)",
            (operator, boss_id, str(boss_id)),
        )
        sql("INSERT INTO billing_entity VALUES (%s,%s,%s)", (operator, entity, run))
        sql("INSERT INTO site_entity VALUES (%s,%s,%s)", owner)
        for held in (nurse, keeper, boss):
            sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '5 days',now()+interval '1 day')""",
                (operator, held.scope.assignment_id, held.scope.principal_id, SITE,
                 entity, held.role),
            )  # fmt: skip
        sql(
            """INSERT INTO centre_loop (operator_id,site_id,entity_id,loop_id,version,
                   status) VALUES (%s,%s,%s,%s,1,'held')""",
            (*owner, loop),
        )
        for station in stations:
            sql(
                """INSERT INTO centre_station
                       (operator_id,site_id,entity_id,station_id,loop_id)
                   VALUES (%s,%s,%s,%s,%s)""",
                (*owner, station, loop),
            )
        sql(
            """INSERT INTO asset_meter VALUES (%s,%s,%s,DEFAULT,%s,%s,'loop',%s,'tds',
                   'ppm',1,false)""",
            (*owner, meter, loop, loop),
        )

    catalogue, lots = Catalogue(runtime), {}
    received = TREATMENTS + 10
    for name in ("DZ", "TUBING", "SALINE"):
        item, conversion, line, lot, receipt = (uuid4() for _ in range(5))
        catalogue.add_item(keeper.scope, item, f"{run}-{name}", "each")
        catalogue.add_conversion(keeper.scope, conversion, item, 1, "each", "1")
        catalogue.receive(
            keeper.scope, uuid4(), "supplier", f"{run}-{name}", line, item, conversion,
            str(received), lot, f"{run}-{name}", datetime(2099, 1, 1).date(), receipt,
        )  # fmt: skip
        lots[name] = (item, lot, receipt)
    recipe = uuid4()
    catalogue.add_recipe(
        keeper.scope, recipe, f"{run}-KIT", 1,
        [(uuid4(), lots["TUBING"][0], "1"), (uuid4(), lots["SALINE"][0], "0.5")],
    )  # fmt: skip
    for n in range(TREATMENTS):
        catalogue.issue_label(
            keeper.scope, uuid4(), f"{run}-{n}", "OPERATOR", 3, "WAREHOUSE",
            lots["DZ"][1], lots["DZ"][2],
        )  # fmt: skip

    access = Access(
        runtime, "demo", (nurse, boss), FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )  # fmt: skip
    who = (access, nurse.subject, nurse)
    now = datetime.now(UTC)
    lost = now - timedelta(hours=HOURS)
    day = lost.date()
    # The roster of these days was imported before the connection went away.
    content = (
        HEADER
        + "".join(
            f"{run}-{n},{SITE},{day},S{n // STATIONS},P-{run}-{n},HD,PAYER\n"
            for n in range(TREATMENTS)
        )
    ).encode()
    commit_roster(*who, uuid4(), content, sha256(content).hexdigest(), day, now)
    sessions: dict[int, UUID] = {}
    cursor: str | None = None
    while True:
        page = read_roster(*who, day, cursor=cursor)
        sessions |= {
            int(s.source_booking_id.split("-")[1]): s.session_id for s in page.sessions
        }
        if (cursor := page.next_cursor) is None:
            break
    assert len(sessions) == TREATMENTS

    def treatment(n: int) -> tuple[datetime, datetime]:
        begun = lost + timedelta(hours=8 * (n // STATIONS), minutes=n % STATIONS)
        return begun, begun + timedelta(hours=4)

    def sheet(n: int) -> PaperRequest:
        begun, ended = treatment(n)
        short = {"outcome": "shortened", "reason": "power_failure"}
        return PaperRequest.model_validate(
            dict(paper_ref=f"{run}-{n}", station_id=stations[n % STATIONS],
                 started_at=begun, ended_at=ended, outcome="completed")
            | (short if n % 10 == 0 else {})
        )  # fmt: skip

    def scan(n: int) -> dict[str, Any]:
        parts = [
            dict(line_id=uuid4(), lot_id=lots[name][1], quantity=quantity)
            for name, quantity in (("TUBING", "1"), ("SALINE", "0.5"))
        ]
        request = {
            "occurred_at": treatment(n)[0] + timedelta(minutes=5),
            "serial": f"{run}-{n}", "serial_version": 0, "capture": "barcode",
            "kit": {"recipe_id": recipe, "components": parts},
        }  # fmt: skip
        return dict(kind="use", session_id=sessions[n], request=request)

    def reading(hour: int) -> dict[str, Any]:
        at = lost + timedelta(hours=hour, minutes=30)
        request = dict(meter_id=meter, value="9", unit="ppm", captured_at=at)
        return dict(kind="reading", request=request)

    # What each tablet keeps, in the order in which it was saved.
    tablets, papers = (uuid4(), uuid4()), [(n, uuid4()) for n in range(TREATMENTS)]
    secrets = ("0" * 64, "1" * 64)
    kept = []
    for device in range(2):
        enrol_device(
            access, boss.subject, boss, uuid4(), tablets[device],
            DeviceRequest(
                occurred_at=now, key_ref=f"safe/{run}-{device}",
                proof_hash=sha256(secrets[device].encode()).hexdigest(),
            ),
        )  # fmt: skip
        bodies = [scan(n) for n in range(device, TREATMENTS, 2)]
        bodies += [reading(hour) for hour in range(device, HOURS, 2)]
        kept.append(
            [
                dict(sequence=i, event_id=uuid4(), recorded_by=nurse_id, body=body)
                for i, body in enumerate(bodies, 1)
            ]
        )
    waiting = TREATMENTS + sum(map(len, kept))

    def give(device: int) -> list[tuple[int, str, str | None]]:
        """Send everything of one tablet. Each answer is lost once."""
        answers: list[tuple[int, str, str | None]] = []
        for n, key in papers[device::2]:
            paper, _ = enter_paper(*who, key, sessions[n], sheet(n))
            repeated, new = enter_paper(*who, key, sessions[n], sheet(n))
            assert repeated.receipt == paper.receipt and not new
        for start in range(0, len(kept[device]), 50):
            request = SyncRequest.model_validate(
                {
                    "events": kept[device][start : start + 50],
                    "proof": secrets[device],
                }
            )
            first = sync(*who, tablets[device], request).results
            assert sync(*who, tablets[device], request).results == first
            answers += [(r.sequence, r.status, r.reason) for r in first]
        return answers

    def books() -> list[list[tuple[Any, ...]]]:
        queries = (
            "SELECT state, count(*) FROM care_session WHERE entity_id = %s"
            " GROUP BY 1 ORDER BY 1",
            "SELECT count(*), count(DISTINCT session_id), count(DISTINCT serial_id),"
            " max(use_no) FROM serial_use WHERE entity_id = %s",
            "SELECT count(*), count(DISTINCT captured_at) FROM asset_reading"
            " WHERE entity_id = %s",
            "SELECT count(*) FROM downtime_entry WHERE entity_id = %s",
            "SELECT count(*) FROM dispute WHERE entity_id = %s",
            "SELECT status, count(*) FROM sync_result WHERE entity_id = %s GROUP BY 1",
            "SELECT lot_id::text, sum(qty_signed)::float FROM stock_movement"
            " WHERE entity_id = %s GROUP BY 1 ORDER BY 1",
        )
        with admin.connect() as conn:
            return [
                [tuple(row) for row in conn.exec_driver_sql(q, (entity,))]
                for q in queries
            ]

    begun = perf_counter()
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(give, range(2)))
    took = perf_counter() - begun
    for device, found in enumerate(answers):
        assert found == [(e["sequence"], "accepted", None) for e in kept[device]], [
            a for a in found if a[1] != "accepted"
        ][:5]
    result = books()
    short = len(range(0, TREATMENTS, 10))
    left = {"DZ": 10.0, "TUBING": 10.0, "SALINE": received - TREATMENTS / 2}
    assert result == [
        [("completed", TREATMENTS - short), ("shortened", short)],
        [(TREATMENTS, TREATMENTS, TREATMENTS, 1)],
        [(HOURS, HOURS)],
        [(TREATMENTS,)],
        [(0,)],
        [("accepted", TREATMENTS + HOURS)],
        sorted((str(lots[name][1]), rest) for name, rest in left.items()),
    ], result
    # Both send everything once more, the other one first. Nothing changes.
    assert [give(1), give(0)] == answers[::-1]
    assert books() == result
    # A manager still has to compare every sheet, and none counts as compared.
    open_sheets = list_paper(access, boss.subject, boss).entries
    assert {e.verdict for e in open_sheets} == {None}
    assert len(open_sheets) == TREATMENTS
    print(
        f"Verified {waiting} entries of a three-day outage from two tablets, each sent"
        f" twice in {took:.0f} seconds, without a loss or a second effect."
    )
