-- What a centre already holds on its first day. The warehouse counts it, the centre
-- lead signs the count, and only a signed count becomes stock, once.
CREATE TABLE public.opening_count (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    -- The counted lines exactly as entered. Posting uses these and nothing else.
    lines jsonb NOT NULL CHECK (jsonb_typeof(lines) = 'array' AND lines <> '[]'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);

CREATE TABLE public.opening_signature (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    count_id uuid NOT NULL,
    verdict text NOT NULL CHECK (verdict IN ('sign', 'return')),
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    proof_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    CONSTRAINT opening_signed_once UNIQUE (operator_id, site_id, entity_key, count_id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, count_id) REFERENCES public.opening_count
);

CREATE FUNCTION public.check_opening_signature() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    counted public.opening_count;
BEGIN
    IF NOT public.scope_active() OR NOT EXISTS (
        SELECT FROM public.assignment a
        WHERE a.operator_id = NEW.operator_id AND a.principal_id = NEW.actor_id
          AND a.relation = 'manager'
          AND a.id::text = current_setting('care.assignment_id', true)
    ) THEN
        RAISE EXCEPTION 'Not allowed to sign a count' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO counted FROM public.opening_count c
    WHERE (c.operator_id, c.site_id, c.entity_key, c.id)
          = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
             NEW.count_id);
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Unknown count' USING ERRCODE = 'DC110';
    END IF;
    IF public.same_hand(counted.actor_id, counted.created_at) THEN
        RAISE EXCEPTION 'Somebody else has to sign' USING ERRCODE = 'DC111';
    END IF;
    IF NOT EXISTS (
        SELECT FROM public.step_up_proof p
        WHERE (p.operator_id, p.site_id, p.entity_key, p.id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.proof_id)
          AND p.actor_id = NEW.actor_id AND p.consumed_event = NEW.id
          AND p.assignment_id::text = current_setting('care.assignment_id', true)
          AND p.action = 'stock.opening.sign'
          AND p.object_ref = 'opening/' || NEW.count_id
    ) THEN
        RAISE EXCEPTION 'A fresh second factor is required' USING ERRCODE = 'DC016';
    END IF;
    RETURN NEW;
END
$$;
REVOKE ALL ON FUNCTION public.check_opening_signature() FROM PUBLIC;
CREATE TRIGGER opening_signature_rules BEFORE INSERT ON public.opening_signature
    FOR EACH ROW EXECUTE FUNCTION public.check_opening_signature();

CREATE FUNCTION public.keep_opening() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'An opening count is never changed' USING ERRCODE = '55000';
END
$$;
CREATE TRIGGER opening_count_kept BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.opening_count FOR EACH STATEMENT EXECUTE FUNCTION public.keep_opening();
CREATE TRIGGER opening_signature_kept BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.opening_signature FOR EACH STATEMENT EXECUTE FUNCTION public.keep_opening();

-- This source is reserved. Its reference is the signed count, so the unique
-- reference of a receipt lets each count become stock once.
CREATE FUNCTION public.check_opening_receipt() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.source <> 'Opening count' OR NOT EXISTS (
        SELECT FROM public.opening_signature s
        WHERE (s.operator_id, s.site_id, s.entity_key)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'))
          AND s.count_id::text = NEW.external_ref AND s.verdict = 'sign'
    ) THEN
        RAISE EXCEPTION 'An opening count needs a signature' USING ERRCODE = 'DC112';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER opening_receipt BEFORE INSERT ON public.goods_receipt
    FOR EACH ROW WHEN (lower(btrim(NEW.source)) = 'opening count')
    EXECUTE FUNCTION public.check_opening_receipt();
