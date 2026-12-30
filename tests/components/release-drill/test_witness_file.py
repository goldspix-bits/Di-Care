from pathlib import Path

from tools.ci.services.witness import keep


def test_a_later_run_never_replaces_a_signed_checklist(tmp_path: Path) -> None:
    first = keep(tmp_path, "first")
    assert first.name == "release-witness.md"
    first.write_text("signed", encoding="utf-8")
    others = [keep(tmp_path, text) for text in ("second", "third")]
    assert [path.name for path in others] == [
        "release-witness-2.md",
        "release-witness-3.md",
    ]
    assert first.read_text(encoding="utf-8") == "signed"
    assert others[0].read_text(encoding="utf-8") == "second"
