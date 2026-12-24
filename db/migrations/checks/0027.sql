-- A release says that the water was in order when it was given. Whether it still
-- is follows from the last reading of every check in the current policy. Without
-- a policy there is nothing to judge, and nothing can be released either.
CREATE FUNCTION public.loop_checks_current(op uuid, place uuid, ekey text, target uuid)
RETURNS boolean
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT NOT EXISTS (
        SELECT FROM (
            SELECT p.* FROM public.loop_policy p
            WHERE (p.operator_id, p.site_id, p.entity_key, p.loop_id) = (op, place, ekey, target)
            ORDER BY p.revision DESC LIMIT 1
        ) policy
        -- A policy without any check lets nobody start.
        LEFT JOIN public.loop_check c
          ON (c.operator_id, c.site_id, c.entity_key, c.loop_id, c.revision)
             = (policy.operator_id, policy.site_id, policy.entity_key, policy.loop_id,
                policy.revision)
        WHERE NOT coalesce((
            -- The last one received speaks for its check, also if it is unusable.
            SELECT r.review IS NULL AND r.unit = c.unit AND r.value <= c.maximum
                AND r.captured_at > clock_timestamp() - c.max_age_minutes * interval '1 minute'
            FROM public.asset_reading r
            JOIN public.asset_meter m
              ON (m.operator_id, m.site_id, m.entity_key, m.id)
                 = (r.operator_id, r.site_id, r.entity_key, r.meter_id)
            WHERE (m.operator_id, m.site_id, m.entity_key, m.loop_id, m.kind)
                  = (op, place, ekey, target, c.kind)
            ORDER BY r.received_at DESC LIMIT 1), false)
    )
$$;

-- After the check for holds and contact, which already locked the loop.
CREATE FUNCTION public.check_start_evidence() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    target uuid;
BEGIN
    SELECT s.loop_id INTO target FROM public.centre_station s
    WHERE (s.operator_id, s.site_id, s.entity_key, s.station_id)
          = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.station_id);
    IF public.loop_checks_current(NEW.operator_id, NEW.site_id, NEW.entity_key, target)
        IS NOT TRUE THEN
        RAISE EXCEPTION 'A check of the loop is not in order' USING ERRCODE = 'DC004';
    END IF;
    RETURN NULL;
END
$$;
CREATE TRIGGER start_evidence AFTER UPDATE ON public.care_session
    FOR EACH ROW WHEN (NEW.state = 'started' AND OLD.state <> 'started')
    EXECUTE FUNCTION public.check_start_evidence();
