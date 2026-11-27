"""LangGraph entry point for the live NVIDIA valuation workflow."""

import argparse
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypedDict
from uuid import uuid4
from zoneinfo import ZoneInfo

import requests
from langgraph.graph import END, START, StateGraph

from tools.valuation.dcf import value_company
from tools.valuation.nvidia_data import load_fundamentals, load_market
from tools.valuation.report import write_report
from tools.valuation.workbook import write_workbook


class ValuationState(TypedDict, total=False):
    ticker: str
    as_of: date
    output_dir: Path
    fundamentals: dict
    market: dict
    valuation: dict
    artifacts: dict[str, str]


def retrieve_market(state: ValuationState) -> dict:
    ticker = state["ticker"].strip().upper()
    if ticker != "NVDA":
        raise ValueError("The live valuation workflow currently supports NVIDIA (NVDA).")
    new_york_today = datetime.now(ZoneInfo("America/New_York")).date()
    as_of = state.get("as_of", new_york_today - timedelta(days=1))
    if as_of >= new_york_today:
        raise ValueError("The valuation cutoff must precede today's New York calendar date.")
    return {"ticker": ticker, "as_of": as_of, "market": load_market(as_of)}


def retrieve_fundamentals(state: ValuationState) -> dict:
    return {"fundamentals": load_fundamentals(state["market"]["close_date"])}


def calculate_valuation(state: ValuationState) -> dict:
    return {"valuation": value_company(state["fundamentals"], state["market"])}


def publish_report(state: ValuationState) -> dict:
    output_dir = Path(state.get("output_dir", "valuations")).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    name = f'{state["ticker"]}-{state["market"]["close_date"]}'
    destination = output_dir / f"{name}-{uuid4().hex[:12]}"
    with TemporaryDirectory(prefix=".valuation-", dir=output_dir) as scratch:
        staging = Path(scratch) / name
        staging.mkdir()
        data = (state["fundamentals"], state["market"], state["valuation"])
        write_report(staging / "valuation-report.pdf", *data)
        write_workbook(staging / "valuation-model.xlsx", *data)
        staging.rename(destination)
    return {
        "artifacts": {
            "report": str(destination / "valuation-report.pdf"),
            "workbook": str(destination / "valuation-model.xlsx"),
        }
    }


def build_valuation_agent():
    graph = StateGraph(ValuationState)
    graph.add_node("market", retrieve_market)
    graph.add_node("fundamentals", retrieve_fundamentals)
    graph.add_node("dcf", calculate_valuation)
    graph.add_node("report", publish_report)
    graph.add_edge(START, "market")
    graph.add_edge("market", "fundamentals")
    graph.add_edge("fundamentals", "dcf")
    graph.add_edge("dcf", "report")
    graph.add_edge("report", END)
    return graph.compile()


valuation_agent = build_valuation_agent()


def main():
    parser = argparse.ArgumentParser(description="Run the live NVIDIA valuation agent.")
    parser.add_argument("ticker", choices=["NVDA"], type=str.upper)
    parser.add_argument("--as-of", type=date.fromisoformat, help="Include completed closes through YYYY-MM-DD.")
    parser.add_argument("--output-dir", type=Path, default=Path("valuations"))
    args = parser.parse_args()
    state: ValuationState = {"ticker": args.ticker, "output_dir": args.output_dir}
    if args.as_of is not None:
        state["as_of"] = args.as_of
    try:
        result = valuation_agent.invoke(state)
    except (ValueError, requests.RequestException) as exc:
        parser.exit(1, f"Valuation failed: {exc}\n")
    close = result["market"]
    print(f'{args.ticker} reference close: ${close["price"]:,.2f} ({close["close_date"]})')
    for name, values in result["valuation"]["results"].items():
        print(f'{name}: ${values["per_share"]:,.2f} per share')
    for kind, path in result["artifacts"].items():
        print(f"{kind.capitalize()}: {path}")


if __name__ == "__main__":
    main()
