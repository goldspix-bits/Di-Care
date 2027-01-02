"""Exercise invoice observations and comparisons under real grants and locks.

Runs after the stock count proof on the same disposable database.
"""

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from functools import partial
from hashlib import sha256
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, event, text

from app.centre.guard.service import stations
from app.finance.comparison.contracts import CompareRequest, InvoiceImport, Review
from app.finance.comparison.service import (
    Compared,
    Imported,
    compare_day,
    import_invoices,
    read_review,
    read_reviews,
    reviews_at,
)
from app.finance.comparison.terms import BillingTerm
from app.finance.contracts.fixture import import_fixture_rates
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import scoped_transaction
from app.network.rules import Tally
from app.network.service import bill
from app.patients.keys import PatientKeys
from app.sessions.contracts import (
    FinishRequest,
    SessionView,
    StartRequest,
    UndeliveredRequest,
)
from app.sessions.lifecycle import Refused
from app.sessions.service import (
    commit_roster,
    finish_session,
    read_roster,
    read_session,
    record_undelivered,
    start_session,
)
from app.stock.catalogue.service import Catalogue
from app.stock.issue.contracts import UseRequest
from app.stock.issue.ledger import LedgerStock
from app.stock.issue.service import record_use
from tools.ci.services.identity import (
    COVER,
    PRIMARY,
    SECOND,
    SITE,
    SITE_ONLY,
    X,
    denied,
)

HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
STATION, LOOP = UUID(int=901), UUID(int=902)
DIALYZER, CONVERSION = UUID(int=30_001), UUID(int=31_001)
DIALYZERS, RECEIPT = UUID(int=61_200), UUID(int=61_203)
TUBING_LOT, RECIPE = UUID(int=30_102), UUID(int=30_010)
FIRST_RATE = UUID(int=61_001)
TABLES = (
    "invoice_fact",
    "comparison_case",
    "service_disposition",
    "stock_movement",
    "observation",
    "command_receipt",
    "event_outbox",
)


def term(payer: str, ownership: Any, service: str) -> BillingTerm:
    return BillingTerm(
        booked_service="HD",
        payer=payer,
        ownership=ownership,
        setting="centre",
        contract="SYN-26",
        package="HD",
        service=service,
        invoice_due_days=7,
    )


TERMS = (
    term("PAYER", "FIRST", "HD-FIRST"),
    term("PAYER", "REPEAT", "HD-REPEAT"),
    term("PAYER", "BYO", "HD-BYO"),
    # Mapped, but no approved rate exists for this payer.
    term("UNPRICED", "FIRST", "HD-FIRST"),
    # Mapped by mistake to a rate for another kind of dialyzer.
    term("MISMAPPED", "FIRST", "HD-REPEAT"),
)


def refused(code: str, call: Callable[[], object]) -> Refused:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return error
    raise AssertionError(f"Expected {code}")


def seed(admin: Engine) -> None:
    def rate(
        revision: UUID, payer: str, service: str, ownership: str, amount: int
    ) -> Any:
        return dict(
            operator_id=str(PRIMARY.operator_id),
            site_id=str(SITE),
            entity_id=str(X),
            key=dict(
                setting="centre", payer=payer, contract="SYN-26", package="HD",
                service=service,
            ),
            effective_from="2020-01-01",
            effective_until=None,
            price=dict(
                amount_minor=amount, currency="INR", rate_revision=str(revision),
                mapping_revision=str(UUID(int=61_100)), package_version=1,
                disposition=ownership,
            ),
        )  # fmt: skip

    rates = [
        rate(FIRST_RATE, "PAYER", "HD-FIRST", "FIRST", 250_000),
        rate(UUID(int=61_002), "PAYER", "HD-REPEAT", "REPEAT", 180_000),
        rate(UUID(int=61_003), "MISMAPPED", "HD-REPEAT", "REPEAT", 180_000),
    ]
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "GRANT SELECT, INSERT ON public.invoice_fact, public.comparison_case TO scope_reader"
        )
        import_fixture_rates(conn, json.dumps(rates))
        conn.exec_driver_sql(
            """UPDATE centre_loop SET version=version+1, status='released',
                confirmed_version=version+1, confirmed_at=now(),
                confirmed_until=now()+interval '1 hour'
                WHERE operator_id=%s AND entity_id=%s AND loop_id=%s""",
            (PRIMARY.operator_id, X, LOOP),
        )


def site_day(admin: Engine) -> date:
    """Today at the site. The UTC date is behind it for part of every day."""
    with admin.connect() as conn:
        day: date = conn.execute(
            text(
                "SELECT timezone(timezone, now())::date FROM site"
                " WHERE operator_id=:o AND id=:s"
            ),
            {"o": PRIMARY.operator_id, "s": SITE},
        ).scalar_one()
    return day


def verify(admin: Engine, runtime: Engine) -> None:
    seed(admin)
    Catalogue(runtime).receive(
        PRIMARY, UUID(int=61_201), "supplier", "BILL-GRN", UUID(int=61_202), DIALYZER,
        CONVERSION, "40", DIALYZERS, "BILL-dz", site_day(admin), RECEIPT,
    )  # fmt: skip
    care = Binding(subject=str(PRIMARY.principal_id), role="capture", scope=PRIMARY)
    # A different person, holding only the billing role.
    clerk = Binding(subject=str(COVER.principal_id), role="billing", scope=COVER)
    foreign = Binding(subject=str(SECOND.principal_id), role="billing", scope=SECOND)
    site_only = Binding(
        subject=str(SITE_ONLY.principal_id), role="billing", scope=SITE_ONLY
    )
    access = Access(
        runtime,
        "demo",
        (care, clerk, foreign, site_only),
        FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )
    nurse, billing = (access, care.subject, care), (access, clerk.subject, clerk)
    counter = iter(range(62_000, 70_000))

    def key() -> UUID:
        return UUID(int=next(counter))

    def now() -> datetime:
        return datetime.now(UTC)

    def counts() -> dict[str, int]:
        with admin.connect() as conn:
            return {
                table: conn.scalar(text(f"SELECT count(*) FROM {table}"))
                for table in TABLES
            }

    def grew(before: dict[str, int], **expected: int) -> None:
        after = counts()
        actual = {t: after[t] - before[t] for t in TABLES if after[t] != before[t]}
        assert actual == expected, actual

    today = site_day(admin)
    payers = {"NOTERMS": "OTHER", "NORATE": "UNPRICED", "WRONGMAP": "MISMAPPED"}
    names = (
        "MATCH", "LATER", "OVERDUE", "DUETODAY", "AMOUNT", "REASONS", "NOSCAN", "CANCEL",
        "ABSENT", "DRAFT", "NOAMOUNT", "TWICE", "NOTERMS", "NORATE", "WRONGMAP", "RACE",
        "SHORT", "FOREIGN",
    )  # fmt: skip
    booked = {name: today for name in names} | {"LATER": today + timedelta(days=1)}
    content = (
        HEADER
        + "".join(
            f"F-{n},{SITE},{booked[n]},AM,B-{n},HD,{payers.get(n, 'PAYER')}\n"
            for n in names
        )
    ).encode()
    commit_roster(*nurse, key(), content, sha256(content).hexdigest(), today, now())
    drafts = {
        view.source_booking_id.removeprefix("F-"): view
        for day in (today, today + timedelta(days=1))
        for view in read_roster(*nurse, day).sessions
    }
    (station,) = [s for s in stations(*nurse) if s.station_id == STATION]
    labels = iter(range(1, 100))

    def scan(session: SessionView, at: datetime) -> None:
        serial = f"BILL-{next(labels)}"
        Catalogue(runtime).issue_label(
            PRIMARY, key(), serial, "OPERATOR", 2, "WAREHOUSE", DIALYZERS, RECEIPT
        )
        line = dict(line_id=key(), lot_id=TUBING_LOT, quantity="1")
        record_use(
            *nurse, key(), session.session_id, session.version,
            UseRequest.model_validate(
                dict(
                    occurred_at=at, serial=serial, serial_version=0, capture="barcode",
                    kit=dict(recipe_id=RECIPE, components=[line]),
                )
            ),
        )  # fmt: skip

    def deliver(name: str, scanned: bool = True) -> datetime:
        started = start_session(
            *nurse, key(), drafts[name].session_id, 1,
            StartRequest(
                occurred_at=now(), station_id=STATION, loop_id=LOOP,
                loop_version=station.loop_version, patient_confirmed=True,
            ),
        ).result.session  # fmt: skip
        during = now()
        if scanned:
            scan(started, during)
        finish_session(
            *nurse, key(), started.session_id, 2,
            FinishRequest(
                occurred_at=now(), outcome="shortened", reason="patient_request"
            ) if name == "SHORT" else FinishRequest(
                occurred_at=now(), outcome="completed"
            ),
            LedgerStock(),
        )  # fmt: skip
        return during

    for name in names:
        if name in ("CANCEL", "ABSENT"):
            record_undelivered(
                *nurse, key(), drafts[name].booking_id, 1,
                UndeliveredRequest(
                    occurred_at=now(), outcome="missed", reason="patient_absent"
                ), LedgerStock(),
            )  # fmt: skip
        elif name == "NOSCAN":
            unscanned_at = deliver(name, scanned=False)
        elif name != "DRAFT":
            deliver(name)
    # Move two starts back, so that the invoice was due yesterday and today.
    for name, age in (("OVERDUE", 8), ("DUETODAY", 7)):
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            assert (
                conn.exec_driver_sql(
                    """UPDATE session_event SET observed_at=observed_at-make_interval(days=>%s)
                       WHERE session_id=%s AND kind='started'""",
                    (age, drafts[name].session_id),
                ).rowcount
                == 1
            )

    def line(
        name: str, ref: str | None = None, revision: int = 1, **change: Any
    ) -> Any:
        return {
            "source": "ledger",
            "line_ref": ref or f"INV-{name}",
            "revision": revision,
            "source_booking_id": f"F-{name}",
            "service_date": today,
            "code": "HD-FIRST",
            "amount_minor": 250_000,
            "currency": "INR",
            "ownership": "FIRST",
            **change,
        }

    def send(
        *lines: Any, command: UUID | None = None, at: datetime | None = None
    ) -> Imported:
        body = InvoiceImport.model_validate(
            {"occurred_at": at or now(), "lines": list(lines)}
        )
        return import_invoices(*billing, command or key(), body, TERMS)

    def day(
        when: date = today, command: UUID | None = None, at: datetime | None = None
    ) -> Compared:
        body = CompareRequest(occurred_at=at or now(), service_date=when)
        return compare_day(*billing, command or key(), body, TERMS)

    def review(name: str) -> Review:
        return read_review(*billing, drafts[name].session_id).review

    accepted = dict(observation=1, command_receipt=1, event_outbox=1)
    with admin.connect() as conn:
        stock = conn.exec_driver_sql(
            "SELECT count(*), sum(qty_signed) FROM stock_movement"
        ).one()

    # A day's comparison covers delivered care only and settles the price.
    before = counts()
    first, moment = key(), now()
    done = day(command=first, at=moment)
    assert done.created and done.result.sessions == 14
    # Ten deliveries have both a scan and an exact rate.
    grew(before, comparison_case=14, service_disposition=10, **accepted)
    before = counts()
    assert not day(command=first, at=moment).created
    grew(before)
    day()  # Nothing changed, so no new comparison is written.
    grew(before, **accepted)
    refused("not_found", lambda: review("CANCEL"))
    refused("not_found", lambda: review("DRAFT"))
    settled = read_session(*nurse, drafts["MATCH"].session_id).disposition
    assert settled is not None and settled.rate_revision == FIRST_RATE
    assert (settled.status, settled.revision) == ("confirmed", 2)
    assert {n: review(n).state for n in ("MATCH", "OVERDUE", "DUETODAY")} == {
        "MATCH": "pending",
        "OVERDUE": "overdue",
        "DUETODAY": "pending",
    }
    assert review("DUETODAY").due_on == today
    assert review("OVERDUE").notes == ("booking_date",)
    assert review("NOSCAN").reasons == ("missing_scan",)
    assert review("NOTERMS").reasons == ("missing_terms",)
    for name in ("NORATE", "WRONGMAP"):
        assert (review(name).state, review(name).reasons) == (
            "pending",
            ("missing_rate",),
        )

    # Faults leave neither an invoice nor a comparison.
    for table in ("invoice_fact", "comparison_case", "event_outbox"):
        rolled_back(runtime, table, lambda: send(line("MATCH")), counts)
    rolled_back(runtime, "service_disposition", lambda: send(line("LATER")), counts)

    before = counts()
    batch, at = key(), now()
    lines = (
        line("MATCH"),
        line("LATER"),
        line("AMOUNT", amount_minor=249_900),
        line("REASONS", code="HD-REPEAT", ownership="REPEAT", amount_minor=180_000),
        line("NOSCAN"),
        line("CANCEL"),
        line("DRAFT"),
        line("NOAMOUNT", amount_minor=None),
        line("TWICE", "INV-A"),
        line("TWICE", "INV-B"),
        line("NORATE"),
        line("SHORT"),
        line("FOREIGN", currency="USD"),
    )
    sent = send(*lines, command=batch, at=at)
    assert sent.created and (sent.result.added, sent.result.unchanged) == (13, 0)
    found = {
        r.source_booking_id.removeprefix("F-"): (r.state, r.reasons)
        for r in sent.result.reviews
    }
    assert found == {
        "MATCH": ("matched", ()),
        "LATER": ("matched", ()),
        "AMOUNT": ("mismatch", ("invoice_amount",)),
        "REASONS": (
            "mismatch",
            ("invoice_ownership", "invoice_code", "invoice_amount"),
        ),
        "NOSCAN": ("unavailable", ("missing_scan",)),
        "CANCEL": ("mismatch", ("not_delivered",)),
        "DRAFT": ("unavailable", ("not_finished",)),
        "NOAMOUNT": ("unavailable", ("missing_amount",)),
        "TWICE": ("unavailable", ("multiple_invoices",)),
        "NORATE": ("unavailable", ("missing_rate",)),
        # Care that ended early was still delivered.
        "SHORT": ("matched", ()),
        "FOREIGN": ("mismatch", ("invoice_currency",)),
    }
    assert review("LATER").notes == ("booking_date",)
    grew(
        before, invoice_fact=13, comparison_case=12, service_disposition=1, **accepted
    )  # fmt: skip
    before = counts()
    replay = send(*lines, command=batch, at=at)
    assert not replay.created and replay.result == sent.result
    refused("command_conflict", lambda: send(line("MATCH"), command=batch, at=at))
    same = send(line("MATCH"))
    assert (same.result.added, same.result.unchanged) == (0, 1)
    grew(before, **accepted)

    # A comparison from before did not name several invoices of a running session.
    send(line("DRAFT", "INV-DRAFT-B"))
    both = ("not_finished", "multiple_invoices")
    assert review("DRAFT").reasons == both
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            """UPDATE comparison_case SET reasons = '{not_finished}'
               WHERE 'not_finished' = ANY (reasons)"""
        )
    assert review("DRAFT").reasons == both
    assert read_review(*billing, drafts["DRAFT"].session_id).review.reasons == both

    # A corrected revision is checked again and closes the review once.
    before = counts()
    fixed = send(line("AMOUNT", revision=2))
    assert [r.state for r in fixed.result.reviews] == ["matched"]
    send(line("AMOUNT", revision=2))
    grew(
        before, invoice_fact=1, comparison_case=1, observation=2, command_receipt=2,
        event_outbox=2,
    )  # fmt: skip
    detail = read_review(*billing, drafts["AMOUNT"].session_id)
    assert [i.amount_minor for i in detail.invoices] == [249_900, 250_000]
    assert [(h.revision, h.state) for h in detail.history] == [
        (1, "pending"),
        (2, "mismatch"),
        (3, "matched"),
    ]
    # An older revision that arrives late is kept but never compared.
    send(line("MATCH", revision=3))
    send(line("MATCH", revision=2, amount_minor=1))
    assert review("MATCH").state == "matched"
    assert review("MATCH").invoice and review("MATCH").invoice.revision == 3  # type: ignore[union-attr]

    before = counts()
    refused("revision_conflict", lambda: send(line("AMOUNT", revision=2, code="X")))
    moved = refused(
        "invoice_moved", lambda: send(line("MATCH"), line("LATER", "INV-MATCH", 9))
    )
    assert moved.fields == ("lines.1",)
    refused("unknown_booking", lambda: send(line("NOBODY")))
    refused(
        "time_in_future", lambda: send(line("MATCH"), at=now() + timedelta(hours=1))
    )
    grew(before)

    # A late scan is picked up by the next comparison.
    unscanned = read_session(*nurse, drafts["NOSCAN"].session_id)
    scan(unscanned, unscanned_at)
    day()
    assert review("NOSCAN").state == "matched"

    # Roles, entities and operators stay apart.
    body = InvoiceImport.model_validate({"occurred_at": now(), "lines": [line("RACE")]})
    for call in (
        lambda: import_invoices(*nurse, key(), body, TERMS),
        lambda: read_reviews(*nurse),
        lambda: read_roster(*billing, today),
        lambda: read_session(*billing, drafts["RACE"].session_id),
    ):
        with denied():
            call()
    ask = (access, foreign.subject, foreign)
    refused("unknown_booking", lambda: import_invoices(*ask, key(), body, TERMS))
    refused("not_found", lambda: read_review(*ask, drafts["MATCH"].session_id))
    assert read_reviews(*ask).reviews == ()
    alone = (access, site_only.subject, site_only)
    refused("entity_required", lambda: import_invoices(*alone, key(), body, TERMS))

    # Two different versions of one new revision: the first is kept.
    def attempt(amount: int) -> object:
        try:
            return send(line("RACE", amount_minor=amount))
        except Refused as error:
            return error.code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, (250_000, 1), timeout=20))
    assert [r for r in results if isinstance(r, str)] == ["revision_conflict"]

    same_totals(admin, runtime, today)

    # MATCH, LATER, AMOUNT, NOSCAN and SHORT match. RACE does if its true amount won.
    page = read_reviews(*billing)
    assert page.counts["overdue"] == 1 and page.counts["matched"] in (5, 6)
    assert sum(page.counts.values()) == 17
    walked: list[UUID] = []
    cursor = None
    while True:
        part = read_reviews(*billing, cursor=cursor, limit=2)
        walked += [r.session_id for r in part.reviews]
        cursor = part.next_cursor
        if cursor is None:
            break
    assert walked == [r.session_id for r in page.reviews]
    assert len(set(walked)) == 17 - page.counts["matched"]
    assert [r.source_booking_id for r in read_reviews(*billing, "overdue").reviews] == [
        "F-OVERDUE"
    ]

    # Each answer describes one moment, even if an invoice arrives meanwhile.
    ours = iter(range(20, 30))

    def during(read: Callable[[], Any]) -> Any:
        pending = True

        def inject(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
            nonlocal pending
            if pending and "FROM public.comparison_case" in statement:
                pending = False
                n = next(ours)
                late = line("LATER", revision=n, amount_minor=n)
                if n % 2:
                    late["amount_minor"] = 250_000
                with ThreadPoolExecutor(1) as other:
                    other.submit(send, late).result(timeout=20)

        event.listen(runtime, "after_cursor_execute", inject)
        try:
            return read()
        finally:
            event.remove(runtime, "after_cursor_execute", inject)
            assert not pending

    for _ in range(2):
        listed = during(partial(read_reviews, *billing, "matched"))
        assert listed.counts["matched"] == len(listed.reviews)
        shown = during(partial(read_review, *billing, drafts["LATER"].session_id))
        assert shown.history[-1].revision == shown.review.revision
        assert shown.invoices[-1] == shown.review.invoice

    database_rules(admin, runtime, drafts)
    with admin.connect() as conn:
        # One late scan moved stock. Billing itself moved nothing.
        after = conn.exec_driver_sql(
            "SELECT count(*), sum(qty_signed) FROM stock_movement"
        ).one()
        assert (after[0] - stock[0], after[1] - stock[1]) == (2, -2)
        assert (
            conn.exec_driver_sql("""SELECT count(*) FROM (
                SELECT session_id FROM comparison_case GROUP BY 1
                HAVING max(revision) <> count(*)) gaps""").scalar_one()
            == 0
        )
    print(
        "Verified invoice observations, comparisons, corrections, roles and isolation."
    )


def same_totals(admin: Engine, runtime: Engine, today: date) -> None:
    """Count the money again from the raw rows, without any rule of the service."""
    with scoped_transaction(runtime, COVER) as conn:
        tally = Tally()
        for one in reviews_at(conn, datetime.now(UTC)):
            if one.source_booking_id.startswith("F-"):
                bill(tally, one)
    with admin.connect() as conn:
        rows = conn.exec_driver_sql(
            """SELECT s.state IN ('completed', 'shortened') AS delivered,
                   r.payload->>'payer_code' AS payer,
                   timezone(w.timezone, e.observed_at)::date AS day,
                   EXISTS (SELECT FROM serial_use u WHERE u.session_id = s.id) AS scanned,
                   (SELECT jsonb_agg(jsonb_build_array(i.amount_minor, i.currency))
                    FROM invoice_fact i WHERE i.session_id = s.id AND NOT EXISTS (
                        SELECT FROM invoice_fact n
                        WHERE (n.operator_id, n.site_id, n.entity_id, n.source, n.line_ref)
                              = (i.operator_id, i.site_id, i.entity_id, i.source, i.line_ref)
                          AND n.revision > i.revision)) AS invoices
               FROM care_session s
               JOIN site w ON (w.operator_id, w.id) = (s.operator_id, s.site_id)
               JOIN import_row r ON (r.operator_id, r.batch_id, r.line)
                    = (s.operator_id, s.batch_id, s.line)
               LEFT JOIN session_event e ON e.session_id = s.id AND e.kind = 'started'
               WHERE r.payload->>'source_booking_id' LIKE 'F-%%' AND s.entity_id = %s""",
            (X,),
        ).all()
    sums: dict[tuple[str, str], int] = {}

    def add(currency: str, column: str, amount: int) -> None:
        if amount:
            key = (currency, column)
            sums[key] = sums.get(key, 0) + amount

    for row in rows:
        invoices = row.invoices or []
        price = 250_000 if row.delivered and row.scanned and row.payer == "PAYER" else 0
        add("INR", "expected_minor", price)
        if not invoices and row.delivered and row.day + timedelta(days=7) < today:
            add("INR", "late_minor", price)
        if len(invoices) == 1 and invoices[0][0] is not None:
            ((amount, currency),) = invoices
            add(currency, "invoiced_minor", amount)
            if price and currency == "INR":
                add("INR", "under_minor", max(price - amount, 0))
                add("INR", "over_minor", max(amount - price, 0))
    assert sums["USD", "invoiced_minor"] == 250_000
    assert ("USD", "expected_minor") not in sums and sums[
        "INR", "late_minor"
    ] == 250_000
    assert {k: v for k, v in tally.money.items() if v} == sums


def database_rules(
    admin: Engine, runtime: Engine, drafts: dict[str, SessionView]
) -> None:
    """The database refuses what the service would never send."""
    with admin.connect() as conn:
        last = conn.exec_driver_sql(
            """SELECT id, revision, invoice_fact FROM comparison_case WHERE session_id=%s
               ORDER BY revision DESC LIMIT 1""",
            (drafts["AMOUNT"].session_id,),
        ).one()
        elsewhere: UUID = conn.exec_driver_sql(
            """SELECT id FROM comparison_case WHERE session_id=%s
               ORDER BY revision DESC LIMIT 1""",
            (drafts["MATCH"].session_id,),
        ).scalar_one()
        old: UUID = conn.exec_driver_sql(
            "SELECT id FROM invoice_fact WHERE session_id=%s AND revision=1",
            (drafts["AMOUNT"].session_id,),
        ).scalar_one()
    base = dict(
        operator=COVER.operator_id, site=SITE, entity=X, actor=COVER.principal_id,
        event=PRIMARY.assignment_id, session=drafts["AMOUNT"].session_id, last=last.id, elsewhere=elsewhere,
        invoice=last.invoice_fact, old=old, rate=FIRST_RATE, stranger=UUID(int=1),
        other=drafts["MATCH"].session_id, next=last.revision + 1,
        day=site_day(admin),
    )  # fmt: skip
    case = """INSERT INTO comparison_case (operator_id,site_id,entity_id,session_id,revision,
        supersedes,invoice_fact,delivered_on,ownership,expected_code,rate_revision,due_on,
        state,reasons,notes,event_id,actor_id)
        VALUES (:operator,:site,:entity,:session,{revision},{last},{invoice},:day,{ownership},
        'HD-FIRST',:rate,:day,{state},{reasons},'{{}}',:event,{actor})"""
    good = dict(
        revision=":next", last=":last", invoice=":invoice", ownership="'FIRST'",
        state="'matched'", reasons="'{}'", actor=":actor",
    )  # fmt: skip
    fact = """INSERT INTO invoice_fact (operator_id,site_id,entity_id,source,line_ref,revision,
        session_id,service_date,code,event_id,actor_id)
        VALUES (:operator,:site,:entity,'ledger','INV-AMOUNT',9,{session},:day,'X',:event,:actor)"""
    attempts = [
        ("23514", case.format(**{**good, "revision": ":next + 1"})),
        ("23514", case.format(**{**good, "last": ":elsewhere"})),
        ("23514", case.format(**{**good, "invoice": ":old"})),
        ("23514", case.format(**{**good, "ownership": "'REPEAT'"})),
        ("23514", case.format(**{**good, "reasons": "ARRAY['invoice_amount']"})),
        ("23514", case.format(**{**good, "invoice": "NULL"})),
        ("23514", case.format(**{**good, "state": "'pending'"})),
        ("42501", case.format(**{**good, "actor": ":stranger"})),
        ("23514", fact.format(session=":other")),
        ("42501", "UPDATE invoice_fact SET amount_minor=0"),
        ("42501", "DELETE FROM comparison_case"),
    ]
    for code, statement in attempts:
        with denied(code), scoped_transaction(runtime, COVER) as conn:
            conn.execute(text(statement), base)
    # The same statements with correct facts are accepted.
    with scoped_transaction(runtime, COVER) as conn:
        assert conn.execute(text(case.format(**good)), base).rowcount == 1
        assert conn.execute(text(fact.format(session=":session")), base).rowcount == 1
        conn.rollback()


def rolled_back(
    runtime: Engine,
    table: str,
    call: Callable[[], object],
    counts: Callable[[], dict[str, int]],
) -> None:
    """Fail immediately after one write and confirm that nothing remains."""
    before, failed = counts(), False

    def inject(
        conn: Connection,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        nonlocal failed
        if statement.lstrip().startswith(f"INSERT INTO public.{table}"):
            failed = True
            raise RuntimeError("Injected after database write")

    event.listen(runtime, "after_cursor_execute", inject)
    try:
        call()
    except RuntimeError as error:
        assert str(error) == "Injected after database write"
    else:
        raise AssertionError(f"Expected injected failure after {table}")
    finally:
        event.remove(runtime, "after_cursor_execute", inject)
    assert failed and counts() == before, table
