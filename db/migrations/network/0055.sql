-- The figures of each centre for the pages of the head office, made by a job. They can
-- always be made again from the records, and hold no reference to a patient.
CREATE TABLE public.network_figure (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    page text NOT NULL CHECK (page IN ('network', 'care', 'money', 'supply')),
    -- What the program that made it understands. Another version makes it again.
    format integer NOT NULL CHECK (format > 0),
    day date NOT NULL,
    computed_at timestamptz NOT NULL CHECK (isfinite(computed_at)),
    body jsonb NOT NULL CHECK (jsonb_typeof(body) = 'object'),
    PRIMARY KEY (operator_id, site_id, entity_key, page),
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site (operator_id, id),
    FOREIGN KEY (operator_id, site_id, entity_id)
        REFERENCES public.site_entity (operator_id, site_id, entity_id)
);
ALTER TABLE public.network_figure ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.network_figure FORCE ROW LEVEL SECURITY;
CREATE POLICY head_office ON public.network_figure
    USING ((SELECT public.scope_active())
        AND current_setting('care.relation', true) = 'headoffice'
        AND operator_id::text = current_setting('care.operator_id', true)
        AND site_id::text = current_setting('care.site_id', true)
        AND entity_key = current_setting('care.entity_id', true))
    WITH CHECK ((SELECT public.scope_active())
        AND current_setting('care.relation', true) = 'headoffice'
        AND operator_id::text = current_setting('care.operator_id', true)
        AND site_id::text = current_setting('care.site_id', true)
        AND entity_key = current_setting('care.entity_id', true));
-- `network_due` runs as the owner, and has to see which figures are ready.
CREATE POLICY owner_select ON public.network_figure FOR SELECT USING (
    current_user = pg_get_userbyid(
        (SELECT relowner FROM pg_class WHERE oid = 'public.network_figure'::regclass)));

-- It also has to see whether a command came since. 0006 let nobody read these rows.
CREATE POLICY owner_select ON public.event_audit FOR SELECT USING (
    current_user = pg_get_userbyid(
        (SELECT relowner FROM pg_class WHERE oid = 'public.event_audit'::regclass)));

-- One page of every centre where the caller works for the head office at this moment.
-- It goes from centre to centre with the rights of the caller, so the same rule as for
-- every other table decides. A centre without figures gives a row without a body.
-- Without `bodies` it only says which centres these are.
CREATE FUNCTION public.network_figures(
    wanted text, account_issuer text, account text, bodies boolean
)
RETURNS TABLE (assignment_id uuid, site_id uuid, entity_id uuid, format integer, day date, computed_at timestamptz, current boolean, body jsonb)
LANGUAGE plpgsql VOLATILE SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    held record;
    operator text := current_setting('care.operator_id', true);
    me text := current_setting('care.principal_id', true);
    old text[] := ARRAY[current_setting('care.site_id', true),
        current_setting('care.entity_id', true),
        current_setting('care.assignment_id', true),
        current_setting('care.relation', true)];
BEGIN
    FOR held IN
        SELECT a.* FROM public.account_assignments(account_issuer, account) a
        WHERE a.relation = 'headoffice' AND a.operator_id::text = operator
          AND a.principal_id::text = me
    LOOP
        PERFORM set_config('care.site_id', held.site_id::text, true),
            set_config('care.entity_id', coalesce(held.entity_id::text, 'site'), true),
            set_config('care.assignment_id', held.assignment_id::text, true),
            set_config('care.relation', held.relation, true);
        IF public.scope_active() THEN
            RETURN QUERY SELECT held.assignment_id, held.site_id, held.entity_id,
                    f.format, f.day, f.computed_at,
                    -- By the clock of the centre itself.
                    f.day = (SELECT timezone(s.timezone, statement_timestamp())::date
                             FROM public.site s
                             WHERE (s.operator_id, s.id)
                                 = (held.operator_id, held.site_id)),
                    CASE WHEN bodies THEN f.body END
                FROM (SELECT) one LEFT JOIN public.network_figure f
                  ON f.operator_id = held.operator_id AND f.site_id = held.site_id
                 AND f.entity_key = coalesce(held.entity_id::text, 'site')
                 AND f.page = wanted;
        END IF;
    END LOOP;
    PERFORM set_config('care.site_id', old[1], true),
        set_config('care.entity_id', old[2], true),
        set_config('care.assignment_id', old[3], true),
        set_config('care.relation', old[4], true);
END;
$$;

-- For the job only: places whose figures are missing, older than an hour, of another
-- day or version, or older than the last accepted command. The oldest come first. Any of
-- the accounts may be refused, so the job gets all of them.
CREATE FUNCTION public.network_due(account_issuer text, current_format integer)
RETURNS TABLE (accounts text[], operator_id uuid, site_id uuid, entity_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT w.accounts, w.operator_id, w.site_id, w.entity_id
    FROM (
        SELECT array_agg(p.subject ORDER BY a.starts_at, a.id) AS accounts,
               a.operator_id, a.site_id, a.entity_id
        FROM public.assignment a
        JOIN public.principal p ON (p.operator_id, p.id) = (a.operator_id, a.principal_id)
        WHERE p.issuer = account_issuer AND a.relation = 'headoffice'
          AND a.delegated_from IS NULL AND a.revoked_at IS NULL
          AND a.starts_at <= statement_timestamp()
          AND statement_timestamp() < a.expires_at
        GROUP BY a.operator_id, a.site_id, a.entity_id
    ) w
    JOIN public.site s ON (s.operator_id, s.id) = (w.operator_id, w.site_id)
    CROSS JOIN LATERAL (
        SELECT count(*) AS pages, min(f.computed_at) AS made, min(f.day) AS day
        FROM public.network_figure f
        WHERE f.operator_id = w.operator_id AND f.site_id = w.site_id
          AND f.entity_key = coalesce(w.entity_id::text, 'site')
          AND f.format = current_format
    ) f
    WHERE f.pages < 4 OR f.made < statement_timestamp() - interval '1 hour'
       OR f.day <> timezone(s.timezone, statement_timestamp())::date
       OR EXISTS (
            SELECT FROM public.event_audit e
            WHERE e.operator_id = w.operator_id AND e.site_id = w.site_id
              AND e.entity_id IS NOT DISTINCT FROM w.entity_id
              AND e.action = 'submit' AND e.decision = 'accepted'
              -- A command that was still under way was not counted yet.
              AND e.recorded_at > f.made - interval '30 seconds')
    ORDER BY f.made NULLS FIRST, w.site_id
$$;
REVOKE ALL ON FUNCTION public.network_figures(text, text, text, boolean),
    public.network_due(text, integer) FROM PUBLIC;
