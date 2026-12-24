"""The first centre of an operator, and what stands in a centre."""

from decimal import Decimal
from typing import Annotated
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Connection, text

Name = Annotated[str, Field(pattern=r"^\S(.{0,58}\S)?$")]
Code = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")]
Kind = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Unit = Annotated[str, Field(pattern=r"^[A-Za-z0-9%/._-]{1,16}$")]
Minutes = Annotated[int, Field(ge=1, le=1440)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Limit(Model):
    """A limit that the site approved. The product knows none of its own."""

    kind: Kind
    unit: Unit
    maximum: Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]
    max_age_minutes: Minutes


class Loop(Model):
    name: Name
    release_minutes: Minutes
    limits: Annotated[tuple[Limit, ...], Field(min_length=1)]
    stations: Annotated[tuple[Name, ...], Field(min_length=1)]


class Meter(Model):
    name: Name
    kind: Kind
    unit: Unit
    cumulative: bool = True


class Kit(Model):
    code: Code
    items: Annotated[
        dict[str, Annotated[Decimal, Field(gt=0, allow_inf_nan=False)]],
        Field(min_length=1),
    ]


class Centre(Model):
    site_code: Code
    region_code: Code
    timezone: str
    entity_code: Code
    loops: tuple[Loop, ...] = ()
    meters: tuple[Meter, ...] = ()
    kits: tuple[Kit, ...] = ()

    @model_validator(mode="after")
    def one_name_each(self) -> "Centre":
        names = [loop.name for loop in self.loops]
        names += [station for loop in self.loops for station in loop.stations]
        names += [meter.name for meter in self.meters]
        if len(set(names)) != len(names):
            raise ValueError("Give every loop, station and meter its own name")
        for loop in self.loops:
            if len({limit.kind for limit in loop.limits}) != len(loop.limits):
                raise ValueError("Give one limit for each kind of reading")
        return self


class NotPossible(RuntimeError):
    pass


def add_first_place(conn: Connection, centre: Centre) -> tuple[UUID, UUID, UUID]:
    """One installation has one operator here. Further places start on the screen."""
    conn.execute(text("LOCK TABLE public.operator IN SHARE ROW EXCLUSIVE MODE"))
    if conn.scalar(text("SELECT EXISTS (SELECT FROM public.operator)")):
        raise NotPossible("This installation has a first centre. Add others on screen")
    if not conn.scalar(
        text("SELECT EXISTS (SELECT FROM pg_timezone_names WHERE name = :zone)"),
        {"zone": centre.timezone},
    ):
        raise NotPossible("This time zone is not known. Use one like Asia/Kolkata")
    new = dict(operator=uuid4(), region=uuid4(), site=uuid4(), entity=uuid4())
    for sql in (
        "INSERT INTO public.operator (operator_id) VALUES (:operator)",
        """INSERT INTO public.region (operator_id, id, local_key)
           VALUES (:operator, :region, :region_code)""",
        """INSERT INTO public.site (operator_id, id, region_id, local_key, timezone)
           VALUES (:operator, :site, :region, :site_code, :timezone)""",
        """INSERT INTO public.billing_entity (operator_id, id, local_key)
           VALUES (:operator, :entity, :entity_code)""",
        "INSERT INTO public.site_entity VALUES (:operator, :site, :entity)",
    ):
        conn.execute(text(sql), {**new, **centre.model_dump(include=_CODES)})
    return new["operator"], new["site"], new["entity"]


_CODES = {"region_code", "site_code", "entity_code", "timezone"}


def equip(conn: Connection, centre: Centre) -> dict[str, int]:
    """Add what is missing, by name. What is there already never changes."""
    found = conn.execute(
        text("""SELECT s.operator_id, s.id AS site_id, e.id AS entity_id
                FROM public.site s
                JOIN public.site_entity m USING (operator_id)
                JOIN public.billing_entity e
                  ON (e.operator_id, e.id) = (m.operator_id, m.entity_id)
                WHERE m.site_id = s.id AND s.local_key = :site_code
                  AND e.local_key = :entity_code"""),
        centre.model_dump(include=_CODES),
    ).mappings()
    place = found.one_or_none()
    if place is None:
        raise NotPossible("There is no such site with this billing entity")
    at = dict(place)
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended('equip', 0))"),
    )
    names = {
        row.name: (row.asset_id, row.kind)
        for row in conn.execute(
            text("""SELECT name, asset_id, kind FROM public.asset_name
                    WHERE (operator_id, site_id, entity_id)
                          = (:operator_id, :site_id, :entity_id)"""),
            at,
        )
    }
    made = dict.fromkeys(("loops", "stations", "meters", "kits"), 0)

    def known(name: str, kind: str) -> tuple[UUID, bool]:
        """The number behind a name, and whether it is new."""
        if name in names:
            asset, held = names[name]
            if held != kind:
                raise NotPossible(f"{name} is a {held} already")
            return asset, False
        asset = uuid4()
        conn.execute(
            text("""INSERT INTO public.asset_name (operator_id, site_id, entity_id,
                        asset_id, kind, name)
                    VALUES (:operator_id, :site_id, :entity_id, :asset, :kind, :name)"""),
            {**at, "asset": asset, "kind": kind, "name": name},
        )
        names[name] = asset, kind
        return asset, True

    def meter(name: str, asset: UUID, kind: str, loop: UUID | None, one: Meter) -> None:
        conn.execute(
            text("""INSERT INTO public.asset_meter (operator_id, site_id, entity_id, id,
                        asset_id, asset_kind, loop_id, kind, unit, revision, cumulative)
                    VALUES (:operator_id, :site_id, :entity_id, :id, :asset, :held,
                        :loop, :kind, :unit, 1, :cumulative)"""),
            dict(
                at, id=known(name, "meter")[0], asset=asset, held=kind, loop=loop,
                kind=one.kind, unit=one.unit, cumulative=one.cumulative,
            ),
        )  # fmt: skip

    for loop in centre.loops:
        number, new = known(loop.name, "loop")
        if new:
            policy = uuid4()
            here = {**at, "loop": number, "policy": policy}
            # Nobody released it yet, so no session can start on it.
            conn.execute(
                text("""INSERT INTO public.centre_loop (operator_id, site_id, entity_id,
                            loop_id, version, policy_id)
                        VALUES (:operator_id, :site_id, :entity_id, :loop, 1, :policy)"""),
                here,
            )
            conn.execute(
                text("""INSERT INTO public.loop_policy (operator_id, site_id, entity_id,
                            id, loop_id, revision, release_minutes)
                        VALUES (:operator_id, :site_id, :entity_id, :policy, :loop, 1,
                            :minutes)"""),
                {**here, "minutes": loop.release_minutes},
            )
            for limit in loop.limits:
                conn.execute(
                    text("""INSERT INTO public.loop_check (operator_id, site_id,
                                entity_id, loop_id, revision, kind, unit, maximum,
                                max_age_minutes)
                            VALUES (:operator_id, :site_id, :entity_id, :loop, 1, :kind,
                                :unit, :maximum, :max_age_minutes)"""),
                    {**here, **limit.model_dump()},
                )
                meter(
                    f"{limit.kind}, {loop.name}"[:60].rstrip(), number, "loop", number,
                    Meter(
                        name=limit.kind, kind=limit.kind, unit=limit.unit,
                        cumulative=False,
                    ),
                )  # fmt: skip
            made["loops"] += 1
        for station in loop.stations:
            bay, new = known(station, "station")
            if new:
                conn.execute(
                    text("""INSERT INTO public.centre_station (operator_id, site_id,
                                entity_id, station_id, loop_id)
                            VALUES (:operator_id, :site_id, :entity_id, :station, :loop)"""),
                    {**at, "station": bay, "loop": number},
                )
                made["stations"] += 1
    for one in centre.meters:
        if one.name not in names:
            meter(one.name, uuid4(), "meter", None, one)
            made["meters"] += 1
    for kit in centre.kits:
        made["kits"] += _add_kit(conn, at, kit)
    return made


def _add_kit(conn: Connection, at: dict[str, object], kit: Kit) -> int:
    items = {
        row.code: row.id
        for row in conn.execute(
            text("""SELECT code, id FROM public.stock_item
                    WHERE (operator_id, site_id, entity_id)
                          = (:operator_id, :site_id, :entity_id)"""),
            at,
        )
    }
    if missing := sorted(set(kit.items) - set(items)):
        raise NotPossible(f"Add these items on the screen first: {', '.join(missing)}")
    latest = conn.execute(
        text("""SELECT r.id, r.revision,
                    (SELECT jsonb_object_agg(c.item_id, c.qty::text)
                     FROM public.recipe_component c
                     WHERE (c.operator_id, c.recipe_id) = (r.operator_id, r.id)) AS parts
                FROM public.kit_recipe r
                WHERE (r.operator_id, r.site_id, r.entity_id)
                      = (:operator_id, :site_id, :entity_id) AND r.code = :code
                ORDER BY r.revision DESC LIMIT 1"""),
        {**at, "code": kit.code},
    ).one_or_none()
    wanted = {str(items[code]): qty for code, qty in kit.items.items()}
    if latest and {k: Decimal(v) for k, v in latest.parts.items()} == wanted:
        return 0
    values = dict(
        at, id=uuid4(), code=kit.code, revision=latest.revision + 1 if latest else 1
    )
    admin = """(SELECT a.principal_id FROM public.assignment a
        WHERE (a.operator_id, a.site_id, a.entity_id)
              = (:operator_id, :site_id, :entity_id)
          AND a.relation = 'admin' ORDER BY a.starts_at, a.id LIMIT 1)"""
    conn.execute(
        text(f"""INSERT INTO public.kit_recipe (operator_id, site_id, entity_id, id,
                     code, revision, actor_id)
                 VALUES (:operator_id, :site_id, :entity_id, :id, :code, :revision,
                     {admin})"""),
        values,
    )
    for line, (item, qty) in enumerate(wanted.items(), 1):
        conn.execute(
            text(f"""INSERT INTO public.recipe_component (operator_id, site_id,
                         entity_key, id, recipe_id, line, item_id, qty, actor_id)
                     VALUES (:operator_id, :site_id, CAST(:entity_id AS text), :line_id,
                         :id, :line, :item, :qty, {admin})"""),
            {**values, "line_id": uuid4(), "line": line, "item": item, "qty": qty},
        )
    return 1
