"""Do a job once, although a worker can stop or wake up late at any moment."""

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction


class LostLease(RuntimeError):
    """The lease ended, or the job is finished. Nothing was written."""


@dataclass(frozen=True)
class Lease:
    job_key: str
    fence: int
    attempt: int


# The conflicting row is locked first, so only one of several workers gets it.
_TAKE = text("""
    INSERT INTO public.job_lease AS j
        (operator_id, site_id, entity_id, job_key, fence, attempt, lease_until, actor_id)
    VALUES (:operator, :site, :entity, :job, 1, 1,
            clock_timestamp() + :seconds * interval '1 second', :actor)
    ON CONFLICT (operator_id, site_id, entity_key, job_key) DO UPDATE
    SET fence = j.fence + 1, attempt = j.attempt + 1, lease_until = excluded.lease_until
    WHERE j.finished_at IS NULL AND j.lease_until <= clock_timestamp()
    RETURNING fence, attempt
""")
_LOCK = text("""
    -- Whatever this try writes names it.
    SELECT set_config('care.job_fence', fence::text, true)::bigint FROM public.job_lease
    WHERE job_key = :job AND finished_at IS NULL
      AND lease_until > clock_timestamp() FOR UPDATE
""")
_FINISH = text("""
    UPDATE public.job_lease SET finished_at = clock_timestamp()
    WHERE job_key = :job AND lease_until > clock_timestamp()
""")


def take_job(
    access: Access, subject: str, binding: Binding, job_key: str, seconds: int
) -> Lease | None:
    """None means that the job is done, or that another worker still has it."""
    access.read(subject, binding, "job.run")
    scope = binding.scope
    with scoped_transaction(access.engine, scope) as conn:
        row = conn.execute(
            _TAKE,
            dict(
                operator=scope.operator_id,
                site=scope.site_id,
                entity=scope.entity_id,
                actor=scope.principal_id,
                job=job_key,
                seconds=seconds,
            ),
        ).one_or_none()
    return None if row is None else Lease(job_key, row.fence, row.attempt)


def _still_mine(conn: Connection, lease: Lease) -> None:
    if conn.scalar(_LOCK, {"job": lease.job_key}) != lease.fence:
        raise LostLease(lease.job_key)


def note_job(
    access: Access,
    subject: str,
    binding: Binding,
    lease: Lease,
    work: Callable[[Connection], None],
) -> None:
    """Commit something for a job that goes on, as long as this worker still has it."""
    access.read(subject, binding, "job.run")
    with scoped_transaction(access.engine, binding.scope) as conn:
        _still_mine(conn, lease)
        work(conn)


def finish_job(
    access: Access,
    subject: str,
    binding: Binding,
    lease: Lease,
    work: Callable[[Connection], None],
) -> None:
    """Commit the effect of the job together with its end.

    `work` may write only on the supplied connection.
    """
    access.read(subject, binding, "job.run")
    with scoped_transaction(access.engine, binding.scope) as conn:
        _still_mine(conn, lease)
        work(conn)
        try:
            finished = conn.execute(_FINISH, {"job": lease.job_key}).rowcount
        except IntegrityError as error:
            # The time ended between the two looks at the clock.
            raise LostLease(lease.job_key) from error
        if finished != 1:
            raise LostLease(lease.job_key)
