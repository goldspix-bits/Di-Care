"""Exercise the serial catalogue on disposable PostgreSQL."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from app.identity.scope import scoped_transaction
from app.stock.catalogue.service import Catalogue, CatalogueRejected
from tools.ci.services.identity import PRIMARY, SECOND, SITE_ONLY, Y, denied


def verify(admin: Engine, runtime: Engine) -> None:
    def rejected(call: Callable[[], None]) -> None:
        try:
            call()
        except CatalogueRejected:
            return
        raise AssertionError("Expected catalogue rejection")

    with admin.begin() as conn:
        conn.exec_driver_sql("""GRANT SELECT, INSERT ON public.stock_item,public.unit_conversion,
            public.goods_receipt,public.receipt_line,public.stock_lot,public.lot_receipt,
            public.serial_unit,public.kit_recipe,public.recipe_component TO scope_reader""")
        conn.exec_driver_sql(
            """INSERT INTO public.assignment
            (operator_id,id,principal_id,site_id,entity_id,relation,model_version,starts_at,expires_at)
            VALUES (%s,%s,%s,%s,%s,'warehouse','v1',now()-interval '1 day',now()+interval '1 day')""",
            (
                PRIMARY.operator_id,
                UUID(int=8001),
                PRIMARY.principal_id,
                PRIMARY.site_id,
                PRIMARY.entity_id,
            ),
        )
    catalogue = Catalogue(runtime)
    item = UUID(int=8100)
    conversion = UUID(int=8101)
    catalogue.add_item(PRIMARY, item, "dialyzer", "unit")
    catalogue.add_conversion(PRIMARY, conversion, item, 1, "carton", "10")
    for index in (1, 2):
        base = 8200 + index * 10
        assert catalogue.receive(
            PRIMARY,
            UUID(int=base),
            "supplier",
            f"GRN-{index}",
            UUID(int=base + 1),
            item,
            conversion,
            "2" if index == 1 else "0.15",
            UUID(int=base + 2),
            f"LOT-{index}",
            None,
            UUID(int=base + 3),
        ) == (20 if index == 1 else 1.5)
    assert (
        catalogue.receive(
            PRIMARY,
            UUID(int=8230),
            "supplier",
            "GRN-3",
            UUID(int=8231),
            item,
            conversion,
            "0.1",
            UUID(int=8232),
            "LOT-3",
            None,
            UUID(int=8233),
        )
        == 1
    )
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE public.assignment SET revoked_at=now() WHERE operator_id=%s AND id=%s",
            (PRIMARY.operator_id, UUID(int=8001)),
        )
    with denied("42501"):
        catalogue.issue_label(
            PRIMARY,
            UUID(int=8290),
            "revoked",
            "OPERATOR",
            2,
            "WAREHOUSE",
            UUID(int=8212),
            UUID(int=8213),
        )
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE public.assignment SET revoked_at=NULL, entity_id=%s WHERE operator_id=%s AND id=%s",
            (Y, PRIMARY.operator_id, UUID(int=8001)),
        )
    with denied("42501"):
        catalogue.issue_label(
            PRIMARY,
            UUID(int=8291),
            "wrong-entity",
            "OPERATOR",
            2,
            "WAREHOUSE",
            UUID(int=8212),
            UUID(int=8213),
        )
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE public.assignment SET entity_id=%s WHERE operator_id=%s AND id=%s",
            (PRIMARY.entity_id, PRIMARY.operator_id, UUID(int=8001)),
        )
    catalogue.issue_label(
        PRIMARY,
        UUID(int=8300),
        "  ab-1  ",
        "OPERATOR",
        2,
        "WAREHOUSE",
        UUID(int=8212),
        UUID(int=8213),
    )
    assert catalogue.trace(PRIMARY, "AB-1") == ("OPERATOR", "LOT-1", "GRN-1")
    assert catalogue.trace(PRIMARY, "\tAB-1\t") == ("OPERATOR", "LOT-1", "GRN-1")
    with denied("23505"):
        catalogue.issue_label(
            PRIMARY,
            UUID(int=8307),
            "\tAB-1\t",
            "OPERATOR",
            2,
            "WAREHOUSE",
            UUID(int=8212),
            UUID(int=8213),
        )
    with scoped_transaction(runtime, PRIMARY) as conn:
        with denied("42501"):
            conn.execute(
                text("UPDATE public.serial_unit SET state='USED' WHERE id=:id"),
                {"id": UUID(int=8300)},
            )
    with scoped_transaction(runtime, PRIMARY) as conn:
        with denied("42501"):
            conn.execute(
                text("DELETE FROM public.serial_unit WHERE id=:id"),
                {"id": UUID(int=8300)},
            )
    catalogue.issue_label(
        PRIMARY,
        UUID(int=8292),
        "last-unit",
        "OPERATOR",
        2,
        "WAREHOUSE",
        UUID(int=8222),
        UUID(int=8223),
    )
    with denied("23514"):
        catalogue.issue_label(
            PRIMARY,
            UUID(int=8293),
            "excess",
            "OPERATOR",
            2,
            "WAREHOUSE",
            UUID(int=8222),
            UUID(int=8223),
        )
    with scoped_transaction(runtime, PRIMARY) as conn:
        with denied("23514"):
            conn.execute(
                text("""INSERT INTO public.serial_unit
                (operator_id,site_id,entity_id,id,serial,lot_id,lot_receipt_id,owner,
                 issued_location,max_uses,actor_id)
                VALUES (:operator,:site,:entity,:id,:serial,:lot,:allocation,
                 'OPERATOR','WAREHOUSE',2,:actor)"""),
                dict(
                    operator=PRIMARY.operator_id,
                    site=PRIMARY.site_id,
                    entity=PRIMARY.entity_id,
                    id=UUID(int=8308),
                    serial="\tAB-1\t",
                    lot=UUID(int=8212),
                    allocation=UUID(int=8213),
                    actor=PRIMARY.principal_id,
                ),
            )
    with denied("23505"):
        catalogue.issue_label(
            PRIMARY,
            UUID(int=8301),
            "ab-1",
            "OPERATOR",
            2,
            "WAREHOUSE",
            UUID(int=8212),
            UUID(int=8213),
        )
    rejected(
        lambda: catalogue.issue_label(
            PRIMARY,
            UUID(int=8302),
            "chair",
            "OPERATOR",
            2,
            "CHAIRSIDE",
            UUID(int=8212),
            UUID(int=8213),
        )
    )
    patient = UUID(int=8303)
    catalogue.issue_label(
        PRIMARY,
        UUID(int=8304),
        "byo-1",
        "BYO",
        2,
        "CHAIRSIDE",
        patient_ref=patient,
        provenance_ref="opaque:1",
    )
    assert catalogue.trace(PRIMARY, "BYO-1") == ("BYO", None, None)
    rejected(
        lambda: catalogue.issue_label(
            PRIMARY, UUID(int=8305), "byo-2", "BYO", 2, "CHAIRSIDE"
        )
    )
    rejected(
        lambda: catalogue.issue_label(
            PRIMARY,
            UUID(int=8306),
            "byo-blank",
            "BYO",
            2,
            "CHAIRSIDE",
            patient_ref=patient,
            provenance_ref="  ",
        )
    )
    catalogue.add_recipe(
        PRIMARY, UUID(int=8400), "base", 1, [(UUID(int=8401), item, "1")]
    )
    with scoped_transaction(runtime, SITE_ONLY) as conn:
        assert conn.scalar(text("SELECT count(*) FROM public.serial_unit")) == 0
    with scoped_transaction(runtime, SECOND) as conn:
        assert conn.scalar(text("SELECT count(*) FROM public.serial_unit")) == 0

    def race(n: int) -> str:
        try:
            catalogue.issue_label(
                PRIMARY,
                UUID(int=8500 + n),
                "race",
                "OPERATOR",
                2,
                "WAREHOUSE",
                UUID(int=8212),
                UUID(int=8213),
            )
        except IntegrityError:
            return "duplicate"
        return "created"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(race, (1, 2))) == ["created", "duplicate"]

    def last_unit(n: int) -> str:
        try:
            catalogue.issue_label(
                PRIMARY,
                UUID(int=8600 + n),
                f"distinct-{n}",
                "OPERATOR",
                2,
                "WAREHOUSE",
                UUID(int=8232),
                UUID(int=8233),
            )
        except IntegrityError as exc:
            assert getattr(exc.orig, "sqlstate", None) == "23514"
            return "full"
        return "created"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(last_unit, (1, 2))) == ["created", "full"]
    with admin.connect() as conn:
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM public.serial_unit WHERE normalized_serial='RACE'"
                )
            )
            == 1
        )
    print(
        "Verified serial catalogue receipt trace, grants, scope and concurrent label limits."
    )
