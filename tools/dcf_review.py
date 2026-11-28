"""Draft and review sourced assumptions for the valuation model."""

from copy import deepcopy
from datetime import date
from decimal import Decimal

from tools.company_valuation import DCF_GAP, equity_dcf, latest
from tools.financial_analysis.statement_ratios import finite_decimal
from tools.valuation_report import render_report
from tools.relative_valuation import positive, update_price_target


def draft_dcf(statements, valuation_prices, supplied):
    """Propose reviewable assumptions while leaving unsupported figures open."""
    balance = latest(statements.get("balance_sheets", []))
    shares_record = balance.get("metrics", {}).get("common_shares_outstanding", {})
    shares = finite_decimal(shares_record.get("value"))
    inputs = {
        "base_fcff": None, "net_debt": None,
        "shares_outstanding": str(shares) if shares is not None and shares > 0 else None,
        "forecast_years": 5, "terminal_growth": "0.02", "reference_price": None,
    }
    notes = {
        "base_fcff": {"source": "required", "explanation": "Supply normalized unlevered free cash flow. SEC operating cash flow includes items that require adjustments before it can be used as FCFF."},
        "net_debt": {"source": "required", "explanation": "Supply interest-bearing debt less available cash and confirm the treatment of debt-like items. The statement feed does not establish comprehensive net debt."},
        "shares_outstanding": {
            "source": "financial_statements" if inputs["shares_outstanding"] else "required",
            "period_end": balance.get("period_end"),
            "accessions": shares_record.get("source_accessions", []),
            "explanation": "Period-end common shares outstanding. Confirm the share count reflects the security and valuation date.",
        },
        "forecast_years": {"source": "illustrative", "explanation": "Five years to review the explicit forecast before the terminal period."},
        "terminal_growth": {"source": "illustrative", "explanation": "A 2% nominal USD perpetual growth assumption. Check it against the mature business and its long-run markets."},
    }

    dates = []
    for key, value in valuation_prices.items():
        price = finite_decimal(value)
        try:
            period = date.fromisoformat(key)
        except (TypeError, ValueError):
            continue
        if price is not None and price > 0:
            dates.append((period, price))
    if dates:
        period, price = max(dates)
        inputs["reference_price"] = str(price)
        notes["reference_price"] = {
            "source": "supplied_valuation_prices", "period_end": period.isoformat(),
            "explanation": "Latest supplied period-end close. Confirm its date and share basis before use.",
        }

    ttm = statements.get("ttm_income_statements", [])
    income = latest(ttm)
    anchor = Decimal("0.05")
    growth_note = "Illustrative growth range. Adjust it using the operating outlook and a normalized cash-flow forecast."
    history = {}
    if income:
        end = date.fromisoformat(income["period_end"])
        current = finite_decimal(income.get("metrics", {}).get("revenue", {}).get("value"))
        prior = [
            item for item in ttm
            if 351 <= (end - date.fromisoformat(item["period_end"])).days <= 379
        ]
        if prior and current is not None and current > 0:
            previous = min(prior, key=lambda item: abs((end - date.fromisoformat(item["period_end"])).days - 365))
            original = finite_decimal(previous.get("metrics", {}).get("revenue", {}).get("value"))
            if original is not None and original > 0:
                growth = current / original - 1
                anchor = min(Decimal("0.15"), max(Decimal("-0.10"), growth)).quantize(Decimal("0.001"))
                history = {"revenue_growth": str(growth), "period_end": income["period_end"],
                           "comparison_period_end": previous["period_end"]}
                growth_note = "Anchored to reported year-over-year TTM revenue growth, constrained to −10% through 15% for the draft. Confirm that margins and reinvestment support using this as an FCFF growth starting point."

    inputs["scenarios"] = {
        name: {"fcff_growth": str(anchor + adjustment), "wacc": wacc}
        for name, adjustment, wacc in (
            ("bear", Decimal("-0.03"), "0.12"),
            ("base", Decimal("0.00"), "0.10"),
            ("bull", Decimal("0.03"), "0.08"),
        )
    }
    notes["scenarios"] = {
        "source": "revenue_anchored_with_illustrative_rates" if history else "illustrative",
        **history,
        "explanation": f"{growth_note} The 8% to 12% WACC range is illustrative. Calibrate it to the company's financing mix, equity risk and borrowing costs.",
    }
    if isinstance(supplied, dict):
        inputs.update(supplied)
        for key in supplied:
            notes[key] = {"source": "user_supplied", "explanation": "Provided for review."}

    return {"status": "awaiting_review", "assumptions": inputs, "provenance": notes}


def merge_assumptions(draft, edits):
    merged = {**draft, **edits}
    if isinstance(edits.get("scenarios"), dict) and isinstance(draft.get("scenarios"), dict):
        scenarios = deepcopy(draft["scenarios"])
        for name, changes in edits["scenarios"].items():
            if changes is None:
                scenarios.pop(name, None)
            elif isinstance(changes, dict) and isinstance(scenarios.get(name), dict):
                scenarios[name].update(changes)
            else:
                scenarios[name] = changes
        merged["scenarios"] = scenarios
    return merged


def assumptions_for_report(report):
    assumptions = dict(report["dcf_review"]["assumptions"])
    quote = report["market"].get("market_quote") or {}
    if "upside" in report.get("evidence_check", {}).get("blocked_methods", []):
        assumptions["reference_price"] = None
    elif quote.get("currency") == "USD" and (price := positive(quote.get("price"))) is not None:
        assumptions["reference_price"] = str(price)
    return assumptions


def update_provisional_dcf(report):
    quote = report["market"].get("market_quote") or {}
    draft = report["dcf_review"]
    assumptions = assumptions_for_report(report)
    if assumptions["reference_price"] is not None and quote.get("currency") == "USD" and positive(quote.get("price")) is not None:
        draft["assumptions"]["reference_price"] = assumptions["reference_price"]
        draft["provenance"]["reference_price"] = {
            "source": "market_data", "period_end": quote.get("date"),
            "explanation": "Latest available market close in USD.",
        }
    if "dcf" in report.get("evidence_check", {}).get("blocked_methods", []):
        report["dcf"] = {"status": "blocked_by_evidence", "scenarios": []}
        return
    calculated = equity_dcf(assumptions)
    report["dcf"] = (
        {**calculated, "status": "provisional"} if calculated["status"] == "available"
        else {"status": "awaiting_review", "scenarios": [],
              "reference_price_usd": assumptions.get("reference_price")}
    )


def review_valuation(draft_result, *, approved, edits=None):
    """Apply an explicit decision to a draft, without rerunning data collection."""
    report = deepcopy(draft_result["valuation_report"])
    draft = report["dcf_review"]
    if draft["status"] == "approved":
        raise ValueError("Start from an unapproved valuation draft.")
    if type(approved) is not bool:
        raise ValueError("An explicit boolean approval decision is required.")
    if edits is not None and not isinstance(edits, dict):
        raise ValueError("DCF edits must be a mapping.")
    assumptions = merge_assumptions(draft["assumptions"], edits or {})
    draft["assumptions"] = assumptions
    for key in edits or {}:
        draft["provenance"][key] = {
            "source": "reviewer_edit", "explanation": "Updated during DCF review.",
        }
    if approved:
        blocked = "dcf" in report.get("evidence_check", {}).get("blocked_methods", [])
        calculated = (
            {"status": "blocked_by_evidence", "reason": "Resolve issuer or share-class evidence before approving DCF."}
            if blocked else equity_dcf(assumptions_for_report(report))
        )
        if calculated["status"] == "available":
            draft["status"] = "approved"
            report["dcf"] = calculated
            report["limitations"] = [gap for gap in report["limitations"] if gap != DCF_GAP]
        else:
            draft["status"] = "needs_revision"
            draft["validation_error"] = calculated.get(
                "reason", "Complete all required fields and check growth rates and WACC."
            )
            draft["rejected_scenarios"] = calculated.get("rejected_scenarios", [])
            report["dcf"] = {
                "status": "blocked_by_evidence" if blocked else "awaiting_review", "scenarios": [],
                "reference_price_usd": assumptions_for_report(report).get("reference_price"),
            }
    else:
        draft["status"] = "awaiting_review"
        update_provisional_dcf(report)
    if draft["status"] != "needs_revision":
        draft.pop("validation_error", None)
        draft.pop("rejected_scenarios", None)
    update_price_target(report)
    return {
        **draft_result, "valuation_report": report, "report_markdown": render_report(report),
    }
