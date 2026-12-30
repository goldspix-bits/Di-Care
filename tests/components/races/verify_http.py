"""Race real HTTP clients for one dialyzer and one stock correction.

Runs in the harness of the grants proof, with the real login, relationship service
and second factor. Avery decides, and Blair records.
"""

import socket
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import partial
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine

from app.patients.keys import PatientKeys

DAY = date(2026, 11, 2)
LOOP, STATION, RECIPE = (UUID(int=120_000 + n) for n in (1, 2, 3))
DIALYZER, TUBING = (UUID(int=120_010 + n) for n in (0, 1))
LOTS = {DIALYZER: UUID(int=120_020), TUBING: UUID(int=120_021)}
SHELF = UUID(int=120_022)
HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
CLIENTS = 8


def rebuild(rows: Iterable[tuple[Any, ...]]) -> dict[Any, Decimal]:
    """Balances from (lot, kind, quantity, source, accepted), or an error for a gap."""
    balances: dict[Any, Decimal] = {}
    seen: set[tuple[Any, ...]] = set()
    for lot, kind, quantity, source, accepted in rows:
        assert accepted, f"Nobody accepted this {kind}"
        assert lot in balances or kind in ("receipt", "transfer_in"), "No receipt"
        if source is not None:
            assert (lot, kind, source) not in seen, f"Twice the same {kind}"
            seen.add((lot, kind, source))
        balances[lot] = balances.get(lot, Decimal(0)) + Decimal(quantity)
    return balances


# Every movement with whether the record that has to explain it exists.
TRACE = """
    SELECT m.lot_id, m.kind, m.qty_signed, m.source_ref, CASE m.kind
        WHEN 'receipt' THEN EXISTS (SELECT FROM lot_receipt r
            WHERE r.operator_id = m.operator_id AND r.id = m.source_ref)
        WHEN 'issue' THEN EXISTS (SELECT FROM serial_use u JOIN serial_claim c
              ON (c.operator_id, c.event_id) = (u.operator_id, u.event_id)
            WHERE (u.operator_id, u.event_id, u.serial_id, u.id)
                  = (m.operator_id, m.event_id, m.serial_id, m.source_ref)
              AND c.decision = 'accepted')
        WHEN 'use' THEN EXISTS (SELECT FROM actual_component a
            WHERE a.operator_id = m.operator_id AND a.id = m.source_ref)
        WHEN 'adjustment' THEN EXISTS (SELECT FROM adjustment_decision d
            JOIN movement_link k ON (k.operator_id, k.adjustment_id)
                = (d.operator_id, d.adjustment_id)
            WHERE (d.operator_id, d.id, d.verdict)
                  = (m.operator_id, m.event_id, 'approve') AND k.movement_id = m.id)
        ELSE false END
    FROM stock_movement m WHERE m.lot_id = ANY(%s) ORDER BY m.created_at, m.id
"""


def seed(admin: Engine, runtime: Engine, issuer: str, seeds: dict[str, Any]) -> Any:
    """One shift, one shelf of 140 and two people who cannot act for each other."""
    from app.identity.access import Access, Binding, FixedRoles
    from app.identity.scope import Scope
    from app.sessions.contracts import StartRequest
    from app.sessions.service import commit_roster, read_roster, start_session
    from app.stock.catalogue.service import Catalogue

    primary: Scope = seeds["PRIMARY"]
    owner = (primary.operator_id, primary.site_id, primary.entity_id)
    avery, blair = primary.principal_id, seeds["BLAIR"]
    found = []
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run(
            """UPDATE assignment SET revoked_at = now()
               WHERE delegated_from IS NOT NULL AND revoked_at IS NULL"""
        )
        for n, (person, role) in enumerate(
            ((blair, "capture"), (avery, "checker"), (avery, "warehouse"))
        ):
            grant = UUID(int=120_900 + n)
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (owner[0], grant, person, *owner[1:], role),
            )
            scope = Scope(owner[0], person, *owner[1:], grant)
            if role != "warehouse":
                found.append(Binding(subject=str(person), role=role, scope=scope))
        run(
            """INSERT INTO centre_loop (operator_id,site_id,entity_id,loop_id,version,
               status,policy_id,released_at,release_until,confirmed_version,
               confirmed_at,confirmed_until)
               VALUES (%s,%s,%s,%s,1,'released',%s,now(),now()+interval '1 hour',
                       1,now(),now()+interval '1 hour')""",
            (*owner, LOOP, uuid4()),
        )
        run(
            """INSERT INTO centre_station (operator_id,site_id,entity_id,station_id,loop_id)
               VALUES (%s,%s,%s,%s,%s)""",
            (*owner, STATION, LOOP),
        )
    catalogue = Catalogue(runtime)
    for n, item in enumerate(LOTS):
        catalogue.add_item(primary, item, f"RACE-{n}", "each")
        catalogue.add_conversion(primary, UUID(int=120_100 + n), item, 1, "each", "1")
    for n, (item, lot, quantity) in enumerate(
        (*((i, lot, "50") for i, lot in LOTS.items()), (TUBING, SHELF, "140"))
    ):
        unit = UUID(int=120_100 + list(LOTS).index(item))
        catalogue.receive(
            primary, UUID(int=120_200 + n), "supplier", f"RACE-GRN-{n}",
            UUID(int=120_300 + n), item, unit, quantity, lot, f"RACE-{n}",
            date(2099, 1, 1), UUID(int=120_400 + n),
        )  # fmt: skip
    catalogue.add_recipe(
        primary, RECIPE, "RACE-KIT", 1, [(UUID(int=120_500), TUBING, "1")]
    )
    for n in (1, 2, 3):
        catalogue.issue_label(
            primary, UUID(int=120_600 + n), f"race-{n}", "OPERATOR", 3, "WAREHOUSE",
            LOTS[DIALYZER], UUID(int=120_400),
        )  # fmt: skip
    # Only the labels needed the store keeper. The relationship service has no such role.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE assignment SET revoked_at = now() WHERE id = %s",
            (UUID(int=120_902),),
        )
    nurse, checker = found
    who = (
        Access(
            runtime,
            issuer,
            (nurse,),
            FixedRoles(),
            patients=PatientKeys(synthetic=True),
        ),
        nurse.subject,
        nurse,
    )
    now, site = datetime.now(UTC), primary.site_id
    content = (
        HEADER
        + "".join(
            f"R{n:02},{site},{DAY},AM,R{n},HD,PAYER\n" for n in range(3 * CLIENTS)
        )
    ).encode()
    commit_roster(*who, uuid4(), content, sha256(content).hexdigest(), DAY, now)
    sessions = []
    for view in read_roster(*who, DAY).sessions:
        sessions.append(view.session_id)
        start_session(
            *who, uuid4(), view.session_id, 1,
            StartRequest(
                occurred_at=now, station_id=STATION, loop_id=LOOP, loop_version=1,
                patient_confirmed=True,
            ),
        )  # fmt: skip
    return nurse, checker, sessions


def together(jobs: list[Callable[[], httpx.Response]]) -> list[httpx.Response]:
    with ThreadPoolExecutor(len(jobs)) as pool:
        return [f.result() for f in [pool.submit(job) for job in jobs]]


def main(
    grants: dict[str, Any],
    identity: dict[str, Any],
    seeds: dict[str, Any],
    journey: dict[str, Any],
    admin: Engine,
    runtime: Engine,
    settings: Any,
    sync: Callable[[], None],
) -> None:
    from app.identity.proof import Evidence, issue_proof
    from app.identity.routes import create_identity_app
    from app.identity.scope import scoped_transaction

    # A code works once. The next free one is two steps after this moment.
    started = int(time.time()) // 30
    codes = iter((started + 2, started + 3))
    with admin.begin() as conn:
        for grants_for in ("RUNTIME_GRANTS", "STORE_GRANTS"):
            conn.exec_driver_sql(journey[grants_for].format(role="scope_reader"))

    def unexplained() -> set[UUID]:
        with admin.connect() as conn:
            return set(
                conn.exec_driver_sql(
                    """SELECT o.event_id FROM observation o
                       LEFT JOIN command_receipt r USING (operator_id, event_id)
                       LEFT JOIN event_outbox x USING (operator_id, event_id)
                       WHERE r.event_id IS NULL OR x.event_id IS NULL"""
                ).scalars()
            )

    # The synthetic tenants come with a few events that no command made.
    before = unexplained()
    nurse, checker, sessions = seed(admin, runtime, identity["ISSUER"], seeds)
    sync()
    people = settings.model_copy(update={"bindings": (nurse, checker)})
    with (
        grants["served"](create_identity_app(people, runtime)),
        grants["browser"](identity) as blair,
        grants["browser"](identity) as avery,
    ):
        for page, name, binding in ((blair, "blair", nurse), (avery, "avery", checker)):
            login = grants["returned"](identity, page, name)
            assert login.status_code == 200, login.text
            page.headers["x-csrf-token"] = login.json()["csrf"]
            context = binding.selection.model_dump(mode="json")
            chosen = page.post("/api/v1/me/context", json=context)
            assert chosen.status_code == 200, chosen.text
            page.headers["x-csrf-token"] = chosen.json()["csrf"]

        def send(
            page: httpx.Client, path: str, body: dict[str, Any], key: str
        ) -> httpx.Response:
            """Each call has its own connection, like a separate device."""
            with httpx.Client(
                base_url=page.base_url, headers=page.headers, cookies=page.cookies,
                trust_env=False, timeout=30,
            ) as device:  # fmt: skip
                return device.post(
                    "/api/v1/" + path, json=body, headers={"Idempotency-Key": key}
                )

        def lose_reply(
            page: httpx.Client, path: str, body: dict[str, Any], key: str
        ) -> None:
            """Send everything, then hang up without reading an answer."""
            request = page.build_request(
                "POST", "/api/v1/" + path, json=body, headers={"Idempotency-Key": key}
            )
            head = f"POST {request.url.raw_path.decode()} HTTP/1.1\r\n" + "".join(
                f"{name}: {value}\r\n" for name, value in request.headers.items()
            )
            with socket.create_connection(("127.0.0.1", 8765), 10) as raw:
                raw.sendall(head.encode() + b"\r\n" + request.content)

        def rows(query: str, *given: Any) -> list[Any]:
            with admin.connect() as conn:
                return list(conn.exec_driver_sql(query, given).all())

        def until(query: str, *given: Any) -> None:
            deadline = time.monotonic() + 15
            while not rows(query, *given):
                assert time.monotonic() < deadline, "The lost command never arrived"
                time.sleep(0.05)

        def use(serial: str) -> dict[str, Any]:
            line = {
                "line_id": str(uuid4()),
                "lot_id": str(LOTS[TUBING]),
                "quantity": "1",
            }
            return {
                "occurred_at": datetime.now(UTC).isoformat(),
                "serial": serial,
                "serial_version": 0,
                "capture": "barcode",
                "kit": {"recipe_id": str(RECIPE), "components": [line]},
            }

        received = "SELECT 1 FROM command_receipt WHERE command_key = %s"

        # Eight devices saw the same version of one dialyzer. First they all arrive at
        # once. Then the one that recorded last arrives before all others, and then
        # the one that recorded first.
        for serial, group, first in (
            ("race-1", sessions[:CLIENTS], None),
            ("race-2", sessions[CLIENTS : 2 * CLIENTS], CLIENTS - 1),
            ("race-3", sessions[2 * CLIENTS :], 0),
        ):
            claims = [(s, use(serial), str(uuid4())) for s in group]
            if first is not None:
                session, body, key = claims[first]
                lose_reply(blair, f"sessions/{session}/claims", body, key)
                until(received, key)
            answers = together(
                [
                    partial(
                        send, blair, f"sessions/{claim[0]}/claims", claim[1], claim[2]
                    )
                    for claim in claims
                ]
            )
            decided = [a.json()["decision"] for a in answers]
            assert sorted(decided) == ["accepted"] + ["contested"] * (CLIENTS - 1)
            assert first is None or decided[first] == "accepted"
            assert {a.status_code for a in answers} <= {200, 201}
            disputes = {
                a.json()["dispute_id"] for a in answers if a.json()["dispute_id"]
            }
            assert len(disputes) == 1
            # Everybody sends it again, as after an outage.
            again = together(
                [
                    partial(
                        send, blair, f"sessions/{claim[0]}/claims", claim[1], claim[2]
                    )
                    for claim in claims
                ]
            )
            assert [a.json() for a in again] == [a.json() for a in answers]
            assert {a.status_code for a in again} == {200}
            session, _, key = claims[0]
            other = send(blair, f"sessions/{session}/claims", use(serial), key)
            assert (other.status_code, other.json()["code"]) == (
                409,
                "command_conflict",
            )
            # Every original stays as it was sent, whoever won.
            for session, body, key in claims:
                (saved,) = rows(
                    """SELECT o.payload, o.occurred_at, c.session_id, u.normalized_serial,
                              c.expected_version
                       FROM serial_claim c JOIN observation o USING (operator_id, event_id)
                       JOIN serial_unit u ON (u.operator_id, u.id)
                            = (c.operator_id, c.serial_id)
                       WHERE c.event_id = %s""",
                    UUID(key),
                )
                payload, (line,) = saved.payload, body["kit"]["components"]
                assert tuple(saved)[1:] == (
                    datetime.fromisoformat(body["occurred_at"]), session,
                    serial.upper(), 0,
                )  # fmt: skip
                assert payload["session_id"] == str(session)
                assert payload["capture"] == body["capture"]
                assert payload["kit"]["recipe_id"] == body["kit"]["recipe_id"]
                (stored,) = payload["kit"]["components"]
                assert {name: stored[name] for name in line} == line, stored
            # All of them are in one review.
            (kept,) = rows(
                """SELECT count(*), count(DISTINCT o.payload), count(DISTINCT m.dispute_id)
                   FROM serial_claim c JOIN observation o USING (operator_id, event_id)
                   JOIN dispute_member m ON (m.operator_id, m.claim_id)
                        = (c.operator_id, c.event_id)
                   WHERE c.event_id = ANY(%s)""",
                [UUID(key) for _, _, key in claims],
            )
            assert tuple(kept) == (CLIENTS, CLIENTS, 1)
            (unit,) = rows(
                """SELECT s.state, count(m.id), sum(m.qty_signed) FROM serial_unit s
                   LEFT JOIN stock_movement m ON (m.operator_id, m.serial_id)
                        = (s.operator_id, s.id)
                   WHERE s.normalized_serial = %s GROUP BY s.state""",
                serial.upper(),
            )
            assert tuple(unit) == ("HELD", 1, -1)

        def on_hand() -> str:
            answer = blair.get("/api/v1/availability")
            assert answer.status_code == 200, answer.text
            items = answer.json()["items"]
            (lot,) = [t for i in items for t in i["lots"] if t["lot_id"] == str(SHELF)]
            return f"{lot['on_hand']} {lot['status']}"

        # 128 are on the shelf, and the records say 140.
        now = datetime.now(UTC).isoformat()
        line = {
            "item_id": str(TUBING),
            "lot_id": str(SHELF),
            "observed": "128",
            "unit_cost": {"minor": 60_000, "currency": "INR"},
        }
        count = {"counted_at": now, "lines": [line]}
        counted = send(blair, "counts", count, str(uuid4()))
        case = counted.json()["count"]["lines"][0]["case_id"]
        assert case, counted.text
        ask = {"requested_at": now, "cause": "breakage", "evidence_ref": "form/1"}

        def asked(path: str) -> str:
            """Eight people ask for the same thing. One request is open."""
            answers = together(
                [lambda: send(blair, path, ask, str(uuid4())) for _ in range(CLIENTS)]
            )
            (one,) = [a for a in answers if a.status_code == 201]
            assert {a.json()["code"] for a in answers if a is not one} == {
                "already_requested"
            }
            return str(one.json()["adjustment"]["adjustment_id"])

        def proof(target: str) -> str:
            step = next(codes)
            while int(time.time()) // 30 < step - 1:
                time.sleep(0.5)
            wanted = {
                "action": "stock.adjustment.decide",
                "object_ref": f"adjustment/{target}",
            }
            begun = avery.post(grants["STEP_UP"], json=wanted)
            assert begun.status_code == 200, begun.text
            code = grants["one_time_code"](step - int(time.time()) // 30)
            back = grants["provider_login"](
                identity, begun.json()["location"], "avery", code
            )
            assert back is not None
            answer = avery.get(back)
            assert answer.status_code == 200, answer.text
            return str(answer.json()["proof_id"])

        def another_proof(target: str) -> str:
            """Like a further sign-in. The provider would need half a minute for each."""
            with scoped_transaction(runtime, checker.scope) as conn:
                made = issue_proof(
                    conn, checker.scope, "stock.adjustment.decide",
                    f"adjustment/{target}", Evidence("mfa", datetime.now(UTC)),
                )  # fmt: skip
            return str(made.proof_id)

        def decided_once(target: str) -> None:
            path = f"stock-adjustments/{target}/decision"
            body = {
                "decided_at": datetime.now(UTC).isoformat(),
                "verdict": "approve",
                "reason": "checked",
                "proof_id": proof(target),
            }
            assert send(blair, path, body, str(uuid4())).status_code == 403
            # Half of the requests repeat one command. The others are new commands.
            jobs = [(body, str(uuid4()))] * (CLIENTS // 2)
            # Each new command has a proof of its own. Only the decision stops it.
            spare = [another_proof(target) for _ in range(CLIENTS // 2)]
            jobs += [({**body, "proof_id": one}, str(uuid4())) for one in spare]
            answers = together([partial(send, avery, path, *job) for job in jobs])
            good = [a for a in answers if a.status_code in (200, 201)]
            assert [a.status_code for a in good].count(201) == 1, [
                a.text for a in answers
            ]
            assert len({a.text for a in good}) == 1
            lost = [a for a in answers if a not in good]
            assert lost and {a.json()["code"] for a in lost} == {"already_decided"}, [
                a.text for a in lost
            ]
            # Exactly one proof was spent, and one decision was saved.
            assert rows(
                """SELECT count(*) FROM step_up_proof
                   WHERE id = ANY(%s) AND consumed_event IS NOT NULL""",
                [UUID(one) for one in (body["proof_id"], *spare)],
            ) == [(1,)]
            assert rows(
                "SELECT count(*) FROM adjustment_decision WHERE adjustment_id = %s",
                UUID(target),
            ) == [(1,)]

        posted = asked(f"variance-cases/{case}/adjustments")
        assert on_hand() == "140 unknown"
        decided_once(posted)
        assert on_hand() == "128 usable"
        back = asked(f"stock-adjustments/{posted}/reversals")
        decided_once(back)
        assert on_hand() == "140 unknown"

    # Whatever arrived in whatever order, the balance follows from the movements.
    lots = [*LOTS.values(), SHELF]
    balances = rebuild(tuple(row) for row in rows(TRACE, lots))
    assert balances == {
        LOTS[DIALYZER]: Decimal(47),
        LOTS[TUBING]: Decimal(47),
        SHELF: Decimal(140),
    }
    # Every event that arrived has its receipt and its outbox row.
    assert unexplained() == before
    print("Verified stock races, lost replies and the ledger trace over HTTP.")
