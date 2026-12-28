"""Prepared figures give the same pages, and only to whom they may be shown now."""

from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError

from app.identity.access import Access, FixedRoles
from app.identity.scope import scoped_transaction
from app.jobs.network import due, make_due
from app.network import care, money, prepared, service, supply
from app.patients.keys import PatientKeys
from tools.demo.people import BY_LOGIN, ISSUER

LIVE = (
    ("network", service.read_network),
    ("care", care.read_care),
    ("money", money.read_money),
    ("supply", supply.read_supply),
)
# These move with the clock, also between two live answers.
_MOVES = {"as_of", "oldest_at", "fault_hours", "station_hours"}


def _still(page: Any) -> Any:
    if isinstance(page, dict):
        return {k: _still(v) for k, v in page.items() if k not in _MOVES}
    return [_still(one) for one in page] if isinstance(page, list) else page


def verify(admin: Engine, runtime: Engine, role: str) -> None:
    access = Access(
        runtime, ISSUER, (), FixedRoles(), from_database=True,
        patients=PatientKeys(synthetic=True),
    )  # fmt: skip
    me = str(BY_LOGIN["headoffice"].id)
    here = next(one for one in access.held(me) if one.role == "headoffice")

    def read(page: Any, subject: str = me, binding: Any = here) -> Any:
        return prepared.read(access, subject, binding, page)

    # Nothing is made up for a centre that has no figures yet.
    assert (read("network").centres, read("network").waiting) == ((), 5)

    # The login of the application can read under the rule, and never write or list.
    for refused in (due, lambda access: make_due(access)):
        with pytest.raises(DBAPIError, match="permission denied"):
            refused(access)
    with admin.begin() as conn:
        rights = Path("db/grants/jobs.sql").read_text(encoding="utf-8")
        conn.exec_driver_sql(rights.replace("{role}", role))

    assert len(due(access)) == 5
    assert make_due(access) == (5, 0)
    assert due(access) == []
    for name, live in LIVE:
        made, now = read(name), live(access, me, here)
        assert made.waiting == 0 and made.oldest_at is not None
        assert _still(made.model_dump(mode="json")) == _still(
            now.model_dump(mode="json")
        ), name
        assert now.oldest_at is None

    # No page holds a reference to a patient.
    with admin.connect() as conn:
        sql = conn.exec_driver_sql
        assert (
            sql(
                """SELECT count(*) FROM network_figure f
               WHERE EXISTS (SELECT FROM care_session s
                             WHERE f.body::text LIKE '%%' || s.patient_ref || '%%')"""
            ).scalar_one()
            == 0
        )

    # A new record makes its own centre due, and no other.
    first = here.scope
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE network_figure SET computed_at = computed_at - interval '2 minutes'"
        )
        conn.exec_driver_sql(
            """INSERT INTO event_audit (operator_id, site_id, entity_id, actor_id,
                   command_key, action, decision)
               VALUES (%s,%s,%s,%s,gen_random_uuid(),'submit','accepted')""",
            (first.operator_id, first.site_id, first.entity_id, first.principal_id),
        )
    assert [one.site_id for one in due(access)] == [first.site_id]
    assert make_due(access) == (1, 0)
    assert read("care").oldest_at < read("care").as_of - timedelta(minutes=2)

    # Other roles see nothing, not even beside the function.
    others = [
        (login, binding)
        for login in BY_LOGIN
        for binding in access.held(str(BY_LOGIN[login].id))
        if binding.role != "headoffice"
    ]
    assert len({binding.role for _, binding in others}) > 5
    for login, binding in others:
        with pytest.raises(PermissionError):
            read("network", str(BY_LOGIN[login].id), binding)
        with scoped_transaction(runtime, binding.scope) as conn:
            stored = conn.exec_driver_sql("SELECT count(*) FROM network_figure")
            assert stored.scalar_one() == 0, login

    # Access that has ended counts at once, although the figures are still stored.
    lost = next(o for o in access.held(me) if o.scope.site_id != first.site_id).scope

    def end(when: str) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql(
                f"UPDATE assignment SET revoked_at = {when} WHERE id = %s",
                (lost.assignment_id,),
            )

    def sites() -> set[UUID]:
        return {one.site_id for one in read("network").centres}

    end("now()")
    try:
        assert len(sites()) == 4 and lost.site_id not in sites()
    finally:
        end("NULL")
    assert len(sites()) == 5

    # Figures of another version or of another week are not shown as today's.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE network_figure SET day = day - 40 WHERE site_id = %s",
            (first.site_id,),
        )
    assert (len(sites()), read("network").waiting) == (4, 1)
    assert make_due(access) == (1, 0) and len(sites()) == 5
    print("Verified prepared figures against the live pages, with access and changes.")
