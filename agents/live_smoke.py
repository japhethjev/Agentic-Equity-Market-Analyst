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
    return f'{len(result["prices"])} daily prices, three charts'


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
    parser.add_argument("--ticker", default="AAPL")
    parser.add_argument("--cik", type=int, default=320193)
    args = parser.parse_args()

    # An upstream provider check must reach the network.
    os.environ["INGESTION_CACHE_DIR"] = ""
    failures = 0
    checks: dict[str, Callable[[], str]] = {
        "Market data": lambda: check_market(args.ticker),
        "Financial statements": lambda: check_statements(args.ticker, args.cik),
    }
    for label, check in checks.items():
        try:
            print(f"{label}: {check()}")
        except (ValueError, KeyError, OSError) as error:
            print(f"{label}: FAILED: {error}", file=sys.stderr)
            failures += 1
    return int(failures != 0)


if __name__ == "__main__":
    sys.exit(main())
