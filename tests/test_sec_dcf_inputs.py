from decimal import Decimal

from tools.dcf_review import draft_dcf
from tools.sec_dcf_inputs import cash_flow_estimate, net_debt_estimate


def annual_statement(**values):
    return {
        "period_end": "2026-06-30",
        "metrics": {
            key: {"value": value, "period_start": "2025-07-01", "source_accession": "filing-1"}
            for key, value in values.items()
        },
    }


def test_draft_prefills_cash_debt_and_cover_page_shares_from_sec():
    statements = {
        "annual_income_statements": [annual_statement(pretax_income=100, income_tax_expense=20)],
        "annual_cash_flows": [annual_statement(operating_cash_flow=100, capital_expenditure=30, cash_interest_paid=10)],
        "balance_sheets": [annual_statement(
            cash_and_equivalents=15, long_term_debt=40, current_portion_long_term_debt=10,
            short_term_borrowings=5, commercial_paper=5,
        )],
        "company_facts": {"facts": {"dei": {"EntityCommonStockSharesOutstanding": {
            "units": {"shares": [{
                "end": "2026-07-20", "filed": "2026-07-27", "form": "10-K",
                "val": 10, "accn": "filing-2",
            }]},
        }}}},
    }
    review = draft_dcf(statements, None)
    assumptions = review["assumptions"]
    assert Decimal(assumptions["base_fcff"]) == 78
    assert Decimal(assumptions["net_debt"]) == 30
    assert Decimal(assumptions["shares_outstanding"]) == 10
    assert review["provenance"]["base_fcff"]["accessions"] == ["filing-1"]
    assert review["provenance"]["shares_outstanding"]["accessions"] == ["filing-2"]


def test_derivations_require_aligned_periods_and_disclosed_debt():
    incomes = annual_statement(pretax_income=100, income_tax_expense=20, interest_expense=10)
    cash = annual_statement(operating_cash_flow=100, capital_expenditure=30)
    estimate, note = cash_flow_estimate({
        "annual_income_statements": [incomes], "annual_cash_flows": [cash],
    })
    assert estimate == 78
    assert "interest expense as a proxy" in note["explanation"]
    cash["metrics"]["capital_expenditure"]["period_start"] = "2025-08-01"
    assert cash_flow_estimate({"annual_income_statements": [incomes], "annual_cash_flows": [cash]}) is None
    assert net_debt_estimate(annual_statement(cash_and_equivalents=15)) is None


def test_financial_agent_hands_starting_inputs_to_five_year_dcf():
    from agents.financial_analysis_agent import financial_analysis_agent
    from tools.company_valuation import equity_dcf

    annual = annual_statement(revenue=500, pretax_income=100, income_tax_expense=20)
    result = financial_analysis_agent.invoke({
        "annual_income_statements": [annual],
        "quarterly_income_statements": [],
        "ttm_income_statements": [],
        "annual_cash_flows": [annual_statement(
            operating_cash_flow=100, capital_expenditure=30, cash_interest_paid=10,
        )],
        "balance_sheets": [annual_statement(
            cash_and_equivalents=15, long_term_debt=40, common_shares_outstanding=10,
        )],
    })
    draft = draft_dcf({}, None, starting_inputs=result["dcf_starting_inputs"])
    model = equity_dcf(draft["assumptions"])
    assert model["status"] == "available"
    assert model["forecast_years"] == 5
    for scenario in model["scenarios"]:
        assert len(scenario["forecast"]) == 5
        assert Decimal(scenario["forecast"][0]["fcff_usd"]) == 78 * (1 + Decimal(scenario["fcff_growth"]))


def test_partial_filing_facts_can_build_labeled_provisional_dcf():
    from tools.company_valuation import equity_dcf

    statements = {
        "annual_cash_flows": [annual_statement(operating_cash_flow=125, capital_expenditure=25)],
        "annual_income_statements": [annual_statement(diluted_weighted_average_shares=10)],
        "balance_sheets": [annual_statement(noncurrent_long_term_debt=80, cash_and_equivalents=20)],
    }
    draft = draft_dcf(statements, None)
    assert Decimal(draft["assumptions"]["base_fcff"]) == 100
    assert Decimal(draft["assumptions"]["net_debt"]) == 60
    assert "after financing interest" in draft["provenance"]["base_fcff"]["explanation"]
    assert "weighted-average" in draft["provenance"]["shares_outstanding"]["explanation"]
    assert equity_dcf(draft["assumptions"])["status"] == "available"


def test_cash_interest_addback_without_usable_reported_tax_is_labeled():
    estimate, note = cash_flow_estimate({
        "annual_cash_flows": [annual_statement(
            operating_cash_flow=100, capital_expenditure=30, cash_interest_paid=10,
        )],
        "annual_income_statements": [annual_statement(pretax_income=-10, income_tax_expense=10)],
    })
    assert estimate == Decimal("77.90")
    assert "illustrative 21%" in note["explanation"]


def test_empty_filings_identify_specific_missing_dcf_inputs():
    from tools.company_valuation import equity_dcf

    result = equity_dcf(draft_dcf({}, None)["assumptions"])
    assert result["status"] == "invalid_assumptions"
    for field in ("base fcff", "net debt", "shares outstanding"):
        assert field in result["reason"]


def test_direct_sec_cash_flow_pairs_survive_capex_tag_change_and_missing_quarters():
    def filing(start, end, filed, value, form, accession):
        return {"start": start, "end": end, "filed": filed, "val": value, "form": form, "accn": accession}

    def observations(annual, ytd, earlier_ytd):
        return [
            filing("2025-07-01", "2026-06-30", "2026-07-29", annual, "10-K", "fy"),
            filing("2026-07-01", "2026-09-30", "2026-10-28", ytd, "10-Q", "now"),
            filing("2025-07-01", "2025-09-30", "2026-10-28", earlier_ytd, "10-Q", "now"),
        ]

    filings = {
        "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": observations(100, 40, 20)}},
        "PaymentsToAcquireProductiveAssets": {"units": {"USD": observations(30, 15, 8)}},
        "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": [
            filing("2024-07-01", "2025-06-30", "2025-07-29", 20, "10-K", "old"),
        ]}},
    }
    result = draft_dcf({"company_facts": {"facts": {"us-gaap": filings}}}, None)
    assert Decimal(result["assumptions"]["base_fcff"]) == 83
    provenance = result["provenance"]["base_fcff"]
    assert provenance["period_end"] == "2026-09-30"
    assert provenance["accessions"] == ["fy", "now"]
    assert "plus current YTD less prior YTD" in provenance["explanation"]


def test_direct_sec_cash_flow_requires_period_match():
    def concept(start):
        return {"units": {"USD": [
            {"start": start, "end": "2026-06-30", "filed": "2026-07-29",
             "val": 100, "form": "10-K", "accn": "annual"},
        ]}}
    facts = {
        "NetCashProvidedByUsedInOperatingActivities": concept("2025-07-01"),
        "PaymentsToAcquirePropertyPlantAndEquipment": concept("2025-07-02"),
    }
    assert draft_dcf({"company_facts": {"facts": {"us-gaap": facts}}}, None)["assumptions"]["base_fcff"] is None
