-- One approved cover for each delegated assignment. Provisioned by the owner.
CREATE TABLE public.cover_grant (
    operator_id uuid,
    assignment_id uuid,
    delegate_id uuid NOT NULL,
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (isfinite(ends_at) AND starts_at < ends_at),
    PRIMARY KEY (operator_id, assignment_id),
    FOREIGN KEY (operator_id, assignment_id) REFERENCES public.assignment,
    FOREIGN KEY (operator_id, delegate_id) REFERENCES public.principal
);

-- Cover that was approved before this revision keeps its exact window.
INSERT INTO public.cover_grant (operator_id, assignment_id, delegate_id, starts_at, ends_at)
SELECT operator_id, id, principal_id, starts_at, expires_at
FROM public.assignment WHERE delegated_from IS NOT NULL;

CREATE FUNCTION public.check_cover_grant() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL
           OR to_jsonb(NEW) - 'revoked_at' <> to_jsonb(OLD) - 'revoked_at' THEN
            RAISE EXCEPTION 'Cover can only be revoked, once' USING ERRCODE = '55000';
        END IF;
    ELSIF NOT EXISTS (
        SELECT FROM public.assignment a
        WHERE (a.operator_id, a.id, a.principal_id)
              = (NEW.operator_id, NEW.assignment_id, NEW.delegate_id)
          AND a.delegated_from IS NOT NULL
          AND a.starts_at <= NEW.starts_at AND NEW.ends_at <= a.expires_at
    ) THEN
        RAISE EXCEPTION 'Cover does not match its assignment' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER cover_rules BEFORE INSERT OR UPDATE ON public.cover_grant
    FOR EACH ROW EXECUTE FUNCTION public.check_cover_grant();

CREATE OR REPLACE FUNCTION public.scope_active() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT EXISTS (
        SELECT 1 FROM public.assignment a
        LEFT JOIN public.assignment original
          ON (original.operator_id, original.id) = (a.operator_id, a.delegated_from)
        LEFT JOIN public.cover_grant cover
          ON (cover.operator_id, cover.assignment_id) = (a.operator_id, a.id)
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
              AND cover.delegate_id = a.principal_id
              AND cover.revoked_at IS NULL
              AND cover.starts_at <= statement_timestamp()
              AND statement_timestamp() < cover.ends_at
          ))
    )
$$;

-- What the relationship service must confirm for each assignment. A binding
-- counts only while it is synced with the model the service is pinned to.
CREATE TABLE public.policy_binding (
    operator_id uuid,
    assignment_id uuid,
    tuple_user text NOT NULL,
    relation text NOT NULL,
    tuple_ref text NOT NULL,
    sync_state text NOT NULL DEFAULT 'pending'
        CHECK (sync_state IN ('pending', 'synced', 'stale')),
    model_version text CHECK (model_version <> ''),
    synced_at timestamptz,
    version bigint NOT NULL DEFAULT 1,
    CHECK (sync_state <> 'synced' OR (model_version IS NOT NULL AND synced_at IS NOT NULL)),
    PRIMARY KEY (operator_id, assignment_id),
    FOREIGN KEY (operator_id, assignment_id) REFERENCES public.assignment
);

CREATE FUNCTION public.bind_policy() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    INSERT INTO public.policy_binding AS b
        (operator_id, assignment_id, tuple_user, relation, tuple_ref)
    VALUES (NEW.operator_id, NEW.id,
            format('user:%s/%s', NEW.operator_id, NEW.principal_id), NEW.relation,
            format('scope:%s/%s/%s', NEW.operator_id, NEW.site_id,
                   coalesce(NEW.entity_id::text, 'site')))
    ON CONFLICT (operator_id, assignment_id) DO UPDATE
        SET tuple_user = EXCLUDED.tuple_user, relation = EXCLUDED.relation,
            tuple_ref = EXCLUDED.tuple_ref, sync_state = 'stale',
            version = b.version + 1
        WHERE (b.tuple_user, b.relation, b.tuple_ref)
              <> (EXCLUDED.tuple_user, EXCLUDED.relation, EXCLUDED.tuple_ref);
    RETURN NULL;
END
$$;
CREATE TRIGGER assignment_policy AFTER INSERT OR UPDATE ON public.assignment
    FOR EACH ROW EXECUTE FUNCTION public.bind_policy();
-- Existing assignments get theirs, all pending.
INSERT INTO public.policy_binding (operator_id, assignment_id, tuple_user, relation, tuple_ref)
SELECT operator_id, id, format('user:%s/%s', operator_id, principal_id), relation,
       format('scope:%s/%s/%s', operator_id, site_id, coalesce(entity_id::text, 'site'))
FROM public.assignment;

CREATE FUNCTION public.policy_synced(model text, role text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT public.scope_active() AND EXISTS (
        SELECT FROM public.policy_binding b
        WHERE b.operator_id::text = current_setting('care.operator_id', true)
          AND b.assignment_id::text = current_setting('care.assignment_id', true)
          AND b.sync_state = 'synced' AND b.model_version = model AND b.relation = role
    )
$$;
REVOKE ALL ON FUNCTION public.policy_synced(text, text) FROM PUBLIC;

-- Fresh second-factor evidence for one action on one object, usable once.
CREATE TABLE public.step_up_proof (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    assignment_id uuid NOT NULL,
    action text NOT NULL CHECK (action ~ '^[a-z][a-z_.]{0,63}$'),
    object_ref text NOT NULL CHECK (object_ref ~ '^[A-Za-z0-9][A-Za-z0-9/_-]{0,199}$'),
    acr text NOT NULL CHECK (acr <> ''),
    authenticated_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz,
    consumed_event uuid,
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    CHECK (created_at < expires_at AND expires_at <= created_at + interval '5 minutes'),
    CHECK ((consumed_at IS NULL) = (consumed_event IS NULL)),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, assignment_id) REFERENCES public.assignment,
    FOREIGN KEY (operator_id, consumed_event) REFERENCES public.observation,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);

CREATE FUNCTION public.check_step_up() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        NEW.created_at := clock_timestamp();
        NEW.expires_at := NEW.created_at + interval '5 minutes';
        IF NEW.consumed_event IS NOT NULL
           OR NEW.authenticated_at < NEW.created_at - interval '5 minutes'
           OR NEW.authenticated_at > NEW.created_at + interval '1 minute' THEN
            RAISE EXCEPTION 'The login is not fresh' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.consumed_event IS NOT NULL OR NEW.consumed_event IS NULL
       OR clock_timestamp() >= OLD.expires_at
       -- The generated key is not computed yet at this point.
       OR to_jsonb(NEW) - '{consumed_event,entity_key}'::text[]
          <> to_jsonb(OLD) - '{consumed_event,entity_key}'::text[] THEN
        RAISE EXCEPTION 'A proof can be used once, before it expires' USING ERRCODE = '55000';
    END IF;
    IF NOT EXISTS (
        SELECT FROM public.observation o
        WHERE (o.operator_id, o.event_id, o.site_id, o.actor_id)
              = (NEW.operator_id, NEW.consumed_event, NEW.site_id, NEW.actor_id)
          AND o.entity_id IS NOT DISTINCT FROM NEW.entity_id
    ) THEN
        RAISE EXCEPTION 'The proof belongs to another command' USING ERRCODE = '23503';
    END IF;
    NEW.consumed_at := clock_timestamp();
    RETURN NEW;
END
$$;
CREATE TRIGGER step_up_rules BEFORE INSERT OR UPDATE ON public.step_up_proof
    FOR EACH ROW EXECUTE FUNCTION public.check_step_up();
CREATE TRIGGER step_up_kept BEFORE DELETE OR TRUNCATE ON public.step_up_proof
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
