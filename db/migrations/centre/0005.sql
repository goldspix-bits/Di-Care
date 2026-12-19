-- The disposable lab seeds these decisions. No runtime clearance grants.
CREATE TABLE public.centre_loop (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    loop_id uuid NOT NULL,
    version bigint NOT NULL CHECK (version > 0),
    status text NOT NULL DEFAULT 'unknown' CHECK (status IN ('unknown', 'held', 'released')),
    policy_id uuid CHECK (policy_id <> '00000000-0000-0000-0000-000000000000'),
    released_at timestamptz CHECK (isfinite(released_at)),
    release_until timestamptz CHECK (isfinite(release_until)),
    confirmed_version bigint CHECK (confirmed_version > 0 AND confirmed_version <= version),
    confirmed_at timestamptz CHECK (isfinite(confirmed_at)),
    confirmed_until timestamptz CHECK (isfinite(confirmed_until)),
    PRIMARY KEY (operator_id, site_id, entity_key, loop_id),
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);

CREATE FUNCTION public.advance_loop_version() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.version <= OLD.version THEN
        RAISE EXCEPTION 'Loop revision must advance' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER advancing_revision BEFORE UPDATE ON public.centre_loop
    FOR EACH ROW EXECUTE FUNCTION public.advance_loop_version();

CREATE TABLE public.centre_station (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    station_id uuid NOT NULL,
    loop_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, station_id),
    FOREIGN KEY (operator_id, site_id, entity_key, loop_id)
        REFERENCES public.centre_loop (operator_id, site_id, entity_key, loop_id)
);
