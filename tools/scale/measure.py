"""How long each page of the head office takes, with several readers at once."""

import statistics
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
from typing import Any

from sqlalchemy import Engine, event

from app.identity.access import Access, FixedRoles
from app.network.care import read_care
from app.network.money import read_money
from app.network.service import read_network
from app.network.supply import read_supply
from app.patients.keys import PatientKeys
from tools.demo.people import BY_LOGIN, ISSUER

PAGES: dict[str, Callable[..., Any]] = {
    "network": read_network, "care": read_care, "money": read_money,
    "supply": read_supply,
}  # fmt: skip


def measure(runtime: Engine, readers: int, rounds: int) -> dict[str, Any]:
    access = Access(
        runtime, ISSUER, (), FixedRoles(), from_database=True,
        patients=PatientKeys(synthetic=True),
    )  # fmt: skip
    me = str(BY_LOGIN["headoffice"].id)
    calls = threading.local()

    def count(*_: Any) -> None:
        calls.n = getattr(calls, "n", 0) + 1

    event.listen(runtime, "before_cursor_execute", count)
    found: dict[str, Any] = {}
    try:
        for name, read in PAGES.items():

            def once(_: int, read: Callable[..., Any] = read) -> tuple[float, int, int]:
                calls.n, begun = 0, perf_counter()
                view = read(access, me, access.held(me)[0])
                return perf_counter() - begun, calls.n, len(view.centres)

            with ThreadPoolExecutor(readers) as pool:
                each = list(pool.map(once, range(readers * rounds)))
            times = sorted(took for took, _, _ in each)
            found[name] = {
                "p50": round(statistics.median(times), 2),
                "p95": round(times[max(0, -(-len(times) * 95 // 100) - 1)], 2),
                "statements": each[0][1],
                "centres": each[0][2],
            }
    finally:
        event.remove(runtime, "before_cursor_execute", count)
    return found
