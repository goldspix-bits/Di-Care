-- What the project keeps about installations. It never holds an address of a sender.
CREATE TABLE public.installation (
    id uuid PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('managed', 'self_hosted')),
    release text NOT NULL CHECK (release ~ '^[0-9]+\.[0-9]+\.[0-9]+$' AND length(release) <= 20),
    first_seen timestamptz NOT NULL,
    last_seen timestamptz NOT NULL
);
CREATE TABLE public.reported_week (
    installation_id uuid NOT NULL REFERENCES public.installation ON DELETE CASCADE,
    week_start date NOT NULL CHECK (extract(isodow FROM week_start) = 1),
    scan_used boolean NOT NULL,
    PRIMARY KEY (installation_id, week_start)
);
-- As it arrived, for 90 days. A repeated report changes nothing.
CREATE TABLE public.raw_report (
    installation_id uuid NOT NULL REFERENCES public.installation ON DELETE CASCADE,
    event text NOT NULL CHECK (event IN ('install', 'upgrade', 'week')),
    release text NOT NULL,
    week_start date,
    scan_used boolean,
    received_at timestamptz NOT NULL,
    UNIQUE NULLS NOT DISTINCT (installation_id, event, release, week_start)
);
CREATE INDEX ON public.raw_report (received_at);
CREATE TABLE public.organisation (
    name text PRIMARY KEY CHECK (length(btrim(name)) BETWEEN 1 AND 120),
    registered_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE public.claim (
    installation_id uuid PRIMARY KEY REFERENCES public.installation ON DELETE CASCADE,
    organisation text NOT NULL REFERENCES public.organisation ON DELETE CASCADE,
    claimed_at timestamptz NOT NULL DEFAULT now()
);
-- Who looked at or changed the registry. `person` is the database login.
CREATE TABLE public.registry_audit (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    person text NOT NULL DEFAULT session_user,
    action text NOT NULL,
    at timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION public.collect(sender uuid, sender_kind text, sender_release text,
    what text, week date, used boolean) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE today date := (now() AT TIME ZONE 'UTC')::date;
BEGIN
    IF (what = 'week') IS DISTINCT FROM (week IS NOT NULL AND used IS NOT NULL)
       OR (what <> 'week' AND (week IS NOT NULL OR used IS NOT NULL))
       OR (what = 'week' AND (week + 7 > today OR week < today - 90)) THEN
        RAISE EXCEPTION 'Not a report' USING ERRCODE = '22023';
    END IF;
    DELETE FROM public.raw_report WHERE received_at < now() - interval '90 days';
    INSERT INTO public.installation AS i VALUES (sender, sender_kind, sender_release, now(), now())
    ON CONFLICT (id) DO UPDATE
        SET kind = excluded.kind, release = excluded.release, last_seen = excluded.last_seen;
    INSERT INTO public.raw_report VALUES (sender, what, sender_release, week, used, now())
    ON CONFLICT DO NOTHING;
    IF what = 'week' THEN
        INSERT INTO public.reported_week VALUES (sender, week, used) ON CONFLICT DO NOTHING;
    END IF;
END
$$;

CREATE FUNCTION public.expire() RETURNS bigint
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    WITH gone AS (
        DELETE FROM public.raw_report WHERE received_at < now() - interval '90 days' RETURNING 1
    ) SELECT count(*) FROM gone
$$;

CREATE FUNCTION public.installations() RETURNS TABLE (
    kind text, id uuid, release text, first_seen timestamptz, last_seen timestamptz,
    organisation text)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    INSERT INTO public.registry_audit (action) VALUES ('looked at the installations');
    SELECT i.kind, i.id, i.release, i.first_seen, i.last_seen, c.organisation
    FROM public.installation i LEFT JOIN public.claim c ON c.installation_id = i.id
    ORDER BY i.kind, i.first_seen, i.id
$$;

-- An installation reports its first full week after it was set up. `unknown` counts
-- those that could have reported a week and did not.
CREATE FUNCTION public.weeks() RETURNS TABLE (
    week_start date, kind text, using_scans bigint, reported bigint, unknown bigint)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    INSERT INTO public.registry_audit (action) VALUES ('looked at the weeks');
    WITH known AS (
        SELECT i.id, i.kind,
               least((SELECT min(r.week_start) FROM public.reported_week r
                      WHERE r.installation_id = i.id),
                     (date_trunc('week', i.first_seen AT TIME ZONE 'UTC'))::date + 7) AS since
        FROM public.installation i
    ), week AS (
        SELECT d::date AS week_start
        FROM generate_series((SELECT min(since) FROM known)::timestamp,
            date_trunc('week', now() AT TIME ZONE 'UTC') - interval '7 days',
            interval '7 days') d
    )
    SELECT w.week_start, k.kind, count(*) FILTER (WHERE r.scan_used), count(r.scan_used),
           count(*) FILTER (WHERE r.scan_used IS NULL)
    FROM week w JOIN known k ON k.since <= w.week_start
    LEFT JOIN public.reported_week r ON (r.installation_id, r.week_start) = (k.id, w.week_start)
    GROUP BY 1, 2 ORDER BY 1 DESC, 2
$$;

CREATE FUNCTION public.register(organisation_name text, installation_ids uuid[]) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    INSERT INTO public.registry_audit (action)
        VALUES ('registered ' || organisation_name || ' with ' || installation_ids::text);
    INSERT INTO public.organisation (name) VALUES (organisation_name) ON CONFLICT DO NOTHING;
    -- An unknown number, or one that another organisation holds, stops everything.
    INSERT INTO public.claim (installation_id, organisation)
        SELECT DISTINCT one, organisation_name FROM unnest(installation_ids) one
        WHERE NOT EXISTS (SELECT FROM public.claim c
                          WHERE (c.installation_id, c.organisation) = (one, organisation_name));
$$;

CREATE FUNCTION public.forget(sender uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE holder text;
BEGIN
    SELECT organisation INTO holder FROM public.claim WHERE installation_id = sender;
    DELETE FROM public.installation WHERE id = sender;
    IF NOT FOUND THEN RETURN false; END IF;
    DELETE FROM public.organisation o WHERE o.name = holder
        AND NOT EXISTS (SELECT FROM public.claim c WHERE c.organisation = o.name);
    -- Without its number or name. Nothing about it stays, except in who registered it.
    UPDATE public.registry_audit SET action = 'registered one that was deleted later'
        WHERE action LIKE 'registered %' AND action LIKE '%' || sender::text || '%';
    INSERT INTO public.registry_audit (action) VALUES ('deleted an installation');
    RETURN true;
END
$$;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'collector_receiver') THEN
        CREATE ROLE collector_receiver NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'collector_staff') THEN
        CREATE ROLE collector_staff NOLOGIN;
    END IF;
END $$;
GRANT EXECUTE ON FUNCTION public.collect(uuid, text, text, text, date, boolean)
    TO collector_receiver;
GRANT EXECUTE ON FUNCTION public.expire(), public.installations(), public.weeks(),
    public.register(text, uuid[]), public.forget(uuid) TO collector_staff;
