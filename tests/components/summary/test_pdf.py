import re

from app.reporting.summary.pdf import Line, render


def pages(data: bytes) -> list[str]:
    """Read the text back through the file's own index, not by scanning."""
    start = int(data[data.rindex(b"startxref") + 9 :].split()[0])
    assert data[start : start + 4] == b"xref"
    count = int(data[start:].split()[2])
    offsets = [int(row[:10]) for row in data[start:].splitlines()[3 : 2 + count]]
    objects = {}
    for number, offset in enumerate(offsets, 1):
        head, body = data[offset:].split(b" 0 obj\n", 1)
        assert int(head) == number
        objects[number] = body[: body.index(b"\nendobj")]
    root = re.search(rb"/Kids \[(.*?)\]", objects[2])
    assert root
    result = []
    for page in re.findall(rb"(\d+) 0 R", root[1]):
        found = re.search(rb"/Contents (\d+) 0 R", objects[int(page)])
        assert found
        stream = objects[int(found[1])]
        length = int(re.search(rb"/Length (\d+)", stream)[1])  # type: ignore[index]
        content = stream.split(b"stream\n", 1)[1]
        assert content[length:] == b"\nendstream"
        shown = re.findall(rb"\((.*)\) Tj", content[:length])
        result.append(
            "\n".join(
                re.sub(rb"\\([()\\])", rb"\1", text).decode("cp1252") for text in shown
            )
        )
    return result


def test_the_same_lines_give_the_same_bytes() -> None:
    lines = [Line("Weekly summary", "title"), Line("One"), Line("")]
    assert render("Summary", lines) == render("Summary", lines)
    assert render("Summary", lines) != render("Summary", [*lines, Line("Two")])
    for word in (b"CreationDate", b"ModDate", b"Producer"):
        assert word not in render("Summary", lines)


def test_special_characters_stay_readable() -> None:
    (page,) = pages(render("(", [Line(r"Lot (A)\1"), Line("café"), Line("परीक्षण")]))
    assert r"Lot (A)\1" in page and "café" in page
    # A letter outside the built-in font is spelled out, never dropped.
    assert r"\u092a\u0930" in page


def test_long_text_wraps_and_long_reports_continue() -> None:
    word = "verylongword"
    (page,) = pages(render("S", [Line(" ".join([word] * 40))]))
    assert page.count(word) == 40
    assert max(len(row) for row in page.splitlines()) <= 95
    many = pages(render("S", [Line(f"row {n}") for n in range(150)]))
    assert len(many) == 3
    assert [f"row {n}" for n in range(150)] == re.findall(r"row \d+", "\n".join(many))
    assert "Page 3 of 3" in many[-1]


def test_a_report_about_made_up_data_says_so_on_every_page() -> None:
    lines = [Line(f"Line {n}") for n in range(200)]
    marked = render("Report", lines, synthetic=True)
    pages = marked.count(b"/Type /Page ")
    assert pages > 2
    assert marked.count(b"SYNTHETIC DATA. Made-up centres") == pages
    assert b"/Title (SYNTHETIC DATA. Report)" in marked
    assert b"SYNTHETIC" not in render("Report", lines)
