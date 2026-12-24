-- What people call a station, a loop, a meter or a machine. The site's owner enters
-- these names with the assets themselves.
CREATE TABLE public.asset_name (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    asset_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('station', 'loop', 'meter', 'machine')),
    name text NOT NULL CHECK (name ~ '^\S(.{0,58}\S)?$' AND name !~ '[[:cntrl:]]'),
    PRIMARY KEY (operator_id, site_id, entity_key, asset_id),
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);
-- For somebody whose access was not asked for on the screen, such as the first
-- administrators.
ALTER TABLE public.principal ADD COLUMN display_name text
    CHECK (display_name ~ '^\S(.{0,118}\S)?$' AND display_name !~ '[[:cntrl:]]');

-- Who works here now, by name. Somebody without a name is left out.
CREATE FUNCTION public.colleagues() RETURNS TABLE (
    principal_id uuid, person_name text, relation text
)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT found.principal_id, found.person_name, found.relation FROM (
        SELECT a.principal_id, a.relation, coalesce((
                   SELECT r.person_name FROM public.access_request r
                   JOIN public.access_decision d
                     ON d.operator_id = r.operator_id AND d.request_id = r.id
                   WHERE r.operator_id = p.operator_id AND r.issuer = p.issuer
                     AND r.subject = p.subject AND r.site_id = a.site_id
                     AND r.entity_id IS NOT DISTINCT FROM a.entity_id
                     AND d.verdict = 'approve'
                   ORDER BY r.created_at DESC LIMIT 1), p.display_name) AS person_name
        FROM public.assignment a
        JOIN public.principal p
          ON p.operator_id = a.operator_id AND p.id = a.principal_id
        WHERE (SELECT public.scope_active())
          AND a.operator_id::text = current_setting('care.operator_id', true)
          AND a.site_id::text = current_setting('care.site_id', true)
          AND coalesce(a.entity_id::text, 'site')
              = current_setting('care.entity_id', true)
          AND a.revoked_at IS NULL AND a.starts_at <= statement_timestamp()
          AND a.expires_at > statement_timestamp()) found
    WHERE found.person_name IS NOT NULL
    ORDER BY found.person_name, found.principal_id
$$;
REVOKE ALL ON FUNCTION public.colleagues() FROM PUBLIC;
