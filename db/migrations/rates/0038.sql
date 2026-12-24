-- What finance wants to change about a rate. A second person decides, and only an
-- approval changes a rate. The rate of a past day never changes.
CREATE TABLE public.rate_change (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid NOT NULL,
    entity_key text GENERATED ALWAYS AS (entity_id::text) STORED,
    -- Also the identifier of the rate that an approval makes.
    id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('add', 'replace', 'end')),
    -- The rate that stops on `effective_from`.
    replaces_id uuid,
    setting_code text NOT NULL,
    payer_code text NOT NULL,
    contract_code text NOT NULL,
    package_code text NOT NULL,
    service_code text NOT NULL,
    disposition text NOT NULL CHECK (disposition IN ('FIRST', 'REPEAT', 'BYO')),
    package_version integer NOT NULL CHECK (package_version > 0),
    amount_minor bigint CHECK (amount_minor >= 0),
    currency text CHECK (currency ~ '^[A-Z]{3}$'),
    -- The contract page or letter that says so.
    source_ref text NOT NULL CHECK (source_ref ~ '^[A-Za-z0-9][A-Za-z0-9/_.:-]{0,199}$'),
    inclusions text[] NOT NULL DEFAULT '{}' CHECK (cardinality(inclusions) <= 20),
    extras jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(extras) = 'array'),
    effective_from date NOT NULL CHECK (isfinite(effective_from)),
    effective_until date CHECK (isfinite(effective_until) AND effective_until > effective_from),
    state text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'approved', 'rejected')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, id),
    CHECK ((kind = 'add') = (replaces_id IS NULL)),
    CHECK ((kind = 'end') = (amount_minor IS NULL) AND (kind = 'end') = (currency IS NULL)),
    CHECK (kind <> 'end' OR effective_until IS NULL),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, replaces_id) REFERENCES public.service_rate
);
CREATE UNIQUE INDEX rate_change_open ON public.rate_change (operator_id, replaces_id)
    WHERE state = 'open';
CREATE INDEX rate_change_place ON public.rate_change
    (operator_id, site_id, entity_key, state, created_at);

CREATE TABLE public.rate_decision (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid NOT NULL,
    entity_key text GENERATED ALWAYS AS (entity_id::text) STORED,
    id uuid NOT NULL,
    change_id uuid NOT NULL,
    verdict text NOT NULL CHECK (verdict IN ('approve', 'reject')),
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    proof_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    acting_for uuid,
    PRIMARY KEY (operator_id, id),
    UNIQUE (operator_id, change_id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, change_id) REFERENCES public.rate_change,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, acting_for) REFERENCES public.principal
);
CREATE TRIGGER rate_decision_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.rate_decision
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER rate_change_kept BEFORE DELETE OR TRUNCATE ON public.rate_change
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();

-- Whether a change is possible now. Runs when it is asked for, and at its approval.
CREATE FUNCTION public.check_rate_change(asked public.rate_change) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    present public.service_rate;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(concat_ws(':', 'rate',
        asked.operator_id, asked.site_id, asked.entity_id, asked.payer_code), 0));
    IF asked.replaces_id IS NOT NULL THEN
        SELECT r.* INTO present FROM public.service_rate r
        WHERE (r.operator_id, r.site_id, r.entity_id, r.rate_revision)
              = (asked.operator_id, asked.site_id, asked.entity_id, asked.replaces_id);
        IF NOT FOUND OR (present.setting_code, present.payer_code, present.contract_code,
                present.package_code, present.service_code)
            IS DISTINCT FROM (asked.setting_code, asked.payer_code, asked.contract_code,
                asked.package_code, asked.service_code) THEN
            RAISE EXCEPTION 'Unknown rate' USING ERRCODE = 'DC142';
        END IF;
        -- Somebody may have been billed at this rate until yesterday.
        IF asked.effective_from < current_date
            OR asked.effective_from <= present.effective_from
            OR asked.effective_from >= present.effective_until THEN
            RAISE EXCEPTION 'A rate ends today or later' USING ERRCODE = 'DC146';
        END IF;
    END IF;
    IF asked.kind <> 'end' AND EXISTS (
        SELECT FROM public.service_rate r
        WHERE (r.operator_id, r.site_id, r.entity_id, r.setting_code, r.payer_code,
               r.contract_code, r.package_code, r.service_code)
              = (asked.operator_id, asked.site_id, asked.entity_id, asked.setting_code,
                 asked.payer_code, asked.contract_code, asked.package_code, asked.service_code)
          AND r.rate_revision IS DISTINCT FROM asked.replaces_id
          AND r.effective_dates && daterange(asked.effective_from, asked.effective_until, '[)')
    ) THEN
        RAISE EXCEPTION 'Another rate covers these days' USING ERRCODE = 'DC141';
    END IF;
END
$$;
CREATE FUNCTION public.check_new_rate_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.state <> 'open' THEN
        RAISE EXCEPTION 'A change starts open' USING ERRCODE = '23514';
    END IF;
    PERFORM public.check_rate_change(NEW);
    IF EXISTS (
        SELECT FROM public.rate_change c
        WHERE (c.operator_id, c.replaces_id, c.state) = (NEW.operator_id, NEW.replaces_id, 'open')
    ) THEN
        RAISE EXCEPTION 'A change of this rate waits already' USING ERRCODE = 'DC147';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER rate_change_new BEFORE INSERT ON public.rate_change
    FOR EACH ROW EXECUTE FUNCTION public.check_new_rate_change();

-- A rate can only get an earlier end, and never one before today.
DROP TRIGGER service_rate_immutable ON public.service_rate;
CREATE TRIGGER service_rate_immutable BEFORE DELETE OR TRUNCATE ON public.service_rate
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_service_rate_change();
CREATE FUNCTION public.check_rate_end() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF to_jsonb(NEW) - 'effective_until' - 'effective_dates'
        IS DISTINCT FROM to_jsonb(OLD) - 'effective_until' - 'effective_dates'
        OR NEW.effective_until IS NULL OR NEW.effective_until < current_date
        OR NEW.effective_until >= OLD.effective_until THEN
        RAISE EXCEPTION 'Approved service rates are immutable' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER service_rate_end BEFORE UPDATE ON public.service_rate
    FOR EACH ROW EXECUTE FUNCTION public.check_rate_end();

-- The only way to decide. Runs as the owner, because the service may change no rate.
CREATE FUNCTION public.decide_rate(
    command uuid, target uuid, verdict text, proof uuid, why text
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    op uuid := nullif(current_setting('care.operator_id', true), '')::uuid;
    place uuid := nullif(current_setting('care.site_id', true), '')::uuid;
    ekey text := current_setting('care.entity_id', true);
    me uuid := nullif(current_setting('care.principal_id', true), '')::uuid;
    asked public.rate_change;
BEGIN
    IF NOT public.holds_role('approver') THEN
        RAISE EXCEPTION 'Not allowed to decide' USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (
        SELECT FROM public.step_up_proof p
        WHERE (p.operator_id, p.site_id, p.entity_key, p.id) = (op, place, ekey, proof)
          AND p.actor_id = me AND p.consumed_event = command
          AND p.assignment_id::text = current_setting('care.assignment_id', true)
          AND p.action = 'finance.rate.decide' AND p.object_ref = 'rate/' || target
    ) THEN
        RAISE EXCEPTION 'A fresh second factor is required' USING ERRCODE = 'DC016';
    END IF;
    SELECT c.* INTO asked FROM public.rate_change c
    WHERE (c.operator_id, c.site_id, c.entity_key, c.id) = (op, place, ekey, target)
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Unknown change' USING ERRCODE = 'DC142';
    ELSIF asked.state <> 'open' THEN
        RAISE EXCEPTION 'Already decided' USING ERRCODE = 'DC143';
    ELSIF public.same_hand(asked.actor_id, asked.created_at) THEN
        RAISE EXCEPTION 'Somebody else has to decide' USING ERRCODE = 'DC144';
    ELSIF NOT EXISTS (
        SELECT FROM public.observation o
        WHERE o.operator_id = op AND o.event_id = command
          AND abs(extract(epoch FROM o.occurred_at - clock_timestamp())) <= 300
    ) THEN
        RAISE EXCEPTION 'A decision is made now' USING ERRCODE = 'DC145';
    END IF;
    INSERT INTO public.rate_decision (operator_id, site_id, entity_id, id, change_id,
        verdict, reason, proof_id, actor_id, acting_for)
    VALUES (op, place, asked.entity_id, command, target, verdict, why, proof, me,
        public.acting_for());
    UPDATE public.rate_change c
    SET state = CASE verdict WHEN 'approve' THEN 'approved' ELSE 'rejected' END
    WHERE (c.operator_id, c.id) = (op, target);
    IF verdict <> 'approve' THEN
        RETURN;
    END IF;
    PERFORM public.check_rate_change(asked);
    IF asked.replaces_id IS NOT NULL THEN
        UPDATE public.service_rate r SET effective_until = asked.effective_from
        WHERE (r.operator_id, r.rate_revision) = (op, asked.replaces_id);
    END IF;
    IF asked.kind <> 'end' THEN
        INSERT INTO public.service_rate (operator_id, site_id, entity_id, setting_code,
            payer_code, contract_code, package_code, service_code, effective_from,
            effective_until, amount_minor, currency, rate_revision, mapping_revision,
            package_version, disposition)
        VALUES (op, place, asked.entity_id, asked.setting_code, asked.payer_code,
            asked.contract_code, asked.package_code, asked.service_code,
            asked.effective_from, asked.effective_until, asked.amount_minor, asked.currency,
            asked.id, asked.id, asked.package_version, asked.disposition);
    END IF;
END
$$;
REVOKE ALL ON FUNCTION public.decide_rate(uuid, uuid, text, uuid, text) FROM PUBLIC;
