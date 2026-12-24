-- One row: this installation. Its number is random and says nothing about its owner.
CREATE TABLE public.installation (
    one boolean PRIMARY KEY DEFAULT true CHECK (one),
    deployment_id uuid NOT NULL DEFAULT gen_random_uuid(),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
INSERT INTO public.installation DEFAULT VALUES;

-- Every decision about reports. The latest one of this deployment counts.
CREATE TABLE public.usage_choice (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    deployment_id uuid NOT NULL,
    reporting boolean NOT NULL,
    source text NOT NULL CHECK (source IN ('screen', 'configuration')),
    operator_id uuid,
    actor_id uuid,
    made_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((source = 'screen') = (actor_id IS NOT NULL)),
    CHECK ((operator_id IS NULL) = (actor_id IS NULL)),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal
);
CREATE INDEX usage_choice_latest ON public.usage_choice (deployment_id, id DESC);

CREATE TABLE public.usage_report (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    deployment_id uuid NOT NULL,
    event text NOT NULL CHECK (event IN ('install', 'upgrade', 'week')),
    deployment_type text NOT NULL CHECK (deployment_type IN ('managed', 'self_hosted')),
    release text NOT NULL CHECK (release ~ '^[0-9]{1,4}(\.[0-9]{1,4}){2}$'),
    week_start date CHECK (extract(isodow FROM week_start) = 1),
    scan_used boolean,
    made_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    sent_at timestamptz,
    cleared_at timestamptz,
    CHECK ((event = 'week') = (week_start IS NOT NULL)),
    CHECK ((week_start IS NULL) = (scan_used IS NULL)),
    CHECK (sent_at IS NULL OR cleared_at IS NULL)
);
CREATE UNIQUE INDEX usage_report_week ON public.usage_report (deployment_id, week_start)
    WHERE event = 'week';

CREATE FUNCTION public.usage_latest() RETURNS public.usage_choice
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT c FROM public.usage_choice c
    JOIN public.installation i ON i.deployment_id = c.deployment_id
    ORDER BY c.id DESC LIMIT 1
$$;
REVOKE ALL ON FUNCTION public.usage_latest() FROM PUBLIC;

-- For an administrator. Who chose is shown only as "somebody of this organisation".
CREATE FUNCTION public.read_usage_reporting() RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    this uuid := (SELECT i.deployment_id FROM public.installation i);
BEGIN
    PERFORM public.require_admin();
    RETURN jsonb_build_object(
        'deployment_id', this,
        'choices', coalesce((SELECT jsonb_agg(jsonb_build_object(
                'choice', c.id, 'reporting', c.reporting, 'source', c.source,
                'own', coalesce(c.operator_id::text
                    = current_setting('care.operator_id', true), false),
                'made_at', c.made_at) ORDER BY c.id DESC)
            FROM (SELECT * FROM public.usage_choice u WHERE u.deployment_id = this
                  ORDER BY u.id DESC LIMIT 20) c), '[]'),
        'reports', coalesce((SELECT jsonb_agg(jsonb_build_object(
                'event', r.event, 'deployment_type', r.deployment_type,
                'release', r.release, 'week_start', r.week_start,
                'scan_used', r.scan_used, 'made_at', r.made_at, 'sent_at', r.sent_at,
                'cleared_at', r.cleared_at) ORDER BY r.id DESC)
            FROM (SELECT * FROM public.usage_report u WHERE u.deployment_id = this
                  ORDER BY u.id DESC LIMIT 20) r), '[]'));
END
$$;
REVOKE ALL ON FUNCTION public.read_usage_reporting() FROM PUBLIC;

-- Switching off also clears what waits, in the same moment.
CREATE FUNCTION public.usage_choose(
    wanted boolean, origin text, operator uuid, person uuid
) RETURNS void
LANGUAGE sql SET search_path = pg_catalog, pg_temp AS $$
    INSERT INTO public.usage_choice (deployment_id, reporting, source, operator_id, actor_id)
    SELECT i.deployment_id, wanted, origin, operator, person FROM public.installation i;
    UPDATE public.usage_report SET cleared_at = clock_timestamp()
    WHERE NOT wanted AND sent_at IS NULL AND cleared_at IS NULL;
$$;
REVOKE ALL ON FUNCTION public.usage_choose(boolean, text, uuid, uuid) FROM PUBLIC;

CREATE FUNCTION public.choose_usage_reporting(wanted boolean, seen bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('usage reporting', 0));
    PERFORM public.require_admin();
    -- Off always works. On needs a look at the present state.
    IF wanted AND coalesce((public.usage_latest()).id, 0) IS DISTINCT FROM seen THEN
        RAISE EXCEPTION 'Somebody changed this before' USING ERRCODE = 'DC150';
    END IF;
    PERFORM public.usage_choose(wanted, 'screen',
        current_setting('care.operator_id', true)::uuid,
        current_setting('care.principal_id', true)::uuid);
END
$$;
REVOKE ALL ON FUNCTION public.choose_usage_reporting(boolean, bigint) FROM PUBLIC;

-- The rest is for the login of the reporter alone. It sees no other data.
-- A setting in the configuration can always switch off. It can switch on only where
-- nobody has decided yet.
CREATE FUNCTION public.usage_configured(wanted boolean) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    present public.usage_choice;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('usage reporting', 0));
    present := public.usage_latest();
    IF (present.id IS NULL AND wanted IS NOT NULL) OR (present.reporting AND NOT wanted) THEN
        PERFORM public.usage_choose(wanted, 'configuration', NULL, NULL);
        present := public.usage_latest();
    END IF;
    RETURN coalesce(present.reporting, false);
END
$$;
REVOKE ALL ON FUNCTION public.usage_configured(boolean) FROM PUBLIC;

-- Whether one completed session of the week, anywhere, has a verified scan.
CREATE FUNCTION public.usage_scanned(week date) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp SET care.usage_count = 'on' AS $$
    SELECT EXISTS (
        SELECT FROM public.session_event e
        JOIN public.observation o
          ON o.operator_id = e.operator_id AND o.event_id = e.event_id
        JOIN public.serial_use u
          ON (u.operator_id, u.site_id, u.entity_key, u.session_id)
             = (e.operator_id, e.site_id, e.entity_key, e.session_id)
        WHERE e.kind = 'completed' AND o.origin <> 'synthetic' AND u.capture = 'barcode'
          AND e.observed_at >= week::timestamp AT TIME ZONE 'UTC'
          AND e.observed_at < (week + 7)::timestamp AT TIME ZONE 'UTC')
$$;
REVOKE ALL ON FUNCTION public.usage_scanned(date) FROM PUBLIC;

CREATE FUNCTION public.usage_prepare(present_release text, kind text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    this uuid := (SELECT i.deployment_id FROM public.installation i);
    known text;
    since timestamptz;
    week date := (date_trunc('week', statement_timestamp() AT TIME ZONE 'UTC'))::date - 7;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('usage reporting', 0));
    IF NOT coalesce((public.usage_latest()).reporting, false) THEN
        RETURN;
    END IF;
    SELECT r.release INTO known FROM public.usage_report r
    WHERE r.deployment_id = this AND r.event <> 'week' AND r.cleared_at IS NULL
    ORDER BY r.id DESC LIMIT 1;
    IF known IS DISTINCT FROM present_release THEN
        INSERT INTO public.usage_report (deployment_id, event, deployment_type, release)
        VALUES (this, CASE WHEN known IS NULL THEN 'install' ELSE 'upgrade' END, kind,
            present_release);
    END IF;
    -- Only a week that lies wholly after the switch was turned on.
    SELECT min(c.made_at) INTO since FROM public.usage_choice c
    WHERE c.deployment_id = this AND c.reporting AND c.id > coalesce((
        SELECT max(f.id) FROM public.usage_choice f
        WHERE f.deployment_id = this AND NOT f.reporting), 0);
    IF since <= week::timestamp AT TIME ZONE 'UTC' THEN
        INSERT INTO public.usage_report (deployment_id, event, deployment_type, release,
            week_start, scan_used)
        VALUES (this, 'week', kind, present_release, week, public.usage_scanned(week))
        ON CONFLICT DO NOTHING;
    END IF;
END
$$;
REVOKE ALL ON FUNCTION public.usage_prepare(text, text) FROM PUBLIC;

-- Asked again before every send, so nothing leaves after the switch was turned off.
CREATE FUNCTION public.usage_next() RETURNS TABLE (
    id bigint, deployment_id uuid, event text, deployment_type text, release text,
    week_start date, scan_used boolean
)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT r.id, r.deployment_id, r.event, r.deployment_type, r.release, r.week_start,
           r.scan_used
    FROM public.usage_report r
    JOIN public.installation i ON i.deployment_id = r.deployment_id
    WHERE r.sent_at IS NULL AND r.cleared_at IS NULL
      AND (SELECT (public.usage_latest()).reporting)
    ORDER BY r.id LIMIT 1
$$;
REVOKE ALL ON FUNCTION public.usage_next() FROM PUBLIC;

CREATE FUNCTION public.usage_sent(report bigint) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    UPDATE public.usage_report r SET sent_at = clock_timestamp()
    WHERE r.id = report AND r.sent_at IS NULL AND r.cleared_at IS NULL
$$;
REVOKE ALL ON FUNCTION public.usage_sent(bigint) FROM PUBLIC;

-- For a copy that runs beside the original. It starts without a choice.
CREATE FUNCTION public.usage_renew() RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    fresh uuid := gen_random_uuid();
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('usage reporting', 0));
    UPDATE public.usage_report SET cleared_at = clock_timestamp()
    WHERE sent_at IS NULL AND cleared_at IS NULL;
    UPDATE public.installation SET deployment_id = fresh, created_at = clock_timestamp();
    RETURN fresh;
END
$$;
REVOKE ALL ON FUNCTION public.usage_renew() FROM PUBLIC;
