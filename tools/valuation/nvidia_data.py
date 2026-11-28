"""Retrieve and validate the NVIDIA third-quarter DCF source data."""

import csv
from datetime import date, datetime, timedelta
from io import StringIO
import re

from lxml import html
import pandas as pd
import requests

from tools.financial_statements.sec_edgar import get_company_facts, sec_user_agent
from tools.market_data import get_stock_prices

CIK = 1045810
SUBMISSIONS_URL = f"https://data.sec.gov/submissions/CIK{CIK:010}.json"
ARCHIVES = f"https://www.sec.gov/Archives/edgar/data/{CIK}"
TREASURY = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10"
METRICS = {
    "revenue": ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"),
    "gross_profit": ("GrossProfit",),
    "ebit": ("OperatingIncomeLoss",),
    "net_income": ("NetIncomeLoss",),
    "cfo": ("NetCashProvidedByUsedInOperatingActivities",),
    "capex": ("PaymentsToAcquireProductiveAssets", "PaymentsToAcquirePropertyPlantAndEquipment"),
    "sbc": ("ShareBasedCompensation",),
}


def fetch(url, *, sec=False):
    headers = {"User-Agent": sec_user_agent()} if sec else {}
    response = requests.get(url, headers=headers, timeout=30)
    response.raise_for_status()
    return response


def filing_directory(filing):
    return f"{ARCHIVES}/{filing['accessionNumber'].replace('-', '')}"


def filing_records(as_of):
    recent = fetch(SUBMISSIONS_URL, sec=True).json()["filings"]["recent"]
    return [
        {key: recent[key][index] for key in (
            "form", "filingDate", "reportDate", "accessionNumber", "primaryDocument", "items"
        )}
        for index, filed in enumerate(recent["filingDate"])
        if filed <= as_of.isoformat()
    ]


def table_rows(table):
    rows = []
    for row in table.xpath(".//tr"):
        cells = [" ".join(cell.text_content().split()) for cell in row.xpath("./td|./th")]
        rows.append([cell for cell in cells if cell and cell != "$"])
    return rows


def read_row(rows, label, width, occurrence=0, *, divisor=1000):
    matches = [row[1:] for row in rows if len(row) == width + 1 and row[0] == label]
    if len(matches) <= occurrence:
        raise ValueError(f"NVIDIA earnings release is missing the expected {label!r} row.")

    def number(text):
        if text in {"—", "–", "-"}:
            return 0.0
        return float(text.replace(",", "").replace("(", "-").replace(")", "")) / divisor

    return tuple(number(text) for text in matches[occurrence])


def parse_release(document):
    text = " ".join(document.text_content().split())

    def match(pattern):
        found = re.search(pattern, text, re.IGNORECASE)
        if not found:
            raise ValueError(f"Unrecognized NVIDIA third-quarter release: {pattern}")
        return found.groups()

    fiscal_year, = match(r"Financial Results for Third Quarter Fiscal (\d{4})")
    quarter_end, = match(r"third quarter ended ([A-Z][a-z]+ \d{1,2}, \d{4})")
    period_end = datetime.strptime(quarter_end, "%B %d, %Y").date()
    outlook = text.split("Outlook", 1)[-1].split("Highlights", 1)[0]

    def guide(pattern):
        found = re.search(pattern, outlook, re.IGNORECASE)
        if not found:
            raise ValueError(f"Unrecognized NVIDIA Q4 guidance: {pattern}")
        return [float(value.replace(",", "")) for value in found.groups()]

    revenue, = guide(r"Revenue is expected to be \$([\d,.]+) billion")
    low, high = guide(r"gross margins are expected to be between ([\d.]+)% and ([\d.]+)%")
    opex, = guide(r"operating expenses are expected to be approximately \$([\d,.]+) billion")
    tax_low, tax_high = guide(r"tax rates to be between ([\d.]+)% and ([\d.]+)%")
    tables = [table_rows(table) for table in document.xpath("//table")]

    def find(labels, width):
        candidates = [rows for rows in tables if labels <= {row[0] for row in rows if len(row) == width + 1}]
        if len(candidates) != 1:
            raise ValueError(f"Could not uniquely identify NVIDIA financial table with {sorted(labels)}.")
        return candidates[0]

    income = find({"Revenue", "Operating income", "Gross profit", "Net income", "Diluted"}, 4)
    balance = find({"Cash and cash equivalents", "Marketable debt securities", "Total assets"}, 2)
    cash_flow = find({"Net cash provided by operating activities", "Depreciation and amortization"}, 4)
    capex_label = "Purchases related to property and equipment and intangible assets"
    flows = {
        "revenue": read_row(income, "Revenue", 4),
        "gross_profit": read_row(income, "Gross profit", 4),
        "ebit": read_row(income, "Operating income", 4),
        "net_income": read_row(income, "Net income", 4),
        "cfo": read_row(cash_flow, "Net cash provided by operating activities", 4),
        "capex": tuple(abs(v) for v in read_row(cash_flow, capex_label, 4)),
        "sbc": read_row(cash_flow, "Stock-based compensation expense", 4),
    }
    data_center, = match(r"Data Center revenue of \$([\d,.]+) billion")
    return {
        "fiscal_year": int(fiscal_year), "period_end": period_end, "flows": flows,
        "data_center": float(data_center.replace(",", "")),
        "cash": read_row(balance, "Cash and cash equivalents", 2)[0],
        "securities": read_row(balance, "Marketable debt securities", 2)[0],
        "equity": read_row(balance, "Marketable equity securities", 2)[0],
        "private_equity": read_row(balance, "Non-marketable securities", 2)[0],
        "debt": sum(read_row(balance, label, 2)[0] for label in ("Short-term debt", "Long-term debt")),
        "shares": read_row(income, "Diluted", 4, occurrence=1)[0],
        "q4_revenue": revenue, "q4_gross_margin": (low + high) / 200,
        "q4_opex": opex, "tax": (tax_low + tax_high) / 200,
    }


def parse_commentary(document):
    tables = [table_rows(table) for table in document.xpath("//table")]
    commitments = next((rows for rows in tables if ["(In billions)"] in rows
                        and any(row and row[0] == "Supply and capacity" for row in rows)), None)
    guarantees = next((rows for rows in tables if ["(In billions)"] in rows
                      and any(row and row[0] == "SB Energy Corp. credit support guarantees" for row in rows)), None)
    if commitments is None or guarantees is None:
        raise ValueError("NVIDIA CFO commentary has an unrecognized commitments or guarantees table.")
    return {
        "q4_capex": read_row(commitments, "Capital expenditures", 7, divisor=1)[0],
        "commitments": read_row(commitments, "Total", 7, divisor=1)[-1],
        "guarantees": read_row(guarantees, "Total", 1, divisor=1)[0],
    }


def exhibit_url(index, directory, exhibit_type):
    for row in index.xpath("//tr"):
        if any(cell.text_content().strip() == exhibit_type for cell in row.xpath("./td")):
            filename = row.xpath(".//a/@href")[0].rsplit("/", 1)[-1]
            return f"{directory}/{filename}"
    raise ValueError(f"Latest NVIDIA earnings filing has no {exhibit_type}.")



def annual_history(facts, filing):
    observations = {}
    tags = facts["facts"]["us-gaap"]
    for metric, names in METRICS.items():
        values = {}
        for name in names:
            for obs in tags.get(name, {}).get("units", {}).get("USD", []):
                if obs["accn"] != filing["accessionNumber"] or "start" not in obs:
                    continue
                start, end = (date.fromisoformat(obs[key]) for key in ("start", "end"))
                if 350 <= (end - start).days <= 380:
                    values.setdefault(end, obs["val"] / 1e9)
        observations[metric] = values
    periods = sorted(observations["revenue"], reverse=True)[:3]
    if not periods or periods[0].isoformat() != filing["reportDate"]:
        raise ValueError("Company Facts does not contain revenue for the selected annual filing.")
    history = {}
    for period in reversed(periods):
        missing = [key for key, values in observations.items() if period not in values]
        if missing:
            raise ValueError(f"Annual facts for {period} are missing {', '.join(missing)}.")
        history[period] = {key: values[period] for key, values in observations.items()}
    return history


def load_fundamentals(as_of):
    records = filing_records(as_of)
    periodic = next((row for row in records if row["form"] in {"10-K", "10-Q"}), None)
    annual = next((row for row in records if row["form"] == "10-K"), None)
    earnings = next((row for row in records if row["form"] == "8-K" and "2.02" in row["items"]), None)
    if not (periodic and annual and earnings):
        raise ValueError("Could not locate the NVIDIA annual, periodic and earnings filings.")

    directory = filing_directory(earnings)
    index_url = f"{directory}/{earnings['accessionNumber']}-index.htm"
    index = html.fromstring(fetch(index_url, sec=True).content)
    release = exhibit_url(index, directory, "EX-99.1")
    commentary = exhibit_url(index, directory, "EX-99.2")
    data = parse_release(html.fromstring(fetch(release, sec=True).content))
    data.update(parse_commentary(html.fromstring(fetch(commentary, sec=True).content)))
    if data["period_end"].isoformat() < periodic["reportDate"]:
        raise ValueError("A more recent NVIDIA reporting period exists than the supported earnings exhibit.")
    if date.fromisoformat(annual["reportDate"]).year != data["fiscal_year"] - 1:
        raise ValueError("The annual filing does not precede the selected NVIDIA fiscal year.")
    data["history"] = annual_history(get_company_facts(CIK), annual)
    previous_annual = data["history"][max(data["history"])]
    data["ltm"] = {key: previous_annual[key] + values[2] - values[3] for key, values in data["flows"].items()}
    january_end = date(data["fiscal_year"], 1, 31)
    data["year_end"] = january_end - timedelta(days=(january_end.weekday() + 1) % 7)
    data["filing_metadata"] = [
        {"role": role, "form": row["form"], "filed": row["filingDate"],
         "period": row["reportDate"], "accession": row["accessionNumber"]}
        for role, row in (("Earnings exhibits", earnings), ("Periodic filing", periodic), ("Annual baseline", annual))
    ]
    data["sources"] = {
        "SEC filing index": index_url,
        "NVIDIA earnings exhibit": release,
        "NVIDIA CFO commentary": commentary,
        "Periodic filing": f"{filing_directory(periodic)}/{periodic['primaryDocument']}",
        "Annual 10-K": f"{filing_directory(annual)}/{annual['primaryDocument']}",
    }
    if not (data["shares"] > 0 and data["period_end"] <= as_of < data["year_end"]):
        raise ValueError("The selected date and latest earnings quarter do not define a valid Q4 stub.")
    return data


def load_market(as_of):
    end = (as_of + timedelta(days=1)).isoformat()
    quote = get_stock_prices("NVDA", (as_of - timedelta(days=12)).isoformat(), end, auto_adjust=False)
    close_date = quote.index[-1].date()
    if (as_of - close_date).days > 7:
        raise ValueError(f"Latest NVIDIA quote is stale ({close_date}).")
    start = (close_date - timedelta(days=736)).isoformat()
    nvda = get_stock_prices("NVDA", start, end)["Close"]
    spy = get_stock_prices("SPY", start, end)["Close"]
    weekly = pd.concat({"NVDA": nvda, "SPY": spy}, axis=1).dropna().resample("W-FRI").last()
    returns = weekly[weekly.index.date <= close_date].pct_change().dropna()
    variance = returns["SPY"].var()
    if len(returns) < 90 or not variance > 0:
        raise ValueError("Insufficient aligned market history for a two-year weekly beta.")
    treasury = csv.DictReader(StringIO(fetch(TREASURY).text))
    valid = [(row["observation_date"], float(row["DGS10"])) for row in treasury
             if row["DGS10"] not in {"", "."} and row["observation_date"] < close_date.isoformat()]
    if not valid:
        raise ValueError("No Treasury yield available before the reference close.")
    rate_date, rate = max(valid)
    if (close_date - date.fromisoformat(rate_date)).days > 7:
        raise ValueError(f"Latest eligible Treasury yield is stale ({rate_date}).")
    history_start = (pd.Timestamp(close_date) - pd.DateOffset(months=6)).date()
    price_history = [
        (trading_day.date().isoformat(), float(value))
        for trading_day, value in nvda.items()
        if history_start <= trading_day.date() <= close_date
    ]
    return {
        "price": round(float(quote.iloc[-1]["Close"]), 2), "close_date": close_date,
        "price_history": price_history,
        "beta": float(returns["NVDA"].cov(returns["SPY"]) / variance), "beta_observations": len(returns),
        "treasury_date": rate_date, "treasury": rate / 100,
        "sources": {"NVDA close and adjusted history": "https://finance.yahoo.com/quote/NVDA/history/",
                    "SPY adjusted history": "https://finance.yahoo.com/quote/SPY/history/",
                    "Treasury yield": "https://fred.stlouisfed.org/series/DGS10"},
    }
