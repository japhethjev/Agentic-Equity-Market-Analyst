from unittest.mock import Mock

import pytest

from agents.valuation_agent import build_valuation_agent
from tools.ingestion import IngestionError
from tools.us_issuers import LISTINGS, resolve_us_issuer


def test_sec_resolver_uses_field_names_and_accepts_share_class_alias(monkeypatch):
    listings = {
        "fields": ["exchange", "ticker", "name", "cik"],
        "data": [["NYSE", "BRK-B", "Berkshire Hathaway", 1067983]],
    }
    profile = {"cik": "1067983", "sicDescription": "Insurance",
               "filings": {"recent": {"form": ["10-K", "10-Q", "8-K"]}}}

    def directory(url, key, validator):
        result = listings if url == LISTINGS else profile
        assert validator(result)
        return result

    monkeypatch.setattr("tools.us_issuers.sec_directory", directory)
    result = resolve_us_issuer("brk.b")
    assert result["cik"] == 1067983
    assert result["industry"] == "Insurance"
    assert result["latest_reporting_forms"] == ["10-K", "10-Q"]


def test_ticker_only_runs_all_four_branches_with_resolved_identity(monkeypatch):
    monkeypatch.setattr("agents.valuation_agent.resolve_us_issuer", lambda ticker: {
        "status": "resolved", "cik": 789019, "name": "Microsoft", "industry": "Software",
    })
    market, statements, analysis, macro, competitor = (Mock() for _ in range(5))
    market.invoke.return_value = {"ticker": "MSFT", "statistics": {"observations": 10}}
    statements.invoke.return_value = {
        "ticker": "MSFT", "statement_coverage": {"status": "unsupported", "taxonomies": ["ifrs-full"]},
    }
    analysis.invoke.return_value = {"ticker": "MSFT"}
    macro.invoke.return_value = {"macro_briefing": {"status": "no_evidence"}}
    competitor.invoke.return_value = {"competitor_briefing": {"status": "no_comparable_evidence"}}
    result = build_valuation_agent(market, statements, analysis, macro, competitor).invoke({"ticker": "msft"})
    statements.invoke.assert_called_once_with({"ticker": "MSFT", "cik": 789019})
    market.invoke.assert_called_once_with({
        "ticker": "MSFT", "industry": "", "include_industry_peers": True, "company_name": "Microsoft",
    })
    assert macro.invoke.call_args.args[0]["industry"] == "Software"
    assert competitor.invoke.call_args.args[0]["markets"] == ["US"]
    assert result["valuation_report"]["coverage"]["financial_research"]["status"] == "unavailable"
    assert result["valuation_report"]["financial_validation"]["statement_coverage"]["taxonomies"] == ["ifrs-full"]


def test_unmapped_ticker_leaves_other_branches_running(monkeypatch):
    def unavailable(_):
        raise IngestionError("SEC directory", "unmapped_listing", "Unavailable")

    monkeypatch.setattr("agents.valuation_agent.resolve_us_issuer", unavailable)
    market, statements, analysis, macro, competitor = (Mock() for _ in range(5))
    market.invoke.return_value = {"ticker": "NEW", "statistics": {"observations": 3}}
    macro.invoke.return_value = {"macro_briefing": {"status": "no_evidence"}}
    competitor.invoke.return_value = {"competitor_briefing": {"status": "no_comparable_evidence"}}
    report = build_valuation_agent(market, statements, analysis, macro, competitor).invoke(
        {"ticker": "NEW"}
    )["valuation_report"]
    statements.invoke.assert_not_called()
    assert report["coverage"]["market_data"]["status"] == "available"
    assert report["coverage"]["financial_research"]["error_kind"] == "missing_cik"
    assert report["company"]["issuer"]["error_kind"] == "unmapped_listing"


def test_issuer_resolution_rejects_ambiguous_symbols(monkeypatch):
    monkeypatch.setattr("tools.us_issuers.sec_directory", lambda *_: {
        "fields": ["cik", "name", "ticker", "exchange"],
        "data": [[1, "First", "DUP", "NYSE"], [2, "Second", "DUP", "Nasdaq"]],
    })
    with pytest.raises(IngestionError, match="ambiguous_listing"):
        resolve_us_issuer("DUP")


def test_company_name_resolves_to_actual_ticker_and_multi_class_names_need_symbol(monkeypatch):
    directory = {
        "fields": ["cik", "name", "ticker", "exchange"],
        "data": [
            [1045810, "NVIDIA CORP", "NVDA", "Nasdaq"],
            [1652044, "Alphabet Inc.", "GOOG", "Nasdaq"],
            [1652044, "Alphabet Inc.", "GOOGL", "Nasdaq"],
        ],
    }
    monkeypatch.setattr("tools.us_issuers.sec_directory", lambda url, *_: directory if url == LISTINGS else {})
    assert resolve_us_issuer("NVIDIA")["ticker"] == "NVDA"
    assert resolve_us_issuer("NVIDIA Corporation")["ticker"] == "NVDA"
    assert resolve_us_issuer("GOOGL")["ticker"] == "GOOGL"
    with pytest.raises(IngestionError, match="GOOG, GOOGL"):
        resolve_us_issuer("Alphabet")


def test_web_lookup_dispatches_resolved_ticker(monkeypatch):
    from agents.valuation_agent import prepare

    monkeypatch.setattr("agents.valuation_agent.resolve_us_issuer", lambda name: {
        "status": "resolved", "cik": 1045810, "ticker": "NVDA", "name": "NVIDIA CORP",
    })
    result = prepare({"ticker": "NVIDIA", "resolve_listing": True})
    assert result["company_context"]["ticker"] == "NVDA"
    assert result["company_context"]["cik"] == 1045810
