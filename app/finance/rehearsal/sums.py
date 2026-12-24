"""Work out exercises with made-up money. Pure sums, so nothing can be posted."""

from collections.abc import Iterable
from datetime import date
from typing import Any, TypeVar

from app.finance.rehearsal.contracts import (
    PackageExercise,
    PackageOutcome,
    PackageProblem,
    ShareExercise,
    ShareLine,
    ShareOutcome,
    ShareRate,
)
from app.sessions.lifecycle import Refused

T = TypeVar("T", bound=Any)


def part(amount: int, share: int, whole: int) -> int:
    """Round half up to a whole paisa."""
    return (amount * share * 2 + whole) // (whole * 2)


def _once(items: Iterable[T], *names: str) -> tuple[list[T], int]:
    """Without repeated imports. The same name with other content is refused."""
    found: dict[tuple[Any, ...], T] = {}
    repeated = 0
    for item in items:
        key = tuple(getattr(item, name) for name in names)
        if key in found:
            if found[key] != item:
                raise Refused(422, "same_ref_other_content", (str(key[0]),))
            repeated += 1
        found.setdefault(key, item)
    return list(found.values()), repeated


def _check_rates(rates: tuple[ShareRate, ...]) -> None:
    ordered = sorted(rates, key=lambda rate: rate.valid_from)
    for rate in ordered:
        if rate.valid_to and rate.valid_to < rate.valid_from:
            raise Refused(422, "rate_ends_before_it_starts", ("rates",))
    for first, second in zip(ordered, ordered[1:], strict=False):
        if first.valid_to is None or first.valid_to >= second.valid_from:
            raise Refused(422, "rate_overlap", ("rates",))


def _rate(rates: tuple[ShareRate, ...], day: date) -> int | None:
    for rate in rates:
        if rate.valid_from <= day and (rate.valid_to is None or day <= rate.valid_to):
            return rate.share_bp
    return None


def share(exercise: ShareExercise) -> ShareOutcome:
    _check_rates(exercise.rates)
    charges, repeated = _once(exercise.charges, "ref", "revision")
    collections, more = _once(exercise.collections, "ref")
    differences, most = _once(exercise.differences, "ref")
    # An amended charge replaces the earlier one.
    current = {c.ref: c for c in sorted(charges, key=lambda c: c.revision)}
    collected_of: dict[str, int] = {}
    explained_of: dict[str, int] = {}
    pairs = [(collected_of, i.charge_ref, i.amount_minor) for i in collections]
    pairs += [(explained_of, i.charge_ref, i.amount_minor) for i in differences]
    for total, ref, amount in pairs:
        if ref not in current:
            raise Refused(422, "unknown_charge", (ref,))
        total[ref] = total.get(ref, 0) + amount
    lines = []
    for charge in sorted(current.values(), key=lambda c: c.ref):
        billed = charge.amount_minor
        collected = collected_of.get(charge.ref, 0)
        explained = explained_of.get(charge.ref, 0)
        rate = _rate(exercise.rates, charge.service_date)
        lines.append(
            ShareLine(
                charge_ref=charge.ref,
                revision=charge.revision,
                billed_minor=billed,
                collected_minor=collected,
                explained_minor=explained,
                unresolved_minor=billed - collected - explained,
                share_bp=rate,
                billed_share_minor=None if rate is None else part(billed, rate, 10_000),
                collected_share_minor=None
                if rate is None
                else part(collected, rate, 10_000),
                problem="no_rate"
                if rate is None
                else "more_than_billed"
                if collected + explained > billed
                else None,
            )
        )
    good = [line for line in lines if line.problem is None]
    by_billed = sum(line.billed_share_minor or 0 for line in good)
    by_collected = sum(line.collected_share_minor or 0 for line in good)
    return ShareOutcome(
        basis=exercise.basis,
        lines=tuple(lines),
        repeated=repeated + more + most,
        billed_minor=sum(line.billed_minor for line in lines),
        collected_minor=sum(line.collected_minor for line in lines),
        unresolved_minor=sum(line.unresolved_minor for line in lines),
        billed_share_minor=by_billed,
        collected_share_minor=by_collected,
        share_minor=by_billed if exercise.basis == "billed" else by_collected,
        complete=all(
            line.problem is None and line.unresolved_minor == 0 for line in lines
        ),
    )


def package(exercise: PackageExercise) -> PackageOutcome:
    if not exercise.sold_on <= exercise.expires_on:
        raise Refused(422, "expires_before_the_sale", ("expires_on",))
    moves, repeated = _once(exercise.moves, "ref")
    used = paid = refunded = 0
    problems = []

    def worth(sessions: int) -> int:
        return part(exercise.price_minor, sessions, exercise.sessions)

    # On one day, money comes in before a session, and goes out last.
    order = {"payment": 0, "session": 1, "refund": 2}
    for move in sorted(moves, key=lambda m: (m.on, order[m.kind], m.ref)):
        if (move.amount_minor is None) != (move.kind == "session"):
            raise Refused(422, "amount_does_not_fit", (move.ref,))
        if move.on > exercise.as_of:
            continue
        amount = move.amount_minor or 0
        problem: Any = None
        if move.on < exercise.sold_on:
            problem = "before_the_sale"
        elif move.kind == "payment":
            paid += amount
        elif move.kind == "refund":
            if amount > paid - refunded - worth(used):
                problem = "more_than_unused"
            else:
                refunded += amount
        elif move.on > exercise.expires_on:
            problem = "after_expiry"
        elif used == exercise.sessions:
            problem = "no_session_left"
        else:
            used += 1
        if problem:
            problems.append(PackageProblem(ref=move.ref, problem=problem))
    unused = exercise.sessions - used
    over = exercise.as_of > exercise.expires_on
    balance = paid - refunded - worth(used)
    return PackageOutcome(
        used=used,
        left=0 if over else unused,
        expired=unused if over else 0,
        paid_minor=paid,
        refunded_minor=refunded,
        used_value_minor=worth(used),
        deposit_minor=max(balance, 0),
        owed_minor=max(-balance, 0),
        repeated=repeated,
        problems=tuple(problems),
    )
