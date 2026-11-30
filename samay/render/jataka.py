"""The Jataka (full horoscope) as page content: title page, chart pictures, tables and the checked readings.

This module only decides WHAT goes in the document; `jataka_pdf` lays it out and draws it. Everything here is the engine's
own numbers or the output of rules that a person has checked (the same views the chat answers use); an unchecked rule
is never quoted, and a part with nothing checked says so in one line. Nothing here predicts anything beyond those rules.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .. import qa, service
from ..engine.ephemeris import GRAHAS
from ..engine.profiles import load_profile
from ..engine.vedic import (
    DASHA_YEARS,
    NAKSHATRAS,
    RASHIS,
    SIGN_LORDS,
    SIGNS,
    antardashas,
    house_from,
    nakshatra,
    sign_index,
)
from ..models import ResolvedBirth
from ..subject import SELF, Subject
from . import prompts
from .text import (
    DISCLAIMER,
    render_lagna,
    render_moon,
    render_reading,
    render_second,
    render_signs,
    render_yogas,
)

TITLE = "Janma Kundali (Jataka)"
NOTE_NO_READING = (
    "Nothing in this part has been checked against its source yet, so it is left out rather than guessed."
)
POSITIONS_NOTE = (
    "Houses are whole signs counted from the rising sign (lagna). Rahu and Ketu are the mean lunar nodes. "
    "Positions are sidereal."
)
NAVAMSA_NOTE = (
    "The navamsa (D9) divides each sign into nine equal parts of 3 degrees 20 minutes; this chart places every planet "
    "and the rising sign by the part they are in."
)
DASHA_NOTE = (
    "Vimshottari chapters (dashas) follow the Moon's nakshatra at birth. The chapter that began before birth is shown "
    "from birth. Sub-chapters are shown for the running chapter and the next one."
)
READINGS_INTRO = (
    "Only readings from texts that a person has checked against the source are given here, in plain words, each with its "
    "source. They are traditional ideas for reflection, not a forecast, and many will not fit a modern life."
)


@dataclass(frozen=True)
class Heading:
    text: str


@dataclass(frozen=True)
class Text:
    """Plain text; a line starting with "• " is a bullet, a blank line separates paragraphs."""

    text: str
    small: bool = False


@dataclass(frozen=True)
class Table:
    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    widths: tuple[float, ...]  # fractions of the page width, summing to 1
    highlight: frozenset[int] = frozenset()  # row numbers drawn emphasised (the running chapter)


@dataclass(frozen=True)
class Pictures:
    """Charts drawn side by side: (style, varga) for each."""

    charts: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class Section:
    title: str
    blocks: tuple[Heading | Text | Table | Pictures, ...]


@dataclass(frozen=True)
class Document:
    name: str  # whose horoscope; "" for the user's own
    footer: str
    sections: tuple[Section, ...]
    birth: ResolvedBirth

    def all_text(self) -> str:
        """Every string the document will print, for tests and for a quick look."""
        parts: list[str] = [self.name, self.footer]
        for s in self.sections:
            parts.append(s.title)
            for b in s.blocks:
                if isinstance(b, Heading | Text):
                    parts.append(b.text)
                elif isinstance(b, Table):
                    parts += [*b.header, *(c for row in b.rows for c in row)]
        return "\n".join(parts)


def _day(moment: datetime) -> str:
    return f"{moment.day} {moment:%b %Y}"


def _clock(moment: datetime) -> str:
    return f"{moment.hour % 12 or 12}:{moment.minute:02d} {'am' if moment.hour < 12 else 'pm'}"


def _dms(value: float) -> str:
    d = int(value)
    m = int((value - d) * 60)
    s = round(((value - d) * 60 - m) * 60)
    if s == 60:
        m, s = m + 1, 0
    if m == 60:
        d, m = d + 1, 0
    return f"{d} deg {m:02d}' {s:02d}\""


def _coord(value: float, pos: str, neg: str) -> str:
    return f"{abs(value):.4f} deg {pos if value >= 0 else neg}"


def _offset(delta: timedelta) -> str:
    minutes = round(delta.total_seconds() / 60)
    sign = "+" if minutes >= 0 else "-"
    return f"UTC{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"


def _title_section(birth: ResolvedBirth, name: str, now: datetime, who: Subject) -> Section:
    natal = service.natal_report(birth)
    profile = load_profile(birth.profile)
    chart, stamp, prov = natal.chart, natal.stamp, birth.provenance
    rows = [
        ("Name", name or "(the person who asked)"),
        ("Born", f"{_day(birth.local)}, {_clock(birth.local)} (local time as entered)"),
        ("Place", birth.place.label),
        (
            "Latitude, longitude",
            f"{_coord(birth.place.latitude, 'N', 'S')}, {_coord(birth.place.longitude, 'E', 'W')}",
        ),
        ("Time zone", f"{birth.place.tz}, {_offset(prov.offset)} at birth"),
        ("Offset source", prov.offset_source),
        ("Universal time (UTC)", f"{_day(birth.utc)}, {birth.utc:%H:%M}"),
        (
            "Ayanamsa",
            f"{profile.ayanamsa.replace('_', ' ').title()}, {_dms(chart.ayanamsa)} at birth",
        ),
        ("Lunar nodes", f"{profile.node.title()} nodes"),
        ("Tradition profile", f"{stamp.profile_id} ({profile.name})"),
        ("Version stamp", f"{stamp.code()}  ({stamp.short()})"),
        ("Prepared", _day(now)),
    ]
    blocks: list[Heading | Text | Table | Pictures] = [
        Text(f"{TITLE}\n{name or 'Birth chart'}"),
        Table(("", ""), tuple(rows), (0.28, 0.72)),
    ]
    if prov.warning:
        blocks.append(Text(prov.warning, small=True))
    if prov.approx_note:
        blocks.append(Text(prov.approx_note, small=True))
    if who.minor:
        blocks.append(Text(prompts.MINOR_NOTE, small=True))
    blocks.append(Text(DISCLAIMER))
    return Section("Birth details", tuple(blocks))


def _positions_section(birth: ResolvedBirth) -> Section:
    chart = service.natal_report(birth).chart
    lagna = sign_index(chart.ascendant)
    rows = []

    def row(name: str, lon: float, retro: bool, motion: str = "") -> tuple[str, ...]:
        sign = sign_index(lon)
        n, pada = nakshatra(lon)
        return (
            name,
            f"{SIGNS[sign]} ({RASHIS[sign]})",
            f"{int(lon % 30)} deg {int((lon % 30) % 1 * 60):02d}'",
            f"{NAKSHATRAS[n]}, pada {pada}",
            str(house_from(lagna, sign)),
            "retrograde" if retro else motion,
        )

    rows.append(row("Lagna (rising sign)", chart.ascendant, False))
    for g in GRAHAS:
        p = chart.planets[g]
        rows.append(row(g.title(), p.longitude, p.retrograde and g not in ("rahu", "ketu")))
    table = Table(
        ("Planet", "Sign", "Degrees", "Nakshatra", "House", "Motion"),
        tuple(rows),
        (0.19, 0.22, 0.12, 0.24, 0.08, 0.15),
    )
    return Section("Planetary positions", (table, Text(POSITIONS_NOTE, small=True)))


def _rows_for(periods, born: datetime, now: datetime, with_years: bool):
    rows, running = [], set()
    periods = [
        p for p in periods if p.end > born
    ]  # a sub-chapter that ended before the birth is not part of this life
    for i, p in enumerate(periods):
        start = "birth" if p.start < born else _day(p.start)
        name = p.lord.title()
        if p.contains(now):
            running.add(i)
            name += " (running)"
        row = (name, start, _day(p.end))
        rows.append(row + ((f"{DASHA_YEARS[p.lord]}",) if with_years else ()))
    return tuple(rows), frozenset(running)


def _dasha_section(birth: ResolvedBirth, now: datetime) -> Section:
    natal = service.natal_report(birth)
    rows, running = _rows_for(natal.dashas, birth.utc, now, True)
    blocks: list[Heading | Text | Table | Pictures] = [
        Table(("Chapter (mahadasha)", "From", "To", "Years"), rows, (0.34, 0.24, 0.24, 0.18), running),
        Text(DASHA_NOTE, small=True),
    ]
    now_index = next((i for i, p in enumerate(natal.dashas) if p.contains(now)), None)
    if now_index is not None:
        for p in natal.dashas[now_index : now_index + 2]:
            sub_rows, sub_running = _rows_for(antardashas(p), birth.utc, now, False)
            blocks.append(Heading(f"Sub-chapters of the {p.lord.title()} chapter"))
            blocks.append(
                Table(("Sub-chapter (antardasha)", "From", "To"), sub_rows, (0.42, 0.29, 0.29), sub_running)
            )
    return Section("Vimshottari dasha", tuple(blocks))


def _houses_section(birth: ResolvedBirth) -> Section:
    chart = service.natal_report(birth).chart
    lagna = sign_index(chart.ascendant)
    rows = []
    for h in range(1, 13):
        sign = (lagna + h - 1) % 12
        here = [g.title() for g in GRAHAS if sign_index(chart.planets[g].longitude) == sign]
        rows.append(
            (str(h), f"{SIGNS[sign]} ({RASHIS[sign]})", SIGN_LORDS[sign].title(), ", ".join(here) or "-")
        )
    table = Table(("House", "Sign", "Lord", "Planets in it"), tuple(rows), (0.12, 0.30, 0.18, 0.40))
    return Section(
        "Houses (bhavas)", (table, Text("Whole-sign houses; the 1st house is the rising sign.", small=True))
    )


def _readings_sections(
    birth: ResolvedBirth, now: datetime, who: Subject, tz: str | None
) -> tuple[Section, ...]:
    """The checked readings, one section each. Each reuses the view the chat answer for that topic is built from."""
    pieces: list[tuple[str, list[str]]] = []

    def answer(topic: str):
        return qa.answer_topic(topic, birth, now, None, "", who, tz)

    lagna = answer("chart:lagna")
    pieces.append(("Rising sign", [render_lagna(lagna, who)]))
    moon = answer("chart:moon")
    pieces.append(("Moon sign and birth nakshatra", [render_moon(moon.moon, full=False, who=who)]))
    placed: list[str] = []
    for g in GRAHAS:
        a = answer(f"planet:{g}")
        if a.reading is not None:
            placed.append(
                f"{render_reading(a.reading, a.shares, full=False, who=who)}\nSource: {a.reading.citation} · checked"
            )
        placed += [render_second(v, who) + f"\nSource: Phaladeepika 8.{v.verse} · checked" for v in a.second]
    if (
        who.minor
    ):  # the house and yoga readings speak of adult life; a child's horoscope keeps to the gentle parts
        pieces.append(("Planets in the signs and houses, and yogas", [prompts.JATAKA_CHILD_SKIPPED]))
    else:
        pieces.append(("Planets in their signs", [render_signs(answer("chart:signs"), who)]))
        pieces.append(("Planets in the houses", placed or [NOTE_NO_READING]))
        pieces.append(("Yogas", [render_yogas(qa._yogas_view(birth), who, full=False)]))
    blocks: list[Heading | Text | Table | Pictures] = [Text(READINGS_INTRO, small=True)]
    if who.minor:
        blocks.append(Text(prompts.MINOR_NOTE, small=True))
    for title, texts in pieces:
        blocks.append(Heading(title))
        blocks += [Text(t) for t in texts]
    return (Section("Checked readings", tuple(blocks)),)


def build(
    birth: ResolvedBirth, who: Subject = SELF, now: datetime | None = None, tz: str | None = None
) -> Document:
    """The whole Jataka for one birth. `who` is the person it is about (their name goes on the title page and in the
    footer); a child's readings carry the usual note that the texts describe adult life."""
    now = now or datetime.now(birth.utc.tzinfo)
    name = who.name or ""
    sections = (
        _title_section(birth, name, now, who),
        Section("Rashi chart (D1)", (Pictures((("south", 1), ("north", 1))),)),
        Section(
            "Navamsa chart (D9)", (Pictures((("south", 9), ("north", 9))), Text(NAVAMSA_NOTE, small=True))
        ),
        _positions_section(birth),
        _dasha_section(birth, now),
        _houses_section(birth),
        *_readings_sections(birth, now, who, tz),
    )
    return Document(name, f"Samay · {name or 'Jataka'} · {TITLE}", sections, birth)
