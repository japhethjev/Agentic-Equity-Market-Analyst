"""LangGraph workflow for evidence-backed competitive intelligence."""

from datetime import UTC, date, datetime
import re
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from tools.competitive_sources import CompetitorFeed, MarketShareSource, fetch_market_share_report
from tools.competitor_analysis import clean, company_key, official_product, scan_competitors
from tools.ingestion import IngestionError
from tools.macro_news import NEWS_FEEDS
from tools.macro_sources import MacroFeed, fetch_macro_feed


NEWSROOMS = (
    CompetitorFeed("Amazon", "https://aws.amazon.com/about-aws/whats-new/recent/feed/",
                   ("aws", "cloud", "datacenter", "data center", "ai infrastructure")),
    CompetitorFeed("Google", "https://blog.google/rss/",
                   ("cloud", "ai", "search", "android", "workspace")),
    CompetitorFeed("Microsoft", "https://blogs.microsoft.com/feed/",
                   ("azure", "cloud", "copilot", "enterprise software", "ai")),
    CompetitorFeed("Apple", "https://www.apple.com/newsroom/rss-feed.rss",
                   ("iphone", "ipad", "app store", "apple intelligence")),
)


class MarketCompetitorState(TypedDict, total=False):
    ticker: str
    company_name: str
    industry: str
    markets: list[str]
    aliases: list[str]
    as_of: str
    lookback_days: int
    supplied_evidence: list[dict]
    company_context: dict
    publisher_news: list[dict]
    market_share_records: list[dict]
    source_status: list[dict]
    competitor_briefing: dict


def prepare_context(state: MarketCompetitorState) -> dict:
    ticker = clean(state.get("ticker")).upper()
    company = clean(state.get("company_name"))
    industry = clean(state.get("industry"))
    markets = sorted({clean(market).upper() for market in state.get("markets", [])})
    if not ticker or not company or not industry or not markets or any(
        len(market) != 2 or not market.isascii() or not market.isalpha() for market in markets
    ):
        raise ValueError("Provide a ticker, company name, industry and two-letter operating market codes.")

    as_of = date.fromisoformat(state.get("as_of", datetime.now(UTC).date().isoformat()))
    lookback = state.get("lookback_days", 365)
    if type(lookback) is not int or not 1 <= lookback <= min(3660, as_of.toordinal()):
        raise ValueError("Provide a valid lookback window of up to 3,660 days.")
    aliases = sorted({name for value in state.get("aliases", []) if (name := clean(value))})
    return {
        "as_of": as_of.isoformat(),
        "lookback_days": lookback,
        "company_context": {
            "ticker": ticker, "company_name": company, "industry": industry,
            "markets": markets, "aliases": sorted({company, company_key(company), *aliases} - {""}),
        },
    }


def synthesize(state: MarketCompetitorState) -> dict:
    analysis = scan_competitors(
        state["company_context"], state["publisher_news"],
        state.get("supplied_evidence", []) + state["market_share_records"],
        date.fromisoformat(state["as_of"]), state["lookback_days"],
    )
    rival_count = len(analysis["competitors"])
    comparisons = sum(
        item["status"] == "comparable" for item in analysis["market_share_comparisons"]
    )
    failed = any(item["status"] == "failed" for item in state["source_status"])
    return {"competitor_briefing": {
        "schema_version": 1,
        "company": state["company_context"],
        "as_of": state["as_of"],
        "status": (
            "no_comparable_evidence" if not rival_count and not comparisons
            else "partial" if not comparisons or failed
            else "evidence_available"
        ),
        "summary": f"{rival_count} identified rivals and {comparisons} comparable market-share reports.",
        **analysis,
        "source_status": state["source_status"],
    }}


def build_market_competitor_agent(
    feeds: tuple[MacroFeed, ...] = NEWS_FEEDS,
    share_sources: tuple[MarketShareSource, ...] = (),
    competitor_feeds: tuple[CompetitorFeed, ...] = NEWSROOMS,
):
    """Compile a scan using publisher feeds chosen by the operator."""
    configured_feeds = tuple(feeds)
    configured_share_sources = tuple(share_sources)
    newsrooms = {company_key(feed.company): feed for feed in competitor_feeds}

    def collect_sources(state: MarketCompetitorState) -> dict:
        records = []
        statuses = []
        markets = set(state["company_context"]["markets"])
        for feed in configured_feeds:
            if not (markets | {"GLOBAL"}).intersection(tag.strip().upper() for tag in feed.markets):
                continue
            status = {"source": feed.name, "url": feed.url}
            try:
                items = fetch_macro_feed(feed)
            except IngestionError as error:
                status.update(status="failed", error_kind=error.kind)
            else:
                records.extend(items)
                status.update(status="collected", records=len(items))
            statuses.append(status)
        shares = []
        for source in configured_share_sources:
            status = {"source": source.name, "url": source.url, "type": "market_share"}
            try:
                observations = fetch_market_share_report(source)
            except IngestionError as error:
                status.update(status="failed", error_kind=error.kind)
            else:
                shares.extend(observations)
                status.update(status="collected", records=len(observations))
            statuses.append(status)
        context = state["company_context"]
        preliminary = scan_competitors(
            context, records, state.get("supplied_evidence", []) + shares,
            date.fromisoformat(state["as_of"]), state["lookback_days"],
        )
        known_rivals = [
            (rival["company"], newsrooms[company_key(rival["company"])])
            for rival in preliminary["competitors"] if company_key(rival["company"]) in newsrooms
        ]
        for rival_name, newsroom in known_rivals[:4]:
            status = {"source": f"{newsroom.company} newsroom", "url": newsroom.url, "type": "company_newsroom"}
            feed = MacroFeed(status["source"], newsroom.url, "business_news", ("GLOBAL",))
            try:
                items = fetch_macro_feed(feed)
            except IngestionError as error:
                status.update(status="failed", error_kind=error.kind)
            else:
                relevant = []
                for item in items:
                    body = f'{item["title"]} {item.get("summary", "")}'.casefold()
                    if any(re.search(rf"(?<!\w){re.escape(topic.casefold())}(?!\w)", body)
                           for topic in newsroom.topics):
                        relevant.append({
                            **item, "type": "rivalry", "competitor": rival_name,
                            "competitor_product": official_product(item["title"]),
                        })
                shares.extend(relevant)
                status.update(status="collected", records=len(relevant))
            statuses.append(status)
        return {"publisher_news": records, "market_share_records": shares, "source_status": statuses}

    graph = StateGraph(MarketCompetitorState)
    graph.add_node("prepare_context", prepare_context)
    graph.add_node("collect_sources", collect_sources)
    graph.add_node("synthesize", synthesize)
    graph.add_edge(START, "prepare_context")
    graph.add_edge("prepare_context", "collect_sources")
    graph.add_edge("collect_sources", "synthesize")
    graph.add_edge("synthesize", END)
    return graph.compile()


market_competitor_agent = build_market_competitor_agent()
