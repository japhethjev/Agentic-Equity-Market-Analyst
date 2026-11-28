from unittest.mock import patch

from agents.market_competitor_agent import build_market_competitor_agent
from tools.ingestion import IngestionError
from tools.macro_sources import MacroFeed


COMPANY = {
    "ticker": "TEST", "company_name": "Acme", "industry": "mobile devices",
    "markets": ["US"], "as_of": "2026-11-27",
}


def citation(title="US smartphone market report", path="report"):
    return {
        "source": "Research fixture", "title": title,
        "published_on": "2026-11-15", "url": f"https://example.org/{path}",
    }


def share(company, pct, **changes):
    return {
        **citation(), "type": "market_share", "company": company,
        "share_pct": pct, "market": "smartphones", "geography": "US",
        "period_end": "2026-09-30", "basis": "units", **changes,
    }


def test_graph_combines_competing_products_share_and_threats():
    rivalry = {
        **citation("Zenith launches lower prices for its competing product", "launch"),
        "type": "rivalry", "competitor": "Zenith",
        "company_product": "Acme One", "competitor_product": "Zenith Pro",
    }
    result = build_market_competitor_agent(feeds=()).invoke({
        **COMPANY, "supplied_evidence": [rivalry, share("Acme", 25), share("Zenith", 35), share("Others", 40)],
    })["competitor_briefing"]

    assert result["status"] == "evidence_available"
    rival, = result["competitors"]
    assert rival["company"] == "Zenith"
    assert rival["competing_products"][0]["competitor_product"] == "Zenith Pro"
    assert rival["competing_products"][0]["company_product"] == "Acme One"
    assert {threat["type"] for threat in rival["threats"]} == {
        "pricing_pressure", "product_substitution", "market_share_lead",
    }
    comparison, = result["market_share_comparisons"]
    assert comparison["status"] == "comparable"
    assert comparison["rows"][-1]["gap_vs_company_pp"] == 10
    assert all(set(threat["evidence_ids"]) <= {item["id"] for item in result["evidence"]}
               for threat in rival["threats"])


def test_market_share_keeps_separate_datasets_and_flags_conflicts():
    records = [
        share("Acme", 20),
        share("Zenith", 24, basis="revenue"),
        share("Zenith", 35, url="https://example.org/other-study"),
        share("Acme", 25, market="tablets"),
        share("Acme", 30, market="tablets"),
        share("Acme", 120, market="headphones"),
        share("Acme", 20, geography="BR"),
    ]
    result = build_market_competitor_agent(feeds=()).invoke({
        **COMPANY, "supplied_evidence": records,
    })["competitor_briefing"]
    assert not result["competitors"]
    assert sorted(item["status"] for item in result["market_share_comparisons"]) == [
        "company_share_missing", "company_share_missing", "invalid_report", "peer_share_missing",
    ]
    assert result["rejected_research_records"] == 2
    assert all(row["gap_vs_company_pp"] is None
               for report in result["market_share_comparisons"] for row in report["rows"])


def test_news_discovers_explicit_rival_and_product_despite_source_failure():
    feeds = (
        MacroFeed("Publisher", "https://example.org/news", "business_news", ("GLOBAL",)),
        MacroFeed("Failed", "https://example.org/error", "business_news", ("US",)),
    )
    records = [
        citation("Acme rival Zenith's Falcon Pro launches with discounts", "launch"),
        citation("Acme and Ambiguous share upbeat forecasts", "non-rival"),
        {**citation("Acme rival FutureTech launches", "future"), "published_on": "2026-12-01"},
    ]
    with patch("agents.market_competitor_agent.fetch_macro_feed", side_effect=[
        records, IngestionError("Failed", "proxy_error", "Denied"),
    ]):
        result = build_market_competitor_agent(feeds).invoke(COMPANY)["competitor_briefing"]

    assert result["status"] == "partial"
    rival, = result["competitors"]
    assert rival["company"] == "Zenith"
    assert rival["competing_products"][0]["competitor_product"] == "Falcon Pro"
    assert result["source_status"][1]["error_kind"] == "proxy_error"
    assert result["market_share_comparisons"] == []


def test_configured_market_share_csv_is_ingested_and_cited():
    from unittest.mock import MagicMock

    from tools.competitive_sources import MarketShareSource

    source = MarketShareSource("Research publisher", "https://example.org/shares.csv")
    csv = (
        b"company,share_pct,market,geography,period_end,basis,published_on\n"
        b"Acme,40,smartphones,US,2026-09-30,units,2026-11-15\n"
        b"Zenith,30,smartphones,US,2026-09-30,units,2026-11-15\n"
    )
    response = MagicMock()
    response.__enter__.return_value = response
    response.status_code = 200
    response.iter_content.return_value = [csv]
    with patch("tools.macro_sources.requests.get", return_value=response):
        result = build_market_competitor_agent(feeds=(), share_sources=(source,)).invoke(
            COMPANY
        )["competitor_briefing"]

    comparison, = result["market_share_comparisons"]
    assert comparison["status"] == "comparable"
    assert comparison["rows"][-1]["gap_vs_company_pp"] == -10
    assert result["evidence"][0]["url"] == source.url
    assert result["source_status"][0]["records"] == 2


def test_confirmed_rival_newsroom_adds_product_and_cited_threat():
    from tools.competitive_sources import CompetitorFeed

    publisher = MacroFeed("Publisher", "https://example.org/business", "business_news", ("GLOBAL",))
    official = CompetitorFeed("Zenith Corporation", "https://zenith.example.org/releases.rss", ("mobile",))
    newsroom = {
        **citation("Zenith launches Falcon Pro for mobile devices", "official-release"),
        "url": "https://zenith.example.org/falcon", "source": "Zenith newsroom",
    }
    with patch("agents.market_competitor_agent.fetch_macro_feed", side_effect=[
        [citation("Acme rival Zenith expands into mobile devices", "rival")], [newsroom],
    ]) as fetch:
        result = build_market_competitor_agent((publisher,), competitor_feeds=(official,)).invoke(
            COMPANY
        )["competitor_briefing"]

    assert fetch.call_args_list[-1].args[0].url == official.url
    rival, = result["competitors"]
    assert rival["competing_products"][0]["competitor_product"] == "Falcon Pro"
    assert any(threat["type"] == "product_substitution" for threat in rival["threats"])
    assert any(item["url"] == newsroom["url"] for item in result["evidence"])
