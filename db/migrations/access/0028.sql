-- Who may work here. An administrator asks, another one approves, and one is enough
-- to end access. The application changes no assignment except through these functions.
CREATE TABLE public.access_request (
    operator_id uuid,
    site_id uuid NOT NULL,
    entity_id uuid,
    -- Also the identifier of the assignment, once it is approved.
    id uuid,
    issuer text NOT NULL CHECK (issuer <> ''),
    subject text NOT NULL CHECK (subject ~ '^[!-~]{1,255}$'),
    person_name text NOT NULL CHECK (person_name = btrim(person_name)
        AND length(person_name) BETWEEN 1 AND 80),
    relation text NOT NULL CHECK (relation IN ('capture', 'technician', 'stores', 'billing',
        'release', 'auditor', 'warehouse', 'checker', 'approver', 'manager', 'medical',
        'admin')),
    starts_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    reason text NOT NULL CHECK (reason <> ''),
    actor_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (starts_at < expires_at AND expires_at <= starts_at + interval '366 days'),
    CHECK (starts_at <= created_at + interval '92 days' AND created_at < expires_at),
    PRIMARY KEY (operator_id, id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);

CREATE TABLE public.access_decision (
    operator_id uuid,
    id uuid,
    request_id uuid NOT NULL,
    verdict text NOT NULL CHECK (verdict IN ('approve', 'reject')),
    reason text NOT NULL CHECK (reason <> ''),
    proof_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (operator_id, id),
    UNIQUE (operator_id, request_id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, request_id) REFERENCES public.access_request,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal
);

CREATE TABLE public.access_end (
    operator_id uuid,
    id uuid,
    assignment_id uuid NOT NULL,
    reason text NOT NULL CHECK (reason <> ''),
    actor_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (operator_id, id),
    UNIQUE (operator_id, assignment_id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, assignment_id) REFERENCES public.assignment,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal
);

CREATE TRIGGER access_request_kept BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.access_request
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER access_decision_kept BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.access_decision
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER access_end_kept BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.access_end
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();

-- Every present assignment of one account, for a server that keeps no list of its own.
-- Two at one place would leave the choice open, so that place then gives none.
CREATE FUNCTION public.account_assignments(account_issuer text, account text)
RETURNS TABLE (operator_id uuid, site_id uuid, entity_id uuid, principal_id uuid,
               assignment_id uuid, relation text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT f.operator_id, f.site_id, f.entity_id, f.principal_id, f.id, f.relation
    FROM (
        SELECT a.*, count(*) OVER (PARTITION BY a.operator_id, a.site_id, a.entity_id) AS held
        FROM public.principal p
        JOIN public.assignment a ON (a.operator_id, a.principal_id) = (p.operator_id, p.id)
        WHERE p.issuer = account_issuer AND p.subject = account AND a.revoked_at IS NULL
          AND a.starts_at <= statement_timestamp() AND statement_timestamp() < a.expires_at
    ) f
    WHERE f.held = 1
    ORDER BY f.operator_id, f.site_id, f.entity_id NULLS FIRST
$$;
REVOKE ALL ON FUNCTION public.account_assignments(text, text) FROM PUBLIC;

-- One change at a time for one place. Everything checked after this is the present.
CREATE FUNCTION public.lock_people() RETURNS void
LANGUAGE sql SET search_path = pg_catalog, pg_temp AS $$
    SELECT pg_advisory_xact_lock(hashtextextended('people/' || concat_ws('/',
        current_setting('care.operator_id', true), current_setting('care.site_id', true),
        current_setting('care.entity_id', true)), 0))
$$;
REVOKE ALL ON FUNCTION public.lock_people() FROM PUBLIC;

-- Refuses everybody but an administrator of this place, in person and not as a cover.
CREATE FUNCTION public.require_admin() RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF public.scope_active() AND EXISTS (
        SELECT FROM public.assignment a
        WHERE a.operator_id::text = current_setting('care.operator_id', true)
          AND a.id::text = current_setting('care.assignment_id', true)
          AND a.relation = 'admin' AND a.delegated_from IS NULL
    ) THEN
        RETURN;
    END IF;
    RAISE EXCEPTION 'Not allowed to administer access' USING ERRCODE = '42501';
END
$$;
REVOKE ALL ON FUNCTION public.require_admin() FROM PUBLIC;

CREATE FUNCTION public.request_access(
    command uuid, account_issuer text, account text, person text, role text,
    since timestamptz, until timestamptz, why text
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM public.lock_people();
    PERFORM public.require_admin();
    INSERT INTO public.access_request (operator_id, site_id, entity_id, id, issuer, subject,
        person_name, relation, starts_at, expires_at, reason, actor_id)
    VALUES (current_setting('care.operator_id', true)::uuid,
        current_setting('care.site_id', true)::uuid,
        nullif(current_setting('care.entity_id', true), 'site')::uuid,
        command, account_issuer, account, person, role, since, until, why,
        current_setting('care.principal_id', true)::uuid);
END
$$;
REVOKE ALL ON FUNCTION public.request_access(uuid, text, text, text, text, timestamptz,
    timestamptz, text) FROM PUBLIC;

CREATE FUNCTION public.decide_access(
    command uuid, target uuid, verdict text, proof uuid, why text
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    op uuid := nullif(current_setting('care.operator_id', true), '')::uuid;
    place uuid := nullif(current_setting('care.site_id', true), '')::uuid;
    entity uuid := nullif(current_setting('care.entity_id', true), 'site')::uuid;
    me uuid := nullif(current_setting('care.principal_id', true), '')::uuid;
    asked public.access_request;
    holder uuid;
    since timestamptz;
BEGIN
    PERFORM public.lock_people();
    PERFORM public.require_admin();
    SELECT r.* INTO asked FROM public.access_request r
    WHERE (r.operator_id, r.site_id, r.id) = (op, place, target)
      AND r.entity_id IS NOT DISTINCT FROM entity;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Unknown request' USING ERRCODE = 'DC080';
    END IF;
    IF NOT EXISTS (
        SELECT FROM public.step_up_proof p
        WHERE p.operator_id = op AND p.site_id = place AND p.id = proof
          AND p.entity_id IS NOT DISTINCT FROM entity
          AND p.actor_id = me AND p.consumed_event = command
          AND p.assignment_id::text = current_setting('care.assignment_id', true)
          AND p.action = 'access.decide' AND p.object_ref = 'access/' || target
    ) THEN
        RAISE EXCEPTION 'A fresh second factor is required' USING ERRCODE = 'DC016';
    END IF;
    IF EXISTS (SELECT FROM public.access_decision d
               WHERE (d.operator_id, d.request_id) = (op, target)) THEN
        RAISE EXCEPTION 'Already decided' USING ERRCODE = 'DC081';
    END IF;
    SELECT p.id INTO holder FROM public.principal p
    WHERE (p.operator_id, p.issuer, p.subject) = (op, asked.issuer, asked.subject);
    -- Two people for every grant: neither who asked nor who gets it can approve.
    IF public.same_hand(asked.actor_id, asked.created_at)
        OR public.same_hand(asked.actor_id, clock_timestamp())
        OR holder IS NOT NULL AND public.same_hand(holder, clock_timestamp()) THEN
        RAISE EXCEPTION 'Somebody else has to decide' USING ERRCODE = 'DC082';
    END IF;
    INSERT INTO public.access_decision (operator_id, id, request_id, verdict, reason,
        proof_id, actor_id)
    VALUES (op, command, target, verdict, why, proof, me);
    IF verdict <> 'approve' THEN
        RETURN;
    END IF;
    -- Nobody gets access for a time before it was approved.
    since := greatest(asked.starts_at, clock_timestamp());
    IF asked.expires_at <= since THEN
        RAISE EXCEPTION 'The requested time is over' USING ERRCODE = 'DC083';
    END IF;
    IF holder IS NULL THEN
        holder := gen_random_uuid();
        INSERT INTO public.principal (operator_id, id, issuer, subject)
        VALUES (op, holder, asked.issuer, asked.subject)
        ON CONFLICT (operator_id, issuer, subject) DO NOTHING;
        -- Another place of this operator may have added the same person just now.
        SELECT p.id INTO STRICT holder FROM public.principal p
        WHERE (p.operator_id, p.issuer, p.subject) = (op, asked.issuer, asked.subject);
    END IF;
    IF EXISTS (
        SELECT FROM public.assignment a
        WHERE a.operator_id = op AND a.principal_id = holder AND a.site_id = place
          AND a.entity_id IS NOT DISTINCT FROM entity AND a.revoked_at IS NULL
          AND a.starts_at < asked.expires_at AND since < a.expires_at
    ) THEN
        RAISE EXCEPTION 'This person has a role here in that time' USING ERRCODE = 'DC084';
    END IF;
    INSERT INTO public.assignment (operator_id, id, principal_id, site_id, entity_id,
        relation, model_version, starts_at, expires_at)
    VALUES (op, target, holder, place, entity, asked.relation, 'v1', since,
        asked.expires_at);
END
$$;
REVOKE ALL ON FUNCTION public.decide_access(uuid, uuid, text, uuid, text) FROM PUBLIC;

-- Works at once, on the next statement of whoever held it.
CREATE FUNCTION public.end_access(command uuid, target uuid, why text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    op uuid := nullif(current_setting('care.operator_id', true), '')::uuid;
    held public.assignment;
BEGIN
    PERFORM public.lock_people();
    PERFORM public.require_admin();
    SELECT a.* INTO held FROM public.assignment a
    WHERE a.operator_id = op AND a.id = target
      AND a.site_id::text = current_setting('care.site_id', true)
      AND coalesce(a.entity_id::text, 'site') = current_setting('care.entity_id', true)
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Unknown access' USING ERRCODE = 'DC080';
    END IF;
    IF held.revoked_at IS NOT NULL OR held.expires_at <= clock_timestamp() THEN
        RAISE EXCEPTION 'This access has ended' USING ERRCODE = 'DC085';
    END IF;
    -- So that a place never loses its last administrator by a command.
    IF held.principal_id::text = current_setting('care.principal_id', true) THEN
        RAISE EXCEPTION 'Somebody else has to end this' USING ERRCODE = 'DC086';
    END IF;
    UPDATE public.assignment a SET revoked_at = clock_timestamp(), version = a.version + 1
    WHERE (a.operator_id, a.id) = (op, target);
    INSERT INTO public.access_end (operator_id, id, assignment_id, reason, actor_id)
    VALUES (op, command, target, why, current_setting('care.principal_id', true)::uuid);
END
$$;
REVOKE ALL ON FUNCTION public.end_access(uuid, uuid, text) FROM PUBLIC;

-- What an administrator of this place sees. The newest 500 grants and open requests.
CREATE FUNCTION public.list_access() RETURNS TABLE (
    id uuid, kind text, principal_id uuid, subject text, person_name text, relation text,
    starts_at timestamptz, expires_at timestamptz, revoked_at timestamptz,
    covers_for uuid, sync_state text, model_version text, reason text,
    requested_by uuid, requested_at timestamptz, decided_by uuid, ended_by uuid
)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    op uuid := nullif(current_setting('care.operator_id', true), '')::uuid;
    place uuid := nullif(current_setting('care.site_id', true), '')::uuid;
    ekey text := current_setting('care.entity_id', true);
BEGIN
    PERFORM public.require_admin();
    RETURN QUERY
    SELECT a.id, 'grant'::text, a.principal_id, p.subject, coalesce(r.person_name, (
               SELECT n.person_name FROM public.access_request n
               WHERE (n.operator_id, n.issuer, n.subject)
                     = (p.operator_id, p.issuer, p.subject)
                 AND (n.site_id, coalesce(n.entity_id::text, 'site')) = (place, ekey)
               ORDER BY n.created_at DESC LIMIT 1)),
           a.relation, a.starts_at, a.expires_at, a.revoked_at, original.principal_id,
           b.sync_state, b.model_version, r.reason, r.actor_id, r.created_at, d.actor_id,
           e.actor_id
    FROM public.assignment a
    JOIN public.principal p ON (p.operator_id, p.id) = (a.operator_id, a.principal_id)
    LEFT JOIN public.assignment original
      ON (original.operator_id, original.id) = (a.operator_id, a.delegated_from)
    LEFT JOIN public.policy_binding b
      ON (b.operator_id, b.assignment_id) = (a.operator_id, a.id)
    LEFT JOIN public.access_request r ON (r.operator_id, r.id) = (a.operator_id, a.id)
    LEFT JOIN public.access_decision d
      ON (d.operator_id, d.request_id) = (a.operator_id, a.id)
    LEFT JOIN public.access_end e
      ON (e.operator_id, e.assignment_id) = (a.operator_id, a.id)
    WHERE a.operator_id = op AND a.site_id = place
      AND coalesce(a.entity_id::text, 'site') = ekey
    UNION ALL
    SELECT r.id, 'request', NULL, r.subject, r.person_name, r.relation, r.starts_at,
           r.expires_at, NULL, NULL, NULL, NULL, r.reason, r.actor_id, r.created_at, NULL,
           NULL
    FROM public.access_request r
    WHERE r.operator_id = op AND r.site_id = place
      AND coalesce(r.entity_id::text, 'site') = ekey
      AND r.expires_at > statement_timestamp()
      AND NOT EXISTS (SELECT FROM public.access_decision d
                      WHERE (d.operator_id, d.request_id) = (r.operator_id, r.id))
    -- What works now or waits comes before what is over.
    ORDER BY 2 DESC, 9 DESC NULLS FIRST, 8 DESC, 1
    LIMIT 501;
END
$$;
REVOKE ALL ON FUNCTION public.list_access() FROM PUBLIC;
