"""The view over all centres, against the figures that each centre froze itself."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from app.identity.access import Access, Binding, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import scoped_transaction
from app.network.care import read_care
from app.network.contracts import LotSearch, Network
from app.network.money import read_money
from app.network.service import read_network
from app.network.supply import find_lot, read_supply
from app.people.contracts import AccessDecision, HeadOfficeRequest
from app.people.service import decide_access, request_access
from app.sessions.lifecycle import Refused
from tools.demo.people import BY_LOGIN, CENTRES, ISSUER


def _one_lot(access: Access, subject: str, binding: Binding) -> LotSearch:
    return find_lot(access, subject, binding, "L0-SALINE")


def _money(access: Access, me: str, binding: Binding, network: Network) -> str:
    """The payers of a period add up to its money on the other pages."""
    money = read_money(access, me, binding)
    assert (money.weeks, money.months) == (network.weeks, network.months)
    for paid, centre in zip(money.centres, network.centres, strict=True):
        assert (paid.site_id, paid.name) == (centre.site_id, centre.name)
        for periods in ("weeks", "months"):
            for mine, all_of_it in zip(
                getattr(paid.trend, periods),
                getattr(centre.trend, periods),
                strict=True,
            ):
                (total,) = all_of_it.money or (None,)
                for column in (
                    "expected_minor", "late_minor", "under_minor", "over_minor",
                ):  # fmt: skip
                    assert sum(getattr(one, column) for one in mine.payers) == (
                        getattr(total, column) if total else 0
                    )
        # On some days of the week, nothing is late yet.
        waits = [
            one
            for one in network.actions
            if one.kind == "invoice_late" and one.site_id == centre.site_id
        ]
        assert sum(o.sessions for o in paid.late) == sum(o.count for o in waits)
        assert sum(one.amount_minor for one in paid.late) == sum(
            amount.amount_minor for one in waits for amount in one.amounts
        )
    assert {p.payer for c in money.centres for p in c.trend.weeks[-2].payers} == {
        "SCHEME-A", "SELF",
    }  # fmt: skip
    return money.model_dump_json()


def _supply(
    admin: Engine, access: Access, me: str, binding: Binding, network: Network
) -> str:
    """Each made-up centre has its own story: one runs short, and at one, stock expires."""
    supply = read_supply(access, me, binding)
    assert (supply.weeks, supply.months) == (network.weeks, network.months)
    assert [o.site_id for o in supply.centres] == [o.site_id for o in network.centres]
    for one in supply.centres:
        (known,) = (c for c in CENTRES if c.id == one.site_id)
        short = sum(week.short_days for week in one.trend.weeks)
        assert (short > 0) == (known.tubing_up_to is not None), known.code
        assert bool(one.expiring) == (known.saline_days < 90), known.code
        assert {i.code for i in one.items if i.essential} == {
            "DEMO-SALINE", "DEMO-TUBING",
        }  # fmt: skip
        assert all(lot.value_minor for lot in one.expiring)
        for week in one.trend.weeks:
            assert week.stock_days >= week.short_days
            assert week.repairs >= week.repairs_in_time
    assert any(m.open_since for one in supply.centres for m in one.machines)

    # A lot is found by its label, also after a dialyzer was used again.
    sent = supply.model_dump_json()
    for code in ("L0-SALINE", "L0-DIALYZER"):
        found = find_lot(access, me, binding, f" {code} ")
        assert [one.site_id for one in found.found] == [
            one.site_id for one in network.centres
        ]
        with admin.connect() as conn:
            used = {
                row.site_id: (row.sessions, row.patients)
                for row in conn.execute(
                    text("""
                        SELECT s.site_id, count(DISTINCT s.id) AS sessions,
                               count(DISTINCT s.patient_ref) AS patients
                        FROM care_session s
                        WHERE s.id IN (
                            SELECT u.session_id FROM actual_component c
                            JOIN serial_use u ON u.id = c.use_id
                            JOIN stock_lot l ON l.id = c.lot_id AND l.lot_code = :code
                            UNION ALL
                            SELECT u.session_id FROM serial_use u
                            JOIN serial_unit x ON x.id = u.serial_id
                            JOIN stock_lot l ON l.id = x.lot_id AND l.lot_code = :code)
                        GROUP BY 1"""),
                    {"code": code},
                )
            }
        assert {o.site_id: (o.sessions, o.patients) for o in found.found} == used
        sent += found.model_dump_json()
    assert find_lot(access, me, binding, "NO-SUCH-LOT").found == ()
    return sent


def verify(admin: Engine, runtime: Engine) -> None:
    """Both engines belong to a finished demonstration."""
    access = Access(runtime, ISSUER, (), FixedRoles(), from_database=True)
    me = str(BY_LOGIN["headoffice"].id)
    mine = access.held(me)
    network = read_network(access, me, mine[0])
    assert {one.site_id for one in network.centres} == {c.id for c in CENTRES}
    assert not network.weeks[-1].complete

    # The same sessions as in the weekly report of each centre.
    with admin.connect() as conn:
        frozen = {
            (row.site_id, row.week_start): (row.scanned, row.delivered, row.bare)
            for row in conn.execute(
                text("""
                    SELECT r.site_id, r.week_start,
                           max(v.numerator) FILTER (WHERE v.metric_code = 'verified_coverage')
                               AS scanned,
                           max(v.denominator) AS delivered,
                           max(v.numerator) FILTER (WHERE v.metric_code = 'no_recorded_use')
                               AS bare
                    FROM metric_run r JOIN metric_value v
                      ON (v.operator_id, v.site_id, v.entity_key, v.run_id)
                         = (r.operator_id, r.site_id, r.entity_key, r.id)
                    GROUP BY 1, 2""")
            )
        }
    assert len(frozen) >= len(CENTRES)
    index = {period.start: n for n, period in enumerate(network.weeks)}
    for (site, week), counts in frozen.items():
        (centre,) = (one for one in network.centres if one.site_id == site)
        shown = centre.trend.weeks[index[week]]
        assert (shown.scanned, shown.delivered, shown.unrecorded) == counts, centre.name

    # Sums are the sums of the centres, and unknown weeks do not count as zero.
    for periods in ("weeks", "months"):
        for n, total in enumerate(getattr(network.total, periods)):
            each = [getattr(one.trend, periods)[n] for one in network.centres]
            assert total.delivered == sum(one.delivered for one in each)
            assert total.centres == sum(one.booked > 0 for one in each)
            for money in total.money:
                assert money.expected_minor == sum(
                    own.expected_minor
                    for one in each
                    for own in one.money
                    if own.currency == money.currency
                )
    last = network.total.weeks[-2]
    assert last.money and last.station_days and last.used

    # Each action has somebody who can act, and the order is by priority.
    assert network.actions and all(one.owners for one in network.actions)
    order = ["safety", "money", "routine"]
    ranks = [order.index(one.priority) for one in network.actions]
    assert ranks == sorted(ranks)
    late = [a for a in network.actions if a.kind == "follow_up_late"]
    assert all(a.due_at and a.due_at < network.as_of for a in late)

    # The care view counts the same sessions, and it agrees with the records.
    care = read_care(access, me, mine[0])
    assert [(o.site_id, o.name) for o in care.centres] == [
        (o.site_id, o.name) for o in network.centres
    ]
    for periods in ("weeks", "months"):
        assert getattr(care, periods) == getattr(network, periods)
        rows = [(network.total, care.total)] + [
            (a.trend, b.trend)
            for a, b in zip(network.centres, care.centres, strict=True)
        ]
        for a, b in rows:
            for x, y in zip(getattr(a, periods), getattr(b, periods), strict=True):
                assert (x.booked, x.delivered, x.missed, x.cancelled, x.fault_hours) == (
                    y.booked, y.delivered, y.missed, y.cancelled, y.fault_hours,
                )  # fmt: skip
                assert y.lost == y.missed + y.shortened + y.cancelled
                assert y.lost == sum(one.count for one in y.causes)
                assert y.lost >= y.followed >= y.closed >= y.closed_in_time
                assert y.delivered >= y.timed >= y.four_hours
                assert y.patients >= y.patients_missed
                assert y.shifts >= y.shifts_counted >= y.shifts_short
                assert y.care_days >= y.water_days
                assert y.uses >= y.reuses >= y.uses_over_five == 0
    # What a centre typed is only at that centre, and a missing month stays unknown.
    for one in care.centres:
        assert len(one.typed) == len(care.months) and one.typed[-1] is None
        (known,) = (c for c in CENTRES if c.id == one.site_id)
        assert (one.typed[-2] is not None) == known.typed_last
        assert one.typed[-3] and one.typed[-3].month == care.months[-3].start
    done = care.total.weeks[-2]
    assert done.shortened and done.four_hours and done.staff_needed and done.water_days
    assert done.patients == len(CENTRES) * 24 and done.patient_weeks == done.patients
    with admin.connect() as conn:
        reasons = set(
            conn.scalars(
                text(
                    "SELECT DISTINCT reason FROM session_event WHERE reason IS NOT NULL"
                )
            )
        )
    assert "no_transport" in reasons
    # What somebody typed as a reason stays at the centre.
    sent = care.model_dump_json()
    assert not any(f'"{reason}"' in sent for reason in reasons - {"did_not_come"})

    sent += _money(access, me, mine[0], network)
    sent += _supply(admin, access, me, mine[0], network)

    # No patient, booking or session is in it.
    body = network.model_dump_json() + sent
    with admin.connect() as conn:
        for sql in (
            "SELECT DISTINCT payload->>'patient_ref' FROM import_row",
            "SELECT DISTINCT patient_ref::text FROM care_session",
            "SELECT id::text FROM care_session",
            "SELECT DISTINCT payload->>'source_booking_id' FROM import_row",
        ):
            private = conn.scalars(text(sql)).all()
            assert private and not any(value and value in body for value in private)

    # An assignment that ends takes its centre away at once. Others see nothing.
    ended = mine[-1]
    with admin.begin() as conn:
        conn.execute(
            text("UPDATE assignment SET revoked_at = now() WHERE id = :id"),
            {"id": ended.scope.assignment_id},
        )
    left = read_network(access, me, access.held(me)[0])
    assert ended.scope.site_id not in {one.site_id for one in left.centres}
    assert len(left.centres) == len(CENTRES) - 1
    boss = str(BY_LOGIN["manager"].id)
    for subject, binding in ((boss, access.held(boss)[0]), (boss, mine[0])):
        for read in (
            read_network,
            read_care,
            read_money,
            read_supply,
            _one_lot,
        ):
            try:
                read(access, subject, binding)
            except PermissionError:
                pass
            else:
                raise AssertionError("Somebody without the role saw all centres")
    with admin.begin() as conn:
        conn.execute(
            text("UPDATE assignment SET revoked_at = NULL WHERE id = :id"),
            {"id": ended.scope.assignment_id},
        )
    assert isinstance(ended.scope.site_id, UUID)
    assert network.as_of - timedelta(days=1) < left.as_of

    # Two administrators give the role at one centre. The view then has that centre only.
    newcomer = f"hana-{uuid4().hex[:8]}"
    first, second = (
        next(b for b in access.held(str(BY_LOGIN[login].id)) if b.scope.site_id == site)
        for login in ("admin", "admin2")
    )
    now = datetime.now(UTC)
    wanted = request_access(
        access, first.subject, first, uuid4(),
        HeadOfficeRequest(
            requested_at=now, account=newcomer, person_name="Made-up head office",
            starts_at=now, expires_at=now + timedelta(days=30), reason="compares",
        ),
    ).result.id  # fmt: skip
    for by in (first, second):
        assert access.held(newcomer) == ()
        with scoped_transaction(runtime, by.scope) as conn:
            proof = issue_proof(
                conn,
                by.scope,
                "access.decide",
                f"access/{wanted}",
                Evidence("mfa", now),
            )
        decision = AccessDecision(
            decided_at=datetime.now(UTC), verdict="approve", reason="checked",
            proof_id=proof.proof_id,
        )  # fmt: skip
        try:
            decide_access(access, by.subject, by, uuid4(), wanted, decision)
        except Refused as error:
            assert (by, error.code) == (first, "not_independent")
        else:
            assert by == second
    (given,) = access.held(newcomer)
    assert given.role == "headoffice"
    alone = read_network(access, newcomer, given)
    assert [one.site_id for one in alone.centres] == [site]
    print("Verified one view over five centres, with sums, owners and no patient.")
