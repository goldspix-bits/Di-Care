-- Close the gaps that a review of billing, follow-ups and reports found.

CREATE OR REPLACE FUNCTION public.check_comparison_case() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    latest public.comparison_case;
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.observation o
        WHERE o.operator_id = NEW.operator_id AND o.event_id = NEW.event_id
          AND o.site_id = NEW.site_id AND o.entity_id = NEW.entity_id
    ) THEN
        RAISE EXCEPTION 'Comparison belongs to another scope' USING ERRCODE = '23503';
    END IF;
    SELECT * INTO latest FROM public.comparison_case c
    WHERE (c.operator_id, c.site_id, c.entity_key, c.session_id)
          = (NEW.operator_id, NEW.site_id, NEW.entity_id::text, NEW.session_id)
    ORDER BY c.revision DESC LIMIT 1;
    IF NEW.revision <> coalesce(latest.revision, 0) + 1
       OR NEW.supersedes IS DISTINCT FROM latest.id THEN
        RAISE EXCEPTION 'A comparison must supersede the current one' USING ERRCODE = '23514';
    END IF;
    IF NEW.invoice_fact IS NOT NULL AND NOT EXISTS (
        SELECT FROM public.invoice_fact f
        WHERE (f.operator_id, f.site_id, f.entity_key, f.id, f.session_id)
              = (NEW.operator_id, NEW.site_id, NEW.entity_id::text, NEW.invoice_fact, NEW.session_id)
          -- A corrected line is never compared by an earlier revision.
          AND NOT EXISTS (
              SELECT FROM public.invoice_fact later
              WHERE (later.operator_id, later.site_id, later.entity_key, later.source, later.line_ref)
                    = (f.operator_id, f.site_id, f.entity_key, f.source, f.line_ref)
                AND later.revision > f.revision)
    ) THEN
        RAISE EXCEPTION 'Invoice is not the current one for this session' USING ERRCODE = '23514';
    END IF;
    IF NEW.rate_revision IS NOT NULL AND NOT EXISTS (
        SELECT FROM public.service_rate r
        WHERE r.operator_id = NEW.operator_id AND r.rate_revision = NEW.rate_revision
          AND r.site_id = NEW.site_id AND r.entity_id = NEW.entity_id
          AND r.disposition = NEW.ownership AND r.service_code = NEW.expected_code
          AND r.effective_dates @> NEW.delivered_on
    ) THEN
        RAISE EXCEPTION 'Rate does not apply to this service' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;

CREATE OR REPLACE FUNCTION public.decide_expense(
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
    -- Again, because it may have waited for the bill.
    IF NOT EXISTS (
        SELECT FROM public.step_up_proof p
        WHERE (p.operator_id, p.site_id, p.entity_key, p.id) = (op, place, ekey, proof)
          AND p.expires_at > clock_timestamp()
    ) THEN
        RAISE EXCEPTION 'The second factor is too old' USING ERRCODE = 'DC016';
    END IF;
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

-- Who has the job now. Only the server writes it. A new try starts when the time of
-- the last one is up. Anything else about a try changes only while it runs, and only
-- by who runs it. Only who may send bills tries to send one, and that is done when
-- the receiver has answered. In the same way only a manager makes the report of a
-- week, and that is done when the report exists.
ALTER TABLE public.job_lease ADD COLUMN taken_by uuid,
    ADD FOREIGN KEY (operator_id, taken_by) REFERENCES public.principal;
CREATE FUNCTION public.name_lease_holder() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    me uuid := nullif(current_setting('care.principal_id', true), '')::uuid;
    export boolean := starts_with(NEW.job_key, 'export:');
    report boolean := starts_with(NEW.job_key, 'digest:');
BEGIN
    IF export AND NOT public.holds_relation('billing') THEN
        RAISE EXCEPTION 'Not allowed to send bills' USING ERRCODE = '23514';
    ELSIF report AND NOT public.holds_relation('manager') THEN
        RAISE EXCEPTION 'Not allowed to make reports' USING ERRCODE = '23514';
    ELSIF TG_OP = 'UPDATE' AND NEW.fence = OLD.fence THEN
        IF OLD.lease_until > clock_timestamp() AND OLD.taken_by = me AND (
            NOT export OR NEW.finished_at IS NULL OR EXISTS (
                SELECT FROM public.export_ack k
                WHERE (k.operator_id, k.site_id, k.entity_key, 'export:' || k.line_id)
                      = (NEW.operator_id, NEW.site_id,
                         coalesce(NEW.entity_id::text, 'site'), NEW.job_key)
                  AND k.status <> 'delayed')
        ) AND (
            -- Whoever ends the job may not see a report that somebody else made.
            NOT report OR NEW.finished_at IS NULL
            OR public.digest_superseded(substr(NEW.job_key, 8)::date, 0)
        ) THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'This try is over, not yours, or has no answer'
            USING ERRCODE = '23514';
    ELSIF NEW.finished_at IS NOT NULL
          OR TG_OP = 'UPDATE' AND OLD.lease_until > clock_timestamp() THEN
        RAISE EXCEPTION 'Somebody else has this job' USING ERRCODE = '23514';
    END IF;
    NEW.taken_by := me;
    RETURN NEW;
END
$$;
CREATE TRIGGER next_step_holder BEFORE INSERT OR UPDATE ON public.job_lease
    FOR EACH ROW EXECUTE FUNCTION public.name_lease_holder();

-- Only who exports can record an answer, and only whoever sends the line now, for the
-- try that runs. A worker that woke up late names an older fence. What the receiver
-- really said, only this exporter can know.
CREATE POLICY exporter ON public.export_ack AS RESTRICTIVE FOR INSERT WITH CHECK (
    public.holds_relation('billing') AND EXISTS (
        SELECT FROM public.job_lease j
        WHERE (j.operator_id, j.site_id, j.entity_key, j.job_key)
              = (export_ack.operator_id, export_ack.site_id,
                 coalesce(export_ack.entity_id::text, 'site'),
                 'export:' || export_ack.line_id)
          AND j.taken_by::text = current_setting('care.principal_id', true)
          AND j.fence::text = current_setting('care.job_fence', true)
          AND j.finished_at IS NULL AND j.lease_until > clock_timestamp()));

CREATE OR REPLACE FUNCTION public.check_follow_up() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    scope_key text := coalesce(NEW.entity_id::text, 'site');
    original uuid;
    last public.follow_up;
BEGIN
    SELECT b.booking_id INTO original FROM public.incident_booking b
    WHERE (b.operator_id, b.site_id, b.entity_key, b.id)
          = (NEW.operator_id, NEW.site_id, scope_key, NEW.link_id);
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Unknown follow-up' USING ERRCODE = 'DC060';
    END IF;
    IF NEW.state NOT IN ('open', 'proposed') AND NOT public.holds_relation('capture') THEN
        RAISE EXCEPTION 'Only the care team ends a follow-up' USING ERRCODE = '42501';
    END IF;
    -- Always in the same order, so that two moves cannot block each other.
    PERFORM public.lock_booking(NEW.operator_id, NEW.site_id, scope_key,
        least(original, NEW.replacement_id));
    PERFORM public.lock_booking(NEW.operator_id, NEW.site_id, scope_key,
        greatest(original, NEW.replacement_id));
    -- A new statement, so it sees everything that this waited for.
    SELECT f.* INTO last FROM public.follow_up f
    WHERE (f.operator_id, f.site_id, f.entity_key, f.link_id)
          = (NEW.operator_id, NEW.site_id, scope_key, NEW.link_id)
    ORDER BY f.revision DESC LIMIT 1;
    IF last.state NOT IN ('open', 'proposed') THEN
        RAISE EXCEPTION 'Already resolved' USING ERRCODE = 'DC062';
    ELSIF NEW.revision <> coalesce(last.revision, 0) + 1 THEN
        RAISE EXCEPTION 'Somebody changed it' USING ERRCODE = 'DC063';
    END IF;
    IF NEW.replacement_id IS NOT NULL THEN
        IF NOT EXISTS (
            SELECT FROM public.care_session s
            JOIN public.import_row r
              ON (r.operator_id, r.batch_id, r.line) = (s.operator_id, s.batch_id, s.line)
            JOIN public.care_session o
              ON (o.operator_id, o.site_id, o.entity_key, o.booking_id)
                 = (s.operator_id, s.site_id, s.entity_key, original)
            JOIN public.import_row q
              ON (q.operator_id, q.batch_id, q.line) = (o.operator_id, o.batch_id, o.line)
            WHERE (s.operator_id, s.site_id, s.entity_key, s.booking_id)
                  = (NEW.operator_id, NEW.site_id, scope_key, NEW.replacement_id)
              AND s.booking_id <> original AND s.patient_ref = o.patient_ref
              AND s.state NOT IN ('missed', 'cancelled')
              AND r.payload ->> 'service_date' = NEW.proposed_on::text
              AND r.payload ->> 'service_date' >= q.payload ->> 'service_date'
        ) OR EXISTS (
            SELECT FROM public.follow_up f
            WHERE (f.operator_id, f.site_id, f.entity_key, f.replacement_id, f.state)
                  = (NEW.operator_id, NEW.site_id, scope_key, NEW.replacement_id, 'rebooked')
        ) OR EXISTS (
            -- It was moved itself, so the patient does not come then. Without this,
            -- two bookings could replace each other.
            SELECT FROM public.follow_up f
            JOIN public.incident_booking b
              ON (b.operator_id, b.site_id, b.entity_key, b.id)
                 = (f.operator_id, f.site_id, f.entity_key, f.link_id)
            WHERE (b.operator_id, b.site_id, b.entity_key, b.booking_id)
                  = (NEW.operator_id, NEW.site_id, scope_key, NEW.replacement_id)
              AND f.state = 'rebooked'
        ) THEN
            RAISE EXCEPTION 'This booking replaces nothing' USING ERRCODE = 'DC065';
        END IF;
    END IF;
    RETURN NEW;
END
$$;

CREATE OR REPLACE FUNCTION public.check_digest() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    scope_key text := coalesce(NEW.entity_id::text, 'site');
    last integer;
BEGIN
    IF NOT public.holds_relation('manager') THEN
        RAISE EXCEPTION 'Not allowed to make reports' USING ERRCODE = '42501';
    END IF;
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

CREATE OR REPLACE FUNCTION public.digest_recipients() RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT DISTINCT a.principal_id FROM public.assignment a
    LEFT JOIN public.assignment original
      ON (original.operator_id, original.id) = (a.operator_id, a.delegated_from)
    LEFT JOIN public.cover_grant cover
      ON (cover.operator_id, cover.assignment_id) = (a.operator_id, a.id)
    WHERE public.scope_active()
      AND a.operator_id::text = current_setting('care.operator_id', true)
      AND a.site_id::text = current_setting('care.site_id', true)
      AND coalesce(a.entity_id::text, 'site') = current_setting('care.entity_id', true)
      AND a.relation = 'manager' AND a.revoked_at IS NULL
      AND a.starts_at <= statement_timestamp() AND statement_timestamp() < a.expires_at
      -- A substitute only while the cover lasts, as in scope_active.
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
          AND statement_timestamp() < cover.ends_at))
$$;

-- Whoever gets a task can also do it. A substitute can only while the cover lasts.
CREATE OR REPLACE FUNCTION public.works_here(person uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT public.scope_active() AND EXISTS (SELECT FROM public.assignment a
    LEFT JOIN public.assignment original
      ON (original.operator_id, original.id) = (a.operator_id, a.delegated_from)
    LEFT JOIN public.cover_grant cover
      ON (cover.operator_id, cover.assignment_id) = (a.operator_id, a.id)
    WHERE a.operator_id::text = current_setting('care.operator_id', true)
      AND a.site_id::text = current_setting('care.site_id', true)
      AND coalesce(a.entity_id::text, 'site') = current_setting('care.entity_id', true)
      AND a.principal_id = person AND a.revoked_at IS NULL
      AND a.starts_at <= statement_timestamp() AND statement_timestamp() < a.expires_at
      -- A substitute only while the cover lasts, as in scope_active.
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
          AND statement_timestamp() < cover.ends_at)))
$$;

-- A delivery lets somebody read a report, so it belongs to the moment the report is made.
CREATE FUNCTION public.check_digest_delivery() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.digest_revision d
        WHERE (d.operator_id, d.site_id, d.entity_key, d.id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.digest_id)
          AND d.actor_id = NEW.actor_id AND d.xmin = pg_current_xact_id()::xid
    ) THEN
        RAISE EXCEPTION 'A report is delivered when it is made' USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER digest_delivery_made BEFORE INSERT ON public.digest_delivery
    FOR EACH ROW EXECUTE FUNCTION public.check_digest_delivery();

CREATE FUNCTION public.digest_superseded(week date, seen integer) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT public.scope_active() AND EXISTS (
        SELECT FROM public.digest_revision d
        WHERE d.operator_id::text = current_setting('care.operator_id', true)
          AND d.site_id::text = current_setting('care.site_id', true)
          AND d.entity_key = current_setting('care.entity_id', true)
          AND d.week_start = week AND d.revision > seen)
$$;
REVOKE ALL ON FUNCTION public.digest_superseded(date, integer) FROM PUBLIC;

-- A manager sees what they made or got, and nothing from before their time.
-- The owner still sees every one, because `digest_superseded` runs as the owner.
CREATE POLICY own_read ON public.digest_revision AS RESTRICTIVE FOR SELECT USING (
    current_user = pg_get_userbyid(
        (SELECT relowner FROM pg_class WHERE oid = 'public.digest_revision'::regclass))
    OR public.holds_relation('manager') AND (
        actor_id::text = current_setting('care.principal_id', true) OR EXISTS (
            SELECT FROM public.digest_delivery i
            WHERE (i.operator_id, i.site_id, i.entity_key, i.digest_id)
                  = (digest_revision.operator_id, digest_revision.site_id,
                     digest_revision.entity_key, digest_revision.id)
              AND i.recipient_id::text = current_setting('care.principal_id', true))));
CREATE POLICY own_read ON public.digest_source AS RESTRICTIVE FOR SELECT USING (
    EXISTS (
        SELECT FROM public.digest_revision d
        WHERE (d.operator_id, d.site_id, d.entity_key, d.id)
              = (digest_source.operator_id, digest_source.site_id,
                 digest_source.entity_key, digest_source.digest_id)));
