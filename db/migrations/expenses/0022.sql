-- A request to post one expense, or to take back a posted one. Each gets at most one
-- decision. A returned or rejected bill is entered again as the next revision.
CREATE TABLE public.expense (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    source_ref text NOT NULL CHECK (source_ref ~ '^[A-Za-z0-9][A-Za-z0-9/_.:-]{0,199}$'),
    revision integer NOT NULL CHECK (revision > 0),
    category text NOT NULL CHECK (category = 'maintenance'),
    amount_minor bigint NOT NULL,
    currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    reason text CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    evidence_ref text NOT NULL CHECK (evidence_ref ~ '^[A-Za-z0-9][A-Za-z0-9/_.:-]{0,199}$'),
    reverses_id uuid,
    state text NOT NULL DEFAULT 'open'
        CHECK (state IN ('open', 'returned', 'rejected', 'approved')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    CHECK (CASE WHEN reverses_id IS NULL THEN amount_minor > 0 AND reason IS NULL
        ELSE amount_minor < 0 AND reason IS NOT NULL END),
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, source_ref, revision),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_key, reverses_id) REFERENCES public.expense
);
CREATE UNIQUE INDEX expense_open ON public.expense
    (operator_id, site_id, entity_key, source_ref) WHERE state = 'open';
CREATE UNIQUE INDEX expense_reversed_once ON public.expense
    (operator_id, site_id, entity_key, reverses_id) WHERE state = 'approved';

CREATE TABLE public.expense_decision (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    expense_id uuid NOT NULL,
    verdict text NOT NULL CHECK (verdict IN ('approve', 'return', 'reject')),
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    proof_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    acting_for uuid,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, expense_id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, acting_for) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, expense_id) REFERENCES public.expense
);

-- What the receiver has to get. Only an approval makes one, in the same transaction.
CREATE TABLE public.export_line (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    expense_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('expense', 'reversal')),
    -- Sent with every try, so that the receiver keeps one line.
    key uuid NOT NULL UNIQUE,
    original_line uuid,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    CHECK ((kind = 'reversal') = (original_line IS NOT NULL)),
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, expense_id),
    UNIQUE (operator_id, site_id, entity_key, original_line),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, expense_id) REFERENCES public.expense,
    FOREIGN KEY (operator_id, site_id, entity_key, original_line) REFERENCES public.export_line
);

-- Every answer of the receiver. A lost answer leaves no row.
CREATE TABLE public.export_ack (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    line_id uuid NOT NULL,
    status text NOT NULL CHECK (status IN ('delayed', 'accepted', 'rejected')),
    receiver_ref text CHECK (receiver_ref ~ '^[A-Za-z0-9][A-Za-z0-9/_.:-]{0,199}$'),
    observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    CHECK (status <> 'accepted' OR receiver_ref IS NOT NULL),
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, line_id) REFERENCES public.export_line
);
CREATE UNIQUE INDEX export_final_once ON public.export_ack
    (operator_id, site_id, entity_key, line_id) WHERE status <> 'delayed';

-- Requests, decisions and reversals of one bill wait for each other.
CREATE FUNCTION public.lock_expense_source(operator uuid, site uuid, entity text, source text)
RETURNS void LANGUAGE sql SET search_path = pg_catalog, pg_temp AS $$
    SELECT pg_advisory_xact_lock(
        hashtextextended(concat_ws(':', 'expense', operator, site, entity, source), 0))
$$;

-- The final answer to the line of an expense, or null.
CREATE FUNCTION public.expense_answer(operator uuid, site uuid, entity text, target uuid)
RETURNS text LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT k.status FROM public.export_line l
    JOIN public.export_ack k
      ON (k.operator_id, k.site_id, k.entity_key, k.line_id)
         = (l.operator_id, l.site_id, l.entity_key, l.id)
    WHERE (l.operator_id, l.site_id, l.entity_key, l.expense_id)
          = (operator, site, entity, target) AND k.status <> 'delayed'
$$;

CREATE FUNCTION public.check_expense() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    scope_key text := coalesce(NEW.entity_id::text, 'site');
    original public.expense;
BEGIN
    IF NEW.reverses_id IS NOT NULL THEN
        SELECT e.* INTO original FROM public.expense e
        WHERE (e.operator_id, e.site_id, e.entity_key, e.id)
              = (NEW.operator_id, NEW.site_id, scope_key, NEW.reverses_id);
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Unknown expense' USING ERRCODE = 'DC050';
        END IF;
        -- Nobody can choose what a reversal takes back.
        NEW.source_ref := original.source_ref;
        NEW.category := original.category;
        NEW.currency := original.currency;
        NEW.amount_minor := -original.amount_minor;
    END IF;
    PERFORM public.lock_expense_source(NEW.operator_id, NEW.site_id, scope_key, NEW.source_ref);
    -- New statements, so they see everything that this waited for.
    IF NEW.reverses_id IS NULL THEN
        IF EXISTS (
            SELECT FROM public.expense e
            WHERE (e.operator_id, e.site_id, e.entity_key, e.source_ref)
                  = (NEW.operator_id, NEW.site_id, scope_key, NEW.source_ref)
              AND (e.state = 'open' OR e.state = 'approved' AND e.reverses_id IS NULL
                AND public.expense_answer(e.operator_id, e.site_id, e.entity_key, e.id)
                    IS DISTINCT FROM 'rejected'
                AND NOT EXISTS (
                    SELECT FROM public.expense r
                    WHERE (r.operator_id, r.site_id, r.entity_key, r.reverses_id, r.state)
                          = (e.operator_id, e.site_id, e.entity_key, e.id, 'approved')
                      AND public.expense_answer(r.operator_id, r.site_id, r.entity_key, r.id)
                          = 'accepted'))
        ) THEN
            RAISE EXCEPTION 'This bill is already entered' USING ERRCODE = 'DC051';
        END IF;
    ELSE
        SELECT e.* INTO original FROM public.expense e
        WHERE (e.operator_id, e.site_id, e.entity_key, e.id)
              = (NEW.operator_id, NEW.site_id, scope_key, NEW.reverses_id);
        IF original.state <> 'approved' OR original.reverses_id IS NOT NULL OR EXISTS (
            SELECT FROM public.expense e
            WHERE (e.operator_id, e.site_id, e.entity_key, e.reverses_id, e.state)
                  = (NEW.operator_id, NEW.site_id, scope_key, NEW.reverses_id, 'approved')
        ) THEN
            RAISE EXCEPTION 'This cannot be reversed' USING ERRCODE = 'DC055';
        ELSIF EXISTS (
            SELECT FROM public.expense e
            WHERE (e.operator_id, e.site_id, e.entity_key, e.reverses_id, e.state)
                  = (NEW.operator_id, NEW.site_id, scope_key, NEW.reverses_id, 'open')
        ) THEN
            RAISE EXCEPTION 'A reversal is already open' USING ERRCODE = 'DC054';
        ELSIF public.expense_answer(NEW.operator_id, NEW.site_id, scope_key, NEW.reverses_id)
            IS DISTINCT FROM 'accepted' THEN
            RAISE EXCEPTION 'The receiver has not accepted it' USING ERRCODE = 'DC056';
        END IF;
    END IF;
    NEW.state := 'open';
    SELECT coalesce(max(e.revision), 0) + 1 INTO NEW.revision FROM public.expense e
    WHERE (e.operator_id, e.site_id, e.entity_key, e.source_ref)
          = (NEW.operator_id, NEW.site_id, scope_key, NEW.source_ref);
    RETURN NEW;
END
$$;
CREATE TRIGGER expense_source BEFORE INSERT ON public.expense
    FOR EACH ROW EXECUTE FUNCTION public.check_expense();

CREATE FUNCTION public.check_expense_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE changing text[] := '{state,entity_key}';
BEGIN
    IF OLD.state <> 'open' OR NEW.state = 'open'
        OR to_jsonb(NEW) - changing <> to_jsonb(OLD) - changing THEN
        RAISE EXCEPTION 'An expense is decided once' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER expense_change BEFORE UPDATE ON public.expense
    FOR EACH ROW EXECUTE FUNCTION public.check_expense_change();
CREATE TRIGGER expense_kept BEFORE DELETE OR TRUNCATE ON public.expense
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER expense_decision_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.expense_decision
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER export_line_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.export_line
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER export_ack_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.export_ack
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();

-- The only way to decide, and the only way to make an export line. Runs as the owner,
-- because the service may not do either itself.
CREATE FUNCTION public.decide_expense(
    command uuid, target uuid, verdict text, proof uuid, why text
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    op uuid := nullif(current_setting('care.operator_id', true), '')::uuid;
    place uuid := nullif(current_setting('care.site_id', true), '')::uuid;
    ekey text := current_setting('care.entity_id', true);
    entity uuid := nullif(current_setting('care.entity_id', true), 'site')::uuid;
    me uuid := nullif(current_setting('care.principal_id', true), '')::uuid;
    asked public.expense;
BEGIN
    IF NOT public.scope_active() OR NOT EXISTS (
        SELECT FROM public.assignment a
        WHERE a.operator_id = op AND a.principal_id = me AND a.relation = 'approver'
          AND a.id::text = current_setting('care.assignment_id', true)
    ) THEN
        RAISE EXCEPTION 'Not allowed to decide' USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (
        SELECT FROM public.step_up_proof p
        WHERE (p.operator_id, p.site_id, p.entity_key, p.id) = (op, place, ekey, proof)
          AND p.actor_id = me AND p.consumed_event = command
          AND p.assignment_id::text = current_setting('care.assignment_id', true)
          AND p.action = 'finance.expense.decide' AND p.object_ref = 'expense/' || target
    ) THEN
        RAISE EXCEPTION 'A fresh second factor is required' USING ERRCODE = 'DC016';
    END IF;
    SELECT e.* INTO asked FROM public.expense e
    WHERE (e.operator_id, e.site_id, e.entity_key, e.id) = (op, place, ekey, target);
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Unknown expense' USING ERRCODE = 'DC050';
    END IF;
    PERFORM public.lock_expense_source(op, place, ekey, asked.source_ref);
    SELECT e.* INTO asked FROM public.expense e
    WHERE (e.operator_id, e.site_id, e.entity_key, e.id) = (op, place, ekey, target)
    FOR UPDATE;
    IF asked.state <> 'open' THEN
        RAISE EXCEPTION 'Already decided' USING ERRCODE = 'DC052';
    END IF;
    IF NOT EXISTS (
        SELECT FROM public.observation o
        WHERE o.operator_id = op AND o.event_id = command
          AND abs(extract(epoch FROM o.occurred_at - clock_timestamp())) <= 300
    ) THEN
        RAISE EXCEPTION 'A decision is made now' USING ERRCODE = 'DC057';
    END IF;
    IF public.same_hand(asked.actor_id, asked.created_at) THEN
        RAISE EXCEPTION 'Somebody else has to decide' USING ERRCODE = 'DC053';
    END IF;
    INSERT INTO public.expense_decision (operator_id, site_id, entity_id, id,
        expense_id, verdict, reason, proof_id, actor_id, acting_for)
    VALUES (op, place, entity, command, target, verdict, why, proof, me, public.acting_for());
    UPDATE public.expense e SET state = CASE verdict WHEN 'approve' THEN 'approved'
        WHEN 'return' THEN 'returned' ELSE 'rejected' END
    WHERE (e.operator_id, e.site_id, e.entity_key, e.id) = (op, place, ekey, target);
    IF verdict = 'approve' THEN
        INSERT INTO public.export_line (operator_id, site_id, entity_id, id, expense_id,
            kind, key, original_line, actor_id)
        VALUES (op, place, entity, gen_random_uuid(), target,
            CASE WHEN asked.reverses_id IS NULL THEN 'expense' ELSE 'reversal' END,
            gen_random_uuid(), (
                SELECT l.id FROM public.export_line l
                WHERE (l.operator_id, l.site_id, l.entity_key, l.expense_id)
                      = (op, place, ekey, asked.reverses_id)), me);
    END IF;
END
$$;
REVOKE ALL ON FUNCTION public.decide_expense(uuid, uuid, text, uuid, text) FROM PUBLIC;
