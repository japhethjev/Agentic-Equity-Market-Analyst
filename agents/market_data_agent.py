"""LangGraph workflow for equity market-data analysis."""

from typing import TypedDict

import pandas as pd
from langgraph.graph import StateGraph, START, END

from tools.industry_market_data import collect_industry_benchmarks
from tools.market_data import get_stock_prices
from tools.us_issuers import listing_symbol
from tools.return_calculator import (
    calculate_returns,
    calculate_performance_statistics,
)
from tools.chart_generator import generate_market_charts


class MarketDataState(TypedDict, total=False):
    ticker: str
    industry: str
    company_name: str
    include_industry_peers: bool
    industry_benchmarks: dict
    prices: pd.DataFrame
    returns: pd.DataFrame
    statistics: dict
    charts: dict
    market_quote: dict
    closing_prices: dict
    last_split_date: str | None
    first_date: str
    latest_date: str


def retrieve_prices(state: MarketDataState) -> dict:
    ticker = listing_symbol(state["ticker"])
    prices = get_stock_prices(ticker)

    return {
        "ticker": ticker,
        "prices": prices,
        "market_quote": prices.attrs.get("market_quote", {}),
        "closing_prices": prices.attrs.get("closing_prices", {}),
        "last_split_date": prices.attrs.get("last_split_date"),
        "first_date": str(prices.index.min().date()),
        "latest_date": str(prices.index.max().date()),
    }


def analyse_returns(state: MarketDataState) -> dict:
    results = calculate_returns(state["prices"])
    if len(results) >= 3:
        statistics = calculate_performance_statistics(results)
    else:
        # New listings can have a valid close before volatility is measurable.
        statistics = {
            "observations": len(results) - 1,
            "cumulative_return": float(results["Cumulative_Return"].iloc[-1]) if len(results) > 1 else None,
            "annualised_volatility": None,
            "status": "limited_history",
        }

    return {
        "returns": results,
        "statistics": statistics,
    }


def create_charts(state: MarketDataState) -> dict:
    charts = generate_market_charts(
        state["returns"],
        state["ticker"],
    )

    return {"charts": charts}


def research_industry(state: MarketDataState) -> dict:
    if not state.get("include_industry_peers"):
        return {}
    return {"industry_benchmarks": collect_industry_benchmarks(
        state["ticker"], state.get("industry", ""), state.get("company_name", ""),
    )}


def build_market_data_agent():
    graph = StateGraph(MarketDataState)

    graph.add_node("retrieve_prices", retrieve_prices)
    graph.add_node("analyse_returns", analyse_returns)
    graph.add_node("create_charts", create_charts)

    graph.add_edge(START, "retrieve_prices")
    graph.add_edge("retrieve_prices", "analyse_returns")
    graph.add_edge("analyse_returns", "create_charts")
    graph.add_node("research_industry", research_industry)
    graph.add_edge("create_charts", "research_industry")
    graph.add_edge("research_industry", END)

    return graph.compile()


market_data_agent = build_market_data_agent()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticker")
    result = market_data_agent.invoke({"ticker": parser.parse_args().ticker})

    print("\nMARKET DATA AGENT EXECUTION SUCCESSFUL")
    print("Ticker:", result["ticker"])
    print("First date:", result["first_date"])
    print("Latest date:", result["latest_date"])

    print("\nPERFORMANCE STATISTICS")
    for key, value in result["statistics"].items():
        display = f"{value:.2%}" if isinstance(value, float) else value
        print(f"{key}: {display if display is not None else 'unavailable'}")

    print("\nGENERATED CHARTS")
    for name, path in result["charts"].items():
        print(f"{name}: {path}")
