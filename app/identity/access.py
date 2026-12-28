"""Who may do what. Bindings come from the server file, or from the database."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine, text

from app.identity.scope import Scope, scoped_transaction
from app.patients.keys import PatientKeys


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    operator_id: UUID
    site_id: UUID
    entity_id: UUID | None


class Binding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    subject: str
    role: str
    scope: Scope

    @property
    def selection(self) -> Selection:
        return Selection.model_validate(self.scope, from_attributes=True)


class PolicyUnavailable(Exception):
    """No verified decision. Do not use a prior result."""


class Authorizer(Protocol):
    def allows(self, binding: Binding, action: str) -> bool: ...


# Scans, sessions, water and machines. No clinical decision, and no stock keeping.
_CHAIRSIDE = frozenset(
    {
        "assist.ask",
        "assist.bot.receive",
        "assist.camera.read",
        "assist.camera.send",
        "assist.photo.read",
        "context.select",
        "device.sync",
        "downtime.read",
        "events.read",
        "events.submit",
        "fault.open",
        "fault.read",
        "fault.return",
        "followup.read",
        "followup.record",
        "handover.close",
        "handover.read",
        "handover.record",
        "job.run",
        "loop.contact",
        "hardware.read",
        "hardware.report",
        "loop.hold",
        "loop.read",
        "reading.record",
        "reuse.read",
        "reuse.test",
        "roster.commit",
        "roster.preview",
        "roster.read",
        "session.close_undelivered",
        "session.read",
        "session.record_use",
        "session.start",
        "session.terminate",
        "site.read",
        "station.read",
        # Anybody may stop a suspect lot, or discard a suspect dialyzer.
        "stock.discard",
        "stock.hold",
        "stock.read",
    }
)
_STOCK_KEEPING = frozenset(
    {
        "reuse.read",
        "stock.adjustment.read",
        "stock.adjustment.request",
        "stock.count",
        "stock.discard",
        "stock.hold",
        "stock.read",
        "stock.reserve",
        "stock.transfer",
        "variance.read",
    }
)
# Billing staff see amounts and references, never the chairside actions.
_ROLES = {
    # Nurses. Only this role ends clinical work, and the database checks that again.
    "capture": _CHAIRSIDE
    | _STOCK_KEEPING
    | {"followup.resolve", "handover.close_clinical"},
    "technician": _CHAIRSIDE,
    # Counts, moves and corrects stock. Sees no patient and no session.
    "stores": _STOCK_KEEPING
    | {"context.select", "events.read", "events.submit", "site.read"},
    "billing": frozenset(
        {
            "assist.ask",
            "context.select",
            "events.read",
            "events.submit",
            "finance.compare",
            "finance.expense.export",
            "finance.expense.read",
            "finance.expense.request",
            "finance.invoice.import",
            "finance.rate.read",
            "finance.rate.request",
            "finance.rehearse",
            "finance.review.read",
            # The settings also have to name the person.
            "finance.scheme.import",
            "finance.scheme.read",
            "job.run",
            "site.read",
        }
    ),
    # Decides on a loop. Records nothing, so that evidence stays independent.
    "release": frozenset(
        {
            "context.select",
            "events.read",
            "events.submit",
            "fault.read",
            "fault.return",
            "loop.read",
            "loop.release",
            "site.read",
            "station.read",
        }
    ),
    # Gives and ends access. Sees no record of care, stock or money.
    "admin": frozenset(
        {
            "access.decide",
            "access.end",
            "access.read",
            "access.request",
            "context.select",
            "events.read",
            "events.submit",
            "place.change",
            "place.read",
            "place.request",
            "site.read",
        }
    ),
    # Looks up who read or did what. Sees no record of care, stock or money.
    "auditor": frozenset({"audit.search", "context.select", "site.read"}),
    # Compares all centres. Sees sums and who has to act, but no patient or session.
    "headoffice": frozenset({"context.select", "network.read", "site.read"}),
    # Receives goods and labels them. Chairside staff only scan these labels.
    "warehouse": frozenset(
        {
            "context.select",
            "events.read",
            "events.submit",
            # Keeps the spare devices, and answers for all centres.
            "hardware.read",
            "hardware.register",
            "hardware.supply",
            "site.read",
            "stock.item.add",
            "stock.opening.read",
            "stock.read",
            "stock.receipt.read",
            "stock.receive",
            # Sends labelled units on to the centres.
            "stock.transfer",
        }
    ),
    # Decides on corrections of the stock. Neither counts nor asks for them.
    "checker": frozenset(
        {
            "context.select",
            "events.read",
            "events.submit",
            "site.read",
            "stock.adjustment.decide",
            "stock.adjustment.read",
            "stock.read",
            "variance.read",
        }
    ),
    # Decides on expenses. Neither enters nor exports them.
    "approver": frozenset(
        {
            "context.select",
            "events.read",
            "events.submit",
            "finance.expense.decide",
            "finance.expense.read",
            "finance.rate.decide",
            "finance.rate.read",
            "finance.rehearse",
            "site.read",
        }
    ),
    # Approves and ends the reuse of dialyzers. Asks for none and tests none.
    "medical": frozenset(
        {
            "context.select",
            "events.read",
            "events.submit",
            "reuse.decide",
            "reuse.read",
            "site.read",
            "stock.read",
        }
    ),
    "manager": frozenset(
        {
            "context.select",
            "events.read",
            "events.submit",
            "assist.ask",
            "assist.briefing.decide",
            "assist.camera.read",
            "assist.phone.manage",
            "device.enrol",
            "device.revoke",
            # Compares treatments from paper, and enters none.
            "downtime.read",
            "downtime.review",
            "hardware.read",
            "hardware.register",
            "hardware.report",
            "sync.read",
            "job.run",
            # Types the totals of a month. They name no patient.
            "monthly.read",
            "monthly.record",
            # A clinical follow-up stays with the care team.
            "followup.read",
            "followup.record",
            "handover.close",
            "handover.read",
            "handover.record",
            "digest.make",
            "digest.read",
            "metrics.read",
            "metrics.run",
            # Adds a patient without a booking, and joins a late booking to it.
            "roster.walk_in",
            "reuse.read",
            "reuse.request",
            "site.read",
            # Signs what the warehouse counted on the first day.
            "stock.opening.read",
            "stock.opening.sign",
            "summary.read",
            "variance.read",
        }
    ),
}


# Actions that also need a fresh second factor.
PRIVILEGED = frozenset(
    {
        "access.decide",
        "finance.expense.decide",
        "finance.rate.decide",
        "loop.release",
        "reuse.decide",
        "stock.adjustment.decide",
        "stock.opening.sign",
    }
)


class FixedRoles:
    def permits(self, role: str, action: str) -> bool:
        return action in _ROLES.get(role, frozenset())

    def allows(self, binding: Binding, action: str) -> bool:
        return self.permits(binding.role, action)


@dataclass(frozen=True)
class Access:
    engine: Engine
    issuer: str
    bindings: tuple[Binding, ...]
    policy: Authorizer
    # Set with a relationship service: the model each assignment must be synced to.
    policy_model: str | None = None
    # Ask the database for the assignments each time, instead of using `bindings`.
    from_database: bool = False
    # Open and seal the references of patients.
    patients: PatientKeys = PatientKeys()

    def held(self, subject: str) -> tuple[Binding, ...]:
        """Every binding of this account. Nothing is kept, so an end counts at once."""
        if not self.from_database:
            found = tuple(b for b in self.bindings if b.subject == subject)
            if self.policy_model is None:
                return found
            return tuple(self._bound(b.subject, b.role, b.scope) for b in found)
        with self.engine.connect() as conn:
            rows = conn.execute(
                text("SELECT * FROM public.account_assignments(:issuer, :subject)"),
                {"issuer": self.issuer, "subject": subject},
            ).all()
        return tuple(
            self._bound(
                subject,
                row.relation,
                Scope(
                    operator_id=row.operator_id,
                    principal_id=row.principal_id,
                    site_id=row.site_id,
                    entity_id=row.entity_id,
                    assignment_id=row.assignment_id,
                ),
            )
            for row in rows
        )

    def _bound(self, subject: str, role: str, scope: Scope) -> Binding:
        """Every later transaction of this binding also needs this role and model."""
        scope = replace(scope, relation=role, policy_model=self.policy_model)
        return Binding(subject=subject, role=role, scope=scope)

    def allowed(self, bindings: Sequence[Binding], action: str) -> list[Binding]:
        """Ask for many bindings at once. The database still checks each of them."""
        many = getattr(self.policy, "allows_each", None)
        if many is None:
            return [one for one in bindings if self.policy.allows(one, action) is True]
        answers = many(bindings, action)
        return [one for one, yes in zip(bindings, answers, strict=True) if yes is True]

    def read(self, subject: str, binding: Binding, action: str) -> str:
        if binding.subject != subject or binding not in self.held(subject):
            raise PermissionError
        # Ask first, so that no database connection waits for the service.
        if self.policy.allows(binding, action) is not True:
            raise PermissionError
        with scoped_transaction(self.engine, binding.scope) as conn:
            if self.policy_model is not None and not conn.scalar(
                text("SELECT public.policy_synced(:model, :role)"),
                {"model": self.policy_model, "role": binding.role},
            ):
                raise PermissionError
            # RLS rechecks the selected assignment on this statement. Never
            # resolve identity from a subject, role or principal in a request.
            key = conn.scalar(
                text("""
                SELECT s.local_key
                FROM public.site s JOIN public.principal p USING (operator_id)
                WHERE p.issuer=:issuer AND p.subject=:subject
                  AND p.id=:principal AND s.id=:site AND s.operator_id=:operator
                """),
                dict(
                    issuer=self.issuer,
                    subject=subject,
                    principal=binding.scope.principal_id,
                    site=binding.scope.site_id,
                    operator=binding.scope.operator_id,
                ),
            )
            if not isinstance(key, str):
                raise PermissionError
            return key

    def contexts(self, subject: str) -> list[Selection]:
        choices = []
        for binding in self.held(subject):
            try:
                self.read(subject, binding, "context.select")
            except PermissionError:
                continue
            choices.append(binding.selection)
        if not choices:
            raise PermissionError
        return choices
