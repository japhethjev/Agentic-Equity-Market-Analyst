"""Run uncached live ingestion checks outside the fixture-based test suite."""

import argparse
import os
import sys
from collections.abc import Callable
from pathlib import Path

from agents.financial_statements_agent import financial_statements_agent
from agents.market_data_agent import market_data_agent


def check_market(ticker):
    result = market_data_agent.invoke({"ticker": ticker})
    if result["prices"].empty or len(result["charts"]) != 3 or not all(
        Path(path).is_file() for path in result["charts"].values()
    ):
        raise ValueError("Expected non-empty price history and three chart files.")
    quote = result.get("market_quote", {})
    if not result.get("closing_prices"):
        raise ValueError("Yahoo Finance history returned without unadjusted daily closes.")
    if not quote.get("currency"):
        raise ValueError("Yahoo Finance returned daily closes without currency metadata.")
    if not quote.get("date") or quote.get("price") is None:
        raise ValueError("Yahoo Finance returned history without a dated reference close.")
    return (
        f'{result["ticker"]} · {quote["currency"]} {quote["price"]:,.2f} ({quote["date"]}), '
        f'{len(result["closing_prices"])} daily closes, three charts'
    )


def check_statements(ticker, cik):
    result = financial_statements_agent.invoke({"ticker": ticker, "cik": cik})
    if result["company_facts"].get("cik") != cik or not all(
        result[key] for key in (
            "annual_income_statements", "balance_sheets", "quarterly_cash_flows", "tables",
        )
    ):
        raise ValueError("Expected the requested CIK and populated financial statements.")
    return f'{len(result["tables"])} tables, validation {result["validation"]["status"]}'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ticker", nargs="+", default=["AAPL"], help="One or more U.S. listing symbols.")
    parser.add_argument("--market-only", action="store_true", help="Check Yahoo Finance without calling the SEC.")
    parser.add_argument("--cik", type=int, default=320193)
    args = parser.parse_args()
    if len(args.ticker) > 1 and not args.market_only:
        parser.error("Use --market-only with multiple tickers, or provide one ticker and its SEC CIK.")

    # An upstream provider check must reach the network.
    os.environ["INGESTION_CACHE_DIR"] = ""
    failures = 0
    checks: dict[str, Callable[[], str]] = {
        f"Market data {ticker}": lambda ticker=ticker: check_market(ticker)
        for ticker in args.ticker
    }
    if not args.market_only:
        checks["Financial statements"] = lambda: check_statements(args.ticker[0], args.cik)
    for label, check in checks.items():
        try:
            print(f"{label}: {check()}")
        except (ValueError, KeyError, OSError) as error:
            print(f"{label}: FAILED: {error}", file=sys.stderr)
            failures += 1
    return int(failures != 0)


if __name__ == "__main__":
    sys.exit(main())
