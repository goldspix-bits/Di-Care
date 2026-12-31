"""Let the tablets of every centre send what they kept, all at the same moment.

Each batch goes out twice, as after an answer that was lost. Only for an empty test
database that `tools.demo.build` has filled.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from math import ceil
from time import perf_counter
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.identity.access import Access, Binding
from app.sync.contracts import DeviceRequest, SyncRequest
from app.sync.service import enrol_device, sync
from tools.demo.people import BY_LOGIN


def burst(
    admin: Engine, access: Access, tablets: int, kept: int, workers: int
) -> dict[str, Any]:
    """`tablets` for each centre with `kept` water readings each, over `workers`."""

    def places(login: str) -> dict[tuple[UUID, UUID | None], tuple[str, Binding]]:
        subject = str(BY_LOGIN[login].id)
        return {
            (one.scope.site_id, one.scope.entity_id): (subject, one)
            for one in access.held(subject)
            if one.role == login
        }

    now, bosses, people = datetime.now(UTC), places("manager"), places("technician")
    with admin.connect() as conn:
        meters: list[Any] = list(
            conn.exec_driver_sql(
                "SELECT site_id, entity_id, id FROM asset_meter WHERE kind = 'tds'"
            )
        )
    full = []
    for site, entity, meter in meters:
        boss, person = bosses[site, entity], people[site, entity]
        for _ in range(tablets):
            device, secret = uuid4(), uuid4().hex
            enrol_device(
                access, *boss, uuid4(), device,
                DeviceRequest(occurred_at=now, key_ref=f"safe/{device}",
                              proof_hash=sha256(secret.encode()).hexdigest()),
            )  # fmt: skip
            events = [
                dict(
                    sequence=n, event_id=uuid4(),
                    recorded_by=person[1].scope.principal_id,
                    body=dict(kind="reading", request=dict(
                        meter_id=meter, value="21", unit="ppm",
                        captured_at=now - timedelta(minutes=kept - n, seconds=30),
                    )),
                )
                for n in range(1, kept + 1)
            ]  # fmt: skip
            full.append((person, device, secret, events))

    def empty(tablet: Any) -> tuple[list[float], list[str]]:
        (subject, binding), device, secret, events = tablet
        times: list[float] = []
        answers: list[str] = []
        for start in range(0, kept, 50):
            request = SyncRequest(events=events[start : start + 50], proof=secret)
            begun = perf_counter()
            first = sync(access, subject, binding, device, request)
            times.append(perf_counter() - begun)
            assert sync(access, subject, binding, device, request) == first
            answers += [one.status for one in first.results]
        return times, answers

    begun = perf_counter()
    with ThreadPoolExecutor(workers) as pool:
        done = list(pool.map(empty, full))
    took = perf_counter() - begun
    times = sorted(one for part, _ in done for one in part)
    answers = [one for _, part in done for one in part]
    sent = [str(event["event_id"]) for *_, events in full for event in events]
    with admin.connect() as conn:
        stored = conn.exec_driver_sql(
            """SELECT count(*), count(DISTINCT r.id),
                      (SELECT count(*) FROM sync_result s
                       WHERE s.event_id = ANY(%(sent)s::uuid[]) AND s.status = 'accepted')
               FROM asset_reading r WHERE r.id = ANY(%(sent)s::uuid[])""",
            {"sent": sent},
        ).one()
    return {
        "tablets": len(full), "events": len(sent), "seconds": round(took, 1),
        "accepted": answers.count("accepted"), "stored": tuple(stored),
        "batch_p50": round(times[len(times) // 2], 2),
        "batch_p95": round(times[ceil(len(times) * 0.95) - 1], 2),
    }  # fmt: skip
