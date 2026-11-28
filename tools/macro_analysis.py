"""Select cited macro evidence and map it to company performance drivers."""

import re
from datetime import date, timedelta
from hashlib import sha256

from tools.macro_news import classify_news
from tools.macro_sources import CATEGORIES, is_https_url


# Each topic maps evidence to a conditional business effect for scenario analysis.
TOPICS = {
    "fiscal_policy": (
        (r"tax|taxes|taxation|tax credit", "after_tax_earnings",
         "Tax rates and credits could change effective tax expense or investment incentives."),
        (r"tariff|tariffs|customs|import duty|trade restriction", "costs_and_supply_chain",
         "Trade measures could change landed costs, supplier choices or market access."),
        (r"spending|subsidy|subsidies|procurement|budget|stimulus", "revenue_and_capex",
         "Spending and incentives could affect demand, contract opportunities or investment returns."),
    ),
    "monetary_policy": (
        (r"interest rate|interest rates|policy rate|federal funds|rate cut|rate hike",
         "financing_and_demand",
         "Policy-rate changes could affect borrowing costs, rate-sensitive demand and valuation discount rates."),
        (r"inflation|price stability|quantitative tightening|liquidity",
         "input_costs_and_credit",
         "Inflation and liquidity conditions could affect input prices, pricing power and credit availability."),
    ),
    "sovereign_risk": (
        (r"debt|default|downgrade|upgrade|rating|restructuring", "country_risk_premium",
         "Sovereign credit changes could affect local funding costs and country risk premiums."),
        (r"currency|exchange rate|capital controls|reserves", "fx_and_cash_repatriation",
         "Currency pressure or capital restrictions could affect translation, cash conversion and repatriation."),
    ),
    "political_news": (
        (r"election|elections|coalition|regulation|regulatory|legislation", "regulatory_exposure",
         "Political or legislative changes could alter compliance costs, licences or investment timing."),
        (r"sanction|sanctions|conflict|unrest|embargo|strike", "operating_disruption",
         "Political disruption or restrictions could affect supply continuity, sales or asset access."),
    ),
}

FALLBACK = {
    "fiscal_policy": ("tax_and_public_spending", "Check whether the measure changes taxes, incentives or public demand."),
    "monetary_policy": ("financing_conditions", "Check implications for rates, credit availability and customer demand."),
    "sovereign_risk": ("country_exposure", "Check sovereign credit exposure, local funding and currency convertibility."),
    "political_news": ("policy_and_operating_exposure", "Check whether the development changes regulation or operating conditions."),
}


def select_evidence(records, markets, terms, as_of, lookback_days):
    earliest = as_of - timedelta(days=lookback_days - 1)
    wanted = set(markets)
    candidates = []
    excluded = {"invalid": 0, "outside_window": 0, "unrelated": 0, "duplicate": 0}
    for record in records:
        try:
            published = date.fromisoformat(record.get("published_on"))
            url = record.get("url")
            category = record.get("category")
            title = record["title"].strip()
            source = record["source"].strip()
            summary = (record.get("summary") or "").strip()
            market_tags = record["markets"]
            if not isinstance(market_tags, (list, tuple)):
                raise ValueError("Expected a sequence of market tags.")
            record_markets = {value.strip().upper() for value in market_tags if value.strip()}
            if not title or not source or not is_https_url(url) or category not in (*CATEGORIES, "business_news") or not record_markets:
                raise ValueError("Incomplete evidence.")
        except (AttributeError, KeyError, TypeError, ValueError):
            excluded["invalid"] += 1
            continue
        if not earliest <= published <= as_of:
            excluded["outside_window"] += 1
            continue
        text = f"{title} {summary}".casefold()
        matches = [term for term in terms if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text)]
        matched_markets = wanted & record_markets
        if not matched_markets and not ("GLOBAL" in record_markets and matches):
            excluded["unrelated"] += 1
            continue
        if category == "business_news":
            category = classify_news(title, summary)
            if category is None:
                excluded["unrelated"] += 1
                continue
        candidates.append({
            "category": category, "title": title[:350], "summary": summary[:1200],
            "source": source[:150], "url": url, "published_on": published.isoformat(),
            "markets": sorted(matched_markets or {"GLOBAL"}), "matched_terms": matches,
            "relevance": "company_or_industry" if matches else "market_context",
            "collection_method": "publisher_feed" if record.get("publisher_feed") else "source_record",
        })

    candidates.sort(key=lambda item: (
        bool(item["matched_terms"]), item["published_on"], item["source"], item["url"],
    ), reverse=True)
    selected = []
    seen = set()
    for item in candidates:
        key = (item["category"], item["url"])
        if key in seen:
            excluded["duplicate"] += 1
            continue
        seen.add(key)
        item["id"] = sha256(f"{key[0]}:{key[1]}".encode()).hexdigest()[:16]
        selected.append(item)
    return selected, excluded


def build_briefing(context, evidence, source_status, excluded, as_of):
    sections = {}
    for category in CATEGORIES:
        items = [item for item in evidence if item["category"] == category]
        channels = {}
        for item in items:
            text = f'{item["title"]} {item["summary"]}'.casefold()
            applicable = [
                (driver, hypothesis) for pattern, driver, hypothesis in TOPICS[category]
                if re.search(rf"\b(?:{pattern})\b", text)
            ] or [FALLBACK[category]]
            for driver, hypothesis in applicable:
                channel = channels.setdefault(driver, {
                    "driver": driver, "hypothesis": hypothesis, "evidence_ids": [],
                })
                channel["evidence_ids"].append(item["id"])
        sections[category] = {
            "status": "evidence_available" if items else "no_relevant_evidence",
            "evidence_count": len(items),
            "key_developments": [
                {"headline": item["title"], "evidence_id": item["id"]} for item in items[:3]
            ],
            "potential_impacts": list(channels.values()),
        }

    covered = sum(section["evidence_count"] > 0 for section in sections.values())
    failures = any(source["status"] == "failed" for source in source_status)
    return {
        "schema_version": 1,
        "as_of": as_of.isoformat(),
        "company": context,
        "status": (
            "no_evidence" if not evidence else
            "partial" if covered < len(CATEGORIES) or failures else "evidence_available"
        ),
        "summary": f"{len(evidence)} relevant reports across {covered} of {len(CATEGORIES)} scan areas.",
        "sections": sections,
        "evidence": evidence,
        "source_status": source_status,
        "excluded_records": excluded,
    }
