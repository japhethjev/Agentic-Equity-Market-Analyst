from unittest.mock import MagicMock, patch

import pytest
import requests

from agents.macro_environment_agent import build_macro_environment_agent, macro_environment_agent
from tools.ingestion import IngestionError
from tools.macro_sources import MacroFeed, parse_macro_feed


COMPANY = {
    "ticker": "aapl", "company_name": "Apple", "industry": "consumer electronics",
    "markets": ["us", "CN"], "keywords": ["semiconductors"], "as_of": "2026-11-27",
    "lookback_days": 30,
}


def evidence(category, slug, title, markets=("US",), published="2026-11-14"):
    return {
        "title": title, "source": "Fixture source", "url": f"https://example.org/{slug}",
        "category": category, "markets": list(markets), "published_on": published,
    }


def test_offline_briefing_links_four_scan_areas_to_evidence():
    items = [
        evidence("fiscal_policy", "tax", "Semiconductors qualify for proposed tax credit"),
        evidence("monetary_policy", "rates", "Central bank announces an interest rate decision"),
        evidence("sovereign_risk", "debt", "Sovereign debt outlook changed", ("CN",)),
        evidence("political_news", "vote", "Consumer electronics affected by legislation", ("GLOBAL",)),
    ]
    exclusions = [
        items[0],
        evidence("fiscal_policy", "future", "Future announcement", published="2026-11-28"),
        evidence("fiscal_policy", "old", "Old announcement", published="2026-10-28"),
        evidence("sovereign_risk", "other", "Unrelated sovereign debt", ("BR",)),
        evidence("political_news", "global", "Global election report", ("GLOBAL",)),
        evidence("political_news", "substring", "Pineapple industry election report", ("GLOBAL",)),
        {**items[0], "published_on": None},
    ]
    result = build_macro_environment_agent(feeds=()).invoke({
        **COMPANY, "supplied_evidence": items + exclusions,
    })["macro_briefing"]

    assert result["company"]["ticker"] == "AAPL"
    assert result["status"] == "evidence_available"
    assert result["as_of"] == COMPANY["as_of"]
    assert result["excluded_records"] == {
        "invalid": 1, "outside_window": 2, "unrelated": 3, "duplicate": 1,
    }
    lookup = {item["id"]: item for item in result["evidence"]}
    for section in result["sections"].values():
        assert section["evidence_count"] == 1
        assert section["key_developments"][0]["evidence_id"] in lookup
        assert all(
            identifier in lookup for impact in section["potential_impacts"]
            for identifier in impact["evidence_ids"]
        )
    fiscal = result["sections"]["fiscal_policy"]["potential_impacts"]
    assert fiscal[0]["driver"] == "after_tax_earnings"


def test_source_failure_keeps_available_evidence():
    feeds = (
        MacroFeed("Monetary", "https://example.org/monetary", "monetary_policy", ("US",)),
        MacroFeed("Fiscal", "https://example.org/fiscal", "fiscal_policy", ("US",)),
        MacroFeed("Unrelated", "https://example.org/unrelated", "political_news", ("BR",)),
    )
    rss = b"""<rss version="2.0"><channel><item>
          <title>Central bank reviews policy rate</title><link>/rate</link>
          <description>&lt;p&gt;Rate statement&lt;/p&gt;</description>
          <pubDate>Tue, 10 Nov 2026 10:00:00 GMT</pubDate>
          </item></channel></rss>"""
    response = MagicMock()
    response.__enter__.return_value = response
    response.status_code = 200
    response.iter_content.return_value = [rss]

    with patch("tools.macro_sources.requests.get", side_effect=[
        response, requests.exceptions.ProxyError("Denied"),
    ]) as get:
        briefing = build_macro_environment_agent(feeds).invoke(COMPANY)["macro_briefing"]

    assert get.call_count == 2
    assert get.call_args.kwargs["allow_redirects"] is False
    assert briefing["status"] == "partial"
    assert briefing["source_status"][1]["error_kind"] == "proxy_error"
    assert briefing["sections"]["monetary_policy"]["evidence_count"] == 1
    assert briefing["evidence"][0]["url"] == "https://example.org/rate"
    assert briefing["evidence"][0]["summary"] == "Rate statement"


def test_atom_and_unsafe_xml():
    feed = MacroFeed("Risk", "https://example.org/feed", "sovereign_risk", ("CN",))
    atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <title>Sovereign rating</title><updated>2026-11-10T18:00:00Z</updated>
        <link href="/rating"/><content>Rating unchanged</content>
        </entry></feed>"""
    item = parse_macro_feed(feed, atom)[0]
    assert item["published_on"] == "2026-11-10"
    assert item["summary"] == "Rating unchanged"
    with pytest.raises(IngestionError, match="invalid_response"):
        parse_macro_feed(feed, b'<!DOCTYPE feed [<!ENTITY test "bad">]><feed>&test;</feed>')


def test_default_workflow_reports_no_evidence_for_uncovered_market():
    result = macro_environment_agent.invoke({**COMPANY, "markets": ["BR"], "scan_publisher_news": False})["macro_briefing"]
    assert result["status"] == "no_evidence"
    assert result["source_status"] == []
    assert all(section["status"] == "no_relevant_evidence" for section in result["sections"].values())


@pytest.mark.parametrize("changes", [{"markets": []}, {"lookback_days": True}, {"industry": ""}])
def test_invalid_scan_context(changes):
    with pytest.raises(ValueError):
        build_macro_environment_agent(feeds=()).invoke({**COMPANY, **changes})


def test_publisher_scan_enriches_macro_news_and_preserves_feed_fallback():
    feed = MacroFeed(
        "Example News", "https://feed.example.org/rss", "business_news",
        ("GLOBAL",), ("news.example.org",),
    )

    def response(content, status=200):
        result = MagicMock()
        result.__enter__.return_value = result
        result.status_code = status
        result.iter_content.return_value = [content]
        if status != 200:
            failure = requests.Response()
            failure.status_code = status
            result.raise_for_status.side_effect = requests.HTTPError(response=failure)
        return result

    def item(title, summary, link):
        return f"""<item><title>{title}</title><description>{summary}</description>
            <link>{link}</link><pubDate>Tue, 10 Nov 2026 10:00:00 GMT</pubDate></item>"""

    rss = "<rss><channel>" + "".join((
        item("Tariffs on semiconductors", "Trade update", "https://news.example.org/tariffs"),
        item("Semiconductors and interest rates", "Rates update", "https://news.example.org/rates"),
        item("Semiconductors and sovereign debt", "Debt update", "https://other.example.org/debt"),
        item("Semiconductors outperform", "Quarterly earnings", "https://news.example.org/earnings"),
        item("Election coverage", "General update", "https://news.example.org/election"),
    )) + "</channel></rss>"
    routes = {
        feed.url: response(rss.encode()),
        "https://news.example.org/tariffs": response(
            b'<meta property="og:description" content="Proposed tariffs may raise import costs.">'
        ),
        "https://news.example.org/rates": response(b"", status=403),
    }

    with patch("tools.macro_sources.requests.get", side_effect=lambda url, **_: routes[url]) as get:
        briefing = build_macro_environment_agent((feed,)).invoke(COMPANY)["macro_briefing"]

    assert get.call_count == 3
    assert all(call.kwargs["allow_redirects"] is False for call in get.call_args_list)
    by_category = {item["category"]: item for item in briefing["evidence"]}
    assert by_category["fiscal_policy"]["summary"] == "Proposed tariffs may raise import costs."
    assert by_category["fiscal_policy"]["collection_method"] == "publisher_article_metadata"
    assert by_category["monetary_policy"]["summary"] == "Rates update"
    assert by_category["sovereign_risk"]["collection_method"] == "publisher_feed"
    assert briefing["excluded_records"]["unrelated"] == 2
    assert briefing["source_status"][0]["article_errors"] == [{
        "evidence_id": by_category["monetary_policy"]["id"], "error_kind": "access_denied",
    }]


def test_supplied_evidence_cannot_trigger_an_article_request():
    feed = MacroFeed(
        "Example News", "https://feed.example.org/rss", "business_news",
        ("GLOBAL",), ("example.org",),
    )
    supplied = {
        **evidence("fiscal_policy", "private", "Semiconductor tax credits"),
        "source": feed.name, "publisher_feed": True,
    }
    with (
        patch("agents.macro_environment_agent.fetch_macro_feed", return_value=[]),
        patch("agents.macro_environment_agent.fetch_article_description") as scrape,
    ):
        result = build_macro_environment_agent((feed,)).invoke({
            **COMPANY, "supplied_evidence": [supplied],
        })
    scrape.assert_not_called()
    assert result["macro_briefing"]["evidence"][0]["collection_method"] == "source_record"
