-- The warehouse prints a lost or damaged label again, and sends goods back to their
-- supplier. Both leave a record of who, when and why, and neither changes a serial.
CREATE FUNCTION public.require_warehouse() RETURNS void
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT public.scope_active() OR NOT EXISTS (
        SELECT FROM public.assignment a
        WHERE a.id::text = current_setting('care.assignment_id', true)
          AND a.principal_id::text = current_setting('care.principal_id', true)
          AND a.relation = 'warehouse'
    ) THEN
        RAISE EXCEPTION 'Warehouse assignment required' USING ERRCODE = '42501';
    END IF;
END
$$;

CREATE TABLE public.label_reprint (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    serial_id uuid NOT NULL,
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, serial_id) REFERENCES public.serial_unit
);
CREATE INDEX label_reprint_serial ON public.label_reprint
    (operator_id, site_id, entity_key, serial_id, created_at);

CREATE TABLE public.supplier_return (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    lot_id uuid NOT NULL,
    supplier text NOT NULL CHECK (length(btrim(supplier)) BETWEEN 1 AND 100),
    -- The number on the return note.
    external_ref text NOT NULL CHECK (length(btrim(external_ref)) BETWEEN 1 AND 100),
    qty numeric(20, 6) NOT NULL CHECK (qty > 0),
    -- Every labelled unit that goes back. Empty for goods without labels.
    serial_ids uuid[] NOT NULL DEFAULT '{}',
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    CHECK (serial_ids = '{}' OR cardinality(serial_ids) = qty),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, lot_id) REFERENCES public.stock_lot
);
-- One return note names each lot once.
CREATE UNIQUE INDEX supplier_return_once ON public.supplier_return
    (operator_id, site_id, entity_key, lower(supplier), external_ref, lot_id);

CREATE TRIGGER label_reprint_kept BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.label_reprint
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER supplier_return_kept BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.supplier_return
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();

ALTER TABLE public.serial_unit DROP CONSTRAINT serial_state,
    ADD CONSTRAINT serial_state CHECK (state IN
        ('AVAILABLE', 'EXHAUSTED', 'DISCARDED', 'HELD', 'UNTESTED', 'RETURNED'));

CREATE FUNCTION public.check_label_reprint() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM public.require_warehouse();
    -- A label on a unit that is gone could only end up on another one.
    IF NOT EXISTS (
        SELECT FROM public.serial_unit s
        WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.serial_id)
          AND s.owner = 'OPERATOR' AND s.state NOT IN ('EXHAUSTED', 'DISCARDED', 'RETURNED')
        FOR UPDATE
    ) THEN
        RAISE EXCEPTION 'This unit gets no new label' USING ERRCODE = 'DC120';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER label_reprint_rules BEFORE INSERT ON public.label_reprint
    FOR EACH ROW EXECUTE FUNCTION public.check_label_reprint();

-- Held and expired goods can go back, because that is often the reason. What is
-- reserved for somebody cannot.
CREATE FUNCTION public.check_supplier_return() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    scope_key text := coalesce(NEW.entity_id::text, 'site');
    stock record;
    loose numeric;
BEGIN
    PERFORM public.require_warehouse();
    PERFORM public.lock_stock_lot(NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id);
    SELECT a.on_hand, a.reserved INTO stock FROM public.lot_availability a
    WHERE (a.operator_id, a.site_id, a.entity_key, a.lot_id)
          = (NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id);
    IF NOT FOUND THEN
        RAISE EXCEPTION 'The lot is not in this scope' USING ERRCODE = 'DC024';
    ELSIF NEW.qty > coalesce(stock.on_hand, 0) - stock.reserved THEN
        RAISE EXCEPTION 'Not enough stock to return' USING ERRCODE = 'DC020';
    END IF;
    IF NEW.serial_ids = '{}' THEN
        SELECT coalesce(sum(m.qty_signed), 0) - (
            SELECT count(*) FROM public.serial_unit s
            WHERE (s.operator_id, s.site_id, s.entity_key, s.lot_id)
                  = (NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id)
        ) INTO loose FROM public.stock_movement m
        WHERE (m.operator_id, m.site_id, m.entity_key, m.lot_id)
              = (NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id) AND m.serial_id IS NULL;
        IF NEW.qty > loose THEN
            RAISE EXCEPTION 'Labelled units go back by their label' USING ERRCODE = 'DC026';
        END IF;
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER supplier_return_rules BEFORE INSERT ON public.supplier_return
    FOR EACH ROW EXECUTE FUNCTION public.check_supplier_return();

ALTER TABLE public.stock_movement DROP CONSTRAINT movement_kind,
    DROP CONSTRAINT movement_shape, DROP CONSTRAINT movement_serial,
    ADD CONSTRAINT movement_kind CHECK (kind IN ('receipt', 'issue', 'use', 'waste',
        'transfer_out', 'transfer_in', 'adjustment', 'discard', 'return')),
    ADD CONSTRAINT movement_shape CHECK (CASE
        WHEN kind = 'receipt'
            THEN qty_signed > 0 AND event_id IS NULL AND session_id IS NULL
        WHEN kind = 'transfer_in'
            THEN qty_signed > 0 AND event_id IS NOT NULL AND session_id IS NULL
        WHEN kind IN ('transfer_out', 'return')
            THEN qty_signed < 0 AND event_id IS NOT NULL AND session_id IS NULL
        WHEN kind = 'adjustment'
            THEN qty_signed <> 0 AND event_id IS NOT NULL AND session_id IS NULL
        WHEN kind = 'discard'
            THEN qty_signed = -1 AND event_id IS NOT NULL AND session_id IS NULL
        ELSE qty_signed < 0 AND event_id IS NOT NULL AND session_id IS NOT NULL END),
    ADD CONSTRAINT movement_serial CHECK (CASE
        WHEN kind IN ('issue', 'discard') THEN serial_id IS NOT NULL
        WHEN kind IN ('waste', 'return') THEN true ELSE serial_id IS NULL END);

CREATE FUNCTION public.check_return_movement() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.supplier_return r
        WHERE (r.operator_id, r.site_id, r.entity_key, r.id, r.lot_id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.event_id, NEW.lot_id)
          AND CASE WHEN r.serial_ids = '{}'
              THEN NEW.serial_id IS NULL AND NEW.line = 1 AND r.qty = -NEW.qty_signed
              ELSE NEW.serial_id = r.serial_ids[NEW.line] END
    ) THEN
        RAISE EXCEPTION 'Movement does not match a return' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
DROP TRIGGER movement_source ON public.stock_movement;
CREATE TRIGGER movement_source BEFORE INSERT ON public.stock_movement
    FOR EACH ROW WHEN (NEW.kind NOT IN ('transfer_out', 'transfer_in', 'adjustment',
        'discard', 'return'))
    EXECUTE FUNCTION public.check_stock_movement();
CREATE TRIGGER movement_return BEFORE INSERT ON public.stock_movement
    FOR EACH ROW WHEN (NEW.kind = 'return')
    EXECUTE FUNCTION public.check_return_movement();

-- The return takes its goods out of stock itself, so neither exists alone.
CREATE FUNCTION public.apply_supplier_return() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    unit public.serial_unit;
    n integer;
BEGIN
    IF NEW.serial_ids = '{}' THEN
        INSERT INTO public.stock_movement (operator_id, site_id, entity_id, event_id, line,
            kind, lot_id, qty_signed, source_ref, actor_id)
        VALUES (NEW.operator_id, NEW.site_id, NEW.entity_id, NEW.id, 1, 'return',
            NEW.lot_id, -NEW.qty, NEW.id, NEW.actor_id);
        RETURN NULL;
    END IF;
    FOR n IN 1 .. cardinality(NEW.serial_ids) LOOP
        SELECT s.* INTO unit FROM public.serial_unit s
        WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
              = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.serial_ids[n])
        FOR UPDATE;
        IF NOT FOUND OR unit.lot_id IS DISTINCT FROM NEW.lot_id THEN
            RAISE EXCEPTION 'The label is on another lot' USING ERRCODE = 'DC122';
        ELSIF unit.state <> 'AVAILABLE' OR EXISTS (
            SELECT FROM public.serial_use u
            WHERE (u.operator_id, u.site_id, u.entity_key, u.serial_id)
                  = (NEW.operator_id, NEW.site_id, NEW.entity_key, unit.id)
        ) THEN
            RAISE EXCEPTION 'Only an unused unit can go back' USING ERRCODE = 'DC121';
        END IF;
        UPDATE public.serial_unit s SET state = 'RETURNED', version = s.version + 1
        WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
              = (NEW.operator_id, NEW.site_id, NEW.entity_key, unit.id);
        INSERT INTO public.stock_movement (operator_id, site_id, entity_id, event_id, line,
            kind, lot_id, qty_signed, source_ref, serial_id, actor_id)
        VALUES (NEW.operator_id, NEW.site_id, NEW.entity_id, NEW.id, n, 'return',
            NEW.lot_id, -1, NEW.id, unit.id, NEW.actor_id);
    END LOOP;
    RETURN NULL;
END
$$;
CREATE TRIGGER supplier_return_applied AFTER INSERT ON public.supplier_return
    FOR EACH ROW EXECUTE FUNCTION public.apply_supplier_return();

-- A unit that went back has no way on. Nothing else can say that it did.
CREATE FUNCTION public.check_returned_unit() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF OLD.state = 'RETURNED' THEN
        RAISE EXCEPTION 'Returned to its supplier' USING ERRCODE = 'DC103';
    ELSIF NEW.state = 'RETURNED' AND NOT EXISTS (
        SELECT FROM public.supplier_return r
        WHERE (r.operator_id, r.site_id, r.entity_key, r.lot_id)
              = (OLD.operator_id, OLD.site_id, OLD.entity_key, OLD.lot_id)
          AND OLD.id = ANY(r.serial_ids)
    ) THEN
        RAISE EXCEPTION 'Serial change is not allowed' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER returned_unit BEFORE UPDATE ON public.serial_unit
    FOR EACH ROW WHEN (OLD.state = 'RETURNED' OR NEW.state = 'RETURNED')
    EXECUTE FUNCTION public.check_returned_unit();
