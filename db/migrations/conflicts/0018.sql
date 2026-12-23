-- What somebody says about the use of a labelled unit. An accepted claim belongs
-- to an accepted use. A contested one keeps its evidence and moves no stock. The
-- full request is in the observation with the same event.
CREATE TABLE public.serial_claim (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    event_id uuid NOT NULL,
    serial_id uuid NOT NULL,
    session_id uuid NOT NULL,
    patient_ref uuid NOT NULL,
    -- The version of the unit that the person or device had seen.
    expected_version bigint NOT NULL CHECK (expected_version >= 0),
    decision text NOT NULL CHECK (decision IN ('accepted', 'contested')),
    reason text CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, event_id),
    CHECK ((decision = 'accepted') = (reason IS NULL)),
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_key, serial_id) REFERENCES public.serial_unit,
    FOREIGN KEY (operator_id, site_id, entity_key, session_id) REFERENCES public.care_session
);
CREATE INDEX serial_claim_version ON public.serial_claim
    (operator_id, site_id, entity_key, serial_id, expected_version);
CREATE UNIQUE INDEX serial_claim_session ON public.serial_claim
    (operator_id, site_id, entity_key, session_id) WHERE decision = 'accepted';

-- One open review for each contested version of a unit. Its id is the event of
-- the claim that opened it.
CREATE TABLE public.dispute (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    serial_id uuid NOT NULL,
    expected_version bigint NOT NULL,
    state text NOT NULL DEFAULT 'open' CHECK (state = 'open'),
    -- The state of the unit before it was held for this review.
    prior_state text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_key, id) REFERENCES public.serial_claim,
    FOREIGN KEY (operator_id, site_id, entity_key, serial_id) REFERENCES public.serial_unit
);
CREATE UNIQUE INDEX dispute_open ON public.dispute
    (operator_id, site_id, entity_key, serial_id, expected_version) WHERE state = 'open';

CREATE TABLE public.dispute_member (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    dispute_id uuid NOT NULL,
    claim_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, dispute_id, claim_id),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_key, dispute_id) REFERENCES public.dispute,
    FOREIGN KEY (operator_id, site_id, entity_key, claim_id) REFERENCES public.serial_claim
);
CREATE INDEX dispute_member_claim ON public.dispute_member
    (operator_id, site_id, entity_key, claim_id);

-- Every use so far was accepted. Until now only a use, and a final discard,
-- changed the version of a unit, so each use saw the number of uses before it.
ALTER TABLE public.serial_use NO FORCE ROW LEVEL SECURITY;
INSERT INTO public.serial_claim (operator_id, site_id, entity_id, event_id, serial_id,
    session_id, patient_ref, expected_version, decision, created_at, actor_id)
SELECT operator_id, site_id, entity_id, event_id, serial_id, session_id, patient_ref,
    use_no - 1, 'accepted', created_at, actor_id
FROM public.serial_use;
ALTER TABLE public.serial_use FORCE ROW LEVEL SECURITY;

CREATE FUNCTION public.check_serial_claim() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE recorded boolean;
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.observation o
        WHERE o.operator_id = NEW.operator_id AND o.event_id = NEW.event_id
          AND o.site_id = NEW.site_id AND o.entity_id IS NOT DISTINCT FROM NEW.entity_id
    ) THEN
        RAISE EXCEPTION 'Claim belongs to another scope' USING ERRCODE = '23503';
    END IF;
    recorded := EXISTS (
        SELECT FROM public.serial_use u
        WHERE (u.operator_id, u.site_id, u.entity_key, u.event_id, u.serial_id, u.session_id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.event_id, NEW.serial_id, NEW.session_id)
    );
    IF recorded <> (NEW.decision = 'accepted') THEN
        RAISE EXCEPTION 'A claim is accepted exactly when its use is' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER claim_rules BEFORE INSERT ON public.serial_claim
    FOR EACH ROW EXECUTE FUNCTION public.check_serial_claim();

-- The use is written under the lock of its unit, before the version changes.
CREATE FUNCTION public.accept_claim() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    INSERT INTO public.serial_claim (operator_id, site_id, entity_id, event_id, serial_id,
        session_id, patient_ref, expected_version, decision, actor_id)
    SELECT NEW.operator_id, NEW.site_id, NEW.entity_id, NEW.event_id, NEW.serial_id,
        NEW.session_id, NEW.patient_ref, s.version, 'accepted', NEW.actor_id
    FROM public.serial_unit s
    WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
          = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.serial_id);
    RETURN NULL;
END
$$;
CREATE TRIGGER use_claim AFTER INSERT ON public.serial_use
    FOR EACH ROW EXECUTE FUNCTION public.accept_claim();

-- A contested claim holds the unit and joins the one open review, or opens it.
CREATE FUNCTION public.open_dispute() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    unit public.serial_unit;
    review uuid;
BEGIN
    SELECT * INTO STRICT unit FROM public.serial_unit s
    WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
          = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.serial_id)
    FOR UPDATE;
    -- A new statement, so a review committed while this waited is visible.
    SELECT d.id INTO review FROM public.dispute d
    WHERE (d.operator_id, d.site_id, d.entity_key, d.serial_id, d.expected_version, d.state)
          = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.serial_id,
             NEW.expected_version, 'open');
    IF review IS NULL THEN
        review := NEW.event_id;
        INSERT INTO public.dispute (operator_id, site_id, entity_id, id, serial_id,
            expected_version, prior_state, actor_id)
        VALUES (NEW.operator_id, NEW.site_id, NEW.entity_id, review, NEW.serial_id,
            NEW.expected_version, unit.state, NEW.actor_id);
    END IF;
    -- A discarded unit is already out of use for good.
    IF unit.state IN ('AVAILABLE', 'EXHAUSTED') THEN
        UPDATE public.serial_unit SET state = 'HELD', version = version + 1
        WHERE (operator_id, site_id, entity_key, id)
              = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.serial_id);
    END IF;
    INSERT INTO public.dispute_member
        (operator_id, site_id, entity_id, dispute_id, claim_id, actor_id)
    SELECT NEW.operator_id, NEW.site_id, NEW.entity_id, review, c.event_id, NEW.actor_id
    FROM public.serial_claim c
    WHERE (c.operator_id, c.site_id, c.entity_key)
          = (NEW.operator_id, NEW.site_id, NEW.entity_key)
      AND (c.event_id = NEW.event_id OR c.decision = 'accepted' AND (
          -- The accepted use of the same version, or of the same session.
          (c.serial_id, c.expected_version) = (NEW.serial_id, NEW.expected_version)
          OR c.session_id = NEW.session_id))
    ON CONFLICT DO NOTHING;
    RETURN NULL;
END
$$;
CREATE TRIGGER claim_dispute AFTER INSERT ON public.serial_claim
    FOR EACH ROW WHEN (NEW.decision = 'contested')
    EXECUTE FUNCTION public.open_dispute();

-- A used-up unit can now be held as well.
CREATE OR REPLACE FUNCTION public.check_serial_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'DELETE' OR NEW.version <> OLD.version + 1
       OR NOT (OLD.state = 'AVAILABLE' OR OLD.state = 'EXHAUSTED' AND NEW.state = 'HELD')
       OR (to_jsonb(OLD) - ARRAY['state', 'version', 'entity_key', 'normalized_serial'])
          IS DISTINCT FROM
          (to_jsonb(NEW) - ARRAY['state', 'version', 'entity_key', 'normalized_serial'])
    THEN
        RAISE EXCEPTION 'Serial change is not allowed' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END
$$;
