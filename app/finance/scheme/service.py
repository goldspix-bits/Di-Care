"""Keep files of a scheme for one billing entity. Nothing is matched or paid."""

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.finance.scheme.contracts import (
    SchemeFile,
    SchemeFiles,
    SchemeResult,
    SchemeRow,
    SchemeRows,
    SchemeScope,
)
from app.finance.scheme.files import COLUMNS, Extract, Wrong, read_extract
from app.finance.scheme.policy import SchemeIntake
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt

_FILES = """
    SELECT id AS import_id, source, checksum, outcome, reason, line, row_count,
           period_from, period_to, dataset_id, actor_id AS uploaded_by,
           created_at AS uploaded_at
    FROM public.scheme_import"""


@dataclass(frozen=True)
class Taken:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: SchemeResult
    created: bool


def _authorised(
    access: Access,
    subject: str,
    binding: Binding,
    action: str,
    intake: SchemeIntake | None,
) -> SchemeIntake:
    """Only a named officer, at the one place that the operator agreed on."""
    access.read(subject, binding, action)
    scope = binding.scope
    if (
        intake is None
        or (scope.operator_id, scope.site_id, scope.entity_id)
        != (intake.operator_id, intake.site_id, intake.entity_id)
        or scope.principal_id not in intake.officers
    ):
        raise Refused(403, "not_a_scheme_officer", retry="never")
    return intake


def _keep(
    conn: Connection,
    owner: Mapping[str, Any],
    intake: SchemeIntake,
    checksum: str | None,
    found: Extract | Wrong,
) -> None:
    first = None
    if checksum and isinstance(found, Extract):
        # Two uploads of one file wait for each other.
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:name, 40))"),
            {"name": f"{owner['operator']}{owner['entity']}{checksum}"},
        )
        first = conn.scalar(
            text("""SELECT id FROM public.scheme_import
                    WHERE (source, checksum, outcome) = (:source, :checksum, 'imported')"""),
            {"source": intake.source, "checksum": checksum},
        )
    new = isinstance(found, Extract) and first is None
    conn.execute(
        text("""INSERT INTO public.scheme_import (operator_id, site_id, entity_id, id,
                    source, checksum, outcome, reason, line, row_count, period_from,
                    period_to, dataset_id, actor_id)
                VALUES (:operator, :site, :entity, :event, :source, :checksum, :outcome,
                    :reason, :line, :rows, :period_from, :period_to, :first, :actor)"""),
        dict(
            owner,
            source=intake.source,
            checksum=checksum,
            outcome="rejected"
            if isinstance(found, Wrong)
            else "imported"
            if new
            else "duplicate",
            reason=found.reason if isinstance(found, Wrong) else None,
            line=found.line if isinstance(found, Wrong) else None,
            rows=len(found.rows) if isinstance(found, Extract) and new else None,
            period_from=found.period_from
            if isinstance(found, Extract) and new
            else None,
            period_to=found.period_to if isinstance(found, Extract) and new else None,
            first=first,
        ),
    )
    if isinstance(found, Extract) and new:
        conn.execute(
            text("""INSERT INTO public.scheme_row (operator_id, site_id, entity_id,
                        import_id, line, claim_ref, service_date, package_code,
                        amount_minor, official_status, status_at)
                    VALUES (:operator, :site, :entity, :event, :line, :claim_ref,
                        :service_date, :package_code, :amount_minor, :official_status,
                        :status_at)"""),
            [{**owner, **row} for row in found.rows],
        )


def take_file(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    at: datetime,
    content: bytes | None,
    settings: SchemeIntake | None,
) -> Taken:
    """`content` is None when the file was too large. A bad file is logged as well."""
    intake = _authorised(access, subject, binding, "finance.scheme.import", settings)
    scope = binding.scope
    checksum = None if content is None else hashlib.sha256(content).hexdigest()
    found: Extract | Wrong
    try:
        if content is None:
            raise Wrong("too_large")
        found = read_extract(content, intake)
    except Wrong as wrong:
        found = wrong
    owner = dict(
        operator=scope.operator_id,
        site=scope.site_id,
        entity=scope.entity_id,
        actor=scope.principal_id,
        event=key,
    )
    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "finance.scheme_file_received",
        at,
        {"source": intake.source, "checksum": checksum},
        lambda conn: _keep(conn, owner, intake, checksum, found),
    )
    with scoped_transaction(access.engine, scope) as conn:
        row = conn.execute(text(_FILES + " WHERE id = :id"), {"id": receipt.event_id})
        file = SchemeFile(**row.mappings().one())
    return Taken(SchemeResult(receipt=to_receipt(receipt), file=file), created)


def read_files(
    access: Access, subject: str, binding: Binding, settings: SchemeIntake | None
) -> SchemeFiles:
    intake = _authorised(access, subject, binding, "finance.scheme.read", settings)
    with scoped_transaction(access.engine, binding.scope) as conn:
        rows = conn.execute(text(_FILES + " ORDER BY created_at DESC, id LIMIT 200"))
        files = tuple(SchemeFile(**row) for row in rows.mappings())
    return SchemeFiles(
        accepts=SchemeScope(
            source=intake.source,
            scheme=intake.scheme,
            state=intake.state,
            entity_ref=intake.entity_ref,
        ),
        columns=COLUMNS,
        files=files,
    )


def read_rows(
    access: Access,
    subject: str,
    binding: Binding,
    import_id: UUID,
    settings: SchemeIntake | None,
) -> SchemeRows:
    _authorised(access, subject, binding, "finance.scheme.read", settings)
    with scoped_transaction(access.engine, binding.scope) as conn:
        file = conn.execute(text(_FILES + " WHERE id = :id"), {"id": import_id})
        found = file.mappings().one_or_none()
        if found is None:
            raise Refused(404, "not_found")
        rows = conn.execute(
            text("""SELECT line, claim_ref, service_date, package_code, amount_minor,
                           official_status, status_at
                    FROM public.scheme_row WHERE import_id = :id ORDER BY line"""),
            {"id": found["dataset_id"] or import_id},
        )
        return SchemeRows(
            file=SchemeFile(**found),
            rows=tuple(SchemeRow(**row) for row in rows.mappings()),
        )
