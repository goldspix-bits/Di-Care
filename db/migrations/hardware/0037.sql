-- Tablets, scanners and printers with their asset tag, and what happens when one fails.
-- A depot answers for every centre, so all access goes through the functions below.
CREATE TABLE public.hardware (
    operator_id uuid NOT NULL,
    id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    asset_tag text NOT NULL CHECK (asset_tag ~ '^[A-Z0-9][A-Z0-9/_.-]{0,63}$'),
    kind text NOT NULL CHECK (kind IN ('tablet', 'scanner', 'printer')),
    state text NOT NULL CHECK (state IN
        ('spare', 'in_use', 'faulty', 'on_way', 'returned', 'quarantined')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, id),
    UNIQUE (operator_id, asset_tag),
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal
);
CREATE INDEX hardware_place ON public.hardware (operator_id, site_id, entity_key, state);

CREATE TABLE public.hardware_case (
    operator_id uuid NOT NULL,
    -- The command that reported it.
    id uuid NOT NULL,
    hardware_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    fault_at timestamptz NOT NULL CHECK (isfinite(fault_at)),
    diagnosis text NOT NULL CHECK (diagnosis ~ '^[a-z][a-z0-9_]{0,63}$'),
    reported_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    reported_by uuid NOT NULL,
    acknowledged_at timestamptz,
    acknowledged_by uuid,
    replacement_id uuid,
    from_site_id uuid,
    from_entity_id uuid,
    courier text CHECK (length(btrim(courier)) BETWEEN 1 AND 120),
    eta timestamptz CHECK (isfinite(eta)),
    sent_at timestamptz,
    sent_by uuid,
    closed_at timestamptz,
    closed_by uuid,
    settled text CHECK (settled IN ('returned', 'quarantined')),
    settled_at timestamptz,
    settled_by uuid,
    PRIMARY KEY (operator_id, id),
    CHECK ((acknowledged_at IS NULL) = (acknowledged_by IS NULL)),
    CHECK ((sent_at IS NULL) = (replacement_id IS NULL) AND (sent_at IS NULL) = (courier IS NULL)
        AND (sent_at IS NULL) = (eta IS NULL) AND (sent_at IS NULL) = (sent_by IS NULL)),
    CHECK (sent_at IS NULL OR acknowledged_at IS NOT NULL),
    CHECK ((closed_at IS NULL) = (closed_by IS NULL)),
    CHECK (closed_at IS NULL OR sent_at IS NOT NULL),
    CHECK ((settled IS NULL) = (settled_at IS NULL) AND (settled IS NULL) = (settled_by IS NULL)),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, hardware_id) REFERENCES public.hardware,
    FOREIGN KEY (operator_id, replacement_id) REFERENCES public.hardware
);
-- One thing fails once at a time, and one spare goes to one centre.
CREATE UNIQUE INDEX hardware_case_open ON public.hardware_case (operator_id, hardware_id)
    WHERE settled IS NULL;
CREATE UNIQUE INDEX hardware_case_spare ON public.hardware_case (operator_id, replacement_id)
    WHERE closed_at IS NULL;

-- When a tablet last asked for its lists. Silence for a day is a reason to call.
CREATE TABLE public.device_contact (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    device_id uuid NOT NULL,
    seen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (operator_id, site_id, entity_key, device_id),
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site
);

CREATE FUNCTION public.holds_role(VARIADIC roles text[]) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT public.scope_active() AND EXISTS (
        SELECT FROM public.assignment a
        WHERE a.operator_id::text = current_setting('care.operator_id', true)
          AND a.id::text = current_setting('care.assignment_id', true)
          AND a.principal_id::text = current_setting('care.principal_id', true)
          AND a.relation = ANY (roles))
$$;
REVOKE ALL ON FUNCTION public.holds_role(text[]) FROM PUBLIC;

-- Every change of a thing or its case. The caller has recorded the command before.
CREATE FUNCTION public.change_hardware(command uuid, step text, target uuid, facts jsonb)
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    op uuid := nullif(current_setting('care.operator_id', true), '')::uuid;
    place uuid := nullif(current_setting('care.site_id', true), '')::uuid;
    ekey text := current_setting('care.entity_id', true);
    entity uuid := nullif(current_setting('care.entity_id', true), 'site')::uuid;
    me uuid := nullif(current_setting('care.principal_id', true), '')::uuid;
    now_at timestamptz := clock_timestamp();
    thing public.hardware;
    spare public.hardware;
    found_case public.hardware_case;
BEGIN
    IF NOT (CASE step
        WHEN 'add' THEN public.holds_role('manager', 'warehouse')
        WHEN 'settle' THEN public.holds_role('manager', 'warehouse')
        WHEN 'acknowledge' THEN public.holds_role('warehouse')
        WHEN 'send' THEN public.holds_role('warehouse')
        WHEN 'report' THEN public.holds_role('capture', 'technician', 'manager')
        WHEN 'close' THEN public.holds_role('capture', 'technician', 'manager')
        ELSE false END) THEN
        RAISE EXCEPTION 'This role may not do that' USING ERRCODE = '42501';
    ELSIF NOT EXISTS (
        SELECT FROM public.observation o
        WHERE (o.operator_id, o.event_id, o.actor_id) = (op, command, me)
    ) THEN
        RAISE EXCEPTION 'The command is not recorded' USING ERRCODE = '42501';
    END IF;

    IF step = 'add' THEN
        INSERT INTO public.hardware (operator_id, id, site_id, entity_id, asset_tag, kind,
            state, actor_id)
        VALUES (op, command, place, entity, facts->>'asset_tag', facts->>'kind',
            facts->>'state', me);
        RETURN;
    ELSIF step = 'report' THEN
        SELECT * INTO thing FROM public.hardware h
        WHERE (h.operator_id, h.asset_tag, h.site_id, h.entity_key)
              = (op, facts->>'asset_tag', place, ekey) FOR UPDATE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'No such thing here' USING ERRCODE = 'DC137';
        ELSIF thing.state NOT IN ('in_use', 'spare') THEN
            RAISE EXCEPTION 'It is not in use' USING ERRCODE = 'DC138';
        ELSIF (facts->>'fault_at')::timestamptz > now_at + interval '5 minutes' THEN
            RAISE EXCEPTION 'The fault is in the future' USING ERRCODE = 'DC139';
        END IF;
        INSERT INTO public.hardware_case (operator_id, id, hardware_id, site_id, entity_id,
            fault_at, diagnosis, reported_by)
        VALUES (op, command, thing.id, place, entity, (facts->>'fault_at')::timestamptz,
            facts->>'diagnosis', me);
        UPDATE public.hardware h SET state = 'faulty'
        WHERE (h.operator_id, h.id) = (op, thing.id);
        RETURN;
    END IF;

    SELECT * INTO found_case FROM public.hardware_case c
    WHERE (c.operator_id, c.id) = (op, target)
      AND (step IN ('acknowledge', 'send') OR (c.site_id, c.entity_key) = (place, ekey))
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'No such case' USING ERRCODE = 'DC137';
    END IF;
    IF step = 'acknowledge' AND found_case.acknowledged_at IS NULL THEN
        UPDATE public.hardware_case c SET acknowledged_at = now_at, acknowledged_by = me
        WHERE (c.operator_id, c.id) = (op, target);
    ELSIF step = 'send' AND found_case.sent_at IS NULL AND found_case.settled IS NULL THEN
        SELECT * INTO spare FROM public.hardware h
        WHERE (h.operator_id, h.asset_tag, h.site_id, h.entity_key, h.state)
              = (op, facts->>'asset_tag', place, ekey, 'spare') FOR UPDATE;
        SELECT * INTO thing FROM public.hardware h
        WHERE (h.operator_id, h.id) = (op, found_case.hardware_id);
        IF spare.id IS NULL OR spare.kind <> thing.kind THEN
            RAISE EXCEPTION 'No such spare here' USING ERRCODE = 'DC140';
        END IF;
        UPDATE public.hardware h
        SET state = 'on_way', site_id = found_case.site_id, entity_id = found_case.entity_id
        WHERE (h.operator_id, h.id) = (op, spare.id);
        UPDATE public.hardware_case c
        SET acknowledged_at = coalesce(c.acknowledged_at, now_at),
            acknowledged_by = coalesce(c.acknowledged_by, me), replacement_id = spare.id,
            from_site_id = place, from_entity_id = entity, courier = facts->>'courier',
            eta = (facts->>'eta')::timestamptz, sent_at = now_at, sent_by = me
        WHERE (c.operator_id, c.id) = (op, target);
    ELSIF step = 'close' AND found_case.sent_at IS NOT NULL
        AND found_case.closed_at IS NULL THEN
        UPDATE public.hardware h SET state = 'in_use'
        WHERE (h.operator_id, h.id) = (op, found_case.replacement_id);
        UPDATE public.hardware_case c SET closed_at = now_at, closed_by = me
        WHERE (c.operator_id, c.id) = (op, target);
    ELSIF step = 'settle' AND found_case.settled IS NULL THEN
        UPDATE public.hardware h SET state = facts->>'outcome'
        WHERE (h.operator_id, h.id) = (op, found_case.hardware_id);
        UPDATE public.hardware_case c
        SET settled = facts->>'outcome', settled_at = now_at, settled_by = me
        WHERE (c.operator_id, c.id) = (op, target);
    ELSE
        RAISE EXCEPTION 'This step is done or not possible yet' USING ERRCODE = 'DC138';
    END IF;
END
$$;
REVOKE ALL ON FUNCTION public.change_hardware(uuid, text, uuid, jsonb) FROM PUBLIC;

CREATE FUNCTION public.list_hardware() RETURNS TABLE (
    asset_tag text, kind text, state text
)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT h.asset_tag, h.kind, h.state FROM public.hardware h
    WHERE public.holds_role('capture', 'technician', 'manager', 'warehouse')
      AND h.operator_id::text = current_setting('care.operator_id', true)
      AND h.site_id::text = current_setting('care.site_id', true)
      AND h.entity_key = current_setting('care.entity_id', true)
      AND h.state NOT IN ('returned', 'quarantined')
    ORDER BY h.kind, h.asset_tag LIMIT 500
$$;
REVOKE ALL ON FUNCTION public.list_hardware() FROM PUBLIC;

-- The cases of this place. A depot sees the open ones of every centre.
CREATE FUNCTION public.list_hardware_cases() RETURNS TABLE (
    case_id uuid, here boolean, place text, asset_tag text, kind text, fault_at timestamptz,
    diagnosis text, reported_at timestamptz, acknowledged_at timestamptz,
    replacement_tag text, courier text, eta timestamptz, sent_at timestamptz,
    closed_at timestamptz, settled text, checked_at timestamptz
)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT c.id, own.here, p.name, h.asset_tag, h.kind, c.fault_at, c.diagnosis,
           c.reported_at, c.acknowledged_at, r.asset_tag, c.courier, c.eta, c.sent_at,
           c.closed_at, c.settled, statement_timestamp()
    FROM public.hardware_case c
    JOIN public.hardware h ON (h.operator_id, h.id) = (c.operator_id, c.hardware_id)
    LEFT JOIN public.hardware r ON (r.operator_id, r.id) = (c.operator_id, c.replacement_id)
    LEFT JOIN public.transfer_places() p
      ON p.site_id = c.site_id AND p.entity_id IS NOT DISTINCT FROM c.entity_id
    CROSS JOIN LATERAL (SELECT c.site_id::text = current_setting('care.site_id', true)
        AND c.entity_key = current_setting('care.entity_id', true) AS here) own
    WHERE public.holds_role('capture', 'technician', 'manager', 'warehouse')
      AND c.operator_id::text = current_setting('care.operator_id', true)
      AND (own.here AND (c.settled IS NULL OR c.closed_at IS NULL
               OR c.reported_at > now() - interval '30 days')
           OR c.closed_at IS NULL AND public.holds_role('warehouse'))
    ORDER BY c.closed_at IS NOT NULL, c.reported_at LIMIT 200
$$;
REVOKE ALL ON FUNCTION public.list_hardware_cases() FROM PUBLIC;
