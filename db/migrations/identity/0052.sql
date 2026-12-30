-- Access ends with the role it was decided for, and a device proves which one it is.

CREATE OR REPLACE FUNCTION public.scope_active() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT EXISTS (
        SELECT 1 FROM public.assignment a
        LEFT JOIN public.assignment original
          ON (original.operator_id, original.id) = (a.operator_id, a.delegated_from)
        LEFT JOIN public.cover_grant cover
          ON (cover.operator_id, cover.assignment_id) = (a.operator_id, a.id)
        WHERE a.operator_id::text = current_setting('care.operator_id', true)
          AND a.id::text = current_setting('care.assignment_id', true)
          AND a.principal_id::text = current_setting('care.principal_id', true)
          AND a.site_id::text = current_setting('care.site_id', true)
          AND coalesce(a.entity_id::text, 'site') = current_setting('care.entity_id', true)
          -- The role that the application decided for. Without one, only the scope counts.
          AND coalesce(nullif(current_setting('care.relation', true), ''), a.relation)
              = a.relation
          AND (coalesce(current_setting('care.policy_model', true), '') = '' OR EXISTS (
              SELECT FROM public.policy_binding b
              WHERE (b.operator_id, b.assignment_id, b.relation)
                    = (a.operator_id, a.id, a.relation)
                AND b.sync_state = 'synced'
                AND b.model_version = current_setting('care.policy_model', true)))
          AND a.revoked_at IS NULL
          AND a.starts_at <= statement_timestamp() AND statement_timestamp() < a.expires_at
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
              AND statement_timestamp() < cover.ends_at
          ))
    )
$$;

-- SHA-256 of the secret of the device. Never the secret.
ALTER TABLE public.sync_device ADD COLUMN proof_hash text
    CHECK (proof_hash ~ '^[0-9a-f]{64}$');

CREATE FUNCTION public.keep_device_proof() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    NEW.proof_hash := nullif(current_setting('care.device_proof_hash', true), '');
    RETURN NEW;
END
$$;
CREATE TRIGGER sync_device_proof BEFORE INSERT ON public.sync_device
    FOR EACH ROW EXECUTE FUNCTION public.keep_device_proof();

CREATE OR REPLACE FUNCTION public.check_sync_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    old_row jsonb := to_jsonb(OLD);
    new_row jsonb := to_jsonb(NEW);
    may_change text[];
    allowed boolean;
BEGIN
    IF TG_TABLE_NAME = 'sync_device' THEN
        may_change := '{revoked_at,revoked_event_id}';
        allowed := old_row ->> 'revoked_at' IS NULL AND new_row ->> 'revoked_at' IS NOT NULL;
        IF old_row ->> 'proof_hash' IS NULL AND new_row ->> 'proof_hash' IS NOT NULL THEN
            -- Once, for a device from before it had to prove itself.
            may_change := '{proof_hash}';
            allowed := true;
        END IF;
    ELSIF TG_TABLE_NAME = 'sync_result' THEN
        may_change := '{status,reason,settled_at}';
        allowed := old_row ->> 'status' = 'received' AND new_row ->> 'status' <> 'received';
    ELSE
        may_change := '{fence,attempt,lease_until,finished_at,entity_key}';
        allowed := old_row ->> 'finished_at' IS NULL
            AND (new_row ->> 'fence')::bigint >= (old_row ->> 'fence')::bigint;
    END IF;
    IF allowed AND new_row - may_change = old_row - may_change THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'This change of a device or job record is not allowed'
        USING ERRCODE = '23514';
END
$$;

-- Null if this place has no such device. The first proof of an older device stays with it.
CREATE FUNCTION public.device_proven(device uuid, proof text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    given text := encode(sha256(convert_to(nullif(proof, ''), 'UTF8')), 'hex');
    known public.sync_device;
BEGIN
    IF NOT public.scope_active() THEN
        RETURN NULL;
    END IF;
    SELECT d.* INTO known FROM public.sync_device d
    WHERE d.operator_id::text = current_setting('care.operator_id', true)
      AND d.site_id::text = current_setting('care.site_id', true)
      AND coalesce(d.entity_id::text, 'site') = current_setting('care.entity_id', true)
      AND d.device_id = device;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    IF known.proof_hash IS NULL AND given IS NOT NULL AND known.revoked_at IS NULL THEN
        UPDATE public.sync_device d SET proof_hash = given
        WHERE (d.operator_id, d.device_id) = (known.operator_id, device)
          AND d.proof_hash IS NULL;
        -- A new statement, so it sees who was faster.
        SELECT d.* INTO known FROM public.sync_device d
        WHERE (d.operator_id, d.device_id) = (known.operator_id, device);
    END IF;
    RETURN known.proof_hash IS NOT DISTINCT FROM given
        OR known.proof_hash IS NULL AND known.revoked_at IS NOT NULL;
END
$$;
REVOKE ALL ON FUNCTION public.device_proven(uuid, text) FROM PUBLIC;
