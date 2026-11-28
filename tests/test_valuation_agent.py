from decimal import Decimal
from unittest.mock import Mock

from agents.valuation_agent import build_valuation_agent, review_valuation, valuation_agent
from tools.company_valuation import equity_dcf
from tools.ingestion import IngestionError


CONTEXT = {
    "ticker": "TEST", "company_name": "Test Company", "industry": "Retail", "markets": ["US"],
}
ASSUMPTIONS = {
    "base_fcff": 100, "net_debt": 200, "shares_outstanding": 10,
    "terminal_growth": 0, "reference_price": 100, "forecast_years": 2,
    "scenarios": {"base": {"fcff_growth": 0, "wacc": "0.10"}},
}


def test_dcf_matches_constant_cash_flow_perpetuity_and_rejects_invalid_case():
    result = equity_dcf({
        **ASSUMPTIONS,
        "scenarios": {
            **ASSUMPTIONS["scenarios"],
            "invalid": {"fcff_growth": 0, "wacc": 0},
        },
    })
    assert result["status"] == "partial"
    assert result["rejected_scenarios"] == ["invalid"]
    base, = result["scenarios"]
    assert Decimal(base["enterprise_value_usd"]).quantize(Decimal("0.01")) == 1000
    assert Decimal(base["value_per_share_usd"]).quantize(Decimal("0.01")) == 80
    assert Decimal(base["upside_vs_reference_pct"]).quantize(Decimal("0.01")) == -20


def test_graph_collects_four_workflows_and_chains_the_real_ratio_agent():
    market, statements, macro, competitor = (Mock() for _ in range(4))
    market.invoke.return_value = {
        "ticker": "TEST", "first_date": "2025-10-01", "latest_date": "2026-10-01",
        "statistics": {"cumulative_return": 0.1, "annualised_volatility": 0.2},
        "charts": {"prices": "charts/test.html"},
        "market_quote": {"price": 100, "currency": "USD", "date": "2026-10-01"},
        "closing_prices": {"2026-09-29": 100, "2026-10-01": 120},
    }
    statement = {"period_end": "2026-09-30", "metrics": {
        "revenue": {"value": 500}, "diluted_eps": {"value": 5},
    }}
    statements.invoke.return_value = {
        "ticker": "TEST", "annual_income_statements": [statement],
        "quarterly_income_statements": [], "ttm_income_statements": [statement],
        "balance_sheets": [], "validation": {"status": "validated"},
    }
    evidence = {
        "id": "tax", "source": "Treasury fixture", "published_on": "2026-09-29",
        "url": "https://example.org/tax",
    }
    macro.invoke.return_value = {"macro_briefing": {
        "company": CONTEXT, "status": "partial", "evidence": [evidence],
        "sections": {"fiscal_policy": {"potential_impacts": [{
            "hypothesis": "Tax credits could raise cash flow.", "evidence_ids": ["tax"],
        }]}},
    }}
    competitor.invoke.return_value = {"competitor_briefing": {
        "company": CONTEXT, "status": "partial", "evidence": [{**evidence, "id": "rival"}],
        "competitors": [{"company": "Rival", "threats": [{
            "type": "pricing_pressure", "potential_impact": "Discounts could compress margins.",
            "evidence_ids": ["rival"],
        }]}],
    }}
    result = build_valuation_agent(
        market=market, statements=statements, macro=macro, competitor=competitor,
    ).invoke({
        **CONTEXT, "cik": 123, "valuation_prices": {"2026-09-30": 999},
        "dcf_assumptions": ASSUMPTIONS,
    })
    report = result["valuation_report"]
    assert len(report["coverage"]) == 4
    assert report["financial_ratios"]["valuation"]["metrics"]["price_to_earnings"]["value"] == "20"
    assert report["market"]["fiscal_prices"]["2026-09-30"]["date"] == "2026-09-29"
    assert report["fundamentals"]["ttm_income"]["metrics"]["revenue"] == "500"
    assert report["market"]["statistics"]["cumulative_return"] == 0.1
    assert [driver["source"] for driver in report["valuation_drivers"]] == ["macro", "competitor"]
    assert "https://example.org/tax" in result["report_markdown"]
    assert "Selling prices and margins" in result["report_markdown"]
    assert "Provisional price target · $80.00" in result["report_markdown"]
    assert report["dcf"]["status"] == "provisional"
    final = review_valuation(result, approved=True)
    assert final["valuation_report"]["dcf_review"]["status"] == "approved"
    assert "$80.00" in final["report_markdown"]
    assert report["dcf"]["status"] == "provisional"
    statements.invoke.assert_called_once_with({"ticker": "TEST", "cik": 123})
    for runner in (market, macro, competitor):
        runner.invoke.assert_called_once()


def test_provider_failure_preserves_other_outputs_without_inventing_valuation():
    market = Mock()
    market.invoke.side_effect = IngestionError("Yahoo Finance", "proxy_error", "Denied")
    supplied = {
        "financial_research": {"analysis": {"ticker": "TEST"}},
        "macro_environment": {"macro_briefing": {"company": CONTEXT, "status": "no_evidence"}},
        "market_competitor": {"competitor_briefing": {
            "company": {**CONTEXT, "ticker": "OTHER"}, "status": "partial", "evidence": [],
        }},
    }
    result = build_valuation_agent(market=market).invoke({
        **CONTEXT, "research_outputs": supplied,
    })["valuation_report"]
    assert result["coverage"]["market_data"]["error_kind"] == "proxy_error"
    assert result["coverage"]["financial_research"]["mode"] == "supplied"
    assert result["coverage"]["macro_environment"]["status"] == "unavailable"
    assert result["coverage"]["market_competitor"]["status"] == "failed"
    assert result["dcf"]["status"] == "awaiting_review"
    assert result["dcf"]["scenarios"] == []


def test_all_supplied_workflows_work_offline():
    outputs = {
        "market_data": {"ticker": "TEST", "statistics": {"observations": 3}},
        "financial_research": {"analysis": {"ticker": "TEST"}},
        "macro_environment": {"macro_briefing": {"status": "no_evidence"}},
        "market_competitor": {"competitor_briefing": {"status": "no_evidence"}},
    }
    result = valuation_agent.invoke({**CONTEXT, "research_outputs": outputs})
    assert all(item["mode"] == "supplied" for item in result["valuation_report"]["coverage"].values())


def test_dcf_draft_prefills_sourced_figures_and_requires_explicit_review():
    income = [
        {"period_end": period, "metrics": {"revenue": {"value": value}}}
        for period, value in (("2026-09-30", 110), ("2025-09-30", 100))
    ]
    inputs = {
        "market_data": {"ticker": "TEST", "statistics": {"observations": 3},
                        "market_quote": {"price": 100, "currency": "USD", "date": "2026-09-30"}},
        "financial_research": {"statements": {
            "ttm_income_statements": income,
            "balance_sheets": [{"period_end": "2026-09-30", "metrics": {
                "common_shares_outstanding": {"value": 10, "source_accessions": ["fixture"]},
            }}],
        }},
        "macro_environment": {"macro_briefing": {"status": "no_evidence"}},
        "market_competitor": {"competitor_briefing": {"status": "no_evidence"}},
    }
    result = valuation_agent.invoke({
        **CONTEXT, "research_outputs": inputs, "valuation_prices": {"2026-09-30": 100},
    })
    review = result["valuation_report"]["dcf_review"]
    assert review["assumptions"]["shares_outstanding"] == "10"
    assert review["assumptions"]["reference_price"] == "100"
    assert review["assumptions"]["base_fcff"] is None
    assert review["provenance"]["shares_outstanding"]["accessions"] == ["fixture"]
    assert Decimal(review["assumptions"]["scenarios"]["base"]["fcff_growth"]) == Decimal("0.1")

    incomplete = review_valuation(result, approved=True)
    assert incomplete["valuation_report"]["dcf_review"]["status"] == "needs_revision"
    assert incomplete["valuation_report"]["dcf"]["scenarios"] == []
    edited = review_valuation(incomplete, approved=False, edits={
        "base_fcff": 100, "net_debt": 200, "scenarios": {"base": {"wacc": "0.11"}},
    })
    assert edited["valuation_report"]["dcf"]["status"] == "provisional"
    assert edited["valuation_report"]["dcf_review"]["assumptions"]["scenarios"]["base"]["wacc"] == "0.11"
    final = review_valuation(edited, approved=True)
    assert final["valuation_report"]["dcf"]["status"] == "available"
    assert len(final["valuation_report"]["dcf"]["scenarios"]) == 3
    assert final["valuation_report"]["dcf_review"]["provenance"]["base_fcff"]["source"] == "reviewer_edit"


def test_invalid_scenario_blocks_publication_until_revised():
    result = valuation_agent.invoke({
        **CONTEXT, "dcf_assumptions": ASSUMPTIONS,
        "research_outputs": {
            "market_data": {}, "financial_research": {},
            "macro_environment": {}, "market_competitor": {},
        },
    })
    rejected = review_valuation(result, approved=True, edits={
        "scenarios": {"invalid": {"fcff_growth": 0, "wacc": 0}},
    })
    assert rejected["valuation_report"]["dcf"]["scenarios"] == []
    assert rejected["valuation_report"]["dcf_review"]["rejected_scenarios"] == ["invalid"]
    corrected = review_valuation(rejected, approved=True, edits={"scenarios": {"invalid": None}})
    assert corrected["valuation_report"]["dcf_review"]["status"] == "approved"


def test_peer_medians_and_dcf_blend_use_latest_usd_market_close():
    from datetime import UTC, datetime

    peer_date = datetime.now(UTC).date().isoformat()
    peers = [
        {"company": company, "multiple": metric, "value": value,
         "url": "https://example.org/peers", "as_of": peer_date,
         "basis": "latest_book" if metric == "price_to_book" else "ttm"}
        for company, metric, value in (
            ("Peer A", "price_to_earnings", 18), ("Peer B", "price_to_earnings", 22),
            ("Peer A", "price_to_sales", 2), ("Peer B", "price_to_sales", 3),
            ("Peer A", "price_to_book", 2), ("Peer B", "price_to_book", 3),
        )
    ]
    snapshot = {
        "market_data": {"statistics": {"observations": 10}, "market_quote": {
            "price": 80, "currency": "USD", "date": peer_date, "source": "Yahoo Finance",
        }},
        "financial_research": {"statements": {
            "ttm_income_statements": [{"period_end": "2026-09-30", "metrics": {
                "diluted_eps": {"value": 5}, "revenue": {"value": 400},
            }}],
            "balance_sheets": [{"period_end": "2026-09-30", "metrics": {
                "common_shares_outstanding": {"value": 10}, "shareholders_equity": {"value": 400},
            }}],
        }},
        "macro_environment": {}, "market_competitor": {},
    }
    result = valuation_agent.invoke({
        **CONTEXT, "research_outputs": snapshot, "peer_comparables": peers,
        "dcf_assumptions": ASSUMPTIONS,
    })
    report = result["valuation_report"]
    assert len(report["relative_valuation"]["methods"]) == 3
    assert Decimal(report["relative_valuation"]["target_usd"]) == 100
    target = report["price_target"]
    assert target["status"] == "provisional"
    assert Decimal(target["target_usd"]).quantize(Decimal(".01")) == 90
    assert Decimal(target["upside_downside_pct"]).quantize(Decimal(".01")) == Decimal("12.50")
    assert target["reference_price_usd"] == "80"
    assert target["reference_date"] == peer_date
    approved = review_valuation(result, approved=True)["valuation_report"]
    assert approved["price_target"]["status"] == "available"
    assert approved["dcf"]["reference_price_usd"] == "80"

    relative_only = valuation_agent.invoke({
        **CONTEXT, "research_outputs": snapshot, "peer_comparables": peers,
    })["valuation_report"]
    assert set(relative_only["price_target"]["methods"]) == {"relative"}
    assert Decimal(relative_only["price_target"]["upside_downside_pct"]) == 25

    snapshot["market_data"]["industry_benchmarks"] = {
        "status": "available", "industry": "Software—Infrastructure", "source": "Yahoo Finance",
        "as_of": peer_date, "observations": peers, "statistics": {},
    }
    automatic = valuation_agent.invoke({**CONTEXT, "research_outputs": snapshot})["valuation_report"]
    assert automatic["relative_valuation"]["peer_source"] == "Yahoo Finance industry sample"
    assert Decimal(automatic["relative_valuation"]["target_usd"]) == 100



def test_evidence_gate_blocks_currency_mismatch_even_after_dcf_approval():
    result = valuation_agent.invoke({
        **CONTEXT, "dcf_assumptions": ASSUMPTIONS,
        "research_outputs": {
            "market_data": {"ticker": "TEST", "market_quote": {
                "ticker": "TEST", "currency": "EUR", "price": 80, "date": "2026-11-27",
            }},
            "financial_research": {"analysis": {"ticker": "TEST"}},
            "macro_environment": {"macro_briefing": {"status": "no_evidence"}},
            "market_competitor": {"competitor_briefing": {"status": "no_evidence"}},
        },
    })
    report = result["valuation_report"]
    assert report["evidence_check"]["blocked_methods"] == ["upside"]
    assert report["price_target"]["target_usd"] is not None
    assert report["price_target"]["upside_downside_pct"] is None
    approved = review_valuation(result, approved=True)["valuation_report"]
    assert approved["price_target"]["reference_price_usd"] is None
    assert approved["dcf"]["scenarios"][0]["upside_vs_reference_pct"] is None


def test_evidence_gate_excludes_wrong_cik_and_blocks_valuation():
    result = valuation_agent.invoke({
        **CONTEXT, "cik": 123, "dcf_assumptions": ASSUMPTIONS,
        "research_outputs": {
            "market_data": {"ticker": "TEST", "statistics": {"observations": 2}},
            "financial_research": {"statements": {
                "ticker": "TEST", "cik": 456,
                "ttm_income_statements": [{"period_end": "2026-09-30", "metrics": {
                    "revenue": {"value": 999},
                }}],
            }},
            "macro_environment": {"macro_briefing": {"status": "no_evidence"}},
            "market_competitor": {"competitor_briefing": {"status": "no_evidence"}},
        },
    })
    report = result["valuation_report"]
    assert report["coverage"]["financial_research"]["status"] == "excluded"
    assert report["fundamentals"] == {}
    assert report["price_target"]["target_usd"] is None
    assert report["relative_valuation"]["status"] == "blocked_by_evidence"
    assert review_valuation(result, approved=True)["valuation_report"]["dcf"]["status"] == "blocked_by_evidence"


def test_evidence_gate_blocks_unreconciled_share_classes(monkeypatch):
    monkeypatch.setattr("agents.valuation_agent.resolve_us_issuer", lambda _: {
        "status": "resolved", "cik": 123, "name": "Test Company",
        "industry": "Retail", "listing_symbols": ["TEST", "TEST-B"],
    })
    runner = Mock()
    runner.invoke.return_value = {"ticker": "TEST", "cik": 123}
    result = build_valuation_agent(statements=runner).invoke({
        "ticker": "TEST", "dcf_assumptions": ASSUMPTIONS,
        "research_outputs": {
            "market_data": {"ticker": "TEST"},
            "macro_environment": {"macro_briefing": {"status": "no_evidence"}},
            "market_competitor": {"competitor_briefing": {"status": "no_evidence"}},
        },
    })
    assert any(issue["code"] == "share_basis_unverified" for issue in result["evidence_check"]["issues"])
    assert result["valuation_report"]["dcf"]["status"] == "blocked_by_evidence"


def test_dcf_calculation_trail_reconciles_and_sensitivity_centers_on_base_case():
    from tools.company_valuation import dcf_sensitivity

    model = equity_dcf(ASSUMPTIONS)
    scenario, = model["scenarios"]
    assert len(scenario["forecast"]) == model["forecast_years"]
    assert sum(Decimal(row["pv_usd"]) for row in scenario["forecast"]) == Decimal(scenario["explicit_pv_usd"])
    assert Decimal(scenario["explicit_pv_usd"]) + Decimal(scenario["terminal_pv_usd"]) == Decimal(scenario["enterprise_value_usd"])
    assert Decimal(scenario["unfloored_equity_value_usd"]) / 10 == Decimal(scenario["value_per_share_usd"])
    _, _, grid = dcf_sensitivity(model, scenario)
    assert Decimal(grid[1][1]) == Decimal(scenario["value_per_share_usd"])
    assert Decimal(grid[0][1]) > Decimal(grid[2][1])


def test_missing_market_quote_cannot_be_replaced_by_dcf_review():
    result = valuation_agent.invoke({
        **CONTEXT, "dcf_assumptions": ASSUMPTIONS,
        "research_outputs": {
            "market_data": {"ticker": "TEST", "statistics": {"observations": 3}},
            "financial_research": {}, "macro_environment": {}, "market_competitor": {},
        },
    })
    for snapshot in (result, review_valuation(result, approved=True, edits={"reference_price": 50})):
        report = snapshot["valuation_report"]
        assert report["price_target"]["target_usd"] is not None
        assert report["price_target"]["reference_price_usd"] is None
        assert report["price_target"]["upside_downside_pct"] is None


def test_yahoo_target_metrics_enable_relative_model_without_sec_per_share_data():
    from datetime import UTC, datetime
    from tools.relative_valuation import relative_valuation

    today = datetime.now(UTC).date().isoformat()
    inputs = {
        "ticker": "TEST", "currency": "USD", "as_of": today,
        "source": "Yahoo Finance", "url": "https://finance.yahoo.com/quote/TEST/key-statistics/",
    }
    report = {
        "company": CONTEXT, "fundamentals": {},
        "market": {"industry_benchmarks": {"target_metrics": {
            "price_to_earnings": {**inputs, "value": "5"},
            "price_to_sales": {**inputs, "value": "20"},
            "price_to_book": {**inputs, "value": "-2"},
        }}},
    }
    peers = [
        {"company": company, "multiple": method, "value": value, "as_of": today,
         "basis": "latest_book" if method == "price_to_book" else "ttm", "url": "https://example.org"}
        for company in ("Peer A", "Peer B") for method, value in (
            ("price_to_earnings", 20), ("price_to_sales", 5), ("price_to_book", 3),
        )
    ]
    modeled = relative_valuation(report, peers)
    assert Decimal(modeled["target_usd"]) == 100
    assert all(item["target_source"]["source"] == "Yahoo Finance" for item in modeled["methods"])
    assert modeled["gaps"] == [{"multiple": "price_to_book", "peer_count": 2, "reason": "target_metric_nonpositive"}]
