"""Comparable financial periods transposed for the valuation report."""

from collections import Counter
from decimal import Decimal

from tools.financial_analysis.statement_ratios import finite_decimal


INCOME_METRICS = (
    ("revenue", "Revenue"), ("cost_of_revenue", "Cost of revenue"), ("gross_profit", "Gross profit"),
    ("operating_expenses", "Operating expenses"), ("operating_income", "Operating income"),
    ("pretax_income", "Pretax income"), ("income_tax_expense", "Income tax expense"),
    ("net_income", "Net income"), ("diluted_eps", "Diluted EPS (USD/share)"),
)
BALANCE_METRICS = (
    ("total_assets", "Total assets"), ("current_assets", "Current assets"),
    ("cash_and_equivalents", "Cash and equivalents"), ("total_liabilities", "Total liabilities"),
    ("current_liabilities", "Current liabilities"), ("long_term_debt", "Long-term debt"),
    ("shareholders_equity", "Shareholders’ equity"), ("common_shares_outstanding", "Common shares (millions)"),
)
CASH_METRICS = (
    ("operating_cash_flow", "Operating cash flow"), ("capital_expenditure", "Capital expenditure"),
    ("investing_cash_flow", "Investing cash flow"), ("financing_cash_flow", "Financing cash flow"),
    ("cash_interest_paid", "Cash interest paid"),
)


def format_amount(value, divisor=1, suffix=""):
    number = finite_decimal(value)
    return "—" if number is None else f"{number / divisor:,.2f}{suffix}"


def latest_first(records):
    return sorted(records, key=lambda record: record["period_end"], reverse=True)


def fiscal_columns(annual, trailing=None, trailing_label="TTM"):
    records = [(record, record["period_end"][:4]) for record in latest_first(annual)[:5]]
    years = Counter(year for _, year in records)
    columns = [
        (record, f"FY {year}" if years[year] == 1 else record["period_end"], False)
        for record, year in reversed(records)
    ]
    if trailing:
        record = latest_first(trailing)[0]
        if trailing_label != "Latest" or all(record["period_end"] != row["period_end"] for row, _, _ in columns):
            columns.append((record, f"{trailing_label} {record['period_end']}", True))
    return columns


def transposed(title, columns, metrics, display):
    if not columns:
        return None
    rows = []
    for key, name in metrics:
        values = [display(key, record["metrics"].get(key, {}), trailing) for record, _, trailing in columns]
        if any(value != "—" for value in values):
            rows.append([name, *values])
    if not rows:
        return None
    return {"title": title, "headers": ["Financial metric", *(head for _, head, _ in columns)], "rows": rows}


def statement_cell(key, observation, trailing_cash=False):
    if trailing_cash:
        value = observation.get("ttm") if observation.get("status") == "available" else None
    else:
        value = observation.get("value")
    return format_amount(value, 1 if key == "diluted_eps" else Decimal("1000000"))


def ratio_cell(key, observation, trailing):
    if observation.get("status") != "available":
        return "—"
    unit = observation.get("unit")
    return format_amount(observation.get("value"), suffix="%" if unit == "percent" else "x" if unit == "times" else "")


def build_financial_tables(statements, analysis):
    income = statements.get("annual_income_statements", [])
    period_ends = {row["period_end"] for row in income}
    balances = statements.get("balance_sheets", [])
    tables = [
        transposed(
            "Income statement · USD millions except per share",
            fiscal_columns(income, statements.get("ttm_income_statements")),
            INCOME_METRICS, lambda key, obs, trailing: statement_cell(key, obs),
        ),
        transposed(
            "Balance sheet · USD millions",
            fiscal_columns([row for row in balances if row["period_end"] in period_ends], balances, "Latest"),
            BALANCE_METRICS, lambda key, obs, trailing: statement_cell(key, obs),
        ),
        transposed(
            "Cash flow statement · USD millions",
            fiscal_columns(statements.get("annual_cash_flows", []), statements.get("ttm_cash_flows")),
            CASH_METRICS, statement_cell,
        ),
    ]

    for group in ("profitability", "liquidity", "solvency", "valuation"):
        history = analysis.get(group, {})
        columns = fiscal_columns(history.get("annual", []), history.get("ttm"))
        metrics = dict.fromkeys(key for record, _, _ in columns for key in record["metrics"])
        tables.append(transposed(
            group.capitalize() + " ratios", columns,
            [(key, key.replace("_", " ").capitalize()) for key in metrics], ratio_cell,
        ))
    return [table for table in tables if table]


def forecast_tables(dcf):
    scenarios = [item for item in dcf.get("scenarios", []) if item.get("forecast")]
    if not scenarios:
        return []
    base = next((item for item in scenarios if item["name"].casefold() == "base"), scenarios[0])
    count = min(len(item["forecast"]) for item in scenarios)
    tables = []
    for start in range(0, count, 5):
        window = range(start, min(count, start + 5))
        headers = ["Forecast metric", *(f"Year {index + 1}" for index in window)]
        rows = [
            [str(item["name"]).capitalize() + " FCFF",
             *(format_amount(item["forecast"][index]["fcff_usd"], Decimal("1000000")) for index in window)]
            for item in scenarios
        ]
        rows.append([
            f"{base['name'].capitalize()} discount factor",
            *(f"{Decimal(base['forecast'][index]['discount_factor']):.4f}" for index in window),
        ])
        rows.append([
            f"{base['name'].capitalize()} PV of FCFF",
            *(format_amount(base["forecast"][index]["pv_usd"], Decimal("1000000")) for index in window),
        ])
        tables.append({"title": "Free cash flow forecast · USD millions", "headers": headers, "rows": rows})
    return tables
