from decimal import Decimal

import pytest

from agents.financial_analysis_agent import financial_analysis_agent
from tools.financial_analysis.statement_ratios import (
    SOLVENCY_RATIOS,
    solvency_metrics,
    validate_statement_ratios,
)
from tools.financial_statements.balance_sheet import extract_balance_sheet
from tools.financial_statements.income_statement_annual import build_annual_income_statements
from tools.financial_statements.income_statement_quarterly import build_quarterly_income_statements
from tools.financial_statements.normalization import normalize_balance_sheet


PERIOD_END = "2025-12-31"


def metrics(**values):
    return {name: {"value": value} for name, value in values.items()}


def statement(period_end=PERIOD_END, **values):
    return {"period_end": period_end, "metrics": metrics(**values)}


def test_graph_calculates_solvency_and_valuation_without_cash_flow_inputs():
    result = financial_analysis_agent.invoke({
        "ticker": "TEST",
        "annual_income_statements": [
            statement("2024-12-31", revenue=500),
            statement(revenue=800, diluted_eps=4, operating_income=50, interest_expense=10),
        ],
        "quarterly_income_statements": [
            statement(revenue=300, operating_income=20, interest_expense=5),
        ],
        "ttm_income_statements": [
            statement(revenue=1000, diluted_eps=5, operating_income=72, interest_expense=12),
        ],
        "balance_sheets": [
            statement(
                total_assets=1000, total_liabilities=600, shareholders_equity=400,
                long_term_debt=200, common_shares_outstanding=20,
            ),
        ],
        "valuation_prices": {PERIOD_END: "100"},
    })

    assert "profitability" in result
    assert result["liquidity"]["annual"] == []
    solvency = result["solvency"]
    assert [item["period_end"] for item in solvency["annual"]] == [PERIOD_END, "2024-12-31"]
    annual = solvency["annual"][0]["metrics"]
    assert {name: item["value"] for name, item in annual.items()} == {
        "liabilities_to_assets": Decimal("0.6"),
        "liabilities_to_equity": Decimal("1.5"),
        "long_term_debt_to_equity": Decimal("0.5"),
        "equity_to_assets": Decimal("0.4"),
        "interest_coverage": Decimal("5"),
    }
    assert solvency["quarterly"][0]["metrics"]["interest_coverage"]["value"] == 4
    assert solvency["ttm"][0]["metrics"]["interest_coverage"]["value"] == 6

    valuation = result["valuation"]
    assert set(valuation) == {"annual", "ttm"}
    assert valuation["annual"][0]["closing_price"] == 100
    assert {name: item["value"] for name, item in valuation["annual"][0]["metrics"].items()} == {
        "price_to_earnings": Decimal("25"),
        "price_to_book": Decimal("5"),
        "price_to_sales": Decimal("2.5"),
    }
    assert valuation["ttm"][0]["metrics"]["price_to_earnings"]["value"] == 20
    assert result["valuation_tables"]["annual"]["rows"][0]["values"] == ["25.00x", "N/A"]
    assert result["solvency_tables"]["annual"]["rows"][0]["values"] == ["0.60x", "N/A"]
    assert result["valuation_validation"]["status"] == "validated_with_gaps"
    assert result["solvency_validation"]["status"] == "validated_with_gaps"


@pytest.mark.parametrize(("price", "status"), [
    (None, "insufficient_data"), ("NaN", "insufficient_data"),
    (0, "not_meaningful"), (-1, "not_meaningful"),
])
def test_unusable_price_is_reported_as_a_gap(price, status):
    result = financial_analysis_agent.invoke({
        "annual_income_statements": [statement(revenue=40, diluted_eps=2)],
        "quarterly_income_statements": [],
        "ttm_income_statements": [],
        "balance_sheets": [statement(shareholders_equity=10, common_shares_outstanding=5)],
        "valuation_prices": {PERIOD_END: price},
    })
    ratios = result["valuation"]["annual"][0]["metrics"]
    assert {item["status"] for item in ratios.values()} == {status}
    assert all(item["value"] is None for item in ratios.values())


def test_negative_equity_and_earnings_and_missing_period_end_shares():
    result = financial_analysis_agent.invoke({
        "annual_income_statements": [
            statement(revenue=800, diluted_eps=-4, operating_income=-12, interest_expense=3),
            statement("2024-12-31", revenue=500, diluted_eps=5),
        ],
        "quarterly_income_statements": [],
        "ttm_income_statements": [],
        "balance_sheets": [
            statement(total_assets=100, total_liabilities=120, shareholders_equity=-20,
                      common_shares_outstanding=5),
            statement("2024-12-31", shareholders_equity=10, diluted_weighted_average_shares=5),
        ],
        "valuation_prices": {PERIOD_END: 100, "2024-12-31": 50},
    })

    annual = result["solvency"]["annual"][0]["metrics"]
    assert annual["liabilities_to_equity"]["status"] == "not_meaningful"
    assert annual["equity_to_assets"]["value"] == Decimal("-0.2")
    assert annual["interest_coverage"]["value"] == -4

    loss, missing_shares = result["valuation"]["annual"]
    assert loss["metrics"]["price_to_earnings"]["status"] == "not_meaningful"
    assert loss["metrics"]["price_to_book"]["status"] == "not_meaningful"
    assert missing_shares["metrics"]["price_to_earnings"]["value"] == 10
    assert missing_shares["metrics"]["price_to_sales"]["status"] == "insufficient_data"


def test_solvency_validation_rejects_duplicate_dates_and_nonfinite_results():
    ratios = solvency_metrics({}, {})
    ratios["equity_to_assets"].update(value=Decimal("Infinity"), status="available")
    observation = {"period_end": PERIOD_END, "period_type": "annual", "metrics": ratios}
    result = validate_statement_ratios({"annual": [observation, observation]}, SOLVENCY_RATIOS)
    assert result["status"] == "failed"
    assert any("duplicate" in error for error in result["errors"])
    assert any("equity_to_assets" in error for error in result["errors"])


def test_sec_inputs_include_reported_interest_and_period_end_shares():
    filing = {"end": PERIOD_END, "filed": "2026-02-01", "accn": "test", "form": "10-K"}
    annual = {**filing, "start": "2025-01-01"}
    quarter = {**filing, "start": "2025-10-01"}
    company_facts = {"facts": {"us-gaap": {
        "Assets": {"units": {"USD": [{**filing, "val": 100}]}},
        "CommonStockSharesOutstanding": {"units": {"shares": [{**filing, "val": 20}]}},
        "OperatingIncomeLoss": {"units": {"USD": [
            {**annual, "val": 50}, {**quarter, "val": 20},
        ]}},
        "InterestExpense": {"units": {"USD": [
            {**annual, "val": 10}, {**quarter, "val": 4},
        ]}},
    }}}

    balance = normalize_balance_sheet(extract_balance_sheet(company_facts))[0]
    assert balance["metrics"]["common_shares_outstanding"]["unit"] == "shares"
    assert balance["metrics"]["common_shares_outstanding"]["value"] == 20
    annual_income = build_annual_income_statements(company_facts)[0]
    quarterly_income = build_quarterly_income_statements(company_facts)[0]
    assert annual_income["metrics"]["interest_expense"]["value"] == 10
    assert quarterly_income["metrics"]["interest_expense"]["value"] == 4
