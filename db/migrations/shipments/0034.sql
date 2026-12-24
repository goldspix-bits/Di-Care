-- Labelled units travel with their label, and the sender settles what never arrived.
-- `back` puts goods into the sender's stock again. `lost` gives them up with a reason.
ALTER TABLE public.transfer_leg
    ADD COLUMN serials text[] NOT NULL DEFAULT '{}',
    ADD COLUMN reason text CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    DROP CONSTRAINT transfer_leg_kind_check,
    DROP CONSTRAINT transfer_leg_check1,
    DROP CONSTRAINT transfer_leg_pkey,
    DROP CONSTRAINT transfer_leg_operator_id_event_id_key,
    DROP CONSTRAINT transfer_leg_operator_id_transfer_id_kind_key,
    ADD PRIMARY KEY (operator_id, event_id),
    ADD CONSTRAINT transfer_leg_kind CHECK (kind IN ('out', 'in', 'back', 'lost')),
    ADD CONSTRAINT transfer_leg_id CHECK ((kind = 'out') = (transfer_id = event_id)),
    ADD CONSTRAINT transfer_leg_labels CHECK (serials = '{}' OR cardinality(serials) = qty),
    ADD CONSTRAINT transfer_leg_reason CHECK ((reason IS NOT NULL) = (kind IN ('back', 'lost')));
-- Sent once and received once. The rest can be settled in several steps.
CREATE UNIQUE INDEX transfer_leg_once ON public.transfer_leg (operator_id, transfer_id, kind)
    WHERE kind IN ('out', 'in');
CREATE INDEX transfer_leg_settled ON public.transfer_leg (operator_id, transfer_id);

-- A unit that was sent stays here as history. Where it arrives, it gets a new row with
-- the same serial, so only one row of a serial is ever at a place.
ALTER TABLE public.serial_unit
    ADD COLUMN transfer_event_id uuid,
    DROP CONSTRAINT serial_state,
    ADD CONSTRAINT serial_state CHECK (state IN ('AVAILABLE', 'EXHAUSTED', 'DISCARDED',
        'HELD', 'UNTESTED', 'RETURNED', 'SENT')),
    DROP CONSTRAINT serial_unit_check,
    ADD CONSTRAINT serial_origin CHECK (CASE owner
        WHEN 'OPERATOR' THEN lot_id IS NOT NULL AND issued_location = 'WAREHOUSE'
            AND (lot_receipt_id IS NULL) <> (transfer_event_id IS NULL)
        ELSE lot_id IS NULL AND lot_receipt_id IS NULL AND transfer_event_id IS NULL
            AND patient_ref IS NOT NULL AND provenance_ref IS NOT NULL
            AND btrim(provenance_ref) <> '' END),
    DROP CONSTRAINT serial_unit_operator_id_normalized_serial_key,
    ADD CONSTRAINT serial_unit_lot FOREIGN KEY (operator_id, site_id, entity_key, lot_id)
        REFERENCES public.stock_lot,
    ADD CONSTRAINT serial_unit_transfer FOREIGN KEY (operator_id, transfer_event_id)
        REFERENCES public.transfer_leg;
CREATE UNIQUE INDEX serial_unit_live ON public.serial_unit (operator_id, normalized_serial)
    WHERE state <> 'SENT';
CREATE INDEX serial_unit_serial ON public.serial_unit
    (operator_id, site_id, entity_key, normalized_serial);

DROP TRIGGER warehouse_label ON public.serial_unit;
CREATE TRIGGER warehouse_label BEFORE INSERT ON public.serial_unit
    FOR EACH ROW WHEN (NEW.transfer_event_id IS NULL)
    EXECUTE FUNCTION public.check_warehouse_label();
CREATE FUNCTION public.check_transferred_label() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.state <> 'AVAILABLE' OR NOT EXISTS (
        SELECT FROM public.transfer_leg l
        WHERE (l.operator_id, l.site_id, l.entity_key, l.event_id, l.lot_id, l.actor_id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.transfer_event_id, NEW.lot_id, NEW.actor_id)
          AND l.kind IN ('in', 'back') AND NEW.serial = ANY(l.serials)
    ) THEN
        RAISE EXCEPTION 'This label did not arrive here' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER transferred_label BEFORE INSERT ON public.serial_unit
    FOR EACH ROW WHEN (NEW.transfer_event_id IS NOT NULL)
    EXECUTE FUNCTION public.check_transferred_label();

CREATE FUNCTION public.check_sent_unit() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF OLD.state = 'SENT' OR NOT EXISTS (
        SELECT FROM public.transfer_leg l
        WHERE (l.operator_id, l.site_id, l.entity_key, l.lot_id, l.kind)
              = (OLD.operator_id, OLD.site_id, OLD.entity_key, OLD.lot_id, 'out')
          AND OLD.serial = ANY(l.serials)
    ) THEN
        RAISE EXCEPTION 'Serial change is not allowed' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER sent_unit BEFORE UPDATE ON public.serial_unit
    FOR EACH ROW WHEN (OLD.state = 'SENT' OR NEW.state = 'SENT')
    EXECUTE FUNCTION public.check_sent_unit();

CREATE OR REPLACE FUNCTION public.check_transfer_leg() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    scope_key text := coalesce(NEW.entity_id::text, 'site');
    sent public.transfer_leg;
    loose numeric;
    settled numeric;
BEGIN
    IF NEW.kind = 'out' THEN
        PERFORM public.require_usable(NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id, NEW.qty);
        -- Labelled units go by their label.
        IF NEW.serials = '{}' THEN
            SELECT coalesce(sum(m.qty_signed), 0) - (
                SELECT count(*) FROM public.serial_unit s
                WHERE (s.operator_id, s.site_id, s.entity_key, s.lot_id)
                      = (NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id)
            ) INTO loose FROM public.stock_movement m
            WHERE (m.operator_id, m.site_id, m.entity_key, m.lot_id)
                  = (NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id) AND m.serial_id IS NULL;
            IF NEW.qty > loose THEN
                RAISE EXCEPTION 'Labelled units cannot be sent' USING ERRCODE = 'DC026';
            END IF;
        END IF;
    ELSE
        -- The receiver and the sender may answer at the same moment.
        PERFORM pg_advisory_xact_lock(hashtextextended(
            concat_ws(':', 'transfer', NEW.operator_id, NEW.transfer_id), 0));
        SELECT * INTO sent FROM public.transfer_leg o
        WHERE o.operator_id = NEW.operator_id AND o.transfer_id = NEW.transfer_id
          AND o.kind = 'out' AND CASE NEW.kind
              WHEN 'in' THEN (o.other_site_id, coalesce(o.other_entity_id::text, 'site'),
                      o.site_id, o.entity_key)
                  = (NEW.site_id, scope_key, NEW.other_site_id,
                     coalesce(NEW.other_entity_id::text, 'site'))
              ELSE (o.site_id, o.entity_key, o.other_site_id,
                      coalesce(o.other_entity_id::text, 'site'), o.lot_id)
                  = (NEW.site_id, scope_key, NEW.other_site_id,
                     coalesce(NEW.other_entity_id::text, 'site'), NEW.lot_id) END;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'No such transfer to this scope' USING ERRCODE = 'DC027';
        END IF;
        SELECT coalesce(sum(l.qty), 0) INTO settled FROM public.transfer_leg l
        WHERE (l.operator_id, l.transfer_id) = (NEW.operator_id, NEW.transfer_id)
          AND l.kind <> 'out';
        IF NEW.kind = 'in' AND EXISTS (
            SELECT FROM public.transfer_leg l
            WHERE (l.operator_id, l.transfer_id, l.kind)
                  = (NEW.operator_id, NEW.transfer_id, 'in')) THEN
            RAISE EXCEPTION 'Received before' USING ERRCODE = '23505';
        ELSIF NEW.qty > sent.qty - settled THEN
            RAISE EXCEPTION 'More arrived than was sent' USING ERRCODE = 'DC028';
        ELSIF (NEW.item_code, NEW.base_unit, NEW.lot_code, NEW.expiry)
            IS DISTINCT FROM (sent.item_code, sent.base_unit, sent.lot_code, sent.expiry) THEN
            RAISE EXCEPTION 'The lot is not the one that was sent' USING ERRCODE = 'DC029';
        ELSIF (NEW.serials = '{}') <> (sent.serials = '{}') THEN
            RAISE EXCEPTION 'Labelled units arrive by their label' USING ERRCODE = 'DC130';
        ELSIF NOT NEW.serials <@ sent.serials OR EXISTS (
            SELECT FROM public.transfer_leg l
            WHERE (l.operator_id, l.transfer_id) = (NEW.operator_id, NEW.transfer_id)
              AND l.kind <> 'out' AND l.serials && NEW.serials
        ) THEN
            RAISE EXCEPTION 'A label is not on its way' USING ERRCODE = 'DC131';
        END IF;
    END IF;
    IF NOT EXISTS (
        SELECT FROM public.stock_lot l JOIN public.stock_item i
          ON (i.operator_id, i.site_id, i.entity_key, i.id)
             = (l.operator_id, l.site_id, l.entity_key, l.item_id)
        WHERE (l.operator_id, l.site_id, l.entity_key, l.id)
              = (NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id)
          AND (i.code, i.base_unit, l.lot_code, l.expiry)
              IS NOT DISTINCT FROM (NEW.item_code, NEW.base_unit, NEW.lot_code, NEW.expiry)
    ) THEN
        RAISE EXCEPTION 'The leg does not describe its lot' USING ERRCODE = 'DC029';
    END IF;
    RETURN NEW;
END
$$;

ALTER TABLE public.stock_movement DROP CONSTRAINT movement_serial,
    ADD CONSTRAINT movement_serial CHECK (CASE
        WHEN kind IN ('issue', 'discard') THEN serial_id IS NOT NULL
        WHEN kind IN ('waste', 'return', 'transfer_out') THEN true
        ELSE serial_id IS NULL END);
DROP INDEX public.movement_transfer_once;
CREATE UNIQUE INDEX movement_transfer_once ON public.stock_movement (operator_id, event_id)
    WHERE kind IN ('transfer_out', 'transfer_in') AND serial_id IS NULL;

CREATE OR REPLACE FUNCTION public.post_transfer_movement() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    unit public.serial_unit;
    label text;
    n integer := 0;
BEGIN
    IF NEW.kind = 'lost' THEN
        RETURN NULL;
    ELSIF NEW.kind = 'out' AND NEW.serials <> '{}' THEN
        FOREACH label IN ARRAY NEW.serials LOOP
            n := n + 1;
            SELECT s.* INTO unit FROM public.serial_unit s
            WHERE (s.operator_id, s.site_id, s.entity_key, s.normalized_serial, s.lot_id)
                  = (NEW.operator_id, NEW.site_id, NEW.entity_key, label, NEW.lot_id)
              AND s.state <> 'SENT'
            FOR UPDATE;
            IF NOT FOUND OR unit.state <> 'AVAILABLE' OR EXISTS (
                SELECT FROM public.serial_use u
                WHERE (u.operator_id, u.site_id, u.entity_key, u.serial_id)
                      = (NEW.operator_id, NEW.site_id, NEW.entity_key, unit.id)
            ) THEN
                RAISE EXCEPTION 'Only an unused unit of this lot can be sent'
                    USING ERRCODE = 'DC132';
            END IF;
            UPDATE public.serial_unit s SET state = 'SENT', version = s.version + 1
            WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
                  = (NEW.operator_id, NEW.site_id, NEW.entity_key, unit.id);
            INSERT INTO public.stock_movement (operator_id, site_id, entity_id, event_id,
                line, kind, lot_id, qty_signed, source_ref, serial_id, actor_id)
            VALUES (NEW.operator_id, NEW.site_id, NEW.entity_id, NEW.event_id, n,
                'transfer_out', NEW.lot_id, -1, NEW.transfer_id, unit.id, NEW.actor_id);
        END LOOP;
        RETURN NULL;
    END IF;
    INSERT INTO public.stock_movement (operator_id, site_id, entity_id, event_id, line, kind,
        lot_id, qty_signed, source_ref, actor_id)
    VALUES (NEW.operator_id, NEW.site_id, NEW.entity_id, NEW.event_id, 1,
        CASE NEW.kind WHEN 'out' THEN 'transfer_out' ELSE 'transfer_in' END, NEW.lot_id,
        CASE NEW.kind WHEN 'out' THEN -NEW.qty ELSE NEW.qty END, NEW.transfer_id, NEW.actor_id);
    INSERT INTO public.serial_unit (operator_id, site_id, entity_id, id, serial, lot_id,
        transfer_event_id, owner, issued_location, max_uses, actor_id)
    SELECT NEW.operator_id, NEW.site_id, NEW.entity_id, gen_random_uuid(), s.label,
        NEW.lot_id, NEW.event_id, 'OPERATOR', 'WAREHOUSE', 1, NEW.actor_id
    FROM unnest(NEW.serials) AS s(label) ORDER BY s.label;
    RETURN NULL;
END
$$;

CREATE OR REPLACE FUNCTION public.check_transfer_movement() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM public.lock_stock_lot(NEW.operator_id, NEW.site_id,
        coalesce(NEW.entity_id::text, 'site'), NEW.lot_id);
    IF NOT EXISTS (
        SELECT FROM public.transfer_leg l
        LEFT JOIN public.serial_unit s
          ON (s.operator_id, s.site_id, s.entity_key, s.id)
             = (NEW.operator_id, NEW.site_id, l.entity_key, NEW.serial_id)
        WHERE (l.operator_id, l.site_id, l.entity_key, l.lot_id, l.event_id, l.transfer_id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.lot_id, NEW.event_id, NEW.source_ref)
          AND NEW.kind = CASE l.kind WHEN 'out' THEN 'transfer_out'
              WHEN 'in' THEN 'transfer_in' WHEN 'back' THEN 'transfer_in' END
          AND CASE WHEN l.kind = 'out' AND l.serials <> '{}'
              THEN s.serial = l.serials[NEW.line]
              ELSE NEW.serial_id IS NULL AND l.qty = abs(NEW.qty_signed) END
    ) THEN
        RAISE EXCEPTION 'Movement does not match its transfer' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;

-- Where goods can go: every place of the operator, by its name. Nothing else of it.
CREATE FUNCTION public.transfer_places() RETURNS TABLE (
    site_id uuid, entity_id uuid, name text
)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT p.site_id, p.entity_id, coalesce(
        v.place_name, concat_ws(' ', p.site_code, p.entity_code))
    FROM (
        SELECT s.operator_id, s.id AS site_id, NULL::uuid AS entity_id,
               s.local_key AS site_code, NULL::text AS entity_code
        FROM public.site s
        UNION ALL
        SELECT x.operator_id, x.site_id, x.entity_id, s.local_key, e.local_key
        FROM public.site_entity x
        JOIN public.site s ON (s.operator_id, s.id) = (x.operator_id, x.site_id)
        JOIN public.billing_entity e ON (e.operator_id, e.id) = (x.operator_id, x.entity_id)
    ) p
    LEFT JOIN LATERAL (
        SELECT c.place_name FROM public.place_setting c
        WHERE (c.operator_id, c.site_id, c.entity_key)
              = (p.operator_id, p.site_id, coalesce(p.entity_id::text, 'site'))
        ORDER BY c.revision DESC LIMIT 1
    ) v ON true
    WHERE public.scope_active()
      AND p.operator_id::text = current_setting('care.operator_id', true)
    ORDER BY 3, 1, 2
$$;
REVOKE ALL ON FUNCTION public.transfer_places() FROM PUBLIC;
