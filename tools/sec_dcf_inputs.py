"""Construct reviewable DCF starting figures from SEC Company Facts."""

from datetime import UTC, datetime

from tools.financial_analysis.statement_ratios import finite_decimal
from tools.financial_statements.balance_sheet import select_balance_sheet_observations


def accessions(*records):
    return sorted({
        accession for record in records
        for accession in [record.get("source_accession"), *record.get("source_accessions", [])]
        if accession
    })


def cash_flow_estimate(statements):
    candidates = []
    for period in ("ttm", "annual"):
        incomes = {
            item["period_end"]: item for item in statements.get(f"{period}_income_statements", [])
        }
        value_key = "ttm" if period == "ttm" else "value"
        for cash in statements.get(f"{period}_cash_flows", []):
            income = incomes.get(cash["period_end"])
            if income is None:
                continue
            cash_metrics = cash["metrics"]
            income_metrics = income["metrics"]
            cfo = cash_metrics.get("operating_cash_flow", {})
            capex = cash_metrics.get("capital_expenditure", {})
            interest = cash_metrics.get("cash_interest_paid", {})
            tax = income_metrics.get("income_tax_expense", {})
            pretax = income_metrics.get("pretax_income", {})
            # Require the same four quarters, or the same annual period start.
            if period == "ttm":
                quarters = income.get("quarters_included")
                if not quarters or any(record.get("quarters_used") != quarters for record in (cfo, capex)):
                    continue
                matched_interest = interest.get("quarters_used") == quarters
            else:
                start = tax.get("period_start")
                if not start or any(record.get("period_start") != start for record in (cfo, capex, pretax)):
                    continue
                matched_interest = interest.get("period_start") == start

            cash_interest = finite_decimal(interest.get(value_key)) if matched_interest else None
            interest_label = "reported cash interest paid"
            if cash_interest is None:
                interest = income_metrics.get("interest_expense", {})
                if period == "ttm" or interest.get("period_start") == start:
                    cash_interest = finite_decimal(interest.get("value"))
                interest_label = "reported interest expense as a proxy for cash interest"
            operating, capex_spend, tax_expense, pretax_income = (
                finite_decimal(value) for value in (
                    cfo.get(value_key), capex.get(value_key), tax.get("value"), pretax.get("value"),
                )
            )
            if any(value is None for value in (operating, capex_spend, cash_interest, tax_expense, pretax_income)):
                continue
            if pretax_income <= 0 or not 0 <= tax_expense <= pretax_income or min(capex_spend, cash_interest) < 0:
                continue
            effective_rate = tax_expense / pretax_income
            estimate = operating - capex_spend + cash_interest * (1 - effective_rate)
            candidates.append((cash["period_end"], period, estimate, {
                "source": "sec_derived", "period_end": cash["period_end"],
                "accessions": accessions(cfo, capex, interest, tax, pretax),
                "components": {
                    "operating_cash_flow": str(operating), "cash_capex": str(capex_spend),
                    "interest_addback_before_tax": str(cash_interest), "effective_tax_rate": str(effective_rate),
                },
                "explanation": f"{period.upper()} operating cash flow less cash capex plus after-tax "
                               f"{interest_label}. Historical FCFF proxy. Review unusual cash flows before approval.",
            }))
    if not candidates:
        return None
    _, _, value, note = max(candidates, key=lambda item: (item[0], item[1] == "annual"))
    return value, note


def net_debt_estimate(balance):
    metrics = balance.get("metrics", {})
    cash = finite_decimal(metrics.get("cash_and_equivalents", {}).get("value"))
    debts = {key: finite_decimal(metrics.get(key, {}).get("value")) for key in (
        "long_term_debt", "noncurrent_long_term_debt", "current_portion_long_term_debt",
        "short_term_borrowings", "commercial_paper",
    )}
    if cash is None or cash < 0:
        return None
    if debts["long_term_debt"] is not None:
        keys = ["long_term_debt"]
    elif all(debts[key] is not None for key in ("noncurrent_long_term_debt", "current_portion_long_term_debt")):
        keys = ["noncurrent_long_term_debt", "current_portion_long_term_debt"]
    else:
        return None
    for key in ("short_term_borrowings", "commercial_paper"):
        if debts[key] is not None:
            keys.append(key)
            break
    if any(debts[key] < 0 for key in keys):
        return None
    components = {key: str(debts[key]) for key in keys}
    components["cash_and_equivalents"] = str(cash)
    return sum(debts[key] for key in keys) - cash, {
        "source": "sec_derived", "period_end": balance["period_end"], "components": components,
        "accessions": accessions(*(metrics[key] for key in [*keys, "cash_and_equivalents"])),
        "explanation": "Disclosed borrowings less cash and cash equivalents. "
                       "Separate lease, pension and other debt-like items may require adjustments.",
    }


def shares_estimate(statements):
    candidates = []
    for balance in statements.get("balance_sheets", []):
        record = balance.get("metrics", {}).get("common_shares_outstanding", {})
        if (shares := finite_decimal(record.get("value"))) is not None and shares > 0:
            candidates.append((balance["period_end"], shares, accessions(record), "Balance-sheet common shares"))

    facts = statements.get("company_facts", {}).get("facts", {})
    cover = facts.get("dei", {}).get("EntityCommonStockSharesOutstanding", {}).get("units", {}).get("shares", [])
    today = datetime.now(UTC).date().isoformat()
    eligible = [
        record for record in cover
        if isinstance(record.get("filed"), str) and record["filed"] <= today
        and isinstance(record.get("end"), str) and record["end"] <= record["filed"]
        and (value := finite_decimal(record.get("val"))) is not None and value > 0
    ]
    for record in select_balance_sheet_observations(eligible, limit=1):
        candidates.append((record["end"], finite_decimal(record["val"]), [record["accn"]], "SEC filing cover-page common shares"))
    if not candidates:
        return None
    end, shares, source_ids, label = max(candidates, key=lambda item: item[0])
    return shares, {
        "source": "financial_statements", "period_end": end, "accessions": source_ids,
        "explanation": f"{label} outstanding. Review the date and share-class basis.",
    }


def build_dcf_starting_inputs(statements):
    """Return available SEC-derived inputs and their filing evidence."""
    balances = statements.get("balance_sheets", [])
    balance = max(balances, key=lambda item: item["period_end"], default={})
    derived = {
        "base_fcff": cash_flow_estimate(statements),
        "net_debt": net_debt_estimate(balance),
        "shares_outstanding": shares_estimate(statements),
    }
    return {
        name: {"value": str(item[0]), "provenance": item[1]}
        for name, item in derived.items() if item is not None
    }
