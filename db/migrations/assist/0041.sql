-- What a reading service proposed for one photo or document. It is never a fact.
CREATE TABLE public.extraction (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN
        ('label', 'meter', 'receipt', 'stock_count', 'supplier_document')),
    -- Where the picture came from. The picture itself is not kept here.
    origin text NOT NULL CHECK (origin IN ('page', 'bot', 'evidence')),
    source_id uuid,
    fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
    schema_version integer NOT NULL CHECK (schema_version >= 1),
    model text NOT NULL CHECK (length(model) BETWEEN 1 AND 80),
    outcome text NOT NULL CHECK (outcome IN ('proposed', 'unreadable', 'unavailable')),
    -- Each field with its value and confidence. A field that is missing is null.
    fields jsonb NOT NULL CHECK (jsonb_typeof(fields) = 'object' AND length(fields::text) < 8000),
    took_ms integer NOT NULL CHECK (took_ms >= 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    CHECK ((origin = 'page') = (source_id IS NULL)),
    CHECK (outcome = 'proposed' OR fields = '{}'),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);
CREATE INDEX extraction_recent ON public.extraction
    (operator_id, site_id, entity_key, created_at DESC);

-- What a person made of it. Once, and with the values that the person confirmed.
CREATE TABLE public.extraction_review (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    extraction_id uuid NOT NULL,
    decision text NOT NULL CHECK (decision IN ('accepted', 'corrected', 'rejected')),
    fields jsonb NOT NULL CHECK (jsonb_typeof(fields) = 'object' AND length(fields::text) < 8000),
    edits integer NOT NULL CHECK (edits >= 0),
    -- The booked session that the person chose for a label.
    session_id uuid,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, extraction_id),
    CHECK ((decision = 'rejected') = (fields = '{}')),
    CHECK ((decision = 'corrected') = (edits > 0)),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, extraction_id) REFERENCES public.extraction
);
CREATE TRIGGER extraction_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.extraction
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER extraction_review_immutable
    BEFORE UPDATE OR DELETE OR TRUNCATE ON public.extraction_review
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();

-- The phones that may send photos to the bot. Numbers are kept as marks only.
CREATE TABLE public.bot_phone (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    number_mark text NOT NULL CHECK (number_mark ~ '^[0-9a-f]{64}$'),
    last_digits text NOT NULL CHECK (last_digits ~ '^[0-9]{3}$'),
    person_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    ended_at timestamptz,
    ended_by uuid,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    CHECK ((ended_at IS NULL) = (ended_by IS NULL)),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, person_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, ended_by) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);
-- One number belongs to one person at one place.
CREATE UNIQUE INDEX bot_phone_active ON public.bot_phone (operator_id, number_mark)
    WHERE ended_at IS NULL;

-- Every message once, with what the bot decided before it asked any service.
CREATE TABLE public.bot_message (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    number_mark text NOT NULL CHECK (number_mark ~ '^[0-9a-f]{64}$'),
    phone_id uuid,
    outcome text NOT NULL CHECK (outcome IN
        ('admitted', 'unknown_sender', 'ended_sender', 'over_limit', 'group_message')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    CHECK (outcome <> 'admitted' OR phone_id IS NOT NULL),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_key, phone_id) REFERENCES public.bot_phone
);
CREATE INDEX bot_message_hour ON public.bot_message
    (operator_id, site_id, entity_key, number_mark, created_at) WHERE outcome = 'admitted';
CREATE TRIGGER bot_message_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.bot_message
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();

-- Five photos in any hour for each number. The database counts, whoever asks.
CREATE FUNCTION public.check_bot_message() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    NEW.created_at := clock_timestamp();
    IF NEW.outcome <> 'admitted' THEN
        RETURN NEW;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(NEW.operator_id::text || NEW.number_mark, 41));
    IF NOT EXISTS (
        SELECT FROM public.bot_phone p
        WHERE (p.operator_id, p.site_id, p.id, p.number_mark)
              = (NEW.operator_id, NEW.site_id, NEW.phone_id, NEW.number_mark)
          AND p.ended_at IS NULL
    ) THEN
        RAISE EXCEPTION 'This phone may not send photos' USING ERRCODE = 'DC148';
    ELSIF (
        SELECT count(*) FROM public.bot_message m
        WHERE (m.operator_id, m.number_mark, m.outcome)
              = (NEW.operator_id, NEW.number_mark, 'admitted')
          AND m.created_at > NEW.created_at - interval '1 hour'
    ) >= 5 THEN
        RAISE EXCEPTION 'Five photos in one hour are the limit' USING ERRCODE = 'DC149';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER bot_message_limit BEFORE INSERT ON public.bot_message
    FOR EACH ROW EXECUTE FUNCTION public.check_bot_message();

CREATE FUNCTION public.check_bot_phone() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE changing text[] := '{ended_at,ended_by,entity_key}';
BEGIN
    IF OLD.ended_at IS NOT NULL OR NEW.ended_at IS NULL
        OR to_jsonb(NEW) - changing <> to_jsonb(OLD) - changing THEN
        RAISE EXCEPTION 'A phone can only be ended, and only once' USING ERRCODE = '23514';
    END IF;
    NEW.ended_at := clock_timestamp();
    RETURN NEW;
END
$$;
CREATE TRIGGER bot_phone_end BEFORE UPDATE ON public.bot_phone
    FOR EACH ROW EXECUTE FUNCTION public.check_bot_phone();
CREATE TRIGGER bot_phone_kept BEFORE DELETE OR TRUNCATE ON public.bot_phone
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
REVOKE ALL ON FUNCTION public.check_bot_message(), public.check_bot_phone() FROM PUBLIC;
