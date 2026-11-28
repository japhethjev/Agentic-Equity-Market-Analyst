"""Reconcile research outputs before calculating a valuation."""

from datetime import UTC, date, datetime

from tools.financial_analysis.statement_ratios import finite_decimal
from tools.us_issuers import listing_symbol


def reconcile_evidence(context, outputs):
    issues = []
    blocked = set()

    def record(code, detail, *applies_to):
        issues.append({
            "code": code, "detail": detail,
            "severity": "blocking" if applies_to else "coverage_gap",
            "applies_to": list(applies_to),
        })
        blocked.update(applies_to)

    for name, output in outputs.items():
        status = output["_status"]
        if status["status"] != "available":
            reason = status.get("error_kind")
            detail = f"Research coverage for {name.replace('_', ' ')} is {status['status']}."
            record(f"{name}_coverage", detail + (f" Provider status: {reason}." if reason else ""))
        if status.get("error_kind") == "security_mismatch" and name in {"market_data", "financial_research"}:
            record("security_mismatch", f"The ticker from {name.replace('_', ' ')} does not match the request.",
                   "upside", *(() if name == "market_data" else ("dcf", "relative")))
        if name in {"macro_environment", "market_competitor"}:
            briefing = next((value for key, value in output.items() if key.endswith("_briefing")), {})
            for source in briefing.get("source_status", []):
                if source.get("status") == "failed":
                    record("source_failed", f"{source.get('source', name)}: {source.get('error_kind', 'unavailable')}.")

    financial = outputs["financial_research"]
    statements = financial.get("statements", {})
    quote = outputs["market_data"].get("market_quote") or {}
    expected_cik = context.get("cik")
    identities = [
        statements.get("cik"), statements.get("company_facts", {}).get("cik"),
        financial.get("analysis", {}).get("cik"),
    ]
    known_ciks = {str(value).lstrip("0") for value in [expected_cik, *identities] if value is not None}
    if len(known_ciks) > 1:
        record("issuer_mismatch", "Financial CIKs disagree with the issuer under review.",
               "dcf", "relative", "upside")
    elif not known_ciks:
        record("issuer_unverified", "Research did not provide an SEC CIK to cross-check.")

    if any(
        value and listing_symbol(value) != context["ticker"]
        for value in (quote.get("ticker"), statements.get("share_class_ticker"))
    ):
        record("security_mismatch", "A quote or financial share-class identifier differs from the requested ticker.",
               "dcf", "relative", "upside")
    symbols = context.get("issuer", {}).get("listing_symbols", [])
    if len(symbols) > 1 and not statements.get("share_class_ticker"):
        record("share_basis_unverified",
               "The issuer has multiple listing symbols and the supplied per-share financials do not identify their share class.",
               "dcf", "relative", "upside")

    if quote:
        currency = quote.get("currency")
        if currency != "USD":
            record("quote_currency_mismatch", "The market quote is not confirmed as USD. Upside and downside require a compatible quote.",
                   "upside")
        value = finite_decimal(quote.get("price"))
        if value is None or value <= 0:
            record("invalid_quote", "The source did not provide a positive market price.", "upside")
        try:
            quote_date = date.fromisoformat(quote.get("date"))
            age = (datetime.now(UTC).date() - quote_date).days
            if age < 0:
                raise ValueError
            if age > 7:
                record("stale_quote", f"The market quote is {age} calendar days old.")
        except (TypeError, ValueError):
            record("invalid_quote_date", "The market quote requires a valid, non-future date.", "upside")
    else:
        record("market_quote_missing", "No provider-sourced quote was available.")

    # These are the exact financial units consumed by the relative valuation.
    expected_units = {
        "ttm_income_statements": {"revenue": "USD", "diluted_eps": "USD/shares"},
        "balance_sheets": {"shareholders_equity": "USD", "common_shares_outstanding": "shares"},
    }
    currencies = {statements.get("reporting_currency"), financial.get("analysis", {}).get("reporting_currency")}
    if currencies - {None, "USD"}:
        record("financial_currency_mismatch", "The financial snapshot uses a non-USD or conflicting reporting currency.",
               "relative")
    for section, units in expected_units.items():
        latest = max(statements.get(section, []), key=lambda row: row["period_end"], default={})
        for metric, unit in units.items():
            actual = latest.get("metrics", {}).get(metric, {}).get("unit")
            if actual and actual != unit:
                record("financial_unit_mismatch", f"The latest {metric.replace('_', ' ')} has unit {actual}, expected {unit}.",
                       "relative")

    return {"issues": issues, "blocked_methods": sorted(blocked),
            "status": "blocked" if blocked else "partial" if issues else "reconciled"}
