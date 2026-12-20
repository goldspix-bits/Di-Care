CREATE TABLE public.stock_item (
 operator_id uuid NOT NULL, site_id uuid NOT NULL, entity_id uuid,
 entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
 id uuid NOT NULL, code text NOT NULL CHECK (code <> ''), base_unit text NOT NULL CHECK (base_unit <> ''),
 created_at timestamptz NOT NULL DEFAULT now(), actor_id uuid NOT NULL,
 PRIMARY KEY (operator_id,site_id,entity_key,id), UNIQUE (operator_id,site_id,entity_key,code),
 FOREIGN KEY (operator_id,site_id) REFERENCES public.site,
 FOREIGN KEY (operator_id,site_id,entity_id) REFERENCES public.site_entity
);
CREATE TABLE public.unit_conversion (
 operator_id uuid NOT NULL,site_id uuid NOT NULL,entity_key text NOT NULL,id uuid NOT NULL,
 item_id uuid NOT NULL,revision integer NOT NULL CHECK (revision>0),from_unit text NOT NULL,
 factor numeric(20,6) NOT NULL CHECK (factor>0),created_at timestamptz NOT NULL DEFAULT now(),actor_id uuid NOT NULL,
 PRIMARY KEY(operator_id,site_id,entity_key,id), UNIQUE(operator_id,site_id,entity_key,item_id,revision,from_unit),
 UNIQUE(operator_id,site_id,entity_key,id,item_id),
 FOREIGN KEY(operator_id,site_id,entity_key,item_id) REFERENCES public.stock_item(operator_id,site_id,entity_key,id)
);
CREATE TABLE public.goods_receipt (
 operator_id uuid NOT NULL,site_id uuid NOT NULL,entity_id uuid,
 entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text,'site')) STORED,
 id uuid NOT NULL,source text NOT NULL,external_ref text NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),actor_id uuid NOT NULL,
 PRIMARY KEY(operator_id,site_id,entity_key,id),UNIQUE(operator_id,site_id,entity_key,source,external_ref),
 FOREIGN KEY(operator_id,site_id) REFERENCES public.site,
 FOREIGN KEY(operator_id,site_id,entity_id) REFERENCES public.site_entity
);
CREATE TABLE public.receipt_line (
 operator_id uuid NOT NULL,site_id uuid NOT NULL,entity_key text NOT NULL,id uuid NOT NULL,
 receipt_id uuid NOT NULL,line integer NOT NULL CHECK(line>0),item_id uuid NOT NULL,conversion_id uuid NOT NULL,
 input_qty numeric(20,6) NOT NULL CHECK(input_qty>0),base_qty numeric(20,6) NOT NULL CHECK(base_qty>0),
 created_at timestamptz NOT NULL DEFAULT now(),actor_id uuid NOT NULL,
 PRIMARY KEY(operator_id,site_id,entity_key,id),UNIQUE(operator_id,site_id,entity_key,receipt_id,line),
 UNIQUE(operator_id,site_id,entity_key,id,item_id),
 FOREIGN KEY(operator_id,site_id,entity_key,receipt_id) REFERENCES public.goods_receipt,
 FOREIGN KEY(operator_id,site_id,entity_key,item_id) REFERENCES public.stock_item,
 FOREIGN KEY(operator_id,site_id,entity_key,conversion_id,item_id) REFERENCES public.unit_conversion(operator_id,site_id,entity_key,id,item_id)
);
CREATE FUNCTION public.check_receipt_conversion() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE expected numeric;
BEGIN
 SELECT NEW.input_qty*factor INTO expected FROM public.unit_conversion
 WHERE operator_id=NEW.operator_id AND site_id=NEW.site_id AND entity_key=NEW.entity_key AND id=NEW.conversion_id AND item_id=NEW.item_id;
 IF expected IS NULL OR expected<>NEW.base_qty OR expected<>round(expected,6) THEN
 RAISE EXCEPTION 'Lossy or incorrect receipt conversion'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER receipt_conversion BEFORE INSERT ON public.receipt_line FOR EACH ROW EXECUTE FUNCTION public.check_receipt_conversion();
CREATE FUNCTION public.reject_catalogue_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'Catalogue facts are immutable' USING ERRCODE='55000'; END $$;
CREATE TABLE public.stock_lot (
 operator_id uuid NOT NULL,site_id uuid NOT NULL,entity_key text NOT NULL,id uuid NOT NULL,item_id uuid NOT NULL,
 lot_code text NOT NULL CHECK(lot_code<>''),expiry date,created_at timestamptz NOT NULL DEFAULT now(),actor_id uuid NOT NULL,
 PRIMARY KEY(operator_id,site_id,entity_key,id),UNIQUE(operator_id,site_id,entity_key,item_id,lot_code),
 UNIQUE(operator_id,site_id,entity_key,id,item_id),
 FOREIGN KEY(operator_id,site_id,entity_key,item_id) REFERENCES public.stock_item
);
CREATE TABLE public.lot_receipt (
 operator_id uuid NOT NULL,site_id uuid NOT NULL,entity_key text NOT NULL,id uuid NOT NULL,
 line_id uuid NOT NULL,item_id uuid NOT NULL,lot_id uuid NOT NULL,qty numeric(20,6) NOT NULL CHECK(qty>0),
 created_at timestamptz NOT NULL DEFAULT now(),actor_id uuid NOT NULL,
 PRIMARY KEY(operator_id,site_id,entity_key,id),UNIQUE(operator_id,site_id,entity_key,line_id,lot_id),
 UNIQUE(operator_id,site_id,entity_key,id,lot_id),
 FOREIGN KEY(operator_id,site_id,entity_key,line_id,item_id) REFERENCES public.receipt_line(operator_id,site_id,entity_key,id,item_id),
 FOREIGN KEY(operator_id,site_id,entity_key,lot_id,item_id) REFERENCES public.stock_lot(operator_id,site_id,entity_key,id,item_id)
);
CREATE FUNCTION public.check_lot_allocation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE allowed numeric; allocated numeric;
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended(NEW.operator_id::text||NEW.site_id::text||NEW.entity_key||NEW.line_id::text,0));
 SELECT base_qty INTO allowed FROM public.receipt_line WHERE operator_id=NEW.operator_id
 AND site_id=NEW.site_id AND entity_key=NEW.entity_key AND id=NEW.line_id;
 SELECT coalesce(sum(qty),0) INTO allocated FROM public.lot_receipt WHERE operator_id=NEW.operator_id
 AND site_id=NEW.site_id AND entity_key=NEW.entity_key AND line_id=NEW.line_id;
 IF allowed IS NULL OR allocated+NEW.qty>allowed THEN RAISE EXCEPTION 'Lot allocation exceeds receipt'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER lot_allocation BEFORE INSERT ON public.lot_receipt FOR EACH ROW EXECUTE FUNCTION public.check_lot_allocation();
CREATE TABLE public.serial_unit (
 operator_id uuid NOT NULL,site_id uuid NOT NULL,entity_id uuid,
 entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text,'site')) STORED,
 id uuid NOT NULL,serial text NOT NULL,normalized_serial text GENERATED ALWAYS AS (upper(btrim(serial))) STORED,
 lot_id uuid,lot_receipt_id uuid,owner text NOT NULL CHECK(owner IN ('OPERATOR','BYO')),
 patient_ref uuid,provenance_ref text,issued_at timestamptz NOT NULL DEFAULT now(),issued_location text NOT NULL,
 max_uses integer NOT NULL CHECK(max_uses>0),state text NOT NULL DEFAULT 'AVAILABLE',version bigint NOT NULL DEFAULT 0,
 created_at timestamptz NOT NULL DEFAULT now(),actor_id uuid NOT NULL,
 PRIMARY KEY(operator_id,site_id,entity_key,id),UNIQUE(operator_id,normalized_serial),
 CHECK(serial ~ '^[A-Z0-9][A-Z0-9_.-]*$'),
 CHECK ((owner='OPERATOR' AND lot_id IS NOT NULL AND lot_receipt_id IS NOT NULL AND issued_location='WAREHOUSE') OR
        (owner='BYO' AND lot_id IS NULL AND lot_receipt_id IS NULL AND patient_ref IS NOT NULL AND provenance_ref IS NOT NULL AND btrim(provenance_ref)<>'')),
 FOREIGN KEY(operator_id,site_id) REFERENCES public.site,
 FOREIGN KEY(operator_id,site_id,entity_id) REFERENCES public.site_entity,
 FOREIGN KEY(operator_id,site_id,entity_key,lot_receipt_id,lot_id) REFERENCES public.lot_receipt(operator_id,site_id,entity_key,id,lot_id)
);
CREATE FUNCTION public.check_warehouse_label() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE capacity numeric; used bigint;
BEGIN
 IF NOT public.scope_active() OR NEW.actor_id::text<>current_setting('care.principal_id',true)
 THEN RAISE EXCEPTION 'Scope required' USING ERRCODE='42501'; END IF;
 IF NEW.owner='OPERATOR' AND NOT EXISTS (
 SELECT 1 FROM public.assignment a WHERE a.operator_id=NEW.operator_id
 AND a.site_id=NEW.site_id AND a.principal_id=NEW.actor_id
 AND a.entity_id IS NOT DISTINCT FROM NEW.entity_id
 AND a.relation='warehouse' AND a.revoked_at IS NULL AND a.delegated_from IS NULL
 AND a.starts_at<=statement_timestamp() AND a.expires_at>statement_timestamp()
 ) THEN RAISE EXCEPTION 'Warehouse assignment required' USING ERRCODE='42501'; END IF;
 IF NEW.owner='OPERATOR' THEN
 PERFORM pg_advisory_xact_lock(hashtextextended(NEW.operator_id::text||NEW.site_id::text||coalesce(NEW.entity_id::text,'site')||NEW.lot_receipt_id::text,0));
 SELECT qty INTO capacity FROM public.lot_receipt WHERE operator_id=NEW.operator_id
 AND site_id=NEW.site_id AND entity_key=coalesce(NEW.entity_id::text,'site') AND id=NEW.lot_receipt_id;
 SELECT count(*) INTO used FROM public.serial_unit WHERE operator_id=NEW.operator_id
 AND site_id=NEW.site_id AND entity_key=coalesce(NEW.entity_id::text,'site') AND lot_receipt_id=NEW.lot_receipt_id;
 IF capacity IS NULL OR used+1>capacity THEN RAISE EXCEPTION 'Serial labels exceed receipt quantity' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER warehouse_label BEFORE INSERT ON public.serial_unit FOR EACH ROW EXECUTE FUNCTION public.check_warehouse_label();
CREATE TABLE public.kit_recipe (
 operator_id uuid NOT NULL,site_id uuid NOT NULL,entity_id uuid,
 entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text,'site')) STORED,
 id uuid NOT NULL,code text NOT NULL,revision integer NOT NULL CHECK(revision>0),
 created_at timestamptz NOT NULL DEFAULT now(),actor_id uuid NOT NULL,
 PRIMARY KEY(operator_id,site_id,entity_key,id),UNIQUE(operator_id,site_id,entity_key,code,revision),
 FOREIGN KEY(operator_id,site_id) REFERENCES public.site,FOREIGN KEY(operator_id,site_id,entity_id) REFERENCES public.site_entity
);
CREATE TABLE public.recipe_component (
 operator_id uuid NOT NULL,site_id uuid NOT NULL,entity_key text NOT NULL,id uuid NOT NULL,
 recipe_id uuid NOT NULL,line integer NOT NULL CHECK(line>0),item_id uuid NOT NULL,qty numeric(20,6) NOT NULL CHECK(qty>0),
 created_at timestamptz NOT NULL DEFAULT now(),actor_id uuid NOT NULL,
 PRIMARY KEY(operator_id,site_id,entity_key,id),UNIQUE(operator_id,site_id,entity_key,recipe_id,line),
 FOREIGN KEY(operator_id,site_id,entity_key,recipe_id) REFERENCES public.kit_recipe,
 FOREIGN KEY(operator_id,site_id,entity_key,item_id) REFERENCES public.stock_item
);
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['stock_item','unit_conversion','goods_receipt','receipt_line','stock_lot','lot_receipt','serial_unit','kit_recipe','recipe_component'] LOOP
 EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY',t);
 EXECUTE format('CREATE POLICY scoped_catalogue ON public.%I FOR ALL USING (public.scope_active() AND operator_id::text=current_setting(''care.operator_id'',true) AND site_id::text=current_setting(''care.site_id'',true) AND entity_key=current_setting(''care.entity_id'',true)) WITH CHECK (public.scope_active() AND operator_id::text=current_setting(''care.operator_id'',true) AND site_id::text=current_setting(''care.site_id'',true) AND entity_key=current_setting(''care.entity_id'',true) AND actor_id::text=current_setting(''care.principal_id'',true))',t);
 END LOOP;
END $$;
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['stock_item','unit_conversion','goods_receipt','receipt_line','stock_lot','lot_receipt','serial_unit','kit_recipe','recipe_component'] LOOP
 EXECUTE format('CREATE TRIGGER immutable_catalogue BEFORE UPDATE OR DELETE ON public.%I FOR EACH ROW EXECUTE FUNCTION public.reject_catalogue_change()',t);
 END LOOP;
END $$;
CREATE POLICY catalogue_owner_read ON public.lot_receipt FOR SELECT USING (current_user=pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid='public.lot_receipt'::regclass)));
CREATE POLICY catalogue_owner_read ON public.serial_unit FOR SELECT USING (current_user=pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid='public.serial_unit'::regclass)));
