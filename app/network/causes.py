"""Sort a typed reason into a few fixed causes. The text itself stays at the centre."""

from app.network.contracts import Cause

# The first cause with a matching word wins.
_WORDS: tuple[tuple[Cause, frozenset[str]], ...] = (
    ("hospital", frozenset({"hospital", "hospitalised", "admitted", "ward"})),
    ("low_pressure", frozenset({"pressure", "hypotension", "bp", "dizzy"})),
    ("clotted", frozenset({"clot", "clots", "clotted", "clotting"})),
    ("access", frozenset({"access", "fistula", "catheter", "graft", "needle"})),
    ("water", frozenset({"water", "loop", "ro"})),
    ("machine", frozenset({"machine", "station", "alarm", "power", "breakdown"})),
    ("staff", frozenset({"staff", "nurse", "technician"})),
    ("travel", frozenset({"travel", "travels", "transport", "bus", "distance",
                          "road", "rain", "weather"})),
    ("cost", frozenset({"cost", "money", "payment", "card", "scheme"})),
    ("family_or_work", frozenset({"family", "work", "festival", "wedding"})),
    ("unwell", frozenset({"unwell", "ill", "sick", "fever"})),
    ("asked", frozenset({"asked", "wish", "wished", "request", "left"})),
    ("did_not_come", frozenset({"come", "show", "absent"})),
)  # fmt: skip


def cause(reason: str | None) -> Cause:
    words = set((reason or "").split("_"))
    return next((name for name, known in _WORDS if words & known), "other")
