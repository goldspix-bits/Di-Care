"""The view over all centres, against the figures that each centre froze itself."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from app.identity.access import Access, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import scoped_transaction
from app.network.service import read_network
from app.people.contracts import AccessDecision, HeadOfficeRequest
from app.people.service import decide_access, request_access
from app.sessions.lifecycle import Refused
from tools.demo.people import BY_LOGIN, CENTRES, ISSUER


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

    # No patient, booking or session is in it.
    body = network.model_dump_json()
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
        try:
            read_network(access, subject, binding)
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
