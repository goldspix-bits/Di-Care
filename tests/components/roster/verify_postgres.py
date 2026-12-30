"""Run against a fresh disposable PostgreSQL database migrated to 0004."""

from datetime import date
from uuid import UUID

from sqlalchemy import Engine, text

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import scoped_transaction
from app.patients.keys import PatientKeys
from app.roster.preview import ImportContext, preview_csv
from app.roster.service import scoped_preview
from tools.ci.services.identity import (
    PRIMARY,
    SECOND,
    SITE,
    SITE_ONLY,
    denied,
)

HEADER = b"source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"


def content(*ids: str) -> bytes:
    return (
        HEADER
        + "".join(
            f"{key},{SITE},2026-12-19,A,SYN_PATIENT,SYN_SERVICE,SYN_PAYER\n"
            for key in ids
        ).encode()
    )


def verify(admin: Engine, runtime: Engine) -> None:
    """Use the existing synthetic identity seed and a non-owner scope_reader."""
    bindings = tuple(
        Binding(subject=str(scope.principal_id), role="capture", scope=scope)
        for scope in (PRIMARY, SECOND, SITE_ONLY)
    )
    access = Access(
        runtime, "demo", bindings, FixedRoles(), patients=PatientKeys(synthetic=True)
    )
    seed_date = date(2026, 12, 18)
    primary_batch = UUID(int=101)
    other_batch = UUID(int=102)
    key = "SYN_EXISTING"

    with admin.begin() as conn:
        conn.exec_driver_sql("GRANT SELECT ON public.external_booking TO scope_reader")
        for scope, batch, fingerprint in (
            (PRIMARY, primary_batch, "f" * 64),
            (SECOND, other_batch, "e" * 64),
            (SITE_ONLY, UUID(int=103), "d" * 64),
        ):
            conn.exec_driver_sql(
                """INSERT INTO public.import_batch
                  (operator_id,id,site_id,entity_id,actor_id,source,source_date,schema_version,checksum)
                  VALUES (%s,%s,%s,%s,%s,'register',%s,1,%s)""",
                (
                    scope.operator_id,
                    batch,
                    scope.site_id,
                    scope.entity_id,
                    scope.principal_id,
                    seed_date,
                    bytes(32),
                ),
            )
            conn.exec_driver_sql(
                """INSERT INTO public.external_booking VALUES (%s,%s,%s,'register',%s,%s)""",
                (scope.operator_id, scope.site_id, scope.entity_id, key, fingerprint),
            )

    def snapshot() -> list[list[tuple[object, ...]]]:
        with admin.connect() as conn:
            return [
                [tuple(row) for row in conn.execute(text(query))]
                for query in (
                    "SELECT * FROM public.import_batch ORDER BY operator_id,id",
                    "SELECT * FROM public.import_row ORDER BY operator_id,batch_id,line",
                    "SELECT * FROM public.external_booking ORDER BY operator_id,entity_id",
                )
            ]

    before = snapshot()
    for binding, batch_id in zip(
        bindings, (primary_batch, other_batch, UUID(int=103)), strict=True
    ):
        scope = binding.scope
        with scoped_transaction(runtime, scope) as conn:
            assert conn.execute(
                text("""
                SELECT operator_id, site_id, entity_id, source_booking_id
                FROM public.external_booking
            """)
            ).all() == [(scope.operator_id, scope.site_id, scope.entity_id, key)]
            assert conn.scalar(
                text("""
                SELECT NOT has_table_privilege(current_user, 'public.external_booking',
                                               'INSERT,UPDATE,DELETE')
            """)
            )
        context = ImportContext(
            scope.operator_id, SITE, scope.entity_id, str(SITE), "register"
        )
        conflicting_file = content(key)
        assert preview_csv(context, conflicting_file).accepted
        failure = scoped_preview(
            access, binding.subject, binding, conflicting_file, None
        )
        assert [row.code for row in failure.preview.rejected] == [
            "conflicting_duplicate"
        ]
        assert failure.last_good_import is not None
        assert failure.last_good_import.id == batch_id

        corrected = content(*(f"SYN_BOOKING_{index}" for index in range(6)))
        first = scoped_preview(access, binding.subject, binding, corrected, None)
        second = scoped_preview(access, binding.subject, binding, corrected, None)
        assert first == second
        assert len(first.preview.accepted) == 6
        assert all(
            row.key.operator_id == scope.operator_id for row in first.preview.accepted
        )
        assert all(
            row.key.entity_id == scope.entity_id for row in first.preview.accepted
        )

    with denied():
        scoped_preview(access, bindings[1].subject, bindings[0], content(key), None)
    assert snapshot() == before
