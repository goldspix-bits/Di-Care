"""Send one approved expense and its reversal to a ledger that answers badly.

The bill is entered and approved over HTTP, with the real login, relationship
service and second factor. The ledger is a separate HTTP server with a journal of
its own. The end compares its journal with the service and with the database.
"""

import json
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine

AMOUNT = 125_000
# What one bill may touch. Everything else in the database has to stay as it was.
TOUCHED = {
    "command_receipt", "event_audit", "event_outbox", "read_audit", "expense", "expense_decision",
    "export_ack", "export_line", "job_lease", "observation", "step_up_proof",
}  # fmt: skip


QUEUED = [
    ("finance.expense_decided", "sessions", 2),
    ("finance.expense_requested", "sessions", 2),
]


class Ledger:
    """Keeps one line for each key. `steps` says how it treats the next requests.

    `late` keeps the line only after the caller has given up. `hold` keeps it at once
    and answers when it is released. Without a step it answers immediately.
    """

    def __init__(self, *steps: str) -> None:
        self.steps = list(steps)
        self.journal: list[dict[str, Any]] = []
        self.requests: list[tuple[str, str, bytes]] = []
        self.release = threading.Event()
        self.lock = threading.Lock()

    def post(self, path: str, key: str, content: bytes) -> tuple[int, dict[str, str]]:
        with self.lock:
            self.requests.append((path, key, content))
            step = self.steps.pop(0) if self.steps else "answer"
        if step == "late":
            assert self.release.wait(20)
        with self.lock:
            line = next((n for n in self.journal if n["key"] == key), None)
            if line is None:
                line = {
                    "key": key, "content": content, "ref": f"LINE-{len(self.journal) + 1}",
                    **json.loads(content),
                }  # fmt: skip
                self.journal.append(line)
        if step == "hold":
            assert self.release.wait(20)
        if line["content"] != content:
            return 409, {"code": "changed"}
        return 200, {"status": "accepted", "receiver_ref": line["ref"]}

    def total(self) -> int:
        assert {line["currency"] for line in self.journal} <= {"INR"}
        return sum(line["amount_minor"] for line in self.journal)

    @contextmanager
    def open(self) -> Iterator[str]:
        ledger = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                content = self.rfile.read(int(self.headers["Content-Length"]))
                key = self.headers["Idempotency-Key"]
                status, body = ledger.post(self.path, key, content)
                answer = json.dumps(body).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(answer)))
                    self.end_headers()
                    self.wfile.write(answer)
                except ConnectionError:
                    pass  # The caller gave up. The line stays.

            def log_message(self, format: str, *args: Any) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            self.release.set()
            server.shutdown()
            thread.join(10)
            server.server_close()


def until(check: Callable[[], Any], what: str) -> Any:
    deadline = time.monotonic() + 20
    while not (found := check()):
        assert time.monotonic() < deadline, what
        time.sleep(0.05)
    return found


def seed(admin: Engine, seeds: dict[str, Any]) -> tuple[Any, Any]:
    """Blair enters bills and runs the export. Avery approves."""
    from app.identity.access import Binding
    from app.identity.scope import Scope

    primary: Scope = seeds["PRIMARY"]
    owner = (primary.operator_id, primary.site_id, primary.entity_id)
    found = []
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("""
            GRANT SELECT, INSERT ON public.expense, public.export_ack TO scope_reader;
            GRANT SELECT ON public.expense_decision, public.export_line TO scope_reader;
            GRANT SELECT, INSERT, UPDATE (fence, lease_until, attempt, finished_at)
                ON public.job_lease TO scope_reader;
            GRANT EXECUTE ON FUNCTION
                public.decide_expense(uuid, uuid, text, uuid, text) TO scope_reader
        """)
        for n, (person, role) in enumerate(
            ((seeds["BLAIR"], "billing"), (primary.principal_id, "approver"))
        ):
            grant = UUID(int=131_000 + n)
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (owner[0], grant, person, *owner[1:], role),
            )
            scope = Scope(owner[0], person, *owner[1:], grant)
            found.append(Binding(subject=str(person), role=role, scope=scope))
    return found[0], found[1]


def contents(admin: Engine) -> dict[str, str]:
    """One checksum for the rows of every table."""
    with admin.connect() as conn:
        tables: Any = conn.exec_driver_sql(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
        ).scalars()
        return {
            name: conn.exec_driver_sql(
                f"SELECT md5(coalesce(string_agg(t::text, '|' ORDER BY t::text), ''))"
                f' FROM public."{name}" t'
            ).scalar_one()
            for name in list(tables)
        }


def main(
    grants: dict[str, Any],
    identity: dict[str, Any],
    seeds: dict[str, Any],
    admin: Engine,
    runtime: Engine,
    settings: Any,
    sync: Callable[[], None],
) -> None:
    from app.finance.expenses.exporter import export_pending
    from app.finance.expenses.policy import ExpensePolicy
    from app.identity.access import Access
    from app.identity.relationships import RelationshipPolicy
    from app.identity.routes import create_identity_app

    # A code works once. The next free one is two steps after this moment.
    started = int(time.time()) // 30
    codes = iter((started + 2, started + 3))
    clerk, approver = seed(admin, seeds)
    sync()
    before = contents(admin)
    with admin.connect() as conn:
        earlier: list[Any] = list(
            conn.exec_driver_sql("SELECT DISTINCT event_id FROM event_outbox").scalars()
        )
    people = settings.model_copy(
        update={
            "bindings": (clerk, approver),
            "expenses": ExpensePolicy(limit_minor=500_000, currency="INR"),
        }
    )
    worker = Access(
        runtime, identity["ISSUER"], (clerk,), RelationshipPolicy(settings.relationships)
    )  # fmt: skip
    ledger = Ledger("late")

    with (
        grants["served"](create_identity_app(people, runtime)),
        grants["browser"](identity) as blair,
        grants["browser"](identity) as avery,
        ledger.open() as address,
    ):
        for page, name, binding in (
            (blair, "blair", clerk),
            (avery, "avery", approver),
        ):
            login = grants["returned"](identity, page, name)
            assert login.status_code == 200, login.text
            page.headers["x-csrf-token"] = login.json()["csrf"]
            context = binding.selection.model_dump(mode="json")
            chosen = page.post("/api/v1/me/context", json=context)
            assert chosen.status_code == 200, chosen.text
            page.headers["x-csrf-token"] = chosen.json()["csrf"]

        def send(page: httpx.Client, path: str, **body: Any) -> httpx.Response:
            headers = {"Idempotency-Key": str(uuid4())}
            return page.post("/api/v1/expenses" + path, json=body, headers=headers)

        def now() -> str:
            return datetime.now(UTC).isoformat()

        def approve(expense: str) -> None:
            step = next(codes)
            while int(time.time()) // 30 < step - 1:
                time.sleep(0.5)
            wanted = {
                "action": "finance.expense.decide",
                "object_ref": f"expense/{expense}",
            }
            begun = avery.post(grants["STEP_UP"], json=wanted)
            assert begun.status_code == 200, begun.text
            code = grants["one_time_code"](step - int(time.time()) // 30)
            back = grants["provider_login"](
                identity, begun.json()["location"], "avery", code
            )
            assert back is not None
            proof = avery.get(back)
            assert proof.status_code == 200, proof.text
            decision = dict(
                decided_at=now(),
                verdict="approve",
                reason="checked",
                proof_id=proof.json()["proof_id"],
            )
            path = f"/{expense}/decision"
            # The person who entered the bill cannot approve it, even with that proof.
            assert send(blair, path, **decision).status_code == 403
            done = send(avery, path, **decision)
            assert done.status_code == 201, done.text

        def export(timeout: float) -> list[str]:
            with httpx.Client(
                base_url=address, timeout=timeout, trust_env=False
            ) as client:
                sent = export_pending(worker, clerk.subject, clerk, client, seconds=2)
            return [status for _, status in sent]

        def shown() -> list[tuple[int, str]]:
            listed = blair.get("/api/v1/expenses")
            assert listed.status_code == 200
            return sorted(
                (e["amount_minor"], e["export"]["status"])
                for e in listed.json()["expenses"]
            )

        def totals() -> tuple[int, int, int]:
            """The ledger, the service and the database, each added up by itself."""
            with admin.connect() as conn:
                stored: int = conn.exec_driver_sql(
                    """SELECT coalesce(sum(e.amount_minor), 0)::bigint
                       FROM expense e
                       JOIN expense_decision d ON d.expense_id = e.id
                            AND d.operator_id = e.operator_id AND d.verdict = 'approve'
                       WHERE EXISTS (SELECT FROM export_line l JOIN export_ack k
                             ON (k.operator_id, k.line_id) = (l.operator_id, l.id)
                         WHERE (l.operator_id, l.expense_id) = (e.operator_id, e.id)
                           AND k.status = 'accepted')"""
                ).scalar_one()
            listed = sum(
                amount for amount, state in shown() if state in ("accepted", "reversed")
            )
            return ledger.total(), listed, stored

        entered = send(
            blair, "", requested_at=now(), source_ref="DRILL-1", category="maintenance",
            amount_minor=AMOUNT, currency="INR", evidence_ref="bill/1",
        )  # fmt: skip
        assert entered.status_code == 201, entered.text
        bill = entered.json()["expense"]["expense_id"]
        assert export(5) == [] and ledger.requests == []
        approve(bill)

        # The ledger is slower than the worker waits. Nobody may call that accepted.
        assert export(0.5) == ["unknown"]
        assert shown() == [(AMOUNT, "pending")] and totals() == (0, 0, 0)
        early = send(
            blair, f"/{bill}/reversals",
            requested_at=now(), reason="wrong_site", evidence_ref="bill/2",
        )  # fmt: skip
        assert (early.status_code, early.json()["code"]) == (409, "not_accepted")
        # Then it keeps the line after all. Only the next try can tell.
        ledger.release.set()
        until(lambda: ledger.journal, "The ledger never kept the late line")
        assert totals() == (AMOUNT, 0, 0)
        assert until(lambda: export(5), "The late line was not tried again") == [
            "accepted"
        ]
        assert totals() == (AMOUNT,) * 3 and shown() == [(AMOUNT, "accepted")]

        undone = send(
            blair, f"/{bill}/reversals",
            requested_at=now(), reason="wrong_site", evidence_ref="bill/2",
        )  # fmt: skip
        assert undone.status_code == 201, undone.text
        approve(undone.json()["expense"]["expense_id"])

        # One worker waits so long that a second one takes over. Both are told that
        # the reversal was accepted.
        ledger.release.clear()
        ledger.steps = ["hold"]
        with ThreadPoolExecutor(1) as pool:
            slow = pool.submit(export, 20)
            until(lambda: len(ledger.requests) == 3, "The reversal was never sent")
            fast = until(lambda: export(5), "Nobody took over")
            assert fast == ["accepted"] and not slow.done()
            ledger.release.set()
            assert slow.result(20) == ["unknown"]
        assert totals() == (0, 0, 0)
        assert shown() == [(-AMOUNT, "accepted"), (AMOUNT, "reversed")]
        assert export(5) == []

    # Two lines for four requests, each repeated without any change.
    original, reversal = ledger.journal
    assert [line["amount_minor"] for line in ledger.journal] == [AMOUNT, -AMOUNT]
    assert (original["reverses"], reversal["reverses"]) == (None, original["key"])
    # What the ledger sorts and matches by, compared with what was typed in.
    assert [
        {name: line[name] for name in ("kind", "source_ref", "category", "currency")}
        for line in ledger.journal
    ] == [
        dict(kind=kind, source_ref="DRILL-1", category="maintenance", currency="INR")
        for kind in ("expense", "reversal")
    ]
    assert [line["evidence_ref"] for line in ledger.journal] == ["bill/1", "bill/2"]
    tries = [(line["key"], line["content"]) for line in ledger.journal]
    assert ledger.requests == [("/lines", *t) for t in tries for _ in range(2)]
    with admin.connect() as conn:
        kept = conn.exec_driver_sql(
            """SELECT l.key::text, k.status, k.receiver_ref
               FROM export_line l JOIN export_ack k
                 ON (k.operator_id, k.line_id) = (l.operator_id, l.id)
               ORDER BY k.receiver_ref"""
        ).all()
        moved: int = conn.exec_driver_sql(
            "SELECT count(*) FROM stock_movement"
        ).scalar_one()
    assert [tuple(row) for row in kept] == [
        (line["key"], "accepted", line["ref"]) for line in ledger.journal
    ]
    # Each request and decision left its own event for the one known reader, and
    # nothing asks anybody else to pay or to claim.
    with admin.connect() as conn:
        queued = conn.exec_driver_sql(
            """SELECT b.event_type, o.destination, count(*) FROM event_outbox o
               JOIN observation b ON (b.operator_id, b.event_id)
                    = (o.operator_id, o.event_id)
               WHERE o.event_id <> ALL(%s) GROUP BY 1, 2 ORDER BY 1, 2""",
            (earlier,),
        ).all()
    assert [tuple(row) for row in queued] == QUEUED, queued
    # No stock, claim, invoice or session changed.
    after = contents(admin)
    assert moved > 0 and before.keys() == after.keys()
    changed = {name for name in before if before[name] != after[name]}
    assert changed == TOUCHED, changed ^ TOUCHED
    print("Verified a late and a double answer against the ledger's own journal.")
