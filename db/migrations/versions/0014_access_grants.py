"""Add approved cover, relationship bindings and single-use approval proofs."""

from pathlib import Path

from alembic import op

revision = "0014"
down_revision = "0013"

SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)
    AND actor_id::text = current_setting('care.principal_id', true)
    AND assignment_id::text = current_setting('care.assignment_id', true)"""
IDENTITY = Path(__file__).parents[1] / "identity"


def upgrade() -> None:
    op.execute((IDENTITY / "0014.sql").read_text(encoding="utf-8"))
    for table in ("cover_grant", "policy_binding", "step_up_proof"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
    # Only the owner's fixed functions read these, as for assignments.
    for table in ("cover_grant", "policy_binding"):
        op.execute(f"""
            CREATE POLICY grant_lookup ON public.{table} FOR SELECT USING (
                current_user = pg_get_userbyid(
                    (SELECT relowner FROM pg_class WHERE oid = 'public.{table}'::regclass)
                )
            )""")
    op.execute(f"""
        CREATE POLICY own_read ON public.step_up_proof FOR SELECT USING ({SCOPE});
        CREATE POLICY own_issue ON public.step_up_proof FOR INSERT WITH CHECK ({SCOPE});
        CREATE POLICY own_use ON public.step_up_proof FOR UPDATE
            USING ({SCOPE}) WITH CHECK ({SCOPE});
    """)


def downgrade() -> None:
    for table in ("cover_grant", "policy_binding", "step_up_proof"):
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
    # Without these rows, ended or shortened cover would work again.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM public.step_up_proof) OR EXISTS (
                SELECT FROM public.assignment a LEFT JOIN public.cover_grant c
                  ON (c.operator_id, c.assignment_id) = (a.operator_id, a.id)
                WHERE a.delegated_from IS NOT NULL
                  AND (c.revoked_at IS NOT NULL
                       OR (c.starts_at, c.ends_at)
                          IS DISTINCT FROM (a.starts_at, a.expires_at))
            ) THEN
                RAISE EXCEPTION 'Cover was revoked or proofs exist. '
                    'Repair forward or restore a snapshot' USING ERRCODE = '55000';
            END IF;
        END $$
    """)
    original = (IDENTITY / "0003.sql").read_text(encoding="utf-8")
    start = original.index("CREATE FUNCTION public.scope_active()")
    end = original.index("REVOKE ALL ON FUNCTION public.scope_active()")
    op.execute(original[start:end].replace("CREATE", "CREATE OR REPLACE", 1))
    op.execute("DROP TRIGGER assignment_policy ON public.assignment")
    op.execute("DROP FUNCTION public.policy_synced(text, text)")
    for table in ("step_up_proof", "policy_binding", "cover_grant"):
        op.drop_table(table, schema="public")
    for function in ("check_step_up", "bind_policy", "check_cover_grant"):
        op.execute(f"DROP FUNCTION public.{function}()")
