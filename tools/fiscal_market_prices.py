"""Match Market Data Agent closes to SEC fiscal period ends."""

from bisect import bisect_right
from datetime import date

from tools.relative_valuation import positive


def match_fiscal_closes(market, statements):
    quote = market.get("market_quote") or {}
    if quote.get("currency") != "USD":
        return {}

    dated_prices = {}
    for day, raw in market.get("closing_prices", {}).items():
        try:
            traded = date.fromisoformat(day)
        except (TypeError, ValueError):
            continue
        price = positive(raw)
        if price is not None:
            dated_prices[traded] = price
    dates = sorted(dated_prices)
    split_date = market.get("last_split_date") or ""

    matches = {}
    for key in ("annual_income_statements", "ttm_income_statements"):
        for statement in statements.get(key, []):
            period = statement["period_end"]
            fiscal_end = date.fromisoformat(period)
            index = bisect_right(dates, fiscal_end) - 1
            if index < 0 or (fiscal_end - dates[index]).days > 7:
                continue
            traded = dates[index]
            # Comparing historical filings through a split needs a verified
            # common adjustment basis for both the quote and the statements.
            if traded.isoformat() < split_date:
                continue
            matches[period] = {
                "price": str(dated_prices[traded]), "date": traded.isoformat(),
                "source": quote.get("source") or "Market Data Agent", "currency": "USD",
            }
    return matches
