"""Collect auditable samples of U.S. industry multiples from Yahoo Finance."""

from datetime import UTC, datetime
from decimal import Decimal
import re
from statistics import mean, median
from urllib.parse import quote

import yfinance as yf

from tools.competitor_analysis import company_key
from tools.ingestion import TRANSPORT_ERRORS, transport_error
from tools.relative_valuation import positive
from tools.us_issuers import listing_symbol


FIELDS = {
    "price_to_earnings": "trailingPE",
    "price_to_sales": "priceToSalesTrailing12Months",
    "price_to_book": "priceToBook",
}
MAX_PEERS = 8


def industry_labels():
    values = yf.EquityQuery("eq", ["region", "us"]).valid_values["industry"]
    return sorted({label for group in values.values() for label in group})


def industry_key(label):
    return " ".join(re.findall(r"[^\W_]+", label.casefold()))


def collect_industry_benchmarks(ticker, requested_industry="", company_name=""):
    """Use up to eight distinct, largest-cap peer companies in the selected industry."""
    outcome = {
        "status": "unavailable", "source": "Yahoo Finance", "industry": requested_industry or None,
        "observations": [], "statistics": {}, "sample_limit": MAX_PEERS, "peer_errors": [],
        "universe": "U.S. equity screener, descending market cap, excluding the target",
    }
    try:
        target = {} if requested_industry and company_name else (yf.Ticker(ticker).get_info() or {})
        industry = requested_industry or target.get("industry") or target.get("industryDisp") or ""
        labels = {industry_key(label): label for label in industry_labels()}
        industry = labels.get(industry_key(industry))
        if not industry:
            return {**outcome, "error_kind": "industry_unmapped"}
        outcome["industry"] = industry
        query = yf.EquityQuery("and", [
            yf.EquityQuery("eq", ["region", "us"]),
            yf.EquityQuery("eq", ["industry", industry]),
        ])
        response = yf.screen(query, size=16, sortField="intradaymarketcap", sortAsc=False)
    except TRANSPORT_ERRORS as error:
        return {**outcome, "error_kind": transport_error("Yahoo Finance", error).kind}
    except (ValueError, TypeError, AttributeError, KeyError, yf.exceptions.YFException) as error:
        return {**outcome, "error_kind": type(error).__name__}

    if not isinstance(response, dict) or not isinstance(response.get("quotes"), list):
        return {**outcome, "error_kind": "invalid_screener_response"}
    as_of = datetime.now(UTC).date().isoformat()
    target_name = company_key(target.get("longName") or target.get("shortName") or company_name or ticker)
    seen_names = {target_name}
    outcome["as_of"] = as_of
    seen_symbols = {ticker}
    for raw in response["quotes"]:
        if not isinstance(raw, dict):
            continue
        try:
            symbol = listing_symbol(raw.get("symbol"))
        except ValueError:
            continue
        if symbol in seen_symbols or raw.get("quoteType", "EQUITY") != "EQUITY":
            continue
        seen_symbols.add(symbol)
        name = raw.get("longName") or raw.get("shortName") or symbol
        firm = company_key(name)
        if firm in seen_names:
            continue
        if len(seen_names) > MAX_PEERS:
            break
        seen_names.add(firm)
        try:
            details = yf.Ticker(symbol).get_info()
        except TRANSPORT_ERRORS as error:
            outcome["peer_errors"].append({"ticker": symbol, "error_kind": transport_error("Yahoo Finance", error).kind})
            continue
        except (ValueError, KeyError, TypeError, AttributeError, yf.exceptions.YFException) as error:
            outcome["peer_errors"].append({"ticker": symbol, "error_kind": type(error).__name__})
            continue
        if not isinstance(details, dict) or details.get("currency") != "USD":
            continue
        for metric, field in FIELDS.items():
            if (value := positive(details.get(field))) is not None:
                outcome["observations"].append({
                    "company": name, "ticker": symbol, "multiple": metric, "value": str(value),
                    "url": f"https://finance.yahoo.com/quote/{quote(symbol)}/key-statistics/",
                    "as_of": as_of, "basis": "latest_book" if metric == "price_to_book" else "ttm",
                })
    for metric in FIELDS:
        values = [Decimal(item["value"]) for item in outcome["observations"] if item["multiple"] == metric]
        if len(values) >= 2:
            outcome["statistics"][metric] = {
                "median": str(median(values)), "mean": str(mean(values)), "peer_count": len(values),
            }
    outcome["status"] = "available" if outcome["statistics"] else "insufficient_peers"
    return outcome
