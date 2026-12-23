"""Read one centre summary. Nothing here writes."""

from uuid import UUID

from sqlalchemy import text

from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.reporting.metrics.service import find_run
from app.reporting.summary.contracts import Summary, SummaryResult
from app.reporting.summary.pdf import render
from app.reporting.summary.text import build, describe, digest
from app.sessions.lifecycle import Refused
from app.stock.counts.service import cases_at


def read_summary(
    access: Access, subject: str, binding: Binding, run_id: UUID
) -> SummaryResult:
    """The run and its cutoff fix every fact, so a later read gives the same."""
    access.read(subject, binding, "summary.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        run = find_run(conn, run_id)
        if run is None:
            raise Refused(404, "not_found")
        site = conn.execute(text("SELECT local_key, timezone FROM public.site")).one()
        cases = cases_at(conn, run.cutoff)
    summary = build(site.local_key, site.timezone, run, cases)
    return SummaryResult(digest=digest(summary), summary=summary)


def to_pdf(summary: Summary) -> bytes:
    title = f"Centre summary {summary.site_code}, week of {summary.run.week_start}"
    return render(title, describe(summary))
