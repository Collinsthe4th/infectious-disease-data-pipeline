"""Cases found by the extraction audit (Nov 2026), built from the text of the real reports."""

from src.extraction.classify import classify
from src.extraction.parsers import _realign
from src.extraction.text_readers import read_reporting_week_deaths, read_since_january, read_summary_cards

LASSA_W34 = ("Lassa Fever Situation Report Epi Week: 33 2021 Nigeria Centre for Disease Control "
             "Lassa fever Situation Report Epi Week 34: 23 – 29 August 2021 Key Points Table 1: Summary of current "
             "week (34), cumulative from Epi week 01–34, 2021")
MPOX_W20 = ("TITLE: UPDATE ON MPOX (MPX) IN NIGERIA SERIAL NUMBER: 20 EPI-WEEK: 29 DATE: May 21, 2023 "
            "Table 1 – Key Indicators Reporting Year week 2023 Week 20 15 1 0 0.0 1 1 Current 2023 Week 20 695 79 2")


def test_body_week_wins_when_the_listing_agrees():
    assert classify(LASSA_W34, listing_title="An update of Lassa fever outbreak in Nigeria for Week 34").epi_week == 34
    assert classify(MPOX_W20, listing_title="An update of Mpox outbreak in Nigeria for Week 20").epi_week == 20


def test_title_week_kept_without_agreement():
    assert classify(LASSA_W34, listing_title="An update of Lassa fever outbreak in Nigeria for Week 33").epi_week == 33
    assert classify(LASSA_W34).epi_week == 33


def test_realign_shifted_table_cells():
    fields = [None, None, None, "suspected", "confirmed", None, "deaths", None, "cfr", "affected"]
    row = ["Jan to Jun 2025", "", "", "10,266", "4,972", "48", "", "", "0.97%", "State(s): 36 + FCT"]
    names, cells = _realign(fields, row)
    assert dict(zip(names, cells)) == {"suspected": "10,266", "confirmed": "4,972", "deaths": "48", "cfr": "0.97%"}


def test_realign_leaves_aligned_rows_alone():
    fields = ["period", "suspected", "confirmed", "deaths", "cfr"]
    row = ["Current week", "58", "2", "0", "0.0%"]
    assert _realign(fields, row) == (fields, row)


def test_since_january_without_spaces():
    text = ("AsatJuly25,2021,atotalof27,186suspectedcasesincluding653deaths(CFR 2.4%)havebeenreportedfrom22states"
            "andFCT(Benue,Delta)since thebeginningof2021")
    assert read_since_january(text, 2021) == {"cum_suspected": 27186, "cum_deaths": 653}


def test_reporting_week_deaths():
    text = ("Inthereportingweek,eightstatesreported650suspectedcases-Bauchi(280).Ofthis,there wasnoconfirmedcase "
            "Therewere7deathsfromJigawa(4)andZamfara(3)stateswithCFR1.1% Epi-Summary AsatJuly25,2021")
    assert read_reporting_week_deaths(text) == {"suspected": 650, "deaths": 7}


def test_summary_cards_with_misspelt_heading():
    text = ("CUMMULATIVE FOR 1st JANUARY 2021 – 31st APRIL 2022 a total of 625 suspected cases ... "
            "625 36 SUSPECTED STATES WITH CASES SUSPECTED CASES 0 0 CONFIRMED STATES WITH CASES CONFIRMED CASES "
            "0 0 DEATHS IN STATES WITH CONFIRMED DEATHS IN CASES CONFIRMED CASES")
    assert read_summary_cards(text, 2022) == {"cum_confirmed": 0, "cum_deaths": 0}
    sept = ("CUMULATIVE FOR 1ST JANUARY – 30TH SEPTEMBER 2023 ... 2,203 36 + FCT STATES WITH SUSPECTED SUSPECTED "
            "CASES CASES 21 7 CONFIRMED STATE WITH CASES CONFIRMED CASES 0 0 DEATHS IN STATES WITH CONFIRMED")
    assert read_summary_cards(sept, 2023) == {"cum_confirmed": 21, "cum_deaths": 0}
    assert read_summary_cards(sept, 2024) == {}


def test_reporting_week_deaths_in_one_sentence():
    text = ("Inthereportingweek,sixstatesreported1,786suspectedcases-Bauchi(1,239),Kano,(362),3RDTconfirmedfrom "
            "Niger Stateand16deathswithCFR0.86% Onenewstate")
    assert read_reporting_week_deaths(text) == {"suspected": 1786, "deaths": 16}


def test_cumulative_from_mid_year_is_not_year_to_date():
    from src.extraction.parsers import cumulative_is_calendar
    assert not cumulative_is_calendar("Cumulative (Epi week 40 - 43 in 2023)", 2023)
    assert cumulative_is_calendar("Cumulative (Epi week 1 - 43 in 2023)", 2023)
    assert cumulative_is_calendar("2022 Cumulative (Week 7)", 2022)


def test_daily_check_refreshes_analytics_only_after_new_figures():
    import pytest
    pytest.importorskip("sqlalchemy")
    from src.orchestration.pipeline import RunContext, should_run_analytics
    from src.storage.repository import RunStats
    assert should_run_analytics("daily_check", 39) and not should_run_analytics("daily_check", 0)
    assert should_run_analytics("weekly", 0)
    # the counter that decides must survive the per-step flush that resets stats
    ctx = RunContext(engine=None, settings=None, run_id=None, stats=RunStats())
    ctx.rows_loaded += 39
    ctx.stats = RunStats()
    assert should_run_analytics("daily_check", ctx.rows_loaded)
