"""Derive comparable-company values and combine them with DCF."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from statistics import median

from tools.financial_analysis.statement_ratios import finite_decimal
from tools.macro_sources import is_https_url


MULTIPLES = ("price_to_earnings", "price_to_sales", "price_to_book")


def positive(value):
    number = finite_decimal(value)
    return number if number is not None and number > 0 else None


def relative_valuation(report, peers, as_of=None):
    """Apply median peer multiples to positive and dated target financial metrics."""
    if "relative" in report.get("evidence_check", {}).get("blocked_methods", []):
        return {"status": "blocked_by_evidence", "methods": [], "target_usd": None}
    fundamentals = report["fundamentals"]
    income = fundamentals.get("ttm_income", {})
    balance = fundamentals.get("balance_sheet", {})
    shares = positive(balance.get("metrics", {}).get("common_shares_outstanding"))
    eps = positive(income.get("metrics", {}).get("diluted_eps"))
    revenue = positive(income.get("metrics", {}).get("revenue"))
    book = positive(balance.get("metrics", {}).get("shareholders_equity"))
    as_of = as_of or datetime.now(UTC).date()
    metrics = {
        "price_to_earnings": (eps, income.get("period_end"), "TTM diluted EPS"),
        "price_to_sales": (revenue / shares if revenue and shares and income.get("period_end") == balance.get("period_end") else None,
                           income.get("period_end"), "TTM sales per common share"),
        "price_to_book": (book / shares if book and shares else None,
                          balance.get("period_end"), "Book equity per common share"),
    }
    accepted = {name: {} for name in MULTIPLES}
    target = report["company"]
    aliases = {target["ticker"].casefold(), target["company_name"].casefold()}
    rejected = 0
    for peer in peers:
        try:
            name = peer["company"].strip()
            url = peer["url"]
            observation_date = date.fromisoformat(peer["as_of"])
            multiple = peer["multiple"]
            value = positive(peer["value"])
            if (
                not name or name.casefold() in aliases or not is_https_url(url)
                or multiple not in MULTIPLES or value is None
                or not as_of - timedelta(days=120) <= observation_date <= as_of
                or peer.get("basis") != ("latest_book" if multiple == "price_to_book" else "ttm")
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError):
            rejected += 1
            continue
        current = accepted[multiple].get(name.casefold())
        if current is None or peer["as_of"] > current["as_of"]:
            accepted[multiple][name.casefold()] = {
                "company": name, "url": url, "as_of": peer["as_of"], "value": str(value),
            }

    results, gaps = [], []
    for name, (metric, period, basis) in metrics.items():
        observations = sorted(accepted[name].values(), key=lambda item: item["company"].casefold())
        if metric is None or len(observations) < 2:
            gaps.append({
                "multiple": name, "peer_count": len(observations),
                "reason": "positive_target_metric_required" if metric is None else "two_distinct_peers_required",
            })
            continue
        peer_median = median(Decimal(item["value"]) for item in observations)
        results.append({
            "multiple": name, "peer_median": str(peer_median), "target_metric": str(metric),
            "target_metric_label": basis, "target_period_end": period,
            "target_value_usd": str(metric * peer_median), "peers": observations,
        })
    targets = [Decimal(item["target_value_usd"]) for item in results]
    return {
        "status": "available" if results else "insufficient_data", "methods": results, "gaps": gaps,
        "as_of": as_of.isoformat(), "rejected_records": rejected,
        "target_usd": str(median(targets)) if targets else None,
        "range_usd": [str(min(targets)), str(max(targets))] if targets else None,
    }


def update_price_target(report):
    """Blend the base DCF and relative estimate with equal weight when both exist."""
    dcf = report["dcf"]
    scenarios = dcf.get("scenarios", [])
    base = next((item for item in scenarios if item["name"].casefold() == "base"), None)
    dcf_value = Decimal(base["value_per_share_usd"]) if base else (
        median(Decimal(item["value_per_share_usd"]) for item in scenarios) if scenarios else None
    )
    relative = finite_decimal(report["relative_valuation"].get("target_usd"))
    methods = {
        name: str(value) for name, value in (("dcf", dcf_value), ("relative", relative))
        if value is not None
    }
    quote = report["market"].get("market_quote") or {}
    market_price = positive(quote.get("price")) if quote.get("currency") == "USD" else None
    fallback_price = positive(dcf.get("reference_price_usd"))
    using_market = market_price is not None
    reference = market_price if using_market else fallback_price
    if "upside" in report.get("evidence_check", {}).get("blocked_methods", []):
        reference = None
        using_market = False
    target = sum(map(Decimal, methods.values())) / len(methods) if methods else None
    report["price_target"] = {
        "status": ("provisional" if dcf_value is not None and dcf["status"] != "available"
                   else "available") if methods else "insufficient_data",
        "target_usd": str(target) if target is not None else None,
        "methods": methods,
        "reference_price_usd": str(reference) if reference is not None else None,
        "reference_date": quote.get("date") if using_market else None,
        "reference_source": (quote.get("source") or "Market Data Agent") if using_market else "review_assumption" if reference else None,
        "upside_downside_pct": str((target / reference - 1) * 100)
        if target is not None and reference is not None else None,
    }
