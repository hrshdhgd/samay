"""Lays a `jataka.Document` out on A4 pages and writes it as a PDF, offline, with Pillow only.

`layout` turns the document into pages of drawing operations (plain data, so a test can read every string that will be
printed and check nothing is cut off); `draw_page` paints one page; `render_pdf` saves them all. The bundled font has no
accented letters, emoji or typographic bullets, so `printable` maps them to plain letters first.
"""

from __future__ import annotations

import io
import unicodedata
from dataclasses import dataclass, field

from PIL import Image, ImageDraw

from ..models import NatalReport
from . import chart_image as ci
from .chart_image import _font
from .jataka import Document, Heading, Pictures, Table, Text

DPI = 200
PAGE_W, PAGE_H = 1654, 2339  # A4 portrait at 200 dpi
MARGIN = 130
CONTENT_W = PAGE_W - 2 * MARGIN
BOTTOM = PAGE_H - 150  # the footer sits below this line
INK, MUTED, RULE = (25, 28, 40), (95, 100, 120), (190, 195, 210)
HEAD_BG, HIGHLIGHT, GOLD = (232, 236, 246), (255, 241, 200), (150, 118, 20)
SIZES = {"title": 54, "section": 42, "heading": 32, "body": 27, "small": 22}
LEADING = 1.38

_REPLACE = {
    "•": "-",
    "–": "-",
    "—": "-",
    "−": "-",
    "′": "'",
    "″": '"',
    "←": "<-",
    "→": "->",
    "✓": "(ok)",
    "℞": "(R)",
    " ": " ",
    "\u200b": "",
    "️": "",
}


def printable(text: str) -> str:
    """Text the bundled font can draw: typographic bullets and dashes become plain ones, accents are dropped, and
    emoji and other symbols are removed. Quotes, the degree sign, the middle dot and the ellipsis are kept."""
    out = []
    for ch in text:
        if ch in _REPLACE:
            out.append(_REPLACE[ch])
        elif ch in "“”‘’·°…\n" or " " <= ch <= "~":
            out.append(ch)
        elif ch == "\t":
            out.append(" ")
        else:
            base = unicodedata.normalize("NFKD", ch)
            stripped = "".join(c for c in base if " " <= c <= "~")
            out.append(stripped)
    return "\n".join(" ".join(line.split()) for line in "".join(out).split("\n"))


@dataclass
class Op:
    kind: str  # "text" | "rect" | "line" | "picture"
    x: float
    y: float
    w: float = 0
    h: float = 0
    text: str = ""
    px: int = 0
    bold: bool = False
    fill: tuple = INK
    outline: tuple | None = None
    chart: tuple | None = None  # (style, varga) for a picture


@dataclass
class Page:
    ops: list[Op] = field(default_factory=list)

    def texts(self) -> list[str]:
        return [o.text for o in self.ops if o.kind == "text"]


def _width(text: str, px: int, bold: bool = False) -> float:
    return _font(px).getlength(text) + (px / 14 if bold else 0)


def wrap(text: str, px: int, max_w: float, bold: bool = False) -> list[str]:
    """Greedy word wrap; a single word wider than the line is broken."""
    lines: list[str] = []
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split():
            while _width(word, px, bold) > max_w:  # a very long word
                cut = len(word)
                while cut > 1 and _width(word[:cut], px, bold) > max_w:
                    cut -= 1
                if line:
                    lines.append(line)
                    line = ""
                lines.append(word[:cut])
                word = word[cut:]
            trial = f"{line} {word}".strip()
            if line and _width(trial, px, bold) > max_w:
                lines.append(line)
                line = word
            else:
                line = trial
        lines.append(line)
    return lines


class _Layout:
    def __init__(self, footer: str) -> None:
        self.footer = footer
        self.pages: list[Page] = []
        self.y = MARGIN
        self.new_page()

    @property
    def page(self) -> Page:
        return self.pages[-1]

    def new_page(self) -> None:
        self.pages.append(Page())
        self.y = MARGIN

    def room(self, height: float) -> bool:
        return self.y + height <= BOTTOM

    def ensure(self, height: float) -> None:
        if not self.room(height) and self.y > MARGIN:
            self.new_page()

    def text(self, s: str, px: int, x: float = MARGIN, fill=INK, bold=False) -> None:
        self.page.ops.append(Op("text", x, self.y, text=s, px=px, bold=bold, fill=fill))

    def paragraph(self, s: str, px: int, fill=INK, bold=False, gap: float = 0.5, indent: float = 0) -> None:
        """Wrapped lines, flowing onto the next page when the text is long."""
        for line in wrap(s, px, CONTENT_W - indent, bold):
            self.ensure(px * LEADING)
            self.text(line, px, MARGIN + indent, fill, bold)
            self.y += px * LEADING
        self.y += px * gap

    def heading(self, s: str, px: int, fill=INK) -> None:
        self.ensure(px * LEADING * 2.5)
        self.y += px * 0.4
        self.paragraph(s, px, fill, bold=True, gap=0.3)

    def rule(self) -> None:
        self.page.ops.append(Op("line", MARGIN, self.y, CONTENT_W, 0, fill=RULE))
        self.y += 12

    def table(self, t: Table, px: int) -> None:
        xs = [MARGIN]
        for w in t.widths:
            xs.append(xs[-1] + w * CONTENT_W)
        pad = 12

        def cells(row, bold=False):
            return [wrap(c, px, (xs[i + 1] - xs[i]) - 2 * pad, bold) for i, c in enumerate(row)]

        def draw_row(row, lines, fill=None, bold=False, height=0.0):
            self.page.ops.append(
                Op("rect", MARGIN, self.y, CONTENT_W, height, fill=fill or (255, 255, 255), outline=RULE)
            )
            for i, col in enumerate(lines):
                for k, line in enumerate(col):
                    self.page.ops.append(
                        Op("text", xs[i] + pad, self.y + pad + k * px * LEADING, text=line, px=px, bold=bold)
                    )
            self.y += height

        header = t.header if any(t.header) else None
        head_lines = cells(header, True) if header else None
        head_h = (max(len(c) for c in head_lines) * px * LEADING + 2 * pad) if head_lines else 0

        def start() -> None:
            if head_lines:
                draw_row(header, head_lines, HEAD_BG, True, head_h)

        self.ensure(head_h + px * LEADING * 2.2 + 2 * pad)
        start()
        for n, row in enumerate(t.rows):
            lines = cells(row, n in t.highlight)
            height = max(len(c) for c in lines) * px * LEADING + 2 * pad
            if not self.room(height):
                self.new_page()
                start()
            draw_row(row, lines, HIGHLIGHT if n in t.highlight else None, n in t.highlight, height)
        self.y += px * 0.6

    def pictures(self, p: Pictures) -> None:
        gap = 30
        each = (CONTENT_W - gap * (len(p.charts) - 1)) / len(p.charts)
        height = each * ci.HEIGHT / ci.WIDTH
        self.ensure(height)
        for i, chart in enumerate(p.charts):
            self.page.ops.append(Op("picture", MARGIN + i * (each + gap), self.y, each, height, chart=chart))
        self.y += height + 30


def layout(doc: Document) -> list[Page]:
    """The pages of the document as drawing operations. Each section starts a new page; long ones continue."""
    lay = _Layout(doc.footer)
    first = True
    for section in doc.sections:
        if not first:
            lay.new_page()
        if first:
            lay.paragraph(
                printable(section.blocks[0].text.split("\n")[0]), SIZES["title"], GOLD, bold=True, gap=0.1
            )
            lay.paragraph(
                printable(section.blocks[0].text.split("\n")[1]), SIZES["section"], bold=True, gap=0.8
            )
            lay.rule()
        else:
            lay.paragraph(printable(section.title), SIZES["section"], GOLD, bold=True, gap=0.4)
            lay.rule()
        for block in section.blocks[1 if first else 0 :]:
            if isinstance(block, Heading):
                lay.heading(printable(block.text), SIZES["heading"])
            elif isinstance(block, Text):
                small = block.small
                for part in (
                    printable(block.text).split("\n\n") if "\n\n" in block.text else [printable(block.text)]
                ):
                    for line in part.split("\n"):
                        bullet = line.startswith("- ")
                        lay.paragraph(
                            line[2:] if bullet else line,
                            SIZES["small" if small else "body"],
                            MUTED if small else INK,
                            gap=0.15 if bullet else 0.25,
                            indent=30 if bullet else 0,
                        ) if not bullet else _bullet(lay, line[2:], SIZES["small" if small else "body"])
                    lay.y += SIZES["body"] * 0.35
            elif isinstance(block, Table):
                lay.table(
                    Table(
                        tuple(printable(h) for h in block.header),
                        tuple(tuple(printable(c) for c in r) for r in block.rows),
                        block.widths,
                        block.highlight,
                    ),
                    SIZES["body"],
                )
            elif isinstance(block, Pictures):
                lay.pictures(block)
        first = False
    total = len(lay.pages)
    for n, page in enumerate(lay.pages, 1):
        page.ops.append(
            Op("text", MARGIN, PAGE_H - 110, text=printable(doc.footer), px=SIZES["small"], fill=MUTED)
        )
        label = f"Page {n} of {total}"
        page.ops.append(
            Op(
                "text",
                PAGE_W - MARGIN - _width(label, SIZES["small"]),
                PAGE_H - 110,
                text=label,
                px=SIZES["small"],
                fill=MUTED,
            )
        )
    return lay.pages


def _bullet(lay: _Layout, s: str, px: int) -> None:
    lay.ensure(px * LEADING)
    lay.text("-", px, MARGIN + 6)
    lay.paragraph(s, px, gap=0.15, indent=30)


def draw_page(page: Page, report: NatalReport, cache: dict) -> Image.Image:
    image = Image.new("RGB", (PAGE_W, PAGE_H), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    for op in page.ops:
        if op.kind == "text":
            draw.text(
                (op.x, op.y),
                op.text,
                font=_font(op.px),
                fill=op.fill,
                stroke_width=1 if op.bold else 0,
                stroke_fill=op.fill,
            )
        elif op.kind == "rect":
            draw.rectangle((op.x, op.y, op.x + op.w, op.y + op.h), fill=op.fill, outline=op.outline, width=2)
        elif op.kind == "line":
            draw.line((op.x, op.y, op.x + op.w, op.y), fill=op.fill, width=3)
        elif op.kind == "picture":
            style, varga = op.chart
            if op.chart not in cache:
                cache[op.chart] = ci.render_chart_image(report, style, True, varga)
            image.paste(
                cache[op.chart].resize((round(op.w), round(op.h)), Image.LANCZOS), (round(op.x), round(op.y))
            )
    return image


def render_pdf(doc: Document) -> bytes:
    """The Jataka as PDF bytes, one A4 portrait page per laid-out page."""
    from .. import service

    report = service.natal_report(doc.birth)
    cache: dict = {}
    images = [draw_page(p, report, cache) for p in layout(doc)]
    out = io.BytesIO()
    images[0].save(out, "PDF", save_all=True, append_images=images[1:], resolution=DPI, quality=85)
    return out.getvalue()
