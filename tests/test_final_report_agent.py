from unittest.mock import patch

import pandas as pd
import pytest

from agents.final_report_agent import export_final_report, final_report_agent, review_report_cover
from agents.valuation_agent import review_valuation, valuation_agent


def valuation_snapshot():
    inputs = {
        "market_data": {
            "ticker": "DEMO", "first_date": "2026-09-01", "latest_date": "2026-09-03",
            "statistics": {"cumulative_return": .08, "annualised_volatility": .22},
            "prices": pd.DataFrame({"Close": [90, 92, 97.2]}, index=pd.date_range("2026-09-01", periods=3)),
        },
        "financial_research": {},
        "macro_environment": {},
        "market_competitor": {},
    }
    return valuation_agent.invoke({
        "ticker": "DEMO", "company_name": "Demo Holdings", "industry": "Business services",
        "markets": ["US"], "research_outputs": inputs,
        "dcf_assumptions": {
            "base_fcff": 100, "net_debt": 200, "shares_outstanding": 10,
            "terminal_growth": 0, "scenarios": {
                "bear": {"fcff_growth": 0, "wacc": "0.12"},
                "base": {"fcff_growth": 0, "wacc": "0.10"},
                "bull": {"fcff_growth": 0, "wacc": "0.08"},
            },
        },
    })


def test_cover_review_and_actual_pdf_export(tmp_path):
    valuation = review_valuation(valuation_snapshot(), approved=True)
    original = final_report_agent.invoke({"valuation_output": valuation})["report_draft"]
    draft = review_report_cover(original, {
        "title": "Reviewed valuation", "subtitle": "Investment committee",
        "author": "Alex Research", "date": "2026-11-27", "theme": "orchid",
    })
    assert original["cover"]["theme"] == "ocean"
    assert draft["price_series"][-1] == ["2026-09-03", 97.2]
    assert original["valuation_report"] == draft["valuation_report"]
    path = tmp_path / "report.pdf"
    with pytest.raises(ValueError, match="Submit"):
        export_final_report(draft, path, submitted=False)
    assert not path.exists()
    assert export_final_report(draft, path, submitted=True) == path
    data = path.read_bytes()
    assert data.startswith(b"%PDF-")
    assert b"Reviewed valuation" in data
    assert b"Alex Research" in data
    assert b"/FontFile2" in data
    with pytest.raises(FileExistsError):
        export_final_report(draft, path, submitted=True)
    assert path.read_bytes() == data


def test_draft_can_export_without_approving_dcf_and_invalid_cover_is_rejected(tmp_path):
    valuation = valuation_snapshot()
    draft = final_report_agent.invoke({
        "valuation_output": valuation["valuation_report"],
    })["report_draft"]
    assert draft["valuation_report"]["dcf"]["status"] == "provisional"
    assert draft["valuation_report"]["price_target"]["target_usd"] is not None
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        review_report_cover(draft, {"date": "27/11/2026"})
    with pytest.raises(ValueError, match="Choose a theme"):
        review_report_cover(draft, {"theme": "unknown"})
    export_final_report(draft, tmp_path / "provisional.pdf", submitted=True)


def test_failed_render_leaves_no_pdf(tmp_path):
    draft = final_report_agent.invoke({"valuation_output": valuation_snapshot()})["report_draft"]
    with patch("agents.final_report_agent.render_pdf", side_effect=ValueError("layout")):
        with pytest.raises(ValueError, match="layout"):
            export_final_report(draft, tmp_path / "report.pdf", submitted=True)
    assert list(tmp_path.iterdir()) == []


def test_price_chart_uses_six_months_and_draws_three_dotted_targets():
    from reportlab.lib import colors
    from tools.valuation_pdf import chart_scenarios, plot_price

    valuation = valuation_snapshot()
    valuation["valuation_report"]["market"]["market_quote"] = {"currency": "USD"}
    valuation["market_data"]["prices"] = pd.DataFrame(
        {"Close": [70, 80, 90, 95]},
        index=pd.to_datetime(["2026-02-26", "2026-02-28", "2026-05-01", "2026-08-28"]),
    )
    draft = final_report_agent.invoke({"valuation_output": valuation})["report_draft"]
    assert draft["price_series"] == [["2026-02-28", 80], ["2026-05-01", 90], ["2026-08-28", 95]]
    report = draft["valuation_report"]
    paths = chart_scenarios(report, (colors.teal, colors.blue, colors.orange))
    assert {item[0] for item in paths} == {"Bear", "Base", "Bull"}
    chart = plot_price(draft["price_series"], 470, colors.teal, paths)
    dotted = [entry for entry in chart.contents if getattr(entry, "strokeDashArray", None)]
    assert len(dotted) == 3
    assert len({(line.x1, line.y1) for line in dotted}) == 1
    report["market"]["market_quote"]["currency"] = "EUR"
    assert chart_scenarios(report, (colors.teal, colors.blue, colors.orange)) == []
