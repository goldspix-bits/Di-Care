-- Who read or did what. The application cannot read either table. It can only ask
-- this function, for a person who holds the audit assignment itself.
CREATE INDEX event_audit_time ON public.event_audit (operator_id, site_id, recorded_at);

CREATE FUNCTION public.search_audit(
    since timestamptz, until timestamptz, person uuid, object text, patient uuid,
    refused_only boolean,
    before_at timestamptz, before_source text, before_id bigint, wanted integer
) RETURNS TABLE (
    recorded_at timestamptz, source text, audit_id bigint, actor_id uuid,
    operation text, object_ref text, decision text
)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    op uuid := nullif(current_setting('care.operator_id', true), '')::uuid;
    place uuid := nullif(current_setting('care.site_id', true), '')::uuid;
    ekey text := current_setting('care.entity_id', true);
    me uuid := nullif(current_setting('care.principal_id', true), '')::uuid;
    names text[];
BEGIN
    IF NOT public.scope_active() OR NOT EXISTS (
        SELECT FROM public.assignment a
        WHERE a.operator_id = op AND a.principal_id = me AND a.relation = 'auditor'
          AND a.delegated_from IS NULL
          AND a.id::text = current_setting('care.assignment_id', true)
    ) THEN
        RAISE EXCEPTION 'Not allowed to audit' USING ERRCODE = '42501';
    END IF;
    -- An owner who is held back by the policies would find nothing and say so.
    IF row_security_active('public.read_audit') OR row_security_active('public.event_audit')
    THEN
        RAISE EXCEPTION 'The owner of this function cannot see the audit'
            USING ERRCODE = '55000';
    END IF;
    IF wanted IS NULL OR wanted NOT BETWEEN 1 AND 201 THEN
        RAISE EXCEPTION 'Invalid page' USING ERRCODE = '22023';
    END IF;
    IF object IS NOT NULL THEN
        names := ARRAY[upper(object)];
    END IF;
    IF patient IS NOT NULL THEN
        SELECT coalesce(array_agg(found.name), '{}') INTO names FROM (
            SELECT upper(s.id::text) AS name FROM public.care_session s
            WHERE (s.operator_id, s.site_id, s.entity_key, s.patient_ref)
                = (op, place, ekey, patient)
            UNION
            SELECT u.normalized_serial FROM public.serial_unit u
            JOIN public.serial_use x
              ON (x.operator_id, x.site_id, x.entity_key, x.serial_id)
                 = (u.operator_id, u.site_id, u.entity_key, u.id)
            WHERE (x.operator_id, x.site_id, x.entity_key, x.patient_ref)
                = (op, place, ekey, patient)
            UNION
            SELECT u.normalized_serial FROM public.serial_unit u
            WHERE (u.operator_id, u.site_id, u.entity_key, u.patient_ref)
                = (op, place, ekey, patient)
        ) found
        WHERE object IS NULL OR found.name = upper(object);
    END IF;
    RETURN QUERY
    SELECT f.recorded_at, f.source, f.audit_id, f.actor_id, f.operation, f.object_ref,
           f.decision
    FROM (
        SELECT r.recorded_at, 'read'::text AS source, r.audit_id, r.actor_id, r.operation,
               r.object_ref, r.decision
        FROM public.read_audit r
        WHERE r.operator_id = op AND r.site_id = place
          AND coalesce(r.entity_id::text, 'site') = ekey
          AND r.recorded_at >= since AND r.recorded_at < until
          AND (names IS NULL OR string_to_array(upper(r.object_ref), '/') && names)
        UNION ALL
        SELECT e.recorded_at, 'command', e.audit_id, e.actor_id,
               coalesce(o.event_type, 'unknown'), coalesce(s.session_id, ''),
               CASE e.decision WHEN 'denied' THEN 'denied' ELSE 'allowed' END
        FROM public.event_audit e
        LEFT JOIN public.command_receipt c
          ON (c.operator_id, c.command_key) = (e.operator_id, e.command_key)
         AND e.decision <> 'denied'
        LEFT JOIN public.observation o
          ON (o.operator_id, o.event_id) = (c.operator_id, c.event_id)
        LEFT JOIN LATERAL (
            SELECT min(x.session_id::text) AS session_id FROM public.session_event x
            WHERE x.operator_id = o.operator_id AND x.event_id = o.event_id
            HAVING count(*) = 1
        ) s ON true
        WHERE e.operator_id = op AND e.site_id = place AND e.action = 'submit'
          AND coalesce(e.entity_id::text, 'site') = ekey
          AND e.recorded_at >= since AND e.recorded_at < until
          AND (names IS NULL OR upper(s.session_id) = ANY (names)
               OR EXISTS (SELECT FROM unnest(names) n
                          WHERE strpos(upper(o.payload::text), to_json(n)::text) > 0))
    ) f
    WHERE (person IS NULL OR f.actor_id = person)
      AND (NOT refused_only OR f.decision = 'denied')
      AND (before_at IS NULL
           OR (f.recorded_at, f.source, f.audit_id) < (before_at, before_source, before_id))
    ORDER BY f.recorded_at DESC, f.source DESC, f.audit_id DESC
    LIMIT wanted;
END
$$;
REVOKE ALL ON FUNCTION public.search_audit(timestamptz, timestamptz, uuid, text, uuid,
    boolean, timestamptz, text, bigint, integer) FROM PUBLIC;
