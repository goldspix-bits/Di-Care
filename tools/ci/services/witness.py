"""The checklist that a clinical lead completes and signs after the release drill."""

from itertools import count
from pathlib import Path

STEPS = (
    "The station on hold was shown as blocked, and nobody could start on it.",
    "The other water loop could still be used.",
    "A normal reading did not end the hold.",
    "Somebody without the right to release was refused.",
    "After the release, a session started on the first loop.",
    "When the writer of the other loop was silent, nobody could start there.",
    "Without the network, no session was shown as started.",
    "A hold from that time was respected when the network came back.",
)


def checklist(evidence: dict[str, str], revision: str) -> str:
    """Name the evidence. Whoever watched fills in the rest by hand."""
    if not evidence or not revision or not all(evidence.values()):
        raise ValueError("The drill left no complete evidence")
    lines = [
        "# Release drill, for the clinical witness",
        "",
        "**Status: PENDING. Nobody has witnessed or signed this.**",
        "",
        "The automated part passed on synthetic data, with a fictional limit. That is"
        " not a clinical approval. The limit says nothing about real water.",
        "",
        f"Revision: {revision}",
        "",
        "| Evidence | Identifier |",
        "| --- | --- |",
        *(f"| {name} | {value} |" for name, value in evidence.items()),
        "",
        "| Watch this step | Seen (yes or no) | Remarks |",
        "| --- | --- | --- |",
        *(f"| {step} | | |" for step in STEPS),
        "",
        "Name of the witness:",
        "",
        "Role:",
        "",
        "Date and signature:",
    ]
    return "\n".join(lines) + "\n"


def keep(folder: Path, text: str) -> Path:
    """Save beside earlier ones. Somebody may have filled in and signed those."""
    for number in count(1):
        name = "release-witness" + (f"-{number}" if number > 1 else "") + ".md"
        try:
            with (folder / name).open("x", encoding="utf-8", newline="\n") as file:
                file.write(text)
        except FileExistsError:
            continue
        return folder / name
    raise AssertionError("There is always another number")
