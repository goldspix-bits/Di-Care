-- New places, with two people for each, and how a place is named and shown.
CREATE TABLE public.place_request (
    operator_id uuid,
    -- Where it was asked for, and who may therefore decide.
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid,
    -- Null for the same site. Otherwise the code of the new one.
    site_code text CHECK (site_code ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$'),
    region_code text CHECK (region_code ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$'),
    timezone text,
    entity_mode text NOT NULL CHECK (entity_mode IN ('same', 'new', 'none')),
    entity_code text CHECK (entity_code ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$'),
    place_name text NOT NULL CHECK (length(btrim(place_name)) BETWEEN 1 AND 80),
    reason text NOT NULL CHECK (reason <> ''),
    actor_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((site_code IS NULL) = (region_code IS NULL)
           AND (site_code IS NULL) = (timezone IS NULL)),
    CHECK ((entity_mode = 'new') = (entity_code IS NOT NULL)),
    -- Something has to be new.
    CHECK (site_code IS NOT NULL OR entity_mode = 'new'),
    CHECK (entity_mode <> 'same' OR entity_id IS NOT NULL),
    PRIMARY KEY (operator_id, id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);

CREATE TABLE public.place_decision (
    operator_id uuid,
    site_id uuid NOT NULL,
    entity_id uuid,
    id uuid,
    request_id uuid NOT NULL,
    verdict text NOT NULL CHECK (verdict IN ('approve', 'reject')),
    reason text NOT NULL CHECK (reason <> ''),
    proof_id uuid NOT NULL,
    -- What was made.
    new_site_id uuid,
    new_entity_id uuid,
    actor_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((verdict = 'approve') = (new_site_id IS NOT NULL)),
    PRIMARY KEY (operator_id, id),
    UNIQUE (operator_id, request_id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, request_id) REFERENCES public.place_request,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, new_site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, new_site_id, new_entity_id) REFERENCES public.site_entity
);

-- Every version stays. The highest revision is the present one.
CREATE TABLE public.place_setting (
    operator_id uuid,
    site_id uuid,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    revision integer CHECK (revision > 0),
    event_id uuid NOT NULL,
    place_name text NOT NULL CHECK (length(btrim(place_name)) BETWEEN 1 AND 80),
    brand_name text NOT NULL CHECK (length(btrim(brand_name)) BETWEEN 1 AND 40),
    colour text NOT NULL CHECK (colour ~ '^#[0-9a-f]{6}$'),
    -- A PNG picture in base64.
    logo text CHECK (length(logo) <= 140000),
    restored_from integer CHECK (restored_from < revision),
    actor_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (operator_id, site_id, entity_key, revision),
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);

CREATE TRIGGER place_request_kept BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.place_request
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER place_decision_kept BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.place_decision
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER place_setting_kept BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.place_setting
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();

-- The names of every place where an account works now, to choose one after sign-in.
CREATE FUNCTION public.account_places(account_issuer text, account text)
RETURNS TABLE (operator_id uuid, site_id uuid, entity_id uuid, site_code text,
               entity_code text, place_name text, brand_name text, colour text, logo text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT f.operator_id, f.site_id, f.entity_id, s.local_key, e.local_key, v.place_name,
           v.brand_name, v.colour, v.logo
    FROM (
        SELECT DISTINCT a.operator_id, a.site_id, a.entity_id
        FROM public.principal p
        JOIN public.assignment a ON (a.operator_id, a.principal_id) = (p.operator_id, p.id)
        WHERE p.issuer = account_issuer AND p.subject = account AND a.revoked_at IS NULL
          AND a.starts_at <= statement_timestamp() AND statement_timestamp() < a.expires_at
    ) f
    JOIN public.site s ON (s.operator_id, s.id) = (f.operator_id, f.site_id)
    LEFT JOIN public.billing_entity e ON (e.operator_id, e.id) = (f.operator_id, f.entity_id)
    LEFT JOIN LATERAL (
        SELECT * FROM public.place_setting x
        WHERE (x.operator_id, x.site_id, x.entity_key)
              = (f.operator_id, f.site_id, coalesce(f.entity_id::text, 'site'))
        ORDER BY x.revision DESC LIMIT 1
    ) v ON true
    ORDER BY v.place_name, s.local_key, e.local_key
$$;
REVOKE ALL ON FUNCTION public.account_places(text, text) FROM PUBLIC;

-- Either new content, or `earlier` to take that revision again.
CREATE FUNCTION public.save_place_setting(
    command uuid, seen integer, called text, brand text, paint text, picture text,
    earlier integer
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    op uuid := nullif(current_setting('care.operator_id', true), '')::uuid;
    place uuid := nullif(current_setting('care.site_id', true), '')::uuid;
    entity uuid := nullif(current_setting('care.entity_id', true), 'site')::uuid;
    present integer;
BEGIN
    PERFORM public.lock_people();
    PERFORM public.require_admin();
    SELECT coalesce(max(v.revision), 0) INTO present FROM public.place_setting v
    WHERE (v.operator_id, v.site_id, v.entity_key)
          = (op, place, coalesce(entity::text, 'site'));
    IF seen IS DISTINCT FROM present THEN
        RAISE EXCEPTION 'Somebody changed this before' USING ERRCODE = 'DC090';
    END IF;
    IF earlier IS NOT NULL THEN
        SELECT v.place_name, v.brand_name, v.colour, v.logo
        INTO called, brand, paint, picture FROM public.place_setting v
        WHERE (v.operator_id, v.site_id, v.entity_key, v.revision)
              = (op, place, coalesce(entity::text, 'site'), earlier);
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Unknown revision' USING ERRCODE = 'DC080';
        END IF;
    END IF;
    INSERT INTO public.place_setting (operator_id, site_id, entity_id, revision, event_id,
        place_name, brand_name, colour, logo, restored_from, actor_id)
    VALUES (op, place, entity, present + 1, command, called, brand, paint, picture,
        earlier, current_setting('care.principal_id', true)::uuid);
END
$$;
REVOKE ALL ON FUNCTION public.save_place_setting(uuid, integer, text, text, text, text,
    integer) FROM PUBLIC;

CREATE FUNCTION public.request_place(
    command uuid, code text, region text, zone text, mode text, billing text,
    called text, why text
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM public.lock_people();
    PERFORM public.require_admin();
    IF zone IS NOT NULL AND NOT EXISTS (
        SELECT FROM pg_catalog.pg_timezone_names z WHERE z.name = zone) THEN
        RAISE EXCEPTION 'Unknown time zone' USING ERRCODE = 'DC091';
    END IF;
    INSERT INTO public.place_request (operator_id, site_id, entity_id, id, site_code,
        region_code, timezone, entity_mode, entity_code, place_name, reason, actor_id)
    VALUES (current_setting('care.operator_id', true)::uuid,
        current_setting('care.site_id', true)::uuid,
        nullif(current_setting('care.entity_id', true), 'site')::uuid,
        command, code, region, zone, mode, billing, called, why,
        current_setting('care.principal_id', true)::uuid);
END
$$;
REVOKE ALL ON FUNCTION public.request_place(uuid, text, text, text, text, text, text,
    text) FROM PUBLIC;

-- Makes the place. Both people become its first administrators, for 90 days.
CREATE FUNCTION public.decide_place(
    command uuid, target uuid, verdict text, proof uuid, why text
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    op uuid := nullif(current_setting('care.operator_id', true), '')::uuid;
    place uuid := nullif(current_setting('care.site_id', true), '')::uuid;
    entity uuid := nullif(current_setting('care.entity_id', true), 'site')::uuid;
    me uuid := nullif(current_setting('care.principal_id', true), '')::uuid;
    asked public.place_request;
    area uuid;
    made_site uuid := place;
    made_entity uuid := entity;
    look record;
BEGIN
    PERFORM public.lock_people();
    PERFORM public.require_admin();
    SELECT r.* INTO asked FROM public.place_request r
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
          AND p.action = 'access.decide' AND p.object_ref = 'place/' || target
    ) THEN
        RAISE EXCEPTION 'A fresh second factor is required' USING ERRCODE = 'DC016';
    END IF;
    IF EXISTS (SELECT FROM public.place_decision d
               WHERE (d.operator_id, d.request_id) = (op, target)) THEN
        RAISE EXCEPTION 'Already decided' USING ERRCODE = 'DC081';
    END IF;
    IF public.same_hand(asked.actor_id, asked.created_at)
        OR public.same_hand(asked.actor_id, clock_timestamp()) THEN
        RAISE EXCEPTION 'Somebody else has to decide' USING ERRCODE = 'DC082';
    END IF;
    IF verdict <> 'approve' THEN
        INSERT INTO public.place_decision (operator_id, site_id, entity_id, id, request_id,
            verdict, reason, proof_id, actor_id)
        VALUES (op, place, entity, command, target, verdict, why, proof, me);
        RETURN;
    END IF;
    -- Whoever asked and has lost the role since then must not get a new place by it.
    IF NOT EXISTS (
        SELECT FROM public.assignment a
        WHERE a.operator_id = op AND a.principal_id = asked.actor_id AND a.site_id = place
          AND a.entity_id IS NOT DISTINCT FROM entity AND a.relation = 'admin'
          AND a.delegated_from IS NULL AND a.revoked_at IS NULL
          AND a.starts_at <= clock_timestamp() AND clock_timestamp() < a.expires_at
    ) THEN
        RAISE EXCEPTION 'The person who asked is no longer here' USING ERRCODE = 'DC092';
    END IF;
    IF asked.site_code IS NOT NULL THEN
        INSERT INTO public.region (operator_id, id, local_key)
        VALUES (op, gen_random_uuid(), asked.region_code)
        ON CONFLICT (operator_id, local_key) DO NOTHING;
        SELECT r.id INTO STRICT area FROM public.region r
        WHERE (r.operator_id, r.local_key) = (op, asked.region_code);
        made_site := gen_random_uuid();
        INSERT INTO public.site (operator_id, id, region_id, local_key, timezone)
        VALUES (op, made_site, area, asked.site_code, asked.timezone)
        ON CONFLICT (operator_id, local_key) DO NOTHING;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'This site code is in use' USING ERRCODE = 'DC093';
        END IF;
    END IF;
    IF asked.entity_mode = 'none' THEN
        made_entity := NULL;
    ELSIF asked.entity_mode = 'new' THEN
        made_entity := gen_random_uuid();
        INSERT INTO public.billing_entity (operator_id, id, local_key)
        VALUES (op, made_entity, asked.entity_code)
        ON CONFLICT (operator_id, local_key) DO NOTHING;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'This entity code is in use' USING ERRCODE = 'DC093';
        END IF;
    END IF;
    IF made_entity IS NOT NULL THEN
        INSERT INTO public.site_entity (operator_id, site_id, entity_id)
        VALUES (op, made_site, made_entity);
    END IF;
    INSERT INTO public.place_decision (operator_id, site_id, entity_id, id, request_id,
        verdict, reason, proof_id, new_site_id, new_entity_id, actor_id)
    VALUES (op, place, entity, command, target, verdict, why, proof, made_site,
        made_entity, me);
    INSERT INTO public.assignment (operator_id, id, principal_id, site_id, entity_id,
        relation, model_version, starts_at, expires_at)
    SELECT op, gen_random_uuid(), person, made_site, made_entity, 'admin', 'v1',
           clock_timestamp(), clock_timestamp() + interval '90 days'
    FROM unnest(ARRAY[me, asked.actor_id]) person;
    -- The new place starts with the look of this one.
    SELECT v.brand_name, v.colour, v.logo INTO look FROM public.place_setting v
    WHERE (v.operator_id, v.site_id, v.entity_key)
          = (op, place, coalesce(entity::text, 'site'))
    ORDER BY v.revision DESC LIMIT 1;
    INSERT INTO public.place_setting (operator_id, site_id, entity_id, revision, event_id,
        place_name, brand_name, colour, logo, actor_id)
    VALUES (op, made_site, made_entity, 1, command, asked.place_name,
        coalesce(look.brand_name, 'Di-Care'), coalesce(look.colour, '#103d39'), look.logo,
        me);
END
$$;
REVOKE ALL ON FUNCTION public.decide_place(uuid, uuid, text, uuid, text) FROM PUBLIC;
