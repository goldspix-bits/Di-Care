"""Exercise versioned pricing and tenant isolation on PostgreSQL."""

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from time import monotonic, sleep
from uuid import UUID

from sqlalchemy import Engine

from app.finance.contracts.fixture import FixtureRate, import_fixture_rates
from app.finance.contracts.pricing import (
    PostgresPrices,
    Price,
    RateKey,
    RateUnavailable,
    ServiceDisposition,
)
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope, scoped_transaction
from tools.ci.services.identity import OTHER, PRIMARY, SECOND, SITE_ONLY, Y, denied


class SyntheticPricing(FixedRoles):
    def allows(self, binding: Binding, action: str) -> bool:
        return super().allows(binding, action) or action == "finance.rate.read"


def verify(admin: Engine, runtime: Engine) -> None:
    other_entity = replace(PRIMARY, entity_id=Y, assignment_id=UUID(int=610))
    other_site = replace(PRIMARY, site_id=OTHER, assignment_id=UUID(int=611))
    bindings = tuple(
        Binding(subject=str(scope.principal_id), role="capture", scope=scope)
        for scope in (PRIMARY, other_entity, other_site, SECOND, SITE_ONLY)
    )
    primary, different_entity, different_site, different_operator, site_only = bindings
    prices = PostgresPrices(Access(runtime, "demo", bindings, SyntheticPricing()))
    key = RateKey(
        setting="outpatient",
        payer="sample",
        contract="sample-2026",
        package="base",
        service="dialysis",
    )
    january, february, march = (date(2026, month, 1) for month in (1, 2, 3))

    def rate(
        scope: Scope, revision: int, amount: int, start: date, end: date | None = None
    ) -> FixtureRate:
        assert scope.entity_id is not None
        return FixtureRate(
            operator_id=scope.operator_id,
            site_id=scope.site_id,
            entity_id=scope.entity_id,
            key=key,
            effective_from=start,
            effective_until=end,
            price=Price(
                amount_minor=amount,
                currency="INR",
                rate_revision=UUID(int=revision),
                mapping_revision=UUID(int=700 + revision),
                package_version=revision,
                disposition=ServiceDisposition.BYO,
            ),
        )

    def fixtures(*rows: FixtureRate) -> str:
        return json.dumps([row.model_dump(mode="json") for row in rows])

    first = rate(PRIMARY, 1, 9_007_199_254_740_993, january, february)
    next_rate = rate(PRIMARY, 2, 250_01, february, march)
    entity_rate = rate(other_entity, 3, 120_00, january)
    site_rate = rate(other_site, 4, 99_95, january)
    operator_rate = rate(SECOND, 1, 11_35, january)
    with admin.begin() as conn:
        conn.exec_driver_sql("GRANT SELECT ON public.service_rate TO scope_reader")
        conn.exec_driver_sql(
            "INSERT INTO public.site_entity VALUES (%s,%s,%s)",
            (other_site.operator_id, other_site.site_id, other_site.entity_id),
        )
        for scope in (other_entity, other_site):
            conn.exec_driver_sql(
                """
                INSERT INTO public.assignment
                    (operator_id, id, principal_id, site_id, entity_id, relation,
                     model_version, starts_at, expires_at)
                VALUES (%s,%s,%s,%s,%s,'capture','v1',now()-interval '1 day',now()+interval '1 day')
            """,
                (
                    scope.operator_id,
                    scope.assignment_id,
                    scope.principal_id,
                    scope.site_id,
                    scope.entity_id,
                ),
            )
        import_fixture_rates(
            conn, fixtures(first, next_rate, entity_rate, site_rate, operator_rate)
        )

    for binding, day, expected in (
        (primary, january, first),
        (primary, date(2026, 1, 31), first),
        (primary, february, next_rate),
        (different_entity, march, entity_rate),
        (different_site, january, site_rate),
        (different_operator, january, operator_rate),
    ):
        assert prices.lookup(binding.subject, binding, key, day) == expected.price
        with scoped_transaction(runtime, binding.scope) as conn:
            scope_rows = conn.exec_driver_sql("""
                SELECT DISTINCT operator_id, site_id, entity_id FROM public.service_rate
            """).all()
            assert scope_rows == [
                (
                    binding.scope.operator_id,
                    binding.scope.site_id,
                    binding.scope.entity_id,
                )
            ]
    for binding, day, candidate in (
        (primary, march, key),
        (site_only, january, key),
        (primary, january, key.model_copy(update={"payer": "another"})),
        (primary, january, key.model_copy(update={"setting": "inpatient"})),
        (primary, january, key.model_copy(update={"contract": "unknown"})),
        (primary, january, key.model_copy(update={"package": "special"})),
        (primary, january, key.model_copy(update={"service": "missing"})),
    ):
        try:
            prices.lookup(binding.subject, binding, candidate, day)
        except RateUnavailable:
            pass
        else:
            raise AssertionError("Expected exact-match rate lookup to fail")

    with denied():
        prices.lookup(different_operator.subject, primary, key, january)
    with denied():
        PostgresPrices(Access(runtime, "demo", bindings, FixedRoles())).lookup(
            primary.subject, primary, key, january
        )
    with denied("42501"), scoped_transaction(runtime, PRIMARY) as conn:
        conn.exec_driver_sql("UPDATE public.service_rate SET amount_minor=0")
    with denied("55000"), admin.begin() as conn:
        conn.exec_driver_sql("UPDATE public.service_rate SET amount_minor=0")

    # A mixed fixture is atomic even if the valid row precedes the overlap.
    later = rate(PRIMARY, 5, 50_20, march)
    overlap = rate(PRIMARY, 6, 99_99, january, march)
    with admin.begin() as conn:
        with denied("23P01"):
            import_fixture_rates(conn, fixtures(later, overlap))
        assert (
            conn.exec_driver_sql(
                "SELECT count(*) FROM public.service_rate"
            ).scalar_one()
            == 5
        )

    def insert_contender() -> None:
        with admin.begin() as contender:
            import_fixture_rates(contender, fixtures(rate(PRIMARY, 7, 45_55, march)))

    # Check that the rival actually waits for the exclusion constraint.
    with ThreadPoolExecutor(max_workers=1) as pool:
        with admin.begin() as conn:
            import_fixture_rates(conn, fixtures(later))
            pid: int = conn.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
            pending = pool.submit(insert_contender)
            deadline = monotonic() + 10
            with admin.connect() as probe:
                probe.execution_options(isolation_level="AUTOCOMMIT")
                while not probe.exec_driver_sql(
                    """
                    SELECT EXISTS (SELECT FROM pg_stat_activity WHERE datname=current_database()
                        AND %s = ANY(pg_blocking_pids(pid)))
                """,
                    (pid,),
                ).scalar_one():
                    if pending.done():
                        pending.result()
                        raise AssertionError(
                            "Conflicting fixture wrote before the holder committed"
                        )
                    assert monotonic() < deadline, "No concurrent rate exclusion wait"
                    sleep(0.02)
        with denied("23P01"):
            pending.result(timeout=10)
    assert prices.lookup(primary.subject, primary, key, march) == later.price
    assert prices.lookup(primary.subject, primary, key, january) == first.price
    print(
        "Verified exact service pricing, integer amounts, immutable revisions and concurrent overlap denial."
    )
