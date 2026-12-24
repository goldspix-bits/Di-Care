"""The checklist for another operator, who works without the builders."""

STEPS = (
    "Installed the revision on an empty computer, with the public guide only.",
    "Entered an own operator, site and people. No demo account was left.",
    "Signed in, and saw nothing of any other operator.",
    "Changed one setting, and saw its effect.",
    "Made a backup, and kept its key in another place.",
    "Upgraded from the revision before, and found the same data.",
    "Restored the backup on another empty computer, and found the same data.",
    "Stopped one service, saw what was refused, and started it again.",
)


def checklist(revision: str) -> str:
    lines = [
        "# Demonstration by another operator",
        "",
        "**Status: PENDING. Nobody has done or signed this.**",
        "",
        "Use synthetic data only. The builders may watch but not help. Write down each"
        " question that the guide did not answer.",
        "",
        f"Revision: {revision}",
        "",
        "| Step | Done (yes or no) | Time needed | Questions and problems |",
        "| --- | --- | --- | --- |",
        *(f"| {step} | | | |" for step in STEPS),
        "",
        "Name of the operator:",
        "",
        "Who watched:",
        "",
        "Date and signature:",
    ]
    return "\n".join(lines) + "\n"
