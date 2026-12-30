-- Move sealed files to another key, and record each move.
CREATE TABLE public.key_change (
    operator_id uuid NOT NULL REFERENCES public.operator,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    -- The name of the key, never the key.
    key_name text NOT NULL CHECK (key_name ~ '^[a-z0-9][a-z0-9-]{0,31}$'),
    kind text NOT NULL CHECK (kind IN ('reference', 'file')),
    sealed integer NOT NULL CHECK (sealed > 0),
    account text NOT NULL DEFAULT session_user,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (operator_id, id)
);
-- Only the account that maintains the tables reads or writes this.
ALTER TABLE public.key_change ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.key_change FORCE ROW LEVEL SECURITY;
CREATE TRIGGER key_change_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.key_change
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();

-- A file stays as it is. Only its seal can change, and never back to an open file.
CREATE FUNCTION public.check_new_seal() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    -- The entity key is computed from the entity, and still empty here.
    IF to_jsonb(NEW) - '{body,entity_key}'::text[]
            IS DISTINCT FROM to_jsonb(OLD) - '{body,entity_key}'::text[]
        OR substring(NEW.body FROM 1 FOR 7) <> convert_to('enc:v1:', 'UTF8') THEN
        RAISE EXCEPTION 'Only the seal of a file can change' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END
$$;
DROP TRIGGER evidence_file_immutable ON public.evidence_file;
CREATE TRIGGER evidence_file_immutable BEFORE DELETE OR TRUNCATE
    ON public.evidence_file
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER evidence_file_seal BEFORE UPDATE ON public.evidence_file
    FOR EACH ROW EXECUTE FUNCTION public.check_new_seal();
