"""Solvency and valuation ratios aligned to financial reporting dates."""

from decimal import Decimal, InvalidOperation


SOLVENCY_RATIOS = {
    "liabilities_to_assets": "Total Liabilities / Assets",
    "liabilities_to_equity": "Total Liabilities / Equity",
    "long_term_debt_to_equity": "Long-Term Debt / Equity",
    "equity_to_assets": "Equity / Assets",
    "interest_coverage": "Operating Income / Interest Expense",
}

VALUATION_RATIOS = {
    "price_to_earnings": "Price / Diluted Earnings",
    "price_to_book": "Price / Book",
    "price_to_sales": "Price / Sales",
}


def finite_decimal(raw) -> Decimal | None:
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return value if value.is_finite() else None


def metric_value(metrics: dict, name: str) -> Decimal | None:
    return finite_decimal(metrics.get(name, {}).get("value"))


def ratio(numerator, denominator, sources, *, allow_negative=False) -> dict:
    value = None
    if numerator is None or denominator is None:
        status = "insufficient_data"
    elif denominator <= 0 or (numerator < 0 and not allow_negative):
        status = "not_meaningful"
    else:
        value = numerator / denominator
        status = "available"

    return {
        "value": value,
        "status": status,
        "unit": "times",
        "source_metrics": sources,
    }


def solvency_metrics(income: dict, balance: dict) -> dict:
    assets = metric_value(balance, "total_assets")
    liabilities = metric_value(balance, "total_liabilities")
    equity = metric_value(balance, "shareholders_equity")
    return {
        "liabilities_to_assets": ratio(
            liabilities, assets, ("total_liabilities", "total_assets")
        ),
        "liabilities_to_equity": ratio(
            liabilities, equity, ("total_liabilities", "shareholders_equity")
        ),
        "long_term_debt_to_equity": ratio(
            metric_value(balance, "long_term_debt"), equity,
            ("long_term_debt", "shareholders_equity"),
        ),
        "equity_to_assets": ratio(
            equity, assets, ("shareholders_equity", "total_assets"),
            allow_negative=True,
        ),
        "interest_coverage": ratio(
            metric_value(income, "operating_income"),
            metric_value(income, "interest_expense"),
            ("operating_income", "interest_expense"),
            allow_negative=True,
        ),
    }


def valuation_metrics(income: dict, balance: dict, price: Decimal | None) -> dict:
    shares = metric_value(balance, "common_shares_outstanding")
    market_cap = None
    if price is not None and shares is not None:
        market_cap = price * shares

    earnings = ratio(
        price, metric_value(income, "diluted_eps"),
        ("closing_price", "diluted_eps"),
    )
    book = ratio(
        market_cap, metric_value(balance, "shareholders_equity"),
        ("closing_price", "common_shares_outstanding", "shareholders_equity"),
    )
    sales = ratio(
        market_cap, metric_value(income, "revenue"),
        ("closing_price", "common_shares_outstanding", "revenue"),
    )

    if price is not None and price <= 0:
        for result in (earnings, book, sales):
            result.update(value=None, status="not_meaningful")
    if shares is not None and shares <= 0:
        for result in (book, sales):
            result.update(value=None, status="not_meaningful")

    return {
        "price_to_earnings": earnings,
        "price_to_book": book,
        "price_to_sales": sales,
    }


def build_statement_ratio_histories(
    income_history: dict, balance_sheets: list[dict], valuation_prices: dict,
) -> tuple[dict, dict]:
    balances = {
        sheet["period_end"]: sheet.get("metrics", {})
        for sheet in balance_sheets
    }
    solvency = {period: [] for period in income_history}
    valuation = {period: [] for period in ("annual", "ttm")}

    for period, statements in income_history.items():
        for statement in sorted(
            statements, key=lambda item: item["period_end"], reverse=True,
        ):
            period_end = statement["period_end"]
            income = statement.get("metrics", {})
            balance = balances.get(period_end, {})
            observation = {"period_type": period, "period_end": period_end}
            solvency[period].append({
                **observation, "metrics": solvency_metrics(income, balance),
            })
            if period in valuation:
                price = finite_decimal(valuation_prices.get(period_end))
                valuation[period].append({
                    **observation,
                    "closing_price": price,
                    "metrics": valuation_metrics(income, balance, price),
                })

    return solvency, valuation


def validate_statement_ratios(history: dict, labels: dict) -> dict:
    """Check period uniqueness, numeric values and unavailable statuses."""
    errors = []
    gaps = []
    checks = 0

    for period, observations in history.items():
        dates = [item["period_end"] for item in observations]
        if dates != sorted(set(dates), reverse=True):
            errors.append(f"{period}: duplicate or out-of-order reporting periods")

        for observation in observations:
            date = observation["period_end"]
            if observation.get("period_type") != period:
                errors.append(f"{period} {date}: period type mismatch")

            for name in labels:
                checks += 1
                result = observation["metrics"].get(name, {})
                status = result.get("status")
                value = result.get("value")
                if status == "available" and finite_decimal(value) is not None:
                    continue
                if status in {"insufficient_data", "not_meaningful"} and value is None:
                    gaps.append({
                        "period_type": period, "period_end": date,
                        "ratio": name, "status": status,
                    })
                else:
                    errors.append(f"{period} {date}: invalid result for {name}")

    return {
        "status": "failed" if errors else "validated_with_gaps" if gaps else "validated",
        "checks": checks,
        "errors": errors,
        "gaps": gaps,
    }


def prepare_statement_ratio_tables(history: dict, labels: dict, heading: str) -> dict:
    """Format reporting periods as columns and ratios as rows."""
    return {
        period: {
            "period_type": period,
            "columns": [heading, *(item["period_end"] for item in observations)],
            "rows": [
                {
                    "metric": name,
                    "label": label,
                    "values": [
                        f"{value:.2f}x" if value is not None else "N/A"
                        for value in (item["metrics"][name]["value"] for item in observations)
                    ],
                }
                for name, label in labels.items()
            ],
        }
        for period, observations in history.items()
    }
