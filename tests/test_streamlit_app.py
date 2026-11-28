from datetime import date
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from agents.valuation_agent import valuation_agent
from streamlit_app import peer_observations
from tests.test_final_report_agent import valuation_snapshot


def test_peer_entries_keep_complete_sourced_rows_and_skip_names_only():
    records, skipped = peer_observations([
        {"company": "Alphabet Corporation", "value": float("nan")},
        {"company": "Peer B", "multiple": "P/B", "value": 4.5,
         "as_of": date(2026, 11, 28), "url": "https://example.org/peer"},
        {"company": " ", "value": None},
    ])

    assert skipped == [1]
    assert records == [{
        "company": "Peer B", "multiple": "price_to_book", "value": "4.5",
        "as_of": "2026-11-28", "url": "https://example.org/peer", "basis": "latest_book",
    }]


def test_streamlit_runs_research_with_empty_peer_editor():
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "streamlit_app.py").run()
    assert not app.exception
    app.text_input[0].set_value("MSFT")
    app.selectbox[0].set_value("Software—Infrastructure")
    next(item for item in app.text_input if item.label == "Suggested macro policy topics").set_value(
        "interest rates, export controls"
    )
    with patch.object(valuation_agent, "invoke", return_value=valuation_snapshot()) as invoke:
        next(button for button in app.button if button.label == "Run research").click().run()
    assert not app.exception
    assert invoke.call_args.args[0]["ticker"] == "MSFT"
    assert invoke.call_args.args[0]["peer_comparables"] == []
    assert invoke.call_args.args[0]["industry"] == "Software—Infrastructure"
    assert invoke.call_args.args[0]["keywords"] == ["interest rates", "export controls"]


def test_company_research_requires_industry_or_sector():
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "streamlit_app.py").run()
    app.text_input[0].set_value("MSFT")
    with patch.object(valuation_agent, "invoke") as invoke:
        next(button for button in app.button if button.label == "Run research").click().run()
    assert not app.exception
    assert "select an industry or sector" in app.error[0].value
    invoke.assert_not_called()
