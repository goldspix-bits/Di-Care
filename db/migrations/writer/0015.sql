-- An open hold blocks its loop. The application can only add one. Closing it
-- needs an accepted release event, which no route can record yet.
CREATE TABLE public.loop_hold (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    -- The accepted event that reported it. The device chose this identifier.
    id uuid NOT NULL,
    loop_id uuid NOT NULL,
    policy_version text NOT NULL CHECK (policy_version ~ '^[A-Za-z0-9._-]{1,64}$'),
    opened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    release_event_id uuid CHECK (release_event_id <> id),
    PRIMARY KEY (operator_id, id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, release_event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, loop_id) REFERENCES public.centre_loop
);
CREATE INDEX loop_hold_open ON public.loop_hold (operator_id, site_id, entity_key, loop_id)
    WHERE release_event_id IS NULL;

CREATE FUNCTION public.check_hold_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF OLD.release_event_id IS NULL AND NEW.release_event_id IS NOT NULL
            AND (OLD.operator_id, OLD.site_id, OLD.id, OLD.loop_id, OLD.policy_version,
                 OLD.opened_at, OLD.actor_id)
              = (NEW.operator_id, NEW.site_id, NEW.id, NEW.loop_id, NEW.policy_version,
                 NEW.opened_at, NEW.actor_id)
            AND OLD.entity_id IS NOT DISTINCT FROM NEW.entity_id THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'A hold can only be closed once' USING ERRCODE = '23514';
END
$$;
CREATE TRIGGER hold_change BEFORE UPDATE OR DELETE ON public.loop_hold
    FOR EACH ROW EXECUTE FUNCTION public.check_hold_change();
CREATE TRIGGER hold_truncate BEFORE TRUNCATE ON public.loop_hold
    FOR EACH STATEMENT EXECUTE FUNCTION public.check_hold_change();

-- The one device that writes for a loop, if the site designated one. Without a
-- current lease, that device may hold a reading that nobody else can see.
CREATE TABLE public.writer_contact (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    loop_id uuid NOT NULL,
    device_id uuid NOT NULL CHECK (device_id <> '00000000-0000-0000-0000-000000000000'),
    -- Counted by the device, so that a delayed report cannot renew the lease.
    sequence bigint NOT NULL DEFAULT 0 CHECK (sequence >= 0),
    -- Events still waiting on the device.
    pending integer NOT NULL DEFAULT 0 CHECK (pending >= 0),
    last_seen_at timestamptz,
    lease_until timestamptz,
    PRIMARY KEY (operator_id, site_id, entity_key, loop_id),
    FOREIGN KEY (operator_id, site_id, entity_key, loop_id) REFERENCES public.centre_loop
);

CREATE FUNCTION public.set_writer_lease() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    seen timestamptz := clock_timestamp();
BEGIN
    IF TG_OP = 'INSERT' OR NEW.device_id IS DISTINCT FROM OLD.device_id THEN
        NEW.sequence := 0;
        NEW.pending := 0;
        NEW.last_seen_at := NULL;
        NEW.lease_until := NULL;
        RETURN NEW;
    END IF;
    IF NEW.sequence <= OLD.sequence THEN
        RAISE EXCEPTION 'Writer contact must advance' USING ERRCODE = '23514';
    END IF;
    NEW.last_seen_at := seen;
    NEW.lease_until := CASE WHEN NEW.pending = 0 THEN seen + interval '30 seconds' ELSE seen END;
    RETURN NEW;
END
$$;
CREATE TRIGGER writer_lease BEFORE INSERT OR UPDATE ON public.writer_contact
    FOR EACH ROW EXECUTE FUNCTION public.set_writer_lease();

-- Every start passes here, whichever code asks for it. Holds and contact take
-- the loop row exclusively, so the checks after this lock see their result.
CREATE FUNCTION public.check_start_blocks() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    target uuid;
BEGIN
    SELECT s.loop_id INTO target
    FROM public.centre_station s
    JOIN public.centre_loop l USING (operator_id, site_id, entity_key, loop_id)
    WHERE (s.operator_id, s.site_id, s.entity_key, s.station_id)
          = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.station_id)
    FOR SHARE OF s, l;
    IF target IS NULL THEN
        RAISE EXCEPTION 'The station has no loop' USING ERRCODE = 'DC002';
    END IF;
    IF EXISTS (
        SELECT FROM public.loop_hold h
        WHERE (h.operator_id, h.site_id, h.entity_key, h.loop_id)
              = (NEW.operator_id, NEW.site_id, NEW.entity_key, target)
          AND h.release_event_id IS NULL
    ) THEN
        RAISE EXCEPTION 'The loop is held' USING ERRCODE = 'DC001';
    END IF;
    IF EXISTS (
        SELECT FROM public.writer_contact w
        WHERE (w.operator_id, w.site_id, w.entity_key, w.loop_id)
              = (NEW.operator_id, NEW.site_id, NEW.entity_key, target)
          AND (w.lease_until > clock_timestamp()) IS NOT TRUE
    ) THEN
        RAISE EXCEPTION 'The loop writer is out of contact' USING ERRCODE = 'DC002';
    END IF;
    RETURN NULL;
END
$$;
CREATE TRIGGER start_blocks AFTER UPDATE ON public.care_session
    FOR EACH ROW WHEN (NEW.state = 'started' AND OLD.state <> 'started')
    EXECUTE FUNCTION public.check_start_blocks();
