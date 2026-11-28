"""Prepare, review, and export a PDF from the Valuation Agent output."""

import argparse
import json
import os
import tempfile
from copy import deepcopy
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TypedDict

import pandas as pd
from langgraph.graph import END, START, StateGraph

from tools.financial_analysis.statement_ratios import finite_decimal
from tools.valuation_pdf import THEMES, render_pdf


class FinalReportState(TypedDict, total=False):
    valuation_output: dict
    cover: dict
    report_draft: dict


COVER_LIMITS = {"title": 110, "subtitle": 160, "author": 85, "date": 10, "theme": 20}


def review_report_cover(draft, edits):
    """Return a revised draft without altering the valuation snapshot."""
    if not isinstance(edits, dict) or edits.keys() - COVER_LIMITS.keys():
        raise ValueError("Cover edits may contain title, subtitle, author, date, or theme.")
    cover = dict(draft["cover"])
    for key, value in edits.items():
        if not isinstance(value, str):
            raise ValueError(f"{key} must be text.")
        cover[key] = " ".join(value.split())
    for key, limit in COVER_LIMITS.items():
        if len(cover[key]) > limit or (key != "subtitle" and not cover[key]):
            raise ValueError(f"{key} must contain at most {limit} characters.")
    try:
        if date.fromisoformat(cover["date"]).isoformat() != cover["date"]:
            raise ValueError
    except ValueError as error:
        raise ValueError("Use YYYY-MM-DD for the cover date.") from error
    if cover["theme"] not in THEMES:
        raise ValueError(f"Choose a theme from {', '.join(THEMES)}.")
    return {**draft, "cover": cover}


def price_series(output):
    """Keep bounded, chronological chart observations from the research snapshot."""
    market = output.get("market_data", {})
    prices = market.get("prices")
    if prices is not None and "Close" in prices.columns:
        observations = ((moment.date().isoformat(), price) for moment, price in prices["Close"].items())
    else:
        observations = output.get("price_series", [])

    by_day = {}
    for row in observations:
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            continue
        day, price = row
        value = finite_decimal(price)
        try:
            day = date.fromisoformat(day).isoformat()
        except (TypeError, ValueError):
            continue
        if value is not None and 0 < value <= 1e12:
            by_day[day] = float(value)
    if not by_day:
        return []
    cutoff = (pd.Timestamp(max(by_day)) - pd.DateOffset(months=6)).date().isoformat()
    return [[day, by_day[day]] for day in sorted(by_day) if day >= cutoff]


def prepare_report(state):
    output = state["valuation_output"]
    if not isinstance(output, dict):
        raise ValueError("Supply a Valuation Agent output mapping.")
    report = output.get("valuation_report", output)
    if not isinstance(report, dict) or report.get("schema_version") != 1 or not report.get("company", {}).get("company_name"):
        raise ValueError("Supply a Valuation Agent output with a schema-version 1 report.")
    company = report["company"]
    draft = {
        "cover": {
            "title": f"{company['company_name']} Valuation",
            "subtitle": f"{company['ticker']} | Equity research report",
            "author": "Equity Research",
            "date": datetime.now(UTC).date().isoformat(),
            "theme": "ocean",
        },
        "valuation_report": deepcopy(report),
        "price_series": price_series(output),
    }
    return {"report_draft": review_report_cover(draft, state.get("cover", {}))}


def export_final_report(draft, destination, *, submitted):
    """Write a new PDF after explicit submission of the reviewed cover."""
    if submitted is not True:
        raise ValueError("Submit the reviewed report before exporting.")
    reviewed = review_report_cover(draft, {})
    reviewed["price_series"] = price_series(reviewed)
    path = Path(destination).expanduser()
    if path.suffix.lower() != ".pdf":
        raise ValueError("The export filename must end in .pdf.")
    if path.exists():
        raise FileExistsError(path)

    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".pdf") as temporary:
        render_pdf(reviewed, temporary.name)
        os.link(temporary.name, path)
    return path.resolve()


graph = StateGraph(FinalReportState)
graph.add_node("prepare_report", prepare_report)
graph.add_edge(START, "prepare_report")
graph.add_edge("prepare_report", END)
final_report_agent = graph.compile()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="JSON file containing the structured valuation report")
    parser.add_argument("--output", type=Path, help="Destination for a submitted PDF")
    parser.add_argument("--submit", action="store_true", help="Approve the displayed cover for export")
    for key in COVER_LIMITS:
        parser.add_argument(f"--{key}")
    args = parser.parse_args()
    if args.submit and args.output is None:
        parser.error("--submit requires --output")
    try:
        output = json.loads(args.report.read_text(encoding="utf-8"))
        edits = {key: getattr(args, key) for key in COVER_LIMITS if getattr(args, key) is not None}
        saved_cover = output.get("cover", {}) if isinstance(output, dict) else {}
        draft = final_report_agent.invoke({
            "valuation_output": output, "cover": {**saved_cover, **edits},
        })["report_draft"]
        print(json.dumps(draft["cover"], ensure_ascii=False, indent=2))
        if args.submit:
            print(export_final_report(draft, args.output, submitted=True))
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
