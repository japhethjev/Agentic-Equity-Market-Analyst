"""Construct reviewable DCF starting figures from SEC Company Facts."""

from datetime import UTC, datetime
from decimal import Decimal

from tools.financial_analysis.statement_ratios import finite_decimal
from tools.financial_statements.balance_sheet import select_balance_sheet_observations
from tools.sec_cash_flow_basis import raw_sec_cash_flow_estimate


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
            income = incomes.get(cash["period_end"], {})
            cash_metrics = cash["metrics"]
            income_metrics = income.get("metrics", {})
            cfo = cash_metrics.get("operating_cash_flow", {})
            capex = cash_metrics.get("capital_expenditure", {})
            interest = cash_metrics.get("cash_interest_paid", {})
            tax = income_metrics.get("income_tax_expense", {})
            pretax = income_metrics.get("pretax_income", {})
            if period == "ttm":
                quarters = cfo.get("quarters_used")
                if not quarters or len(quarters) != 4 or capex.get("quarters_used") != quarters:
                    continue
                matched_income = income.get("quarters_included") == quarters
                matched_interest = interest.get("quarters_used") == quarters
            else:
                start = cfo.get("period_start")
                if not start or capex.get("period_start") != start:
                    continue
                matched_income = tax.get("period_start") == pretax.get("period_start") == start
                matched_interest = interest.get("period_start") == start

            operating = finite_decimal(cfo.get(value_key))
            capex_spend = finite_decimal(capex.get(value_key))
            if operating is None or capex_spend is None or capex_spend < 0:
                continue

            cash_interest = finite_decimal(interest.get(value_key)) if matched_interest else None
            interest_label = "reported cash interest paid"
            if cash_interest is None:
                interest = income_metrics.get("interest_expense", {})
                if (period == "ttm" and matched_income) or (
                    period == "annual" and interest.get("period_start") == start
                ):
                    cash_interest = finite_decimal(interest.get("value"))
                interest_label = "reported interest expense as a proxy for cash interest"
            tax_expense = finite_decimal(tax.get("value")) if matched_income else None
            pretax_income = finite_decimal(pretax.get("value")) if matched_income else None
            effective_rate = None
            if (
                tax_expense is not None and pretax_income is not None and pretax_income > 0
                and 0 <= tax_expense <= pretax_income
            ):
                effective_rate = tax_expense / pretax_income

            sources = [cfo, capex]
            components = {"operating_cash_flow": str(operating), "cash_capex": str(capex_spend)}
            estimate = operating - capex_spend
            if cash_interest is not None and cash_interest >= 0:
                sources.append(interest)
                rate = effective_rate if effective_rate is not None else Decimal("0.21")
                estimate += cash_interest * (1 - rate)
                components["interest_addback_before_tax"] = str(cash_interest)
                components["tax_rate"] = str(rate)
                if effective_rate is not None:
                    sources.extend((tax, pretax))
                explanation = f"Operating cash flow less cash capex plus after-tax {interest_label}."
                if effective_rate is None:
                    explanation += " The interest adjustment uses an illustrative 21% U.S. federal tax rate."
            else:
                explanation = (
                    "Operating cash flow less cash capex. No matching interest fact was available, "
                    "so there is no interest addback. This cash-flow proxy remains after financing interest."
                )
            candidates.append((cash["period_end"], period, estimate, {
                "source": "sec_derived", "period_end": cash["period_end"],
                "accessions": accessions(*sources), "components": components,
                "explanation": f"{period.upper()} historical cash-flow estimate. {explanation} "
                               "Review the financing treatment and unusual cash flows before approval.",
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
    else:
        keys = [
            key for key in ("noncurrent_long_term_debt", "current_portion_long_term_debt")
            if debts[key] is not None
        ]
    for key in ("short_term_borrowings", "commercial_paper"):
        if debts[key] is not None:
            keys.append(key)
            break
    if not keys or any(debts[key] < 0 for key in keys):
        return None
    components = {key: str(debts[key]) for key in keys}
    components["cash_and_equivalents"] = str(cash)
    return sum(debts[key] for key in keys) - cash, {
        "source": "sec_derived", "period_end": balance["period_end"], "components": components,
        "accessions": accessions(*(metrics[key] for key in [*keys, "cash_and_equivalents"])),
        "explanation": "Disclosed borrowings less cash and cash equivalents. "
                       "The estimate includes available reported debt components. Untagged debt, "
                       "separate leases and other debt-like items may require adjustments.",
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
        for period in ("quarterly", "annual"):
            for statement in statements.get(f"{period}_income_statements", []):
                record = statement["metrics"].get("diluted_weighted_average_shares", {})
                if (shares := finite_decimal(record.get("value"))) is not None and shares > 0:
                    candidates.append((
                        statement["period_end"], shares, accessions(record),
                        "Reported weighted-average diluted shares used as a share-count proxy",
                    ))
    if not candidates:
        return None
    end, shares, source_ids, label = max(candidates, key=lambda item: item[0])
    return shares, {
        "source": "financial_statements", "period_end": end, "accessions": source_ids,
        "explanation": f"{label}. Review the date and share-class basis.",
    }


def build_dcf_starting_inputs(statements):
    """Return available SEC-derived inputs and their filing evidence."""
    balances = statements.get("balance_sheets", [])
    balance = max(balances, key=lambda item: item["period_end"], default={})
    matched = cash_flow_estimate(statements)
    filed = raw_sec_cash_flow_estimate(statements)
    cash_flow = max(
        (candidate for candidate in (matched, filed) if candidate is not None),
        key=lambda candidate: candidate[1]["period_end"], default=None,
    )
    derived = {
        "base_fcff": cash_flow,
        "net_debt": net_debt_estimate(balance),
        "shares_outstanding": shares_estimate(statements),
    }
    return {
        name: {"value": str(item[0]), "provenance": item[1]}
        for name, item in derived.items() if item is not None
    }
