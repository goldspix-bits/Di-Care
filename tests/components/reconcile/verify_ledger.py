"""Work out every lot of this database again, from the records and not the movements.

It runs after the proofs that move stock, so it covers whatever all earlier proofs received, used, wasted, moved,
sent back, counted and corrected.
"""

from typing import Any

from sqlalchemy import Engine

# What each kind of movement has to add up to for one lot, and where that is recorded.
SOURCES = {
    "receipt": """SELECT operator_id, site_id, entity_key, lot_id, qty AS amount
        FROM lot_receipt""",
    "use": """SELECT operator_id, site_id, entity_key, lot_id, -qty AS amount
        FROM actual_component""",
    # One dialyzer for each label of the operator that was used, however often.
    "issue": """SELECT DISTINCT s.operator_id, s.site_id, s.entity_key, s.lot_id, s.id, -1 AS amount
        FROM serial_unit s JOIN serial_use u
          ON (u.operator_id, u.site_id, u.entity_key, u.serial_id)
             = (s.operator_id, s.site_id, s.entity_key, s.id)
        WHERE s.owner = 'OPERATOR'""",
    "transfer_out": """SELECT operator_id, site_id, entity_key, lot_id, -qty AS amount
        FROM transfer_leg WHERE kind = 'out'""",
    # Also what the sender took back, because it never arrived.
    "transfer_in": """SELECT operator_id, site_id, entity_key, lot_id, qty AS amount
        FROM transfer_leg WHERE kind IN ('in', 'back')""",
    "return": """SELECT operator_id, site_id, entity_key, lot_id, -qty AS amount
        FROM supplier_return""",
    "adjustment": """SELECT a.operator_id, a.site_id, a.entity_key, a.lot_id, a.delta AS amount
        FROM adjustment a JOIN movement_link k
          ON (k.operator_id, k.site_id, k.entity_key, k.adjustment_id)
             = (a.operator_id, a.site_id, a.entity_key, a.id)""",
}
# Opened by mistake or discarded: the movement itself is the record. Nothing here can
# check these.
OWN_RECORD = ("waste", "discard")


def verify(admin: Engine, runtime: Engine) -> None:
    with admin.connect() as conn:

        def rows(sql: str) -> list[tuple[Any, ...]]:
            return [tuple(row) for row in conn.exec_driver_sql(sql)]

        kinds = {kind for (kind,) in rows("SELECT DISTINCT kind FROM stock_movement")}
        assert kinds <= SOURCES.keys() | set(OWN_RECORD), kinds
        wrong = {}
        for kind, source in SOURCES.items():
            wrong[kind] = rows(f"""
                WITH source AS ({source}), wanted AS (
                    SELECT operator_id, site_id, entity_key, lot_id,
                           sum(amount) AS total FROM source GROUP BY 1, 2, 3, 4
                ), moved AS (
                    SELECT operator_id, site_id, entity_key, lot_id,
                           sum(qty_signed) AS total
                    FROM stock_movement WHERE kind = '{kind}' GROUP BY 1, 2, 3, 4
                )
                SELECT lot_id::text, w.total, m.total
                FROM wanted w FULL JOIN moved m
                    USING (operator_id, site_id, entity_key, lot_id)
                WHERE w.total IS DISTINCT FROM m.total""")
        assert not any(wrong.values()), {k: v[:4] for k, v in wrong.items() if v}
        # Arrived, taken back and lost together are never more than what left once.
        assert not rows("""
            SELECT transfer_id FROM transfer_leg GROUP BY operator_id, transfer_id
            HAVING sum(CASE kind WHEN 'out' THEN qty ELSE -qty END) < 0
                OR count(*) FILTER (WHERE kind = 'out') <> 1""")
        # A reversal takes back exactly the movement that it names, which stays.
        reversed_ = rows("""
            SELECT m.lot_id, m.qty_signed, o.lot_id, o.qty_signed FROM movement_link k
            JOIN stock_movement m ON (m.operator_id, m.site_id, m.entity_key, m.id)
                = (k.operator_id, k.site_id, k.entity_key, k.movement_id)
            JOIN stock_movement o ON (o.operator_id, o.site_id, o.entity_key, o.id)
                = (k.operator_id, k.site_id, k.entity_key, k.reverses_movement_id)""")
        assert reversed_ and all(
            (lot, new) == (before, -old) for lot, new, before, old in reversed_
        ), reversed_
        # The view that the screens read adds up the same movements, and leaves out no lot.
        assert not rows("""
            SELECT lot_id FROM lot_availability a FULL JOIN (
                SELECT operator_id, site_id, entity_key, lot_id, sum(qty_signed) AS total
                FROM stock_movement GROUP BY 1, 2, 3, 4) m
                USING (operator_id, site_id, entity_key, lot_id)
            WHERE coalesce(a.on_hand, 0) <> coalesce(m.total, 0)""")
        ((lots, moves),) = rows(
            "SELECT count(DISTINCT (operator_id, site_id, entity_key, lot_id)),"
            " count(*) FROM stock_movement"
        )
    print(f"Verified {moves} movements of {lots} lots against their own records.")
