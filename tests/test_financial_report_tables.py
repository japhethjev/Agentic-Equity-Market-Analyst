from tools.company_valuation import equity_dcf
from tools.financial_report_tables import build_financial_tables, forecast_tables
from tests.test_valuation_agent import ASSUMPTIONS


def statement(end, **values):
    return {"period_end": end, "metrics": {key: {"value": value} for key, value in values.items()}}


def test_financial_periods_are_columns_with_metrics_and_ttm_labeled():
    statements = {
        "annual_income_statements": [
            statement("2025-06-30", revenue=240_000_000, gross_profit=120_000_000, diluted_eps=2),
            statement("2024-06-30", revenue=200_000_000),
        ],
        "ttm_income_statements": [statement("2025-09-30", revenue=250_000_000, diluted_eps=2.1)],
        "balance_sheets": [statement("2025-09-30", total_assets=300_000_000)],
    }
    income, balance = build_financial_tables(statements, {})
    assert income["headers"] == ["Financial metric", "FY 2024", "FY 2025", "TTM 2025-09-30"]
    assert income["rows"] == [
        ["Revenue", "200.00", "240.00", "250.00"],
        ["Gross profit", "—", "120.00", "—"],
        ["Diluted EPS (USD/share)", "—", "2.00", "2.10"],
    ]
    assert balance["headers"][-1] == "Latest 2025-09-30"


def test_forecast_tables_show_years_across_the_top():
    dcf = equity_dcf({**ASSUMPTIONS, "forecast_years": 6, "base_fcff": 100_000_000})
    first, continuation = forecast_tables(dcf)
    assert first["headers"] == ["Forecast metric", "Year 1", "Year 2", "Year 3", "Year 4", "Year 5"]
    assert first["rows"][0] == ["Base FCFF", "100.00", "100.00", "100.00", "100.00", "100.00"]
    assert continuation["headers"] == ["Forecast metric", "Year 6"]
