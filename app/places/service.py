"""Add places and change how they are named and shown. The database checks the role."""

from collections.abc import Callable, Collection
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.identity.access import Access, Binding, Selection
from app.identity.proof import use_proof
from app.identity.scope import scoped_transaction
from app.places.contracts import (
    NamedPlace,
    OpenPlace,
    PlaceDecision,
    PlaceRequest,
    PlaceResult,
    PlaceView,
    SettingsChange,
    SettingsRestore,
    SettingsRevision,
)
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt

DECIDE = "access.decide"
_REFUSED: dict[str, tuple[int, str, Literal["never", "after_refresh"]]] = {
    "DC016": (403, "step_up_required", "never"),
    "DC080": (404, "not_found", "never"),
    "DC081": (409, "already_decided", "after_refresh"),
    "DC082": (403, "not_independent", "never"),
    "DC090": (409, "settings_changed", "after_refresh"),
    "DC091": (422, "unknown_timezone", "never"),
    "DC092": (409, "requester_left", "never"),
    "DC093": (409, "code_in_use", "never"),
}
_SAVE = text("""
    SELECT public.save_place_setting(:event, :base, :place_name, :brand_name, :colour,
        :logo, :revision)
""")
_ASK = text("""
    SELECT public.request_place(:event, :code, :region, :zone, :entity, :entity_code,
        :name, :reason)
""")
_DECIDE = text("SELECT public.decide_place(:event, :target, :verdict, :proof, :reason)")
Done = tuple[PlaceResult, bool]


def _change(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    event_type: str,
    at: datetime,
    payload: dict[str, Any],
    write: Callable[[Connection], object],
) -> Done:
    """The second value is false when an identical earlier command gave the receipt."""

    def guarded(conn: Connection) -> None:
        try:
            write(conn)
        except DBAPIError as exc:
            code = getattr(exc.orig, "sqlstate", None)
            if code == "42501":
                raise PermissionError from exc
            if code == "23514":
                raise Refused(422, "invalid_place") from exc
            if code in _REFUSED:
                status, name, retry = _REFUSED[code]
                raise Refused(status, name, retry=retry) from exc
            raise

    receipt, created = run_command(
        access, subject, binding, key, event_type, at, payload, guarded
    )
    return PlaceResult(receipt=to_receipt(receipt)), created


def save_settings(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    request: SettingsChange | SettingsRestore,
) -> Done:
    """Save a new revision. Taking back an earlier one is a new revision too."""
    access.read(subject, binding, "place.change")
    values: dict[str, Any] = dict.fromkeys(
        ("place_name", "brand_name", "colour", "logo", "revision")
    )
    payload = request.model_dump(mode="json")
    if isinstance(request, SettingsChange):
        values.update(request.look.model_dump())
        # The picture is kept once, with the revision.
        payload["look"]["logo"] = request.look.logo is not None
    else:
        values["revision"] = request.revision
    values.update(event=key, base=request.base_revision)
    return _change(
        access, subject, binding, key, "place.settings_changed", request.changed_at,
        payload, lambda conn: conn.execute(_SAVE, values),
    )  # fmt: skip


def request_place(
    access: Access, subject: str, binding: Binding, key: UUID, request: PlaceRequest
) -> Done:
    access.read(subject, binding, "place.request")
    site = request.site
    values = dict(
        event=key,
        code=site and site.code,
        region=site and site.region_code,
        zone=site and site.timezone,
        entity=request.entity,
        entity_code=request.entity_code,
        name=request.place_name,
        reason=request.reason,
    )
    return _change(
        access, subject, binding, key, "place.requested", request.requested_at,
        request.model_dump(mode="json"), lambda conn: conn.execute(_ASK, values),
    )  # fmt: skip


def decide_place(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    request_id: UUID,
    request: PlaceDecision,
) -> Done:
    access.read(subject, binding, DECIDE)

    def write(conn: Connection) -> None:
        use_proof(conn, request.proof_id, DECIDE, f"place/{request_id}", key)
        conn.execute(
            _DECIDE,
            dict(
                event=key,
                target=request_id,
                verdict=request.verdict,
                proof=request.proof_id,
                reason=request.reason,
            ),
        )

    return _change(
        access, subject, binding, key, "place.decided", request.decided_at,
        {"request_id": str(request_id), **request.model_dump(mode="json")}, write,
    )  # fmt: skip


def read_place(access: Access, subject: str, binding: Binding) -> PlaceView:
    access.read(subject, binding, "place.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        revisions = conn.execute(
            text("""
                SELECT revision, place_name, brand_name, colour, logo, restored_from,
                       actor_id AS changed_by, created_at AS changed_at
                FROM public.place_setting ORDER BY revision DESC LIMIT 20""")
        ).mappings()
        requests = conn.execute(
            text("""
                SELECT r.id AS request_id, r.place_name, r.site_code, r.region_code,
                       r.timezone, r.entity_mode AS entity, r.entity_code, r.reason,
                       r.actor_id AS requested_by, r.created_at AS requested_at
                FROM public.place_request r
                WHERE NOT EXISTS (SELECT FROM public.place_decision d
                    WHERE (d.operator_id, d.request_id) = (r.operator_id, r.id))
                ORDER BY r.created_at LIMIT 100""")
        ).mappings()
        return PlaceView(
            revisions=tuple(SettingsRevision(**row) for row in revisions),
            requests=tuple(OpenPlace(**row) for row in requests),
        )


def named_places(
    access: Access, subject: str, allowed: Collection[Selection]
) -> tuple[NamedPlace, ...]:
    """Names for the places that the caller may choose, and for no other."""
    with access.engine.connect() as conn:
        rows = conn.execute(
            text("SELECT * FROM public.account_places(:issuer, :subject)"),
            {"issuer": access.issuer, "subject": subject},
        ).mappings()
        found = [NamedPlace(**row) for row in rows]
    return tuple(
        place
        for place in found
        if Selection(
            operator_id=place.operator_id,
            site_id=place.site_id,
            entity_id=place.entity_id,
        )
        in allowed
    )
