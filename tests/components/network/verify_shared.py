"""One site with two billing entities that share a station, and a second site."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import Engine

from app.centre.outages.contracts import FaultRequest
from app.centre.outages.service import open_fault
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.network.care import read_care
from app.network.service import read_network
from app.patients.keys import PatientKeys
from app.sessions.downtime.contracts import PaperRequest
from app.sessions.downtime.service import enter_paper
from app.sessions.service import commit_roster, read_roster
from tools.ci.services.identity import OTHER, PRIMARY, SITE

HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"


def verify(admin: Engine, runtime: Engine) -> None:
    run, operator, person = uuid4().hex[:6].upper(), PRIMARY.operator_id, uuid4()
    shared, own, far = uuid4(), uuid4(), uuid4()
    # Two entities at one site share a station. The third is somewhere else.
    places = [
        (SITE, uuid4(), (shared, own)),
        (SITE, uuid4(), (shared,)),
        (OTHER, uuid4(), (far,)),
    ]
    roles: dict[str, list[Binding]] = {}
    with admin.begin() as conn:
        sql = conn.exec_driver_sql
        # The rights of a real installation.
        rights = Path("db/grants/application.sql").read_text(encoding="utf-8")
        sql(rights.replace("{role}", "scope_reader"))
        sql(
            "INSERT INTO principal VALUES (%s,%s,'demo',%s)",
            (operator, person, str(person)),
        )
        # Each centre counts by its own clock, so both sites need the same one here.
        zones: dict[Any, str] = {
            site: sql(
                "SELECT timezone FROM site WHERE (operator_id, id) = (%s,%s)",
                (operator, site),
            ).scalar_one()
            for site in (SITE, OTHER)
        }
        zoned = "UPDATE site SET timezone = %s WHERE (operator_id, id) = (%s,%s)"
        sql(zoned, (zones[SITE], operator, OTHER))
        for n, (site, entity, stations) in enumerate(places):
            owner = (operator, site, entity)
            sql(
                "INSERT INTO billing_entity VALUES (%s,%s,%s)",
                (operator, entity, f"{run}-{n}"),
            )
            sql("INSERT INTO site_entity VALUES (%s,%s,%s)", owner)
            for role in ("capture", "headoffice"):
                scope = Scope(operator, person, site, entity, uuid4())
                sql(
                    """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                        now()-interval '9 days',now()+interval '1 day')""",
                    (operator, scope.assignment_id, person, site, entity, role),
                )
                roles.setdefault(role, []).append(
                    Binding(subject=str(person), role=role, scope=scope)
                )
            loop = uuid4()
            sql(
                """INSERT INTO centre_loop (operator_id,site_id,entity_id,loop_id,
                       version,status) VALUES (%s,%s,%s,%s,1,'held')""",
                (*owner, loop),
            )
            for station in stations:
                sql(
                    """INSERT INTO centre_station
                           (operator_id,site_id,entity_id,station_id,loop_id)
                       VALUES (%s,%s,%s,%s,%s)""",
                    (*owner, station, loop),
                )
    nurses, office = roles["capture"], roles["headoffice"]
    access = Access(
        runtime, "demo", (*nurses, *office), FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )  # fmt: skip

    now = datetime.now(UTC)
    # Three days ago in the middle of the day, in every time zone of the sites.
    begun = (now - timedelta(days=3)).replace(hour=8, minute=0, second=0, microsecond=0)
    day = begun.date()
    for n, (nurse, (site, _, stations)) in enumerate(zip(nurses, places, strict=True)):
        content = (
            HEADER + f"{run}-{n},{site},{day},AM,P-{run}-{n},HD,PAYER\n"
        ).encode()
        who = (access, nurse.subject, nurse)
        commit_roster(*who, uuid4(), content, sha256(content).hexdigest(), day, now)
        (session,) = read_roster(*who, day).sessions
        sheet = dict(
            paper_ref=f"{run}-{n}", station_id=stations[0], outcome="completed",
            started_at=begun + timedelta(hours=4 * n),
            ended_at=begun + timedelta(hours=4 * n + 4),
        )  # fmt: skip
        enter_paper(
            *who, uuid4(), session.session_id, PaperRequest.model_validate(sheet)
        )
        fault = FaultRequest(
            observed_at=now, station_id=stations[0], reason="pump_failed",
            owner_id=person, due_at=now + timedelta(days=1),
        )  # fmt: skip
        open_fault(*who, uuid4(), stations[0], fault)
    # Both entities reported the same broken station yesterday, at another hour.
    with admin.begin() as conn:
        # A fault keeps its time for good, so this skips the rules of the table.
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        for n, (_, entity, _) in enumerate(places):
            conn.exec_driver_sql(
                "UPDATE asset_fault SET opened_at = %s WHERE entity_id = %s",
                (now - timedelta(hours=30 - 10 * (n % 2)), entity),
            )

    def view() -> tuple[Any, Any]:
        me = office[0]
        return (
            read_network(access, me.subject, me),
            read_care(access, me.subject, me),
        )

    network, care = view()
    assert len(network.centres) == len(care.centres) == 3

    def months(found: Any, name: str) -> tuple[list[Any], Any]:
        """Over all months, so that this holds on every day of the year."""
        each = [
            sum((getattr(one, name) for one in centre.trend.months), Decimal(0))
            for centre in found.centres
        ]
        return sorted(each), sum(
            (getattr(one, name) for one in found.total.months), Decimal(0)
        )

    # Each session is one session, whoever sends the invoice.
    assert months(network, "delivered") == ([1, 1, 1], 3)
    # The entities have 2 and 1 stations, but the site has 2. With the other site: 3.
    assert months(network, "station_days") == ([1, 1, 2], 3)
    each, total = months(care, "station_hours")
    one = each[0]
    assert one > 72 and each[1] == one
    assert abs(each[2] - 2 * one) <= Decimal("0.3")
    assert abs(total - 3 * one) <= Decimal("0.3")
    # Out of use for 30 hours at the site and 30 at the other one, not for 80.
    for found in (network, care):
        each, total = months(found, "fault_hours")
        assert [round(hours) for hours in each] == [20, 30, 30], each
        assert round(total) == 60, total
    booked = [one for one in network.total.months if one.booked]
    assert sum(one.centres for one in booked) == 2 * len(booked)

    # When the access to one entity ends, the other one keeps its whole share.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE assignment SET revoked_at = now() WHERE id = %s",
            (office[1].scope.assignment_id,),
        )
    network, care = view()
    assert places[1][1] not in {one.entity_id for one in network.centres}
    assert months(network, "station_days") == ([1, 2], 3)
    assert round(months(care, "fault_hours")[1]) == 60
    with admin.begin() as conn:
        conn.exec_driver_sql(zoned, (zones[OTHER], operator, OTHER))
    print(
        "Verified that a station of two billing entities is one station of the total."
    )
