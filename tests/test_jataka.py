"""The whole-chart overview ("give me the full info on ASH") and the Jataka PDF behind it."""

from datetime import UTC, datetime

import pytest

from samay import qa, service
from samay.engine.paths import EPHEMERIS_PATH
from samay.models import BirthInput
from samay.render import chart_image as ci
from samay.render import jataka, jataka_pdf, prompts
from samay.render.text import render_answer
from samay.subject import SELF, Subject

needs_kernel = pytest.mark.skipif(not EPHEMERIS_PATH.exists(), reason="ephemeris file not present")
NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)
NAMES = frozenset({"ash", "maya"})


@pytest.fixture
def checked(monkeypatch):
    """The shipped rules files as they are (the suite normally reports them unchecked; see conftest)."""
    import importlib
    import pkgutil

    from samay import engine

    for info in pkgutil.iter_modules(engine.__path__):
        mod = importlib.import_module(f"samay.engine.{info.name}")
        real = getattr(getattr(mod, "load_rules", None), "__wrapped_real__", None)
        if real is not None:
            monkeypatch.setattr(mod, "load_rules", real)


@pytest.mark.parametrize(
    "question,topic",
    [
        ("Give me the full info on ASH", "chart:jataka"),
        ("tell me everything about ASH", "chart:jataka"),
        ("full reading ASH", "chart:jataka"),
        ("give me ASH's chart", "chart:jataka"),
        ("overview ASH", "chart:jataka"),
        ("overview of ASH", "chart:jataka"),
        ("summary of ASH", "chart:jataka"),
        ("what does ASH's chart say", "chart:jataka"),
        ("tell me about ASH", "chart:jataka"),
        ("full report on Maya", "chart:jataka"),
        ("my chart", "chart:jataka"),
        ("show me my birth chart", "chart:jataka"),
        ("all about me", "chart:jataka"),
        ("give me my janma kundali", "chart:jataka"),
        ("my full horoscope", "chart:jataka"),
        ("ASH's horoscope", "chart:jataka"),
        ("my horoscope", "future:overview"),  # as before: a horoscope with no name or "full" is the future
        ("full jataka for ASH", "chart:jataka"),
        ("tell me about me", "chart:jataka"),
        # a specific subject always wins
        ("tell me about Jupiter", "planet:jupiter"),
        ("tell me about my career", "life:career"),
        ("tell me about my health", "life:health"),
        ("tell me about ASH's career", "life:career"),
        ("tell me about Saturn in the 7th house", "planet:saturn"),
        ("full info on my dasha", "dasha:current"),
        ("tell me everything about my moon", "planet:moon"),
        ("everything about Ekadashi", None),
        ("full moon", "planet:moon"),  # as before; panchang questions are answered before the sorter
        ("when is the next full moon", "planet:moon"),
        ("tell me my horoscope", "future:overview"),
        ("what is a horoscope", "future:overview"),
        ("tell me about Ekadashi", None),
        ("tell me about my dog", None),
        ("overview of the Mahabharata", None),
        ("tell me about", None),
    ],
)
def test_sorter_table(question, topic):
    assert qa.sort_question(question, NAMES) == topic


def test_a_name_is_needed_unless_the_message_says_me_or_my():
    assert qa.sort_question("give me the full info on ASH") is None  # nobody by that name is known
    assert qa.sort_question("give me the full info on ASH", NAMES) == "chart:jataka"
    assert qa.rule_route("give me the full info on ASH", NAMES).topic == "chart:jataka"


def test_the_topic_is_known_to_the_model_router():
    assert "chart:jataka" in qa.TOPICS
    assert "chart:jataka" in qa.TOPIC_HELP
    assert qa._parse_route("chart:jataka | ASH", {"ASH"}) == qa.Route("chart:jataka", "ASH")


@needs_kernel
def test_the_overview_is_built_from_the_chart_for_the_pune_birth(checked):
    birth = service.resolve_birth(BirthInput("1990-08-15", "14:30", "Pune"))
    answer = qa.answer_topic("chart:jataka", birth, NOW)
    text = render_answer(answer)
    assert "Scorpio (Vrishchika)" in text  # lagna
    assert "Taurus (Vrishabha)" in text and "Rohini, pada 4" in text  # Moon sign and nakshatra
    assert "Cancer (Karka)" in text  # Sun sign
    assert "Jupiter, until Feb 2033" in text and "Venus, until Sep 2027" in text  # running dasha
    assert "Phaladeepika 6" in text and text.count("•") <= 3
    assert prompts.JATAKA_ASK_MORE_SELF in text
    assert len(text) < 1500
    assert prompts.NO_TOPIC not in text


@needs_kernel
def test_the_overview_for_another_person_carries_the_name_and_a_child_skips_the_yogas(checked):
    birth = service.resolve_birth(BirthInput("2026-11-28", "08:57", "Maplewood, US", "5036588"))
    adult = render_answer(qa.answer_topic("chart:jataka", birth, NOW, None, "", Subject("ASH", "friend")))
    assert adult.startswith("👤 ASH (friend)") and "ASH's chart at a glance" in adult
    assert "their career" in adult
    child = render_answer(qa.answer_topic("chart:jataka", birth, NOW, None, "", Subject("ASH", None, True)))
    assert prompts.MINOR_NOTE in child and "Yogas found" not in child


def test_without_a_birth_it_asks_for_one():
    assert (
        render_answer(qa.answer_topic("chart:jataka", None, NOW), birth_known=False)
        == prompts.NEED_BIRTH_FOR_JATAKA
    )


def test_the_whole_chart_is_not_a_sensitive_topic():
    assert qa.sensitivity("chart:jataka", Subject("ASH", None, True)) is None


@needs_kernel
def test_the_model_is_given_the_overview_facts_and_the_standard_prompt():
    birth = service.resolve_birth(BirthInput("1990-08-15", "14:30", "Pune"))
    answer = qa.answer_topic("chart:jataka", birth, NOW)
    prompt = qa._ai_prompt("full info", answer, (), render_answer(answer))
    assert "Verified facts:" in prompt and "rising sign (lagna) is Scorpio" in prompt and "Rohini" in prompt
    assert not qa.is_prediction(answer) and not qa.is_forecast(answer)  # the AI_SYSTEM flow


# --- the Jataka PDF --------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def report():
    return service.natal_report(service.resolve_birth(BirthInput("1990-08-15", "14:30", "Pune")))


@needs_kernel
def test_navamsa_marks_use_the_navamsa_signs(report):
    d1, d9 = ci.marks_by_sign(report), ci.marks_by_sign(report, varga=9)
    assert sum(len(v) for v in d9.values()) == 9
    from samay.engine.vedic import navamsa_sign

    for planet, label in ci.LABELS.items():
        sign = navamsa_sign(report.chart.planets[planet].longitude)
        assert label in [m.text.split("(")[0].split()[0] for m in d9[sign]]
    assert ci.lagna_sign(report, 9) == navamsa_sign(report.chart.ascendant)
    assert d1 != d9
    assert next(n for n, _ in ci.north_houses(report, varga=9)) == ci.lagna_sign(report, 9) + 1


@needs_kernel
def test_the_navamsa_picture_is_a_png_and_unknown_vargas_are_refused(report):
    assert ci.render_chart_png(report, "south", varga=9)[:8] == b"\x89PNG\r\n\x1a\n"
    with pytest.raises(ValueError):
        ci.render_chart_png(report, varga=7)


@pytest.fixture
def pune(checked):
    birth = service.resolve_birth(BirthInput("1990-08-15", "14:30", "Pune"))
    return jataka.build(birth, SELF, NOW)


@needs_kernel
def test_the_title_page_has_the_birth_the_stamp_and_the_disclaimer(pune):
    title = pune.sections[0]
    cells = dict(next(b for b in title.blocks if isinstance(b, jataka.Table)).rows)
    assert cells["Born"].startswith("15 Aug 1990, 2:30 pm")
    assert cells["Time zone"].startswith("Asia/Kolkata, UTC+05:30")
    assert cells["Universal time (UTC)"] == "15 Aug 1990, 09:00"
    assert cells["Ayanamsa"].startswith("Lahiri Mean, 23 deg")
    assert "parashari-lahiri" in cells["Tradition profile"] and "rules " in cells["Version stamp"]
    assert "18.5196 deg N" in cells["Latitude, longitude"]
    assert any(isinstance(b, jataka.Text) and "not a guarantee" in b.text for b in title.blocks)


@needs_kernel
def test_the_planet_table_has_the_lagna_nodes_and_whole_sign_houses(pune):
    table = next(
        b
        for b in next(s for s in pune.sections if s.title == "Planetary positions").blocks
        if isinstance(b, jataka.Table)
    )
    rows = {r[0]: r for r in table.rows}
    assert len(table.rows) == 10 and next(iter(rows)) == "Lagna (rising sign)"
    assert rows["Lagna (rising sign)"][1] == "Scorpio (Vrishchika)" and rows["Lagna (rising sign)"][4] == "1"
    assert (
        rows["Moon"][1] == "Taurus (Vrishabha)"
        and rows["Moon"][3] == "Rohini, pada 4"
        and rows["Moon"][4] == "7"
    )
    assert rows["Saturn"][5] == "retrograde" and rows["Rahu"][5] == "" and "Ketu" in rows


@needs_kernel
def test_the_dasha_table_covers_the_life_and_marks_the_running_chapter(pune):
    section = next(s for s in pune.sections if s.title == "Vimshottari dasha")
    maha = section.blocks[0]
    assert len(maha.rows) == 9 and maha.rows[0][1] == "birth"
    running = [maha.rows[i][0] for i in maha.highlight]
    assert running == ["Jupiter (running)"]
    subs = [b for b in section.blocks if isinstance(b, jataka.Table)][1:]
    assert len(subs) == 2 and all(len(t.rows) == 9 for t in subs)
    assert [t.rows[i][0] for t in subs for i in t.highlight] == ["Venus (running)"]


@needs_kernel
def test_the_houses_table_has_twelve_houses_with_lords_and_planets(pune):
    table = next(
        b
        for b in next(s for s in pune.sections if s.title.startswith("Houses")).blocks
        if isinstance(b, jataka.Table)
    )
    assert len(table.rows) == 12 and table.rows[0][:3] == ("1", "Scorpio (Vrishchika)", "Mars")
    assert table.rows[6][3] == "Moon"  # Taurus, the 7th house from Scorpio


@needs_kernel
def test_the_readings_quote_checked_rules_and_say_so_in_one_line_when_nothing_is_checked(pune):
    text = pune.all_text()
    assert "Source: Phaladeepika" in text and "Brihat Jataka 17." in text
    assert "born with the Moon in Taurus (chapter 17." in text  # the checked text, quoted with its chapter


@needs_kernel
def test_no_text_from_an_unchecked_rule_reaches_the_pages(checked, monkeypatch):
    birth = service.resolve_birth(BirthInput("1990-08-15", "14:30", "Pune"))
    shown = jataka.build(birth, SELF, NOW).all_text()
    assert "born with the Moon in Taurus (chapter 17." in shown  # the checked text is there ...
    import importlib
    import pkgutil

    from samay import engine

    for info in pkgutil.iter_modules(
        engine.__path__
    ):  # ... and now every rules file is reported unchecked again
        mod = importlib.import_module(f"samay.engine.{info.name}")
        real = getattr(mod, "load_rules", None)
        if real is None or not hasattr(mod, "RULES_PATH"):
            continue

        def unchecked(*a, _real=real, **k):
            import dataclasses

            r = _real(*a, **k)
            return (
                dataclasses.replace(r, level="unchecked", checked_by=None)
                if getattr(r, "level", None) not in (None, "unchecked")
                else r
            )

        monkeypatch.setattr(mod, "load_rules", unchecked)
    hidden = jataka.build(birth, SELF, NOW).all_text()
    for line in shown.splitlines():
        if line.startswith(("“A person with", "“Will possess", "“A person born with it")):
            assert line not in hidden
    assert "born with the Moon in Taurus (chapter 17." not in hidden and "Phaladeepika 9." not in hidden
    assert prompts.MOON_UNCHECKED in hidden and prompts.LAGNA_UNCHECKED in hidden


@needs_kernel
def test_the_pdf_starts_with_pdf_has_the_expected_pages_and_is_small(pune):
    pdf = jataka_pdf.render_pdf(pune)
    assert pdf[:5] == b"%PDF-"
    pages = jataka_pdf.layout(pune)
    assert pdf.count(b"/Type /Page\n") + pdf.count(b"/Type /Page ") + pdf.count(b"/Type/Page/") >= len(pages)
    assert 8 <= len(pages) <= 20
    assert len(pdf) < 20 * 1024 * 1024 and len(pdf) < 50 * 1024 * 1024
    assert len(pages) == EXPECTED_PAGES


EXPECTED_PAGES = 12


@needs_kernel
def test_every_laid_out_item_fits_on_its_page(pune):
    for page in jataka_pdf.layout(pune):
        for op in page.ops:
            assert 0 <= op.x and op.x + op.w <= jataka_pdf.PAGE_W + 1
            assert op.y >= 0
            if op.kind == "text":
                assert op.y + op.px * jataka_pdf.LEADING <= jataka_pdf.PAGE_H
                assert (
                    op.x + jataka_pdf._width(op.text, op.px, op.bold)
                    <= jataka_pdf.PAGE_W - jataka_pdf.MARGIN + 40
                )
            elif op.kind in ("rect", "picture"):
                assert op.y + op.h <= jataka_pdf.PAGE_H


def test_printable_keeps_the_font_to_what_it_can_draw():
    assert jataka_pdf.printable("🌅 Rāhu • Ketu – 5′ ✓ “ok” 28°") == "Rahu - Ketu - 5' (ok) “ok” 28°".replace(
        "Rahu", "Rahu"
    )
    assert jataka_pdf.printable("a\n\n  b") == "a\n\nb"


@needs_kernel
def test_a_child_horoscope_leaves_out_the_adult_readings():
    birth = service.resolve_birth(BirthInput("2015-03-14", "06:30", "Pune"))
    doc = jataka.build(birth, Subject("Maya", "daughter", True), NOW)
    text = doc.all_text()
    assert prompts.MINOR_NOTE in text and prompts.JATAKA_CHILD_SKIPPED in text
    assert "Yogas from Phaladeepika" not in text and "in Maya's 1" not in text
