"""An upgrade that is cut off leaves the earlier version whole, and can start again."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, Engine, event
from sqlalchemy.exc import DBAPIError

from tools.recovery.compare import differences, facts

LAST = "SELECT version_num FROM alembic_version"


def verify(admin: Engine, upgrade: Callable[[], None]) -> None:
    """`admin` is a filled database of a published version. It is upgraded here."""
    at = datetime.now(UTC).isoformat()

    def look() -> dict[str, Any]:
        with admin.connect() as conn:
            found: dict[str, Any] = facts(
                lambda many: [
                    [dict(row) for row in conn.exec_driver_sql(
                        sql, execution_options={"no_parameters": True}
                    ).mappings()]
                    for sql in many
                ],
                at,
            )  # fmt: skip
        return found

    def version() -> str:
        with admin.connect() as conn:
            found: str = conn.exec_driver_sql(LAST).scalar_one()
        return found

    before, begun = look(), version()
    steps: list[int] = []

    def cut_after(wanted: int) -> Callable[..., None]:
        """The connection is gone right after this step, as when the server stops."""

        def cut(conn: Connection, _: Any, sql: str, *rest: Any) -> None:
            if not sql.startswith("UPDATE alembic_version"):
                return
            steps[-1] += 1
            if steps[-1] == wanted:
                mine = conn.connection.driver_connection
                assert mine is not None
                with admin.connect() as other:
                    other.exec_driver_sql(
                        "SELECT pg_terminate_backend(%s)", (mine.info.backend_pid,)
                    )

        return cut

    # After the first step, in the middle, and just before the end.
    for wanted in (1, 3, 5):
        steps.append(0)
        cut = cut_after(wanted)
        event.listen(Engine, "after_cursor_execute", cut)
        try:
            upgrade()
        except DBAPIError:
            pass
        else:
            raise AssertionError("The upgrade went on without its connection")
        finally:
            event.remove(Engine, "after_cursor_execute", cut)
        assert steps[-1] == wanted, steps
        assert version() == begun
        assert differences(before, look()) == []

    # The same command again finishes it, and once more changes nothing.
    upgrade()
    after, ended = look(), version()
    assert ended > begun
    upgrade()
    assert version() == ended and differences(after, look()) == []
    # Every row that was there is still there, whatever columns were added.
    counted = {name: rows[0] for name, rows in before["tables"].items()}
    kept = {name: rows[0] for name, rows in after["tables"].items()}
    fewer = {n for n, rows in counted.items() if kept.get(n, 0) < rows}
    assert not fewer - {"public.alembic_version"}, fewer
    print(f"Verified that an upgrade from {begun} to {ended} can be cut off.")
