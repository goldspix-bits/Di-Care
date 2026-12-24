"""Show and change whether this installation reports. The database checks the role."""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.release import RELEASE
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt
from app.usage.contracts import (
    SentReport,
    UsageChoice,
    UsageDecision,
    UsageReport,
    UsageResult,
    UsageView,
)
from app.usage.policy import UsagePolicy


def last_week(today: date) -> date:
    return today - timedelta(days=today.weekday() + 7)


def read_usage(
    access: Access, subject: str, binding: Binding, policy: UsagePolicy
) -> UsageView:
    access.read(subject, binding, "place.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        try:
            found: dict[str, Any] = conn.execute(
                text("SELECT public.read_usage_reporting()")
            ).scalar_one()
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) == "42501":
                raise PermissionError from exc
            raise
    deployment = found["deployment_id"]
    same = dict(
        deployment_id=deployment,
        deployment_type=policy.deployment_type,
        release=RELEASE,
    )
    choices = tuple(UsageChoice.model_validate(one) for one in found["choices"])
    return UsageView(
        destination=policy.destination,
        choice=choices[0] if choices else None,
        off_by_configuration=policy.reporting == "off",
        preview=(
            UsageReport.model_validate({**same, "event": "install"}),
            UsageReport.model_validate(
                {
                    **same,
                    "event": "week",
                    "week_start": last_week(datetime.now(UTC).date()),
                    "scan_used": True,
                }
            ),
        ),
        choices=choices,
        reports=tuple(
            SentReport(
                report=UsageReport.model_validate(
                    {
                        name: one[name]
                        for name in (
                            "event", "deployment_type", "release", "week_start",
                            "scan_used",
                        )
                    }
                    | {"deployment_id": deployment}
                ),
                made_at=one["made_at"],
                sent_at=one["sent_at"],
                cleared_at=one["cleared_at"],
            )
            for one in found["reports"]
        ),
    )  # fmt: skip


def choose_usage(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    request: UsageDecision,
    policy: UsagePolicy,
) -> tuple[UsageResult, bool]:
    """The second value is false when an identical earlier command gave the receipt."""
    access.read(subject, binding, "place.change")
    if request.reporting and policy.reporting == "off":
        raise Refused(409, "off_by_configuration")

    def write(conn: Connection) -> None:
        try:
            conn.execute(
                text("SELECT public.choose_usage_reporting(:wanted, :seen)"),
                {"wanted": request.reporting, "seen": request.seen},
            )
        except DBAPIError as exc:
            code = getattr(exc.orig, "sqlstate", None)
            if code == "42501":
                raise PermissionError from exc
            if code == "DC150":
                raise Refused(409, "usage_changed", retry="after_refresh") from exc
            raise

    receipt, created = run_command(
        access, subject, binding, key, "usage.reporting_chosen", request.chosen_at,
        request.model_dump(mode="json"), write,
    )  # fmt: skip
    return UsageResult(receipt=to_receipt(receipt)), created
