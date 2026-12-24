-- For the login of the weekly job alone: one account for each place, whose present
-- access as a manager the job uses. A place without a manager has nobody to read it.
CREATE FUNCTION public.weekly_managers(account_issuer text) RETURNS TABLE (
    account text, operator_id uuid, site_id uuid, entity_id uuid
)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT DISTINCT ON (a.operator_id, a.site_id, coalesce(a.entity_id::text, 'site'))
           p.subject, a.operator_id, a.site_id, a.entity_id
    FROM public.assignment a
    JOIN public.principal p ON (p.operator_id, p.id) = (a.operator_id, a.principal_id)
    WHERE p.issuer = account_issuer AND a.relation = 'manager'
      AND a.delegated_from IS NULL AND a.revoked_at IS NULL
      AND a.starts_at <= statement_timestamp() AND statement_timestamp() < a.expires_at
    ORDER BY a.operator_id, a.site_id, coalesce(a.entity_id::text, 'site'),
             a.starts_at, a.id
$$;
REVOKE ALL ON FUNCTION public.weekly_managers(text) FROM PUBLIC;
