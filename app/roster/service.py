"""Read existing booking identities and the previous import under the active scope."""

from dataclasses import dataclass
from datetime import date, datetime
from functools import partial
from uuid import UUID

from sqlalchemy import text

from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.roster.preview import ImportContext, Preview, classify, parse_csv


@dataclass(frozen=True)
class LastImport:
    id: UUID
    source_date: date
    received_at: datetime
    checksum: str


@dataclass(frozen=True)
class ScopedPreview:
    preview: Preview
    last_good_import: LastImport | None


def scoped_preview(
    access: Access,
    subject: str,
    binding: Binding,
    content: bytes,
    checksum: str | None,
) -> ScopedPreview:
    site_code = access.read(subject, binding, "roster.preview")
    scope = binding.scope
    context = ImportContext(
        scope.operator_id, scope.site_id, scope.entity_id, site_code, "register"
    )
    actual, expected, rows, errors = parse_csv(context, content, checksum)

    with scoped_transaction(access.engine, scope) as conn:
        params = {
            "operator": scope.operator_id,
            "site": scope.site_id,
            "entity": scope.entity_id,
            "source": context.source,
            "ids": list({row.key.source_booking_id for row in rows}),
        }
        existing = {
            row.source_booking_id: row.fingerprint
            for row in conn.execute(
                text("""
                SELECT source_booking_id, fingerprint
                FROM public.external_booking
                WHERE operator_id = :operator AND site_id = :site
                  AND entity_id IS NOT DISTINCT FROM CAST(:entity AS uuid)
                  AND source = :source AND source_booking_id = ANY(CAST(:ids AS text[]))
            """),
                params,
            )
        }
        batch = conn.execute(
            text("""
            SELECT id, source_date, received_at, encode(checksum, 'hex') AS checksum
            FROM public.import_batch
            WHERE operator_id = :operator AND site_id = :site
              AND entity_id IS NOT DISTINCT FROM CAST(:entity AS uuid)
              AND source = :source AND schema_version = 1
            ORDER BY received_at DESC, id DESC LIMIT 1
        """),
            params,
        ).one_or_none()
        if not conn.scalar(text("SELECT public.scope_active()")):
            raise PermissionError
    last = (
        None
        if batch is None
        else LastImport(batch.id, batch.source_date, batch.received_at, batch.checksum)
    )
    return ScopedPreview(
        classify(
            context,
            actual,
            expected,
            rows,
            errors,
            existing,
            partial(access.patients.mark, scope.operator_id),
        ),
        last,
    )
