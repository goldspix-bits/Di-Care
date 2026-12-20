CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE public.service_rate (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid NOT NULL,
    setting_code text NOT NULL CHECK (setting_code ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$'),
    payer_code text NOT NULL CHECK (payer_code ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$'),
    contract_code text NOT NULL CHECK (contract_code ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$'),
    package_code text NOT NULL CHECK (package_code ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$'),
    service_code text NOT NULL CHECK (service_code ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$'),
    effective_from date NOT NULL CHECK (isfinite(effective_from)),
    effective_until date CHECK (isfinite(effective_until) AND effective_until > effective_from),
    effective_dates daterange GENERATED ALWAYS AS (
        daterange(effective_from, effective_until, '[)')
    ) STORED,
    amount_minor bigint NOT NULL CHECK (amount_minor >= 0),
    currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    rate_revision uuid NOT NULL,
    mapping_revision uuid NOT NULL,
    package_version integer NOT NULL CHECK (package_version > 0),
    disposition text NOT NULL CHECK (disposition IN ('FIRST', 'REPEAT', 'BYO')),
    PRIMARY KEY (operator_id, rate_revision),
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    EXCLUDE USING gist (
        operator_id WITH =, site_id WITH =, entity_id WITH =, setting_code WITH =,
        payer_code WITH =, contract_code WITH =, package_code WITH =, service_code WITH =,
        effective_dates WITH &&
    )
);

ALTER TABLE public.service_rate ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.service_rate FORCE ROW LEVEL SECURITY;
CREATE POLICY scoped_rate ON public.service_rate FOR SELECT USING (
    (SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND entity_id::text = current_setting('care.entity_id', true)
);
CREATE POLICY fixture_seed ON public.service_rate FOR INSERT WITH CHECK (
    current_user = pg_get_userbyid(
        (SELECT relowner FROM pg_class WHERE oid = 'public.service_rate'::regclass)
    )
);

CREATE FUNCTION public.reject_service_rate_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'Approved service rates are immutable' USING ERRCODE = '55000';
END
$$;

CREATE TRIGGER service_rate_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.service_rate
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_service_rate_change();
