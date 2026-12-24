-- One weekly digest as it was made. A correction is the next revision.
CREATE TABLE public.digest_revision (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    -- The metric run that it reports has the same identity.
    id uuid NOT NULL,
    week_start date NOT NULL CHECK (extract(isodow FROM week_start) = 1),
    revision integer NOT NULL CHECK (revision > 0),
    -- Why somebody asked for it. The Monday job gives none.
    reason text CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    -- Text, not jsonb, so that the hash and the document never change.
    content text NOT NULL,
    content_hash text NOT NULL
        CHECK (content_hash = encode(sha256(convert_to(content, 'UTF8')), 'hex')),
    freshness text NOT NULL CHECK (freshness IN ('fresh', 'stale')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, week_start, revision),
    CHECK (revision = 1 OR reason IS NOT NULL),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, site_id, entity_key, id) REFERENCES public.metric_run,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);

-- When each source last recorded something. Null means never.
CREATE TABLE public.digest_source (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    digest_id uuid NOT NULL,
    kind text NOT NULL
        CHECK (kind IN ('roster', 'sessions', 'uses', 'readings', 'billing')),
    last_recorded_at timestamptz,
    stale boolean NOT NULL CHECK (stale OR last_recorded_at IS NOT NULL),
    PRIMARY KEY (operator_id, site_id, entity_key, digest_id, kind),
    FOREIGN KEY (operator_id, site_id, entity_key, digest_id) REFERENCES public.digest_revision
);

-- The inbox. Each person gets a revision once.
CREATE TABLE public.digest_delivery (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    digest_id uuid NOT NULL,
    recipient_id uuid NOT NULL,
    channel text NOT NULL DEFAULT 'inbox' CHECK (channel = 'inbox'),
    delivered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, digest_id, recipient_id, channel),
    FOREIGN KEY (operator_id, recipient_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, digest_id) REFERENCES public.digest_revision
);

-- Everybody who manages this place now. Runs as the owner, so that nobody has to be
-- able to read assignments.
CREATE FUNCTION public.digest_recipients() RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT DISTINCT a.principal_id FROM public.assignment a
    WHERE public.scope_active()
      AND a.operator_id::text = current_setting('care.operator_id', true)
      AND a.site_id::text = current_setting('care.site_id', true)
      AND coalesce(a.entity_id::text, 'site') = current_setting('care.entity_id', true)
      AND a.relation = 'manager' AND a.revoked_at IS NULL
      AND a.starts_at <= statement_timestamp() AND statement_timestamp() < a.expires_at
$$;
REVOKE ALL ON FUNCTION public.digest_recipients() FROM PUBLIC;

CREATE FUNCTION public.check_digest() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    scope_key text := coalesce(NEW.entity_id::text, 'site');
    last integer;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(concat_ws(':', 'digest',
        NEW.operator_id, NEW.site_id, scope_key, NEW.week_start), 0));
    -- A new statement, so it sees everything that this waited for.
    SELECT coalesce(max(d.revision), 0) INTO last FROM public.digest_revision d
    WHERE (d.operator_id, d.site_id, d.entity_key, d.week_start)
          = (NEW.operator_id, NEW.site_id, scope_key, NEW.week_start);
    IF NEW.revision <> last + 1 THEN
        RAISE EXCEPTION 'Another revision exists' USING ERRCODE = 'DC070';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER digest_next BEFORE INSERT ON public.digest_revision
    FOR EACH ROW EXECUTE FUNCTION public.check_digest();
CREATE TRIGGER digest_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.digest_revision
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER digest_source_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.digest_source
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER digest_delivery_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.digest_delivery
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
