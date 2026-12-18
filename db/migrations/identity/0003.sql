CREATE TABLE public.operator (
    operator_id uuid PRIMARY KEY,
    version bigint NOT NULL DEFAULT 1
);

CREATE TABLE public.region (
    operator_id uuid REFERENCES public.operator,
    id uuid,
    local_key text NOT NULL,
    version bigint NOT NULL DEFAULT 1,
    PRIMARY KEY (operator_id, id),
    UNIQUE (operator_id, local_key)
);

CREATE TABLE public.site (
    operator_id uuid,
    id uuid,
    region_id uuid NOT NULL,
    local_key text NOT NULL,
    timezone text NOT NULL,
    version bigint NOT NULL DEFAULT 1,
    PRIMARY KEY (operator_id, id),
    UNIQUE (operator_id, local_key),
    FOREIGN KEY (operator_id, region_id) REFERENCES public.region
);

CREATE TABLE public.billing_entity (
    operator_id uuid REFERENCES public.operator,
    id uuid,
    local_key text NOT NULL,
    version bigint NOT NULL DEFAULT 1,
    PRIMARY KEY (operator_id, id),
    UNIQUE (operator_id, local_key)
);

CREATE TABLE public.site_entity (
    operator_id uuid,
    site_id uuid,
    entity_id uuid,
    PRIMARY KEY (operator_id, site_id, entity_id),
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, entity_id) REFERENCES public.billing_entity
);

CREATE TABLE public.principal (
    operator_id uuid REFERENCES public.operator,
    id uuid,
    issuer text NOT NULL CHECK (issuer <> ''),
    subject text NOT NULL CHECK (subject <> ''),
    version bigint NOT NULL DEFAULT 1,
    PRIMARY KEY (operator_id, id),
    UNIQUE (operator_id, issuer, subject)
);

-- Only approved assignments belong here. No runtime DML on grants.
CREATE TABLE public.assignment (
    operator_id uuid,
    id uuid,
    principal_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    relation text NOT NULL CHECK (relation <> ''),
    model_version text NOT NULL CHECK (model_version <> ''),
    starts_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    delegated_from uuid,
    version bigint NOT NULL DEFAULT 1,
    CHECK (isfinite(expires_at) AND starts_at < expires_at),
    PRIMARY KEY (operator_id, id),
    FOREIGN KEY (operator_id, principal_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, delegated_from) REFERENCES public.assignment
);

-- Keep grant lookup private. Only the table owner may read the grant graph
-- through the fixed, no-argument predicate. Runtime has no assignment privileges.
ALTER TABLE public.assignment ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.assignment FORCE ROW LEVEL SECURITY;
CREATE POLICY grant_lookup ON public.assignment FOR SELECT USING (
    current_user = pg_get_userbyid(
        (SELECT relowner FROM pg_class WHERE oid = 'public.assignment'::regclass)
    )
);

CREATE FUNCTION public.scope_active() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT EXISTS (
        SELECT 1 FROM public.assignment a
        LEFT JOIN public.assignment original
          ON (original.operator_id, original.id) = (a.operator_id, a.delegated_from)
        WHERE a.operator_id::text = current_setting('care.operator_id', true)
          AND a.id::text = current_setting('care.assignment_id', true)
          AND a.principal_id::text = current_setting('care.principal_id', true)
          AND a.site_id::text = current_setting('care.site_id', true)
          AND coalesce(a.entity_id::text, 'site') = current_setting('care.entity_id', true)
          AND a.revoked_at IS NULL
          AND a.starts_at <= statement_timestamp() AND statement_timestamp() < a.expires_at
          AND (a.delegated_from IS NULL OR (
              original.delegated_from IS NULL
              AND original.principal_id <> a.principal_id
              AND original.site_id = a.site_id
              AND original.entity_id IS NOT DISTINCT FROM a.entity_id
              AND original.relation = a.relation
              AND original.model_version = a.model_version
              AND original.revoked_at IS NULL
              AND original.starts_at <= statement_timestamp()
              AND statement_timestamp() < original.expires_at
          ))
    )
$$;
REVOKE ALL ON FUNCTION public.scope_active() FROM PUBLIC;

-- Shared capture keys and provenance. Posting, replay and outbox semantics
-- are intentionally independent of these storage relations.
CREATE TABLE public.observation (
    operator_id uuid,
    event_id uuid,
    site_id uuid NOT NULL,
    entity_id uuid,
    actor_id uuid NOT NULL,
    event_type text NOT NULL,
    schema_version integer NOT NULL CHECK (schema_version = 1),
    correlation_id uuid NOT NULL,
    occurred_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    business_date date NOT NULL,
    site_timezone text NOT NULL,
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    origin text GENERATED ALWAYS AS ('synthetic'::text) STORED,
    PRIMARY KEY (operator_id, event_id),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);

CREATE TABLE public.import_batch (
    operator_id uuid,
    id uuid,
    site_id uuid NOT NULL,
    entity_id uuid,
    actor_id uuid NOT NULL,
    source text NOT NULL,
    source_date date NOT NULL,
    schema_version integer NOT NULL CHECK (schema_version > 0),
    checksum bytea NOT NULL CHECK (octet_length(checksum) = 32),
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    origin text GENERATED ALWAYS AS ('synthetic'::text) STORED,
    PRIMARY KEY (operator_id, id),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);

CREATE TABLE public.import_row (
    operator_id uuid,
    batch_id uuid,
    line integer CHECK (line > 0),
    payload jsonb NOT NULL,
    PRIMARY KEY (operator_id, batch_id, line),
    FOREIGN KEY (operator_id, batch_id) REFERENCES public.import_batch
);
