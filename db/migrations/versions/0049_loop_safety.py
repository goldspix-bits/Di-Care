"""Close the gaps that a review of holds, writer contact and releases found."""

import re
from pathlib import Path

from alembic import op

revision = "0049"
down_revision = "0048"

FOLDER = Path(__file__).parents[1]
BEFORE = {
    "writer/0015.sql": ("check_hold_change", "set_writer_lease"),
    "readings/0016.sql": ("judge_reading", "release_loop"),
}


TABLES = (
    "loop_hold",
    "asset_reading",
    "observation",
    "sync_result",
    "writer_contact",
    "centre_loop",
    "release_evidence",
)

# The command of a device that became this hold. A number alone proves nothing: one from
# another centre can carry the same. Its status does not matter. If two people sent it at
# once, one of them was told of a conflict, and the hold stood.
FROM_DEVICE = """(s.operator_id, s.site_id, s.event_id)
        = ({hold}.operator_id, {hold}.site_id, {hold}.id)
    AND s.entity_id IS NOT DISTINCT FROM {hold}.entity_id
    AND s.body ->> 'kind' = 'hold' AND s.body ->> 'loop_id' = {hold}.loop_id::text"""


def _rules(force: str) -> str:
    return ";".join(
        f"ALTER TABLE public.{table} {force} ROW LEVEL SECURITY" for table in TABLES
    )


def upgrade() -> None:
    op.execute((FOLDER / "loops" / "0049.sql").read_text(encoding="utf-8"))
    # The owner may be an ordinary login, and then the rules of each row hold for it too.
    op.execute(_rules("NO FORCE"))
    # Everybody who took part in an earlier hold. A hold that a reading caused was
    # reported by whoever took that reading. One that came from a device says there who
    # read the meter. Whom these people covered, only the assignments still say.
    op.execute(f"""
        ALTER TABLE public.loop_hold DISABLE TRIGGER hold_change;
        UPDATE public.loop_hold h SET acting_for = r.acting_for,
            recorded_by = s.recorded_by,
            recorded_for = public.covered_since(
                    h.operator_id, h.site_id, h.entity_id, s.recorded_by, s.occurred_at)
                || public.covered_since(
                    h.operator_id, h.site_id, h.entity_id, h.actor_id,
                    least(h.opened_at, o.occurred_at))
        FROM public.loop_hold k
        LEFT JOIN public.asset_reading r ON (r.operator_id, r.id) = (k.operator_id, k.id)
        LEFT JOIN public.sync_result s
          ON {FROM_DEVICE.format(hold="k")}
        LEFT JOIN public.observation o
          ON (o.operator_id, o.event_id) = (k.operator_id, k.id)
        WHERE (k.operator_id, k.id) = (h.operator_id, h.id);
        -- One of them had closed the hold, and nobody independent has decided since. So
        -- it is open again, as in `name_hold_reader`.
        UPDATE public.loop_hold h SET release_event_id = NULL
        FROM public.release_evidence closing
        WHERE (closing.operator_id, closing.id) = (h.operator_id, h.release_event_id)
          AND ARRAY[closing.actor_id, closing.acting_for]
              && (h.recorded_for || h.recorded_by || h.actor_id || h.acting_for)
          AND NOT EXISTS (
              SELECT FROM public.release_evidence e
              WHERE (e.operator_id, e.site_id, e.entity_key, e.loop_id)
                    = (h.operator_id, h.site_id, h.entity_key, h.loop_id)
                AND e.decided_at > h.opened_at
                AND NOT coalesce(ARRAY[e.actor_id, e.acting_for]
                    && (h.recorded_for || h.recorded_by || h.actor_id || h.acting_for),
                    false));
        ALTER TABLE public.loop_hold ENABLE TRIGGER hold_change;
    """)
    # No writer has a proof yet, so no earlier lease counts any longer.
    op.execute("""
        ALTER TABLE public.writer_contact DISABLE TRIGGER writer_lease;
        UPDATE public.writer_contact SET lease_until = NULL;
        ALTER TABLE public.writer_contact ENABLE TRIGGER writer_lease;
    """)
    # Every release was judged by weaker rules. Somebody has to release each loop again.
    # Only `release_loop` releases one, and it always leaves its evidence.
    op.execute("""
        UPDATE public.centre_loop l SET version = l.version + 1,
            release_until = now(), confirmed_until = now()
        WHERE l.release_until > now() AND EXISTS (
            SELECT FROM public.release_evidence e
            WHERE (e.operator_id, e.site_id, e.entity_key, e.loop_id)
                  = (l.operator_id, l.site_id, l.entity_key, l.loop_id))
    """)
    op.execute(_rules("FORCE"))


def downgrade() -> None:
    op.execute(_rules("NO FORCE"))
    op.execute(f"""
        DO $$ BEGIN
            -- What a device sent still names the reader after a downgrade.
            IF EXISTS (SELECT FROM public.loop_hold h
                       WHERE h.acting_for IS NOT NULL
                          OR h.recorded_by IS NOT NULL AND NOT EXISTS (
                              SELECT FROM public.sync_result s
                              WHERE {FROM_DEVICE.format(hold="h")}
                                AND s.recorded_by = h.recorded_by)
                          -- The assignments still say whom the reader or the sender
                          -- covered. Every other name is kept only here.
                          OR NOT h.recorded_for <@ (
                              SELECT public.covered_since(h.operator_id, h.site_id,
                                         h.entity_id, h.recorded_by, o.occurred_at)
                                  || public.covered_since(h.operator_id, h.site_id,
                                         h.entity_id, h.actor_id, o.occurred_at)
                              FROM (SELECT least(h.opened_at, (
                                  SELECT o.occurred_at FROM public.observation o
                                  WHERE (o.operator_id, o.event_id)
                                        = (h.operator_id, h.id))) AS occurred_at) o))
                OR EXISTS (SELECT FROM public.writer_contact
                           WHERE proof_hash IS NOT NULL) THEN
                RAISE EXCEPTION 'Holds name more people, or a writer has a proof. '
                    'Repair forward or restore a snapshot' USING ERRCODE = '55000';
            END IF;
        END $$
    """)
    for file, names in BEFORE.items():
        text = (FOLDER / file).read_text(encoding="utf-8")
        for name in names:
            found = re.search(
                rf"CREATE FUNCTION public\.{name}\(.*?\n\$\$;", text, re.DOTALL
            )
            assert found is not None
            op.execute(found[0].replace("CREATE", "CREATE OR REPLACE", 1))
    op.execute(_rules("FORCE"))
    op.execute("""
        DROP TRIGGER end_lease ON public.sync_device;
        DROP FUNCTION public.end_writer_lease();
        DROP TRIGGER hold_cover ON public.loop_hold;
        DROP FUNCTION public.name_hold_cover();
        DROP FUNCTION public.name_hold_reader(uuid, uuid);
        DROP FUNCTION public.covered_since(uuid, uuid, uuid, uuid, timestamptz);
        ALTER TABLE public.loop_hold DROP COLUMN acting_for, DROP COLUMN recorded_by,
            DROP COLUMN recorded_for;
        ALTER TABLE public.writer_contact DROP COLUMN proof_hash;
        ALTER TABLE public.asset_reading DROP COLUMN known_holds;
    """)
