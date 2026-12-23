"""Prove cover, policy bindings and single-use approval proofs on PostgreSQL."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from app.identity.proof import Evidence, issue_proof, use_proof
from app.identity.scope import Scope, scoped_transaction
from app.sessions.lifecycle import Refused
from tools.ci.services.identity import (
    COVER,
    GRANT,
    PRIMARY,
    SECOND,
    SITE_ONLY,
    A,
    denied,
)

ACTION, OBJECT = "loop.release", "loop/1"
MODEL = "01JF000000000000000000MODEL"


def active(runtime: Engine, scope: Scope) -> bool:
    try:
        with scoped_transaction(runtime, scope) as conn:
            return bool(conn.scalar(text("SELECT count(*) = 1 FROM public.site")))
    except PermissionError:
        return False


def synced(runtime: Engine, scope: Scope, role: str, model: str = MODEL) -> bool:
    with scoped_transaction(runtime, scope) as conn:
        found = conn.scalar(
            text("SELECT public.policy_synced(:model, :role)"),
            {"model": model, "role": role},
        )
    assert isinstance(found, bool)
    return found


def verify(admin: Engine, runtime: Engine) -> None:
    with admin.begin() as conn:
        conn.exec_driver_sql("""
            GRANT EXECUTE ON FUNCTION public.policy_synced(text, text) TO scope_reader;
            GRANT SELECT, INSERT ON public.step_up_proof TO scope_reader;
            GRANT UPDATE (consumed_event) ON public.step_up_proof TO scope_reader;
        """)
    cover_rules(admin, runtime)
    binding_rules(admin, runtime)
    proof_rules(admin, runtime)
    print("Verified cover, policy bindings and single-use proofs on PostgreSQL.")


def cover_rules(admin: Engine, runtime: Engine) -> None:
    # The upgrade kept the cover that was already approved, with its own window.
    with admin.connect() as conn:
        assert conn.exec_driver_sql("""
            SELECT count(*), bool_and((c.delegate_id, c.starts_at, c.ends_at)
                                      = (a.principal_id, a.starts_at, a.expires_at))
            FROM public.assignment a LEFT JOIN public.cover_grant c
              ON (c.operator_id, c.assignment_id) = (a.operator_id, a.id)
            WHERE a.delegated_from IS NOT NULL""").one() == (1, True)
    assert active(runtime, COVER)

    # Later proofs use that cover, so the rest works on assignments of its own.
    add = """INSERT INTO public.cover_grant
        (operator_id, assignment_id, delegate_id, starts_at, ends_at)
        VALUES (%s, %s, %s, now() + %s * interval '1 minute',
                now() + %s * interval '1 minute')"""

    def delegate() -> Scope:
        assignment = uuid4()
        with admin.begin() as conn:
            conn.exec_driver_sql(
                """INSERT INTO public.assignment
                       (operator_id, id, principal_id, site_id, entity_id, relation,
                        model_version, starts_at, expires_at, delegated_from)
                   VALUES (%s, %s, %s, %s, %s, 'capture', 'v1',
                           now() - interval '1 hour', now() + interval '1 hour', %s)""",
                (
                    A,
                    assignment,
                    COVER.principal_id,
                    COVER.site_id,
                    COVER.entity_id,
                    GRANT,
                ),
            )
        return replace(COVER, assignment_id=assignment)

    # A delegated assignment without cover gives nothing.
    late = delegate()
    assert not active(runtime, late)
    for person, start, end in (
        (PRIMARY.principal_id, -5, 5),  # not the person who was assigned
        (COVER.principal_id, -5, 600),  # longer than the assignment
    ):
        with denied("23514"), admin.begin() as conn:
            conn.exec_driver_sql(add, (A, late.assignment_id, person, start, end))
    with denied("23514"), admin.begin() as conn:
        conn.exec_driver_sql(add, (A, GRANT, PRIMARY.principal_id, -5, 5))
    with admin.begin() as conn:
        conn.exec_driver_sql(add, (A, late.assignment_id, COVER.principal_id, 10, 20))
    assert not active(runtime, late), "cover has not started"

    # Ending the cover stops the delegate at once, even on an open transaction.
    covered = delegate()
    with admin.begin() as conn:
        conn.exec_driver_sql(add, (A, covered.assignment_id, COVER.principal_id, -5, 5))
    assert active(runtime, covered)
    change = """UPDATE public.cover_grant SET revoked_at = {}
        WHERE operator_id = %s AND assignment_id = %s"""
    with scoped_transaction(runtime, covered) as conn:
        with admin.begin() as other:
            other.exec_driver_sql(change.format("now()"), (A, covered.assignment_id))
        assert conn.scalar(text("SELECT count(*) FROM public.site")) == 0
    assert not active(runtime, covered)
    assert active(runtime, PRIMARY) and active(runtime, COVER)
    with denied("55000"), admin.begin() as conn:
        conn.exec_driver_sql(change.format("NULL"), (A, covered.assignment_id))
    with denied("42501"), scoped_transaction(runtime, PRIMARY) as conn:
        conn.exec_driver_sql("SELECT count(*) FROM public.cover_grant")


def binding_rules(admin: Engine, runtime: Engine) -> None:
    def state(assignment: UUID) -> tuple[object, ...]:
        with admin.connect() as conn:
            return tuple(
                conn.exec_driver_sql(
                    """SELECT tuple_user, relation, tuple_ref, sync_state, version
                       FROM public.policy_binding
                       WHERE operator_id = %s AND assignment_id = %s""",
                    (A, assignment),
                ).one()
            )

    def sync(model: str = MODEL) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql(
                """UPDATE public.policy_binding SET sync_state = 'synced',
                       model_version = %s, synced_at = now()
                   WHERE operator_id = %s AND assignment_id = %s""",
                (model, A, GRANT),
            )

    # Every existing assignment has a binding, and none counts as confirmed yet.
    with admin.connect() as conn:
        assert conn.exec_driver_sql("""
            SELECT bool_and(b.sync_state = 'pending') FROM public.assignment a
            LEFT JOIN public.policy_binding b
              ON (b.operator_id, b.assignment_id) = (a.operator_id, a.id)""").scalar_one()
    user = f"user:{A}/{PRIMARY.principal_id}"
    site = f"scope:{A}/{PRIMARY.site_id}/"
    assert state(GRANT) == (
        user,
        "capture",
        site + str(PRIMARY.entity_id),
        "pending",
        1,
    )
    assert state(SITE_ONLY.assignment_id)[2] == site + "site"
    assert not synced(runtime, PRIMARY, "capture")
    sync()
    assert synced(runtime, PRIMARY, "capture")
    assert not synced(runtime, PRIMARY, "billing"), "another role"
    assert not synced(runtime, PRIMARY, "capture", "another-model")
    assert not synced(runtime, SECOND, "capture"), "another operator's same grant ID"
    assert not synced(runtime, SITE_ONLY, "capture")
    with runtime.connect() as conn:
        assert not conn.scalar(
            text("SELECT public.policy_synced(:m, 'capture')"), {"m": MODEL}
        )

    # Changing the grant makes the confirmed relationship stale.
    for relation in ("billing", "capture"):
        with admin.begin() as conn:
            conn.exec_driver_sql(
                "UPDATE public.assignment SET relation = %s"
                " WHERE operator_id = %s AND id = %s",
                (relation, A, GRANT),
            )
        assert state(GRANT)[1:4:2] == (relation, "stale")
        assert not synced(runtime, PRIMARY, relation)
    assert state(GRANT)[4] == 3
    sync()
    for statement in (
        "SELECT count(*) FROM public.policy_binding",
        "UPDATE public.policy_binding SET sync_state = 'synced'",
    ):
        with denied("42501"), scoped_transaction(runtime, PRIMARY) as conn:
            conn.exec_driver_sql(statement)


def proof_rules(admin: Engine, runtime: Engine) -> None:
    now = datetime.now(UTC)
    fresh = Evidence("mfa", now)

    def refused(call: Callable[[], object]) -> None:
        try:
            call()
        except Refused as error:
            assert (error.status, error.code) == (403, "step_up_required"), error
            return
        raise AssertionError("Expected a refusal")

    def issue(scope: Scope = PRIMARY, evidence: Evidence = fresh) -> UUID:
        with scoped_transaction(runtime, scope) as conn:
            return issue_proof(conn, scope, ACTION, OBJECT, evidence).proof_id

    def use(
        proof: UUID,
        scope: Scope = PRIMARY,
        action: str = ACTION,
        target: str = OBJECT,
        fail: bool = False,
    ) -> None:
        with scoped_transaction(runtime, scope) as conn:
            event = event_in(conn, scope)
            use_proof(conn, proof, action, target, event)
            if fail:
                raise RuntimeError("The command failed after its proof")

    def event_in(conn: object, scope: Scope) -> UUID:
        event = uuid4()
        conn.execute(  # type: ignore[attr-defined]
            text("""INSERT INTO public.observation
                (operator_id, event_id, site_id, entity_id, actor_id, event_type,
                 schema_version, correlation_id, occurred_at, business_date,
                 site_timezone, payload)
                VALUES (:operator, :event, :site, :entity, :actor, 'demo', 1, :event,
                        now(), current_date, 'UTC', '{}')"""),
            dict(
                operator=scope.operator_id, event=event, site=scope.site_id,
                entity=scope.entity_id, actor=scope.principal_id,
            ),
        )  # fmt: skip
        return event

    proof = issue()
    refused(lambda: use(proof, action="stock.adjustment.decide"))
    refused(lambda: use(proof, target="loop/2"))
    refused(lambda: use(proof, scope=SITE_ONLY))
    refused(lambda: use(proof, scope=SECOND))
    refused(lambda: use(uuid4()))
    # A command that fails gives its proof back. One that commits spends it.
    try:
        use(proof, fail=True)
    except RuntimeError:
        pass
    use(proof)
    refused(lambda: use(proof))

    # Two approvals race for one proof. Exactly one of them commits.
    shared = issue()

    def attempt(_: int) -> bool:
        try:
            use(shared)
        except Refused:
            return False
        return True

    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(attempt, range(4))) == [False, False, False, True]

    # Old or future logins are no evidence, whatever the caller claims.
    for age in (timedelta(minutes=-6), timedelta(minutes=2)):
        with denied("23514"):
            issue(evidence=Evidence("mfa", now + age))

    # The database holds the same rules against a faulty caller.
    late = issue()
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            """UPDATE public.step_up_proof SET created_at = now() - interval '9 minutes',
                   expires_at = now() - interval '4 minutes' WHERE id = %s""",
            (late,),
        )
    refused(lambda: use(late))
    with denied("55000"), scoped_transaction(runtime, PRIMARY) as conn:
        conn.execute(
            text("UPDATE public.step_up_proof SET consumed_event = :e WHERE id = :id"),
            {"e": event_in(conn, PRIMARY), "id": late},
        )
    for statement in (
        "UPDATE public.step_up_proof SET expires_at = now() + interval '1 hour'",
        "UPDATE public.step_up_proof SET action = 'stock.adjustment.decide'",
        "DELETE FROM public.step_up_proof",
    ):
        with denied("42501"), scoped_transaction(runtime, PRIMARY) as conn:
            conn.exec_driver_sql(statement)
    with denied("55000"), admin.begin() as conn:
        conn.exec_driver_sql("DELETE FROM public.step_up_proof")
    with runtime.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM public.step_up_proof")) == 0
