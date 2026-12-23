-- Whether the caller had the present role here at a moment, for work recorded offline.
CREATE FUNCTION public.covered_at(moment timestamptz) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT public.scope_active() AND EXISTS (
        SELECT FROM public.assignment a
        JOIN public.assignment present
          ON (present.operator_id, present.relation) = (a.operator_id, a.relation)
         AND present.id::text = current_setting('care.assignment_id', true)
        LEFT JOIN public.assignment original
          ON (original.operator_id, original.id) = (a.operator_id, a.delegated_from)
        WHERE a.operator_id::text = current_setting('care.operator_id', true)
          AND a.site_id::text = current_setting('care.site_id', true)
          AND coalesce(a.entity_id::text, 'site') = current_setting('care.entity_id', true)
          AND a.principal_id::text = current_setting('care.principal_id', true)
          AND a.starts_at <= moment AND moment < a.expires_at
          AND (a.revoked_at IS NULL OR moment < a.revoked_at)
          AND (a.delegated_from IS NULL OR (
              original.starts_at <= moment AND moment < original.expires_at
              AND (original.revoked_at IS NULL OR moment < original.revoked_at)
          ))
    )
$$;
REVOKE ALL ON FUNCTION public.covered_at(timestamptz) FROM PUBLIC;

CREATE TABLE public.sync_device (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    device_id uuid NOT NULL,
    -- Where the key is kept. Never the key.
    key_ref text NOT NULL CHECK (
        key_ref ~ '^[A-Za-z0-9/_.:-]{1,128}$' AND key_ref !~ '[A-Za-z0-9]{32}'),
    enrolled_event_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    revoked_at timestamptz,
    revoked_event_id uuid,
    PRIMARY KEY (operator_id, device_id),
    CHECK ((revoked_at IS NULL) = (revoked_event_id IS NULL)),
    FOREIGN KEY (operator_id, enrolled_event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, revoked_event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);

-- What a device sent, saved before anything is done with it.
CREATE TABLE public.sync_result (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    device_id uuid NOT NULL,
    sequence bigint NOT NULL CHECK (sequence > 0),
    -- Also the key of the command that it becomes.
    event_id uuid NOT NULL,
    recorded_by uuid NOT NULL,
    occurred_at timestamptz NOT NULL,
    body jsonb NOT NULL CHECK (jsonb_typeof(body) = 'object'),
    body_hash text NOT NULL CHECK (body_hash ~ '^[0-9a-f]{64}$'),
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    status text NOT NULL
        CHECK (status IN ('received', 'accepted', 'contested', 'quarantined')),
    reason text CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    settled_at timestamptz,
    PRIMARY KEY (operator_id, device_id, sequence),
    UNIQUE (operator_id, event_id),
    CHECK ((status = 'received') = (settled_at IS NULL)),
    CHECK ((status IN ('contested', 'quarantined')) = (reason IS NOT NULL)),
    FOREIGN KEY (operator_id, device_id) REFERENCES public.sync_device,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);
CREATE INDEX sync_result_open ON public.sync_result
    (operator_id, site_id, received_at) WHERE status IN ('received', 'quarantined');

-- One worker at a time. A higher fence makes every older lease worthless.
CREATE TABLE public.job_lease (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    job_key text NOT NULL CHECK (job_key ~ '^[a-z0-9][a-z0-9:_.-]{0,127}$'),
    fence bigint NOT NULL CHECK (fence > 0),
    attempt integer NOT NULL CHECK (attempt > 0),
    lease_until timestamptz NOT NULL CHECK (isfinite(lease_until)),
    finished_at timestamptz,
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, job_key),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);

CREATE FUNCTION public.check_sync_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    old_row jsonb := to_jsonb(OLD);
    new_row jsonb := to_jsonb(NEW);
    may_change text[];
    allowed boolean;
BEGIN
    IF TG_TABLE_NAME = 'sync_device' THEN
        may_change := '{revoked_at,revoked_event_id}';
        allowed := old_row ->> 'revoked_at' IS NULL AND new_row ->> 'revoked_at' IS NOT NULL;
    ELSIF TG_TABLE_NAME = 'sync_result' THEN
        may_change := '{status,reason,settled_at}';
        allowed := old_row ->> 'status' = 'received' AND new_row ->> 'status' <> 'received';
    ELSE
        may_change := '{fence,attempt,lease_until,finished_at,entity_key}';
        allowed := old_row ->> 'finished_at' IS NULL
            AND (new_row ->> 'fence')::bigint >= (old_row ->> 'fence')::bigint;
    END IF;
    IF allowed AND new_row - may_change = old_row - may_change THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'This change of a device or job record is not allowed'
        USING ERRCODE = '23514';
END
$$;
