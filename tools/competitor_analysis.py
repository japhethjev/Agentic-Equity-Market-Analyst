"""Evidence-backed competitor discovery and comparable market-share analysis."""

import re
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256

from tools.macro_sources import is_https_url


NAME = r"[A-Z][\w&.-]*(?:[ \t]+[A-Z0-9][\w&.-]*){0,3}"
AGGREGATE_ROWS = {"other", "others", "all others", "total", "rest of market"}
THREATS = {
    "pricing_pressure": (
        r"price cuts?|discounts?|undercut|price war|lower prices?",
        "Rival pricing could pressure selling prices, margins or retention.",
    ),
    "product_substitution": (
        r"launch(?:es|ed)?|new products?|substitut|competing products?",
        "A substitute could reduce unit sales or weaken differentiation.",
    ),
    "distribution_expansion": (
        r"distribution|partnership|expan(?:d|sion)|retail footprint",
        "Broader rival distribution could raise acquisition costs or reduce market access.",
    ),
    "customer_switching": (
        r"switch(?:ing|ed)?|won (?:a |the )?contract|lost (?:a |the )?contract",
        "Customer switching or contract losses could reduce revenue and retention.",
    ),
}


def clean(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def company_key(value):
    return re.sub(r"[, .]+(?:inc|corp|corporation|ltd|plc|llc|limited)\.?$", "", clean(value), flags=re.I).casefold()


def official_product(title):
    """Extract a named offering from explicit launch or introduction language."""
    found = re.search(rf"(?i:\b(?:launches|introduces|unveils|announces)\s+)({NAME})", title)
    return found.group(1).strip(".") if found else ""


def cited_record(record, as_of, earliest):
    published = clean(record.get("published_on"))
    url = clean(record.get("url"))
    source = clean(record.get("source"))
    title = clean(record.get("title"))
    try:
        if not earliest <= date.fromisoformat(published) <= as_of:
            return None
    except ValueError:
        return None
    if not title or not source or not is_https_url(url):
        return None
    identifier = sha256(f"{url}|{published}".encode()).hexdigest()[:16]
    return {
        "id": identifier, "url": url, "source": source, "published_on": published,
        "title": title[:350], "summary": clean(record.get("summary"))[:1200],
    }


def named_rivals(article, aliases):
    """Recognize explicit relationships in headlines and feed descriptions."""
    matches = set()
    for alias in aliases:
        target = rf"(?<!\w)(?i:{re.escape(alias)})(?!\w)"
        patterns = (
            rf"{target}(?:['’]s)?\s+(?i:rival|competitor)\s+({NAME})",
            rf"{target}\s+(?i:competes with|faces competition from)\s+({NAME})",
            rf"({NAME})\s+(?i:competes with)\s+{target}",
        )
        for text in (article["title"], article["summary"]):
            for pattern in patterns:
                matches.update((name.strip("."), "") for name in re.findall(pattern, text))
            product_pattern = rf"{target}(?:['’]s)?\s+(?i:rival|competitor)\s+({NAME})['’]s\s+({NAME})"
            matches.update(
                (name.strip("."), product.strip("."))
                for name, product in re.findall(product_pattern, text)
            )
    return matches


def scan_competitors(context, news, research, as_of, days):
    earliest = as_of - timedelta(days=days - 1)
    aliases = {company_key(item) for item in context["aliases"]}
    markets = set(context["markets"])
    citations = {}
    rivals = {}
    share_reports = defaultdict(dict)
    invalid = 0

    def add_rival(name, reference, product="", target_product=""):
        key = company_key(name)
        if not key or key in aliases:
            return
        rival = rivals.setdefault(key, {
            "company": name, "competing_products": {}, "evidence_ids": set(), "threats": {},
        })
        rival["evidence_ids"].add(reference["id"])
        citations[reference["id"]] = reference
        if product:
            offering_key = (product.casefold(), target_product.casefold())
            offering = rival["competing_products"].setdefault(offering_key, {
                "competitor_product": product, "company_product": target_product or None,
                "evidence_ids": set(),
            })
            offering["evidence_ids"].add(reference["id"])
        text = f'{reference["title"]} {reference["summary"]}'
        for kind, (pattern, implication) in THREATS.items():
            if re.search(rf"\b(?:{pattern})\b", text, re.IGNORECASE):
                threat = rival["threats"].setdefault(kind, {
                    "type": kind, "potential_impact": implication, "evidence_ids": set(),
                })
                threat["evidence_ids"].add(reference["id"])

    for record in news:
        reference = cited_record(record, as_of, earliest)
        if reference is None:
            continue
        for name, product in sorted(named_rivals(reference, context["aliases"])):
            add_rival(name, reference, product)

    for record in research:
        if not isinstance(record, dict) or not (reference := cited_record(record, as_of, earliest)):
            invalid += 1
            continue
        kind = record.get("type")
        if kind == "rivalry":
            name = clean(record.get("competitor"))
            if not name or company_key(name) in aliases:
                invalid += 1
                continue
            add_rival(name, reference, clean(record.get("competitor_product")), clean(record.get("company_product")))
        elif kind == "market_share":
            key = (reference["id"], clean(record.get("market")), clean(record.get("geography")).upper(),
                   clean(record.get("period_end")), clean(record.get("basis")).casefold())
            company = clean(record.get("company"))
            try:
                share = Decimal(str(record.get("share_pct")))
                period = date.fromisoformat(key[3])
                if (
                    not company or not key[1] or key[2] not in markets | {"GLOBAL"}
                    or key[4] not in {"units", "revenue", "subscribers"}
                    or not share.is_finite() or not 0 <= share <= 100
                    or period > date.fromisoformat(reference["published_on"])
                ):
                    raise ValueError("Invalid or out-of-scope observation.")
            except (InvalidOperation, ValueError):
                invalid += 1
                continue
            citations[reference["id"]] = reference
            firm = company_key(context["company_name"]) if company_key(company) in aliases else company_key(company)
            series = share_reports[key]
            previous = series.get(firm)
            if previous is None:
                series[firm] = (company, share)
            elif previous[1] != share:
                series[firm] = (company, None)
        else:
            invalid += 1

    comparisons = []
    target_key = company_key(context["company_name"])
    for key, series in sorted(share_reports.items(), key=lambda item: (item[0][3], item[0]), reverse=True):
        reference_id, market, geography, period, basis = key
        reference = citations[reference_id]
        target = series.get(target_key)
        comparable = (
            all(share is not None for _, share in series.values())
            and sum(share for _, share in series.values()) <= 100
        )
        if comparable and target:
            for firm, (company, _) in series.items():
                if firm != target_key and firm not in AGGREGATE_ROWS:
                    add_rival(company, reference)
                    if series[firm][1] > target[1]:
                        threat = rivals[firm]["threats"].setdefault("market_share_lead", {
                            "type": "market_share_lead",
                            "potential_impact": (
                                "A larger share in this segment could support rival scale or distribution. "
                                "Check whether the gap persists across periods."
                            ),
                            "evidence_ids": set(),
                        })
                        threat["evidence_ids"].add(reference_id)
        rows = []
        for firm, (company, share) in sorted(series.items()):
            gap = None
            if comparable and target and firm != target_key and firm not in AGGREGATE_ROWS:
                gap = float(share - target[1])
            rows.append({
                "company": context["company_name"] if firm == target_key else company,
                "is_company_under_review": firm == target_key,
                "is_aggregate": firm in AGGREGATE_ROWS,
                "share_pct": float(share) if comparable else None,
                "gap_vs_company_pp": gap,
            })
        status = (
            "invalid_report" if not comparable else
            "company_share_missing" if target is None else
            "peer_share_missing" if not (series.keys() - AGGREGATE_ROWS - {target_key}) else "comparable"
        )
        comparisons.append({
            "market": market, "geography": geography, "period_end": period, "basis": basis,
            "status": status, "rows": rows, "evidence_id": reference_id,
        })

    ranked = sorted(rivals.values(), key=lambda rival: (-len(rival["evidence_ids"]), rival["company"].casefold()))
    for rival in ranked:
        rival["evidence_ids"] = sorted(rival["evidence_ids"])
        rival["competing_products"] = list(rival["competing_products"].values())
        for product in rival["competing_products"]:
            product["evidence_ids"] = sorted(product["evidence_ids"])
        rival["threats"] = list(rival["threats"].values())
        for threat in rival["threats"]:
            threat["evidence_ids"] = sorted(threat["evidence_ids"])

    return {
        "competitors": ranked, "market_share_comparisons": comparisons,
        "evidence": list(citations.values()), "rejected_research_records": invalid,
    }
