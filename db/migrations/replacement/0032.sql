-- A dialyzer that clots or leaks is replaced during the session. Both units stay
-- linked to it: the first use names none, and each later one names the use it replaced.
ALTER TABLE public.serial_use
    ADD COLUMN replaces uuid,
    ADD COLUMN replaced_reason text CHECK (replaced_reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    ADD CONSTRAINT replacement_explained CHECK ((replaces IS NULL) = (replaced_reason IS NULL)),
    ADD CONSTRAINT replacement_of FOREIGN KEY (operator_id, site_id, entity_key, replaces)
        REFERENCES public.serial_use;
DO $$
DECLARE rule text;
BEGIN
    SELECT c.conname INTO STRICT rule FROM pg_constraint c
    WHERE c.conrelid = 'public.serial_use'::regclass AND c.contype = 'u'
      AND (SELECT array_agg(a.attname::text ORDER BY a.attname) FROM pg_attribute a
           WHERE a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey))
          = ARRAY['entity_key', 'operator_id', 'session_id', 'site_id'];
    EXECUTE format('ALTER TABLE public.serial_use DROP CONSTRAINT %I', rule);
END
$$;
CREATE UNIQUE INDEX serial_use_first ON public.serial_use
    (operator_id, site_id, entity_key, session_id) WHERE replaces IS NULL;
CREATE UNIQUE INDEX serial_use_replaced_once ON public.serial_use
    (operator_id, site_id, entity_key, replaces) WHERE replaces IS NOT NULL;

-- Each accepted use has its claim, so a session can now have several of them too.
DROP INDEX public.serial_claim_session;
CREATE INDEX serial_claim_session ON public.serial_claim
    (operator_id, site_id, entity_key, session_id) WHERE decision = 'accepted';

CREATE FUNCTION public.check_replacement() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.serial_use u
        WHERE (u.operator_id, u.site_id, u.entity_key, u.id, u.session_id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.replaces, NEW.session_id)
    ) OR EXISTS (
        SELECT FROM public.serial_use u
        WHERE (u.operator_id, u.site_id, u.entity_key, u.session_id, u.serial_id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.session_id, NEW.serial_id)
    ) THEN
        RAISE EXCEPTION 'A replacement needs another dialyzer of the same session'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER serial_use_replacement BEFORE INSERT ON public.serial_use
    FOR EACH ROW WHEN (NEW.replaces IS NOT NULL) EXECUTE FUNCTION public.check_replacement();
