-- Serial facts stay immutable. Only the allocation state may advance.
DROP TRIGGER immutable_catalogue ON public.serial_unit;
ALTER TABLE public.serial_unit
    ADD CONSTRAINT serial_state CHECK (state IN ('AVAILABLE', 'EXHAUSTED', 'DISCARDED', 'HELD'));
CREATE FUNCTION public.check_serial_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'DELETE' OR NEW.version <> OLD.version + 1
       OR OLD.state <> 'AVAILABLE'
       OR (to_jsonb(OLD) - ARRAY['state', 'version', 'entity_key', 'normalized_serial'])
          IS DISTINCT FROM
          (to_jsonb(NEW) - ARRAY['state', 'version', 'entity_key', 'normalized_serial'])
    THEN
        RAISE EXCEPTION 'Serial change is not allowed' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER serial_change BEFORE UPDATE OR DELETE ON public.serial_unit
    FOR EACH ROW EXECUTE FUNCTION public.check_serial_change();

CREATE TABLE public.serial_use (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    session_id uuid NOT NULL,
    serial_id uuid NOT NULL,
    use_no integer NOT NULL CHECK (use_no > 0),
    patient_ref uuid NOT NULL,
    capture text NOT NULL CHECK (capture IN ('barcode', 'manual')),
    verification_kind text NOT NULL CHECK (verification_kind IN ('operator_lot', 'byo_visual')),
    verified_by uuid NOT NULL,
    verified_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    event_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, serial_id, use_no),
    -- One accepted dialyzer for each session.
    UNIQUE (operator_id, site_id, entity_key, session_id),
    UNIQUE (operator_id, event_id),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, verified_by) REFERENCES public.principal,
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, site_id, entity_key, session_id) REFERENCES public.care_session,
    FOREIGN KEY (operator_id, site_id, entity_key, serial_id) REFERENCES public.serial_unit
);

CREATE FUNCTION public.check_serial_use() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    scope_key text := coalesce(NEW.entity_id::text, 'site');
    unit public.serial_unit;
    used integer;
    used_on date;
BEGIN
    SELECT * INTO unit FROM public.serial_unit s
    WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
          = (NEW.operator_id, NEW.site_id, scope_key, NEW.serial_id);
    SELECT o.business_date INTO used_on FROM public.observation o
    WHERE o.operator_id = NEW.operator_id AND o.event_id = NEW.event_id
      AND o.site_id = NEW.site_id AND o.entity_id IS NOT DISTINCT FROM NEW.entity_id;
    IF unit.id IS NULL OR used_on IS NULL THEN
        RAISE EXCEPTION 'Use belongs to another scope' USING ERRCODE = '23503';
    END IF;
    IF NOT EXISTS (
        SELECT FROM public.care_session c
        WHERE (c.operator_id, c.site_id, c.entity_key, c.id)
              = (NEW.operator_id, NEW.site_id, scope_key, NEW.session_id)
          AND c.state IN ('started', 'completed', 'shortened')
          AND c.patient_ref = NEW.patient_ref
    ) THEN
        RAISE EXCEPTION 'Use needs a delivered session of the same patient'
            USING ERRCODE = '23514';
    END IF;
    SELECT count(*) INTO used FROM public.serial_use u
    WHERE (u.operator_id, u.site_id, u.entity_key, u.serial_id)
          = (NEW.operator_id, NEW.site_id, scope_key, NEW.serial_id);
    IF unit.state <> 'AVAILABLE' OR NEW.use_no <> used + 1 OR NEW.use_no > unit.max_uses
       OR (unit.patient_ref IS NOT NULL AND unit.patient_ref <> NEW.patient_ref)
       OR EXISTS (
           SELECT FROM public.serial_use u
           WHERE (u.operator_id, u.site_id, u.entity_key, u.serial_id)
                 = (NEW.operator_id, NEW.site_id, scope_key, NEW.serial_id)
             AND u.patient_ref <> NEW.patient_ref)
       OR NEW.verification_kind
          <> (CASE unit.owner WHEN 'BYO' THEN 'byo_visual' ELSE 'operator_lot' END)
    THEN
        RAISE EXCEPTION 'Serial is not eligible for this use' USING ERRCODE = '23514';
    END IF;
    IF unit.owner = 'OPERATOR' AND NOT EXISTS (
        SELECT FROM public.stock_lot l
        WHERE (l.operator_id, l.site_id, l.entity_key, l.id)
              = (NEW.operator_id, NEW.site_id, scope_key, unit.lot_id)
          AND l.expiry >= used_on
    ) THEN
        RAISE EXCEPTION 'Lot is expired or has no recorded expiry' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER serial_use_eligible BEFORE INSERT ON public.serial_use
    FOR EACH ROW EXECUTE FUNCTION public.check_serial_use();

CREATE TABLE public.actual_component (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    use_id uuid NOT NULL,
    line integer NOT NULL CHECK (line > 0),
    lot_id uuid NOT NULL,
    qty numeric(20, 6) NOT NULL CHECK (qty > 0),
    substituted_for uuid,
    substitution_reason text CHECK (substitution_reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, use_id, line),
    CHECK ((substituted_for IS NULL) = (substitution_reason IS NULL)),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, use_id) REFERENCES public.serial_use,
    FOREIGN KEY (operator_id, site_id, entity_key, lot_id) REFERENCES public.stock_lot,
    FOREIGN KEY (operator_id, site_id, entity_key, substituted_for) REFERENCES public.stock_item
);

-- receipt: accepted goods. issue: the one dialyzer taken on a serial's first use.
-- use: an actual kit component. waste: opened for care that was not delivered.
CREATE TABLE public.stock_movement (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    event_id uuid,
    line integer NOT NULL CHECK (line > 0),
    kind text NOT NULL CHECK (kind IN ('receipt', 'issue', 'use', 'waste')),
    lot_id uuid NOT NULL,
    qty_signed numeric(20, 6) NOT NULL,
    session_id uuid,
    source_ref uuid NOT NULL,
    -- The labelled unit that left. Null means that no label was involved. Never
    -- infer this from source_ref, because callers choose their identifiers.
    serial_id uuid,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, event_id, line),
    CHECK (CASE WHEN kind = 'receipt'
        THEN qty_signed > 0 AND event_id IS NULL AND session_id IS NULL
        ELSE qty_signed < 0 AND event_id IS NOT NULL AND session_id IS NOT NULL END),
    CHECK (serial_id IS NULL OR qty_signed = -1),
    CHECK (CASE kind WHEN 'issue' THEN serial_id IS NOT NULL
        WHEN 'waste' THEN true ELSE serial_id IS NULL END),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, site_id, entity_key, lot_id) REFERENCES public.stock_lot,
    FOREIGN KEY (operator_id, site_id, entity_key, serial_id) REFERENCES public.serial_unit,
    FOREIGN KEY (operator_id, site_id, entity_key, session_id) REFERENCES public.care_session
);
CREATE UNIQUE INDEX movement_receipt_once ON public.stock_movement
    (operator_id, site_id, entity_key, source_ref) WHERE kind = 'receipt';
-- A labelled unit leaves stock once, on its first use or as waste.
CREATE UNIQUE INDEX movement_serial_once ON public.stock_movement
    (operator_id, site_id, entity_key, serial_id) WHERE serial_id IS NOT NULL;
CREATE UNIQUE INDEX movement_waste_once ON public.stock_movement
    (operator_id, site_id, entity_key, event_id, source_ref) WHERE kind = 'waste';
CREATE INDEX movement_lot ON public.stock_movement
    (operator_id, site_id, entity_key, lot_id, created_at);
CREATE INDEX movement_session ON public.stock_movement
    (operator_id, site_id, entity_key, session_id) WHERE session_id IS NOT NULL;

-- Labelling a lot and taking unlabelled stock from it share one balance. Both
-- hold this lock, so neither can miss the other. Take several in lot order.
CREATE FUNCTION public.lock_stock_lot(operator uuid, site uuid, entity text, lot uuid)
RETURNS void LANGUAGE sql SET search_path = pg_catalog, pg_temp AS $$
    SELECT pg_advisory_xact_lock(
        hashtextextended(concat_ws(':', 'lot', operator, site, entity, lot), 0))
$$;

-- A label needs a unit that is still there. Units that left without a label,
-- as waste or in a kit, can never be labelled afterwards.
CREATE FUNCTION public.check_label_stock() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    scope_key text := coalesce(NEW.entity_id::text, 'site');
    on_hand numeric;
    labels bigint;
BEGIN
    IF NEW.owner <> 'OPERATOR' THEN
        RETURN NEW;
    END IF;
    PERFORM public.lock_stock_lot(NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id);
    SELECT count(*) INTO labels FROM public.serial_unit s
    WHERE (s.operator_id, s.site_id, s.entity_key, s.lot_id)
          = (NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id);
    -- Labelled units are counted by their label, whatever happened to them.
    SELECT coalesce(sum(m.qty_signed), 0) INTO on_hand FROM public.stock_movement m
    WHERE (m.operator_id, m.site_id, m.entity_key, m.lot_id)
          = (NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id)
      AND m.serial_id IS NULL;
    IF labels + 1 > on_hand THEN
        RAISE EXCEPTION 'Serial labels exceed the stock on hand' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER label_stock BEFORE INSERT ON public.serial_unit
    FOR EACH ROW EXECUTE FUNCTION public.check_label_stock();

CREATE FUNCTION public.check_stock_movement() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE scope_key text := coalesce(NEW.entity_id::text, 'site');
BEGIN
    IF NEW.kind = 'receipt' THEN
        RETURN NEW;
    END IF;
    IF NOT EXISTS (
        SELECT FROM public.observation o
        WHERE o.operator_id = NEW.operator_id AND o.event_id = NEW.event_id
          AND o.site_id = NEW.site_id AND o.entity_id IS NOT DISTINCT FROM NEW.entity_id
    ) THEN
        RAISE EXCEPTION 'Movement belongs to another scope' USING ERRCODE = '23503';
    END IF;
    IF NEW.kind IN ('use', 'waste') THEN
        PERFORM public.lock_stock_lot(NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id);
    END IF;
    IF NEW.kind = 'waste' THEN
        IF NOT EXISTS (
            SELECT FROM public.session_event e
            WHERE (e.operator_id, e.site_id, e.entity_key, e.session_id, e.event_id)
                  = (NEW.operator_id, NEW.site_id, scope_key, NEW.session_id, NEW.event_id)
              AND e.kind IN ('cancelled', 'missed')
        ) THEN
            RAISE EXCEPTION 'Waste needs its undelivered outcome' USING ERRCODE = '23514';
        END IF;
        -- A labelled unit leaves stock only together with its own serial.
        IF (NEW.serial_id IS NOT NULL OR EXISTS (
            SELECT FROM public.serial_unit s
            WHERE (s.operator_id, s.site_id, s.entity_key, s.lot_id)
                  = (NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id)
        )) AND (NEW.qty_signed <> -1 OR NOT EXISTS (
            SELECT FROM public.serial_unit s
            JOIN public.care_session c USING (operator_id, site_id, entity_key)
            WHERE (s.operator_id, s.site_id, s.entity_key, s.lot_id, s.id)
                  = (NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id, NEW.serial_id)
              AND s.state = 'DISCARDED' AND c.id = NEW.session_id
              AND (s.patient_ref IS NULL OR s.patient_ref = c.patient_ref)
        )) THEN
            RAISE EXCEPTION 'Waste of a labelled lot needs its discarded serial'
                USING ERRCODE = '23514';
        END IF;
    ELSIF NOT EXISTS (
        SELECT FROM public.serial_use u
        JOIN public.serial_unit s USING (operator_id, site_id, entity_key)
        WHERE s.id = u.serial_id
          AND (u.operator_id, u.site_id, u.entity_key, u.session_id, u.event_id)
              = (NEW.operator_id, NEW.site_id, scope_key, NEW.session_id, NEW.event_id)
          AND CASE WHEN NEW.kind = 'issue'
              THEN u.use_no = 1 AND s.owner = 'OPERATOR' AND s.id = NEW.serial_id
                   AND s.lot_id = NEW.lot_id
              ELSE EXISTS (
                  SELECT FROM public.actual_component c
                  WHERE (c.operator_id, c.site_id, c.entity_key, c.use_id, c.id)
                        = (u.operator_id, u.site_id, u.entity_key, u.id, NEW.source_ref)
                    AND c.lot_id = NEW.lot_id AND c.qty = -NEW.qty_signed)
              END
    ) THEN
        RAISE EXCEPTION 'Movement does not match its accepted use' USING ERRCODE = '23514';
    ELSIF NEW.kind = 'use' AND EXISTS (
        SELECT FROM public.serial_unit s
        WHERE (s.operator_id, s.site_id, s.entity_key, s.lot_id)
              = (NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id)
    ) THEN
        RAISE EXCEPTION 'A labelled unit is not a kit component' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER movement_source BEFORE INSERT ON public.stock_movement
    FOR EACH ROW EXECUTE FUNCTION public.check_stock_movement();

CREATE TRIGGER serial_use_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.serial_use
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER component_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.actual_component
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER movement_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.stock_movement
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();

-- Post every receipt already accepted, then every later one as it arrives.
INSERT INTO public.stock_movement
    (operator_id, site_id, entity_id, line, kind, lot_id, qty_signed, source_ref, created_at, actor_id)
SELECT operator_id, site_id, CASE WHEN entity_key <> 'site' THEN entity_key::uuid END,
       1, 'receipt', lot_id, qty, id, created_at, actor_id
FROM public.lot_receipt;

CREATE FUNCTION public.post_receipt_movement() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    INSERT INTO public.stock_movement
        (operator_id, site_id, entity_id, line, kind, lot_id, qty_signed, source_ref, actor_id)
    VALUES (NEW.operator_id, NEW.site_id,
            CASE WHEN NEW.entity_key <> 'site' THEN NEW.entity_key::uuid END,
            1, 'receipt', NEW.lot_id, NEW.qty, NEW.id, NEW.actor_id);
    RETURN NULL;
END
$$;
CREATE TRIGGER receipt_movement AFTER INSERT ON public.lot_receipt
    FOR EACH ROW EXECUTE FUNCTION public.post_receipt_movement();

-- Supplies already recorded as opened for undelivered care become waste movements.
-- An earlier record cannot say which labelled unit was opened. Deducting it would
-- leave that unit available, so stop and let staff identify it first.
DO $$ BEGIN
    IF EXISTS (
        SELECT FROM public.session_event e
        JOIN public.observation o USING (operator_id, event_id)
        CROSS JOIN LATERAL jsonb_array_elements(coalesce(o.payload->'opened', '[]'::jsonb)) AS opened
        JOIN public.serial_unit s ON (s.operator_id, s.site_id, s.entity_key, s.lot_id)
             = (e.operator_id, e.site_id, e.entity_key, (opened->>'lot_id')::uuid)
        WHERE e.kind IN ('cancelled', 'missed')
    ) THEN
        RAISE EXCEPTION 'Waste of a labelled lot names no serial. Correct the record first'
            USING ERRCODE = '55000';
    END IF;
END $$;
INSERT INTO public.stock_movement
    (operator_id, site_id, entity_id, event_id, line, kind, lot_id, qty_signed,
     session_id, source_ref, created_at, actor_id)
SELECT e.operator_id, e.site_id, e.entity_id, e.event_id, supply.line, 'waste',
       (supply.value->>'lot_id')::uuid, -(supply.value->>'quantity')::numeric,
       e.session_id, (supply.value->>'line_id')::uuid, e.created_at, e.actor_id
FROM public.session_event e
JOIN public.observation o USING (operator_id, event_id)
CROSS JOIN LATERAL jsonb_array_elements(coalesce(o.payload->'opened', '[]'::jsonb))
    WITH ORDINALITY AS supply (value, line)
WHERE e.kind IN ('cancelled', 'missed');
