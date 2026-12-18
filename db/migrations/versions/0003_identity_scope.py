"""Scope identity, event and import data by assignment."""

from pathlib import Path

from alembic import op

revision = "0003"
down_revision = "0002"

SITE = "site_id::text = current_setting('care.site_id', true)"
ENTITY = "coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"
READ_SCOPE = {
    "operator": "true",
    "region": """EXISTS (SELECT FROM public.site s
        WHERE s.operator_id = region.operator_id AND s.region_id = region.id)""",
    "site": "id::text = current_setting('care.site_id', true)",
    "billing_entity": "id::text = current_setting('care.entity_id', true)",
    "site_entity": f"{SITE} AND {ENTITY}",
    "principal": "id::text = current_setting('care.principal_id', true)",
    "observation": f"{SITE} AND {ENTITY}",
    "import_batch": f"{SITE} AND {ENTITY}",
    "import_row": """EXISTS (SELECT FROM public.import_batch b
        WHERE b.operator_id = import_row.operator_id AND b.id = import_row.batch_id)""",
}


def upgrade() -> None:
    schema = Path(__file__).parents[1] / "identity" / "0003.sql"
    op.execute(schema.read_text(encoding="utf-8"))
    for table, predicate in READ_SCOPE.items():
        scope = f"""(SELECT public.scope_active())
            AND operator_id::text = current_setting('care.operator_id', true)
            AND {predicate}"""
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({scope})"
        )
        if table in ("observation", "import_batch"):
            op.execute(
                f"CREATE POLICY capture ON public.{table} FOR INSERT WITH CHECK ({scope} AND {ACTOR})"
            )
        elif table == "import_row":
            op.execute(f"""CREATE POLICY capture ON public.import_row FOR INSERT
                WITH CHECK ({scope} AND EXISTS (SELECT FROM public.import_batch b
                    WHERE b.operator_id = import_row.operator_id AND b.id = import_row.batch_id
                      AND b.{ACTOR}))""")


def downgrade() -> None:
    op.execute("DROP POLICY scoped_read ON public.region")
    for table in (
        "import_row",
        "import_batch",
        "observation",
        "assignment",
        "principal",
        "site_entity",
        "billing_entity",
        "site",
        "region",
        "operator",
    ):
        op.drop_table(table, schema="public")
    op.execute("DROP FUNCTION public.scope_active()")
