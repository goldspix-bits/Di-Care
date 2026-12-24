"""Write plain text lines as a PDF that depends on nothing but those lines.

There is no clock, random identifier or library version in the file, so equal
lines always give equal bytes. It uses the fonts that every reader provides.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from textwrap import wrap
from typing import Literal

Style = Literal["title", "heading", "body"]
# Font, size, line height and the characters that fit on one line.
_STYLES: dict[Style, tuple[str, int, int, int]] = {
    "title": ("F2", 16, 26, 45),
    "heading": ("F2", 11, 20, 65),
    "body": ("F1", 9, 13, 90),
}
WIDTH, HEIGHT, MARGIN = 595, 842, 54


@dataclass(frozen=True)
class Line:
    text: str
    style: Style = "body"


def _escape(text: str) -> bytes:
    data = text.encode("cp1252", "backslashreplace")
    for char in (b"\\", b"(", b")"):
        data = data.replace(char, b"\\" + char)
    return data


def _show(line: Line, y: int) -> bytes:
    font, size, _, _ = _STYLES[line.style]
    return b"BT /%s %d Tf %d %d Td (%s) Tj ET" % (
        font.encode(), size, MARGIN, y, _escape(line.text),
    )  # fmt: skip


def _paginate(lines: Sequence[Line]) -> list[list[bytes]]:
    pages: list[list[bytes]] = [[]]
    y = HEIGHT - MARGIN
    for line in lines:
        _, _, height, columns = _STYLES[line.style]
        # Spell letters out before measuring, because that makes them longer.
        plain = line.text.encode("cp1252", "backslashreplace").decode("cp1252")
        for part in wrap(plain, columns) or [""]:
            y -= height
            if y < MARGIN + 20:
                pages.append([])
                y = HEIGHT - MARGIN - height
            if part:
                pages[-1].append(_show(Line(part, line.style), y))
    return pages


def render(title: str, lines: Sequence[Line], synthetic: bool = False) -> bytes:
    """`synthetic` marks every page of a report about made-up data."""
    if synthetic:
        title = f"SYNTHETIC DATA. {title}"
    pages = _paginate(lines)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R /Lang (en) >>",
        b"<< /Type /Pages /Count %d /Kids [%s] >>"
        % (len(pages), b" ".join(b"%d 0 R" % (6 + 2 * n) for n in range(len(pages)))),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
        b"<< /Title (%s) >>" % _escape(title),
    ]
    for number, content in enumerate(pages, 1):
        footer = Line(f"{title}. Page {number} of {len(pages)}")
        marks = [_show(footer, MARGIN - 14)]
        if synthetic:
            mark = Line("SYNTHETIC DATA. Made-up centres, people and money.", "heading")
            marks.append(_show(mark, HEIGHT - MARGIN + 10))
        stream = b"\n".join([*content, *marks])
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R"
            b" /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>"
            % (WIDTH, HEIGHT, 6 + 2 * number - 1)
        )
        objects.append(
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream)
        )
    data = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(data))
        data += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(data)
    data += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    data += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    data += (
        b"trailer\n<< /Size %d /Root 1 0 R /Info 5 0 R >>\nstartxref\n%d\n%%%%EOF\n"
        % (
            len(objects) + 1,
            start,
        )
    )
    return bytes(data)
