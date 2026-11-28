"""LangGraph workflow for company-specific macro environmental scans."""

from datetime import UTC, date, datetime
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from tools.ingestion import IngestionError
from tools.macro_analysis import build_briefing, select_evidence
from tools.competitor_analysis import company_key
from tools.macro_news import NEWS_FEEDS, article_host_allowed, fetch_article_description
from tools.macro_sources import MacroFeed, fetch_macro_feed


DEFAULT_FEEDS = (
    MacroFeed(
        "Federal Reserve", "https://www.federalreserve.gov/feeds/press_monetary.xml",
        "monetary_policy", ("US",),
    ),
    *NEWS_FEEDS,
)


MAX_ARTICLE_REQUESTS = 4


class MacroEnvironmentState(TypedDict, total=False):
    ticker: str
    company_name: str
    industry: str
    markets: list[str]
    keywords: list[str]
    as_of: str
    lookback_days: int
    scan_publisher_news: bool
    supplied_evidence: list[dict]
    company_context: dict
    collected_evidence: list[dict]
    selected_evidence: list[dict]
    excluded_records: dict
    source_status: list[dict]
    macro_briefing: dict


def prepare_context(state: MacroEnvironmentState) -> dict:
    ticker = state.get("ticker", "").strip().upper()
    industry = state.get("industry", "").strip()
    raw_markets = state.get("markets", [])
    if not ticker or not industry or not isinstance(raw_markets, list) or not raw_markets:
        raise ValueError("A ticker, industry and list of operating markets are required.")
    markets = sorted({market.strip().upper() for market in raw_markets})
    if any(len(market) != 2 or not market.isascii() or not market.isalpha() for market in markets):
        raise ValueError("Operating markets must be two-letter country codes.")

    as_of = date.fromisoformat(state.get("as_of", datetime.now(UTC).date().isoformat()))
    lookback = state.get("lookback_days", 90)
    if type(lookback) is not int or not 1 <= lookback <= 366:
        raise ValueError("lookback_days must be an integer from 1 through 366.")
    if (as_of - date.min).days < lookback - 1:
        raise ValueError("The requested lookback predates the supported calendar.")

    company = state.get("company_name", "").strip()
    return {
        "ticker": ticker,
        "as_of": as_of.isoformat(),
        "lookback_days": lookback,
        "company_context": {
            "ticker": ticker, "company_name": company, "industry": industry, "markets": markets,
        },
    }


def filter_evidence(state: MacroEnvironmentState) -> dict:
    context = state["company_context"]
    terms = sorted({
        term.strip().casefold()
        for term in [
            context["industry"], context["company_name"], company_key(context["company_name"]),
            *state.get("keywords", []),
        ]
        if term.strip()
    })
    evidence, excluded = select_evidence(
        state["collected_evidence"], context["markets"], terms,
        date.fromisoformat(state["as_of"]), state["lookback_days"],
    )
    return {"selected_evidence": evidence, "excluded_records": excluded}


def synthesize(state: MacroEnvironmentState) -> dict:
    return {
        "macro_briefing": build_briefing(
            state["company_context"], state["selected_evidence"], state["source_status"],
            state["excluded_records"], date.fromisoformat(state["as_of"]),
        ),
    }


def build_macro_environment_agent(feeds: tuple[MacroFeed, ...] = DEFAULT_FEEDS):
    """Compile a scan using feeds chosen by the operator at build time."""
    configured_feeds = tuple(feeds)

    def collect_evidence(state: MacroEnvironmentState) -> dict:
        markets = set(state["company_context"]["markets"])
        records = [
            {**item, "publisher_feed": False} if isinstance(item, dict) else item
            for item in state.get("supplied_evidence", [])
        ]
        statuses = []
        if records:
            statuses.append({
                "source": "Caller-supplied evidence",
                "status": "collected", "records": len(records),
            })
        for feed in configured_feeds:
            if feed.category == "business_news" and not state.get("scan_publisher_news", True):
                continue
            feed_markets = {market.strip().upper() for market in feed.markets}
            if not feed_markets.intersection(markets | {"GLOBAL"}):
                continue
            status = {"source": feed.name, "url": feed.url, "category": feed.category}
            try:
                items = fetch_macro_feed(feed)
            except IngestionError as error:
                status.update(status="failed", error_kind=error.kind, error=str(error))
            else:
                if feed.category == "business_news":
                    items = [{**item, "publisher_feed": True} for item in items]
                records.extend(items)
                status.update(status="collected", records=len(items))
            statuses.append(status)
        return {"collected_evidence": records, "source_status": statuses}

    def enrich_news(state: MacroEnvironmentState) -> dict:
        feeds_by_name = {feed.name: feed for feed in configured_feeds if feed.article_hosts}
        statuses = [dict(status) for status in state["source_status"]]
        news_status = {
            status["source"]: status for status in statuses
            if status.get("category") == "business_news" and status["status"] == "collected"
        }
        selected = []
        requests_made = 0
        for evidence in state["selected_evidence"]:
            item = dict(evidence)
            source = item["source"]
            feed = feeds_by_name.get(source)
            if (
                requests_made < MAX_ARTICLE_REQUESTS
                and item["collection_method"] == "publisher_feed"
                and feed is not None and source in news_status
                and article_host_allowed(item["url"], feed)
            ):
                requests_made += 1
                status = news_status[source]
                status["article_attempts"] = status.get("article_attempts", 0) + 1
                try:
                    description = fetch_article_description(feed, item["url"])
                except IngestionError as error:
                    failures = status.setdefault("article_errors", [])
                    failures.append({"evidence_id": item["id"], "error_kind": error.kind})
                else:
                    if description and len(description) > len(item["summary"]):
                        item["summary"] = description
                        item["collection_method"] = "publisher_article_metadata"
            selected.append(item)
        return {"selected_evidence": selected, "source_status": statuses}

    graph = StateGraph(MacroEnvironmentState)
    graph.add_node("prepare_context", prepare_context)
    graph.add_node("collect_evidence", collect_evidence)
    graph.add_node("filter_evidence", filter_evidence)
    graph.add_node("enrich_news", enrich_news)
    graph.add_node("synthesize", synthesize)
    graph.add_edge(START, "prepare_context")
    graph.add_edge("prepare_context", "collect_evidence")
    graph.add_edge("collect_evidence", "filter_evidence")
    graph.add_edge("filter_evidence", "enrich_news")
    graph.add_edge("enrich_news", "synthesize")
    graph.add_edge("synthesize", END)
    return graph.compile()


macro_environment_agent = build_macro_environment_agent()
