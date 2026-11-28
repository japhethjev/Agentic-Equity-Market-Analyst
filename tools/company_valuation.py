"""Build a sourced company valuation report from the four research workflows."""

from decimal import Decimal, DecimalException

from tools.financial_analysis.statement_ratios import finite_decimal
from tools.financial_report_tables import build_financial_tables


DCF_GAP = "DCF requires reviewed, valid scenario assumptions."


def equity_dcf(assumptions):
    """Value explicit FCFF scenarios using end-of-year discounting and Gordon growth."""
    if assumptions is None:
        return {"status": "missing_assumptions", "scenarios": []}

    if not isinstance(assumptions, dict):
        return {"status": "invalid_assumptions", "scenarios": [], "reason": "Expected an assumptions mapping."}

    required = ("base_fcff", "net_debt", "shares_outstanding", "terminal_growth")
    values = {name: finite_decimal(assumptions.get(name)) for name in required}
    years = assumptions.get("forecast_years", 5)
    raw_scenarios = assumptions.get("scenarios")
    problems = []
    missing = [name.replace("_", " ") for name, value in values.items() if value is None]
    if missing:
        problems.append("Unavailable or invalid inputs: " + ", ".join(missing) + ".")
    if values["base_fcff"] is not None and values["base_fcff"] <= 0:
        problems.append("Reported starting cash flow is non-positive. The growth model needs a turn-around forecast.")
    if values["shares_outstanding"] is not None and values["shares_outstanding"] <= 0:
        problems.append("Shares outstanding must be positive.")
    if values["terminal_growth"] is not None and values["terminal_growth"] <= -1:
        problems.append("Terminal growth must exceed −100%.")
    if type(years) is not int or not 1 <= years <= 20:
        problems.append("Forecast years must be between 1 and 20.")
    if not isinstance(raw_scenarios, dict) or not raw_scenarios:
        problems.append("At least one forecast scenario is required.")
    if problems:
        return {"status": "invalid_assumptions", "scenarios": [], "reason": " ".join(problems)}

    reference = finite_decimal(assumptions.get("reference_price"))
    if reference is not None and reference <= 0:
        reference = None
    results, rejected = [], []
    for name, scenario in raw_scenarios.items():
        if not isinstance(scenario, dict):
            rejected.append(name)
            continue
        growth = finite_decimal(scenario.get("fcff_growth"))
        wacc = finite_decimal(scenario.get("wacc"))
        terminal = values["terminal_growth"]
        if growth is None or wacc is None or growth <= -1 or wacc <= max(0, terminal):
            rejected.append(name)
            continue

        try:
            base = values["base_fcff"]
            flows = [base * (1 + growth) ** year for year in range(1, years + 1)]
            forecast = [
                {"year": year, "fcff_usd": str(flow), "discount_factor": str(factor), "pv_usd": str(flow * factor)}
                for year, flow in enumerate(flows, 1)
                for factor in (1 / (1 + wacc) ** year,)
            ]
            explicit_pv = sum(Decimal(row["pv_usd"]) for row in forecast)
            terminal_pv = flows[-1] * (1 + terminal) / (wacc - terminal) / (1 + wacc) ** years
            enterprise = explicit_pv + terminal_pv
            equity = max(Decimal(0), enterprise - values["net_debt"])
            per_share = equity / values["shares_outstanding"]
        except DecimalException:
            rejected.append(name)
            continue
        results.append({
            "name": name, "fcff_growth": str(growth), "wacc": str(wacc),
            "enterprise_value_usd": str(enterprise), "equity_value_usd": str(equity),
            "value_per_share_usd": str(per_share), "terminal_share_of_ev": str(terminal_pv / enterprise),
            "upside_vs_reference_pct": str((per_share / reference - 1) * 100) if reference else None,
            "rationale": scenario.get("rationale"),
            "forecast": forecast,
            "explicit_pv_usd": str(explicit_pv), "terminal_pv_usd": str(terminal_pv),
            "unfloored_equity_value_usd": str(enterprise - values["net_debt"]),
        })
    prices = [Decimal(item["value_per_share_usd"]) for item in results]
    return {
        "status": ("partial" if rejected else "available") if results else "invalid_assumptions",
        "scenarios": results, "rejected_scenarios": rejected,
        "forecast_years": years, "inputs": {key: str(value) for key, value in values.items()},
        "reference_price_usd": str(reference) if reference else None,
        "value_range_usd": [str(min(prices)), str(max(prices))] if prices else None,
        "method": "Unlevered FCFF discounted at WACC with a perpetual-growth terminal value.",
    }


def dcf_sensitivity(dcf, scenario):
    """Return a one-point WACC / half-point terminal-growth sensitivity grid."""
    wacc = Decimal(scenario["wacc"])
    terminal = Decimal(dcf["inputs"]["terminal_growth"])
    rates = [wacc + offset for offset in map(Decimal, ("-.01", "0", ".01"))]
    growth = [terminal + offset for offset in map(Decimal, ("-.005", "0", ".005"))]
    rows = []
    for discount in rates:
        values = []
        for perpetual in growth:
            modeled = equity_dcf({
                **dcf["inputs"], "terminal_growth": perpetual, "forecast_years": dcf["forecast_years"],
                "scenarios": {"stress": {"fcff_growth": scenario["fcff_growth"], "wacc": discount}},
            })
            values.append(
                modeled["scenarios"][0]["value_per_share_usd"] if modeled["scenarios"] else None
            )
        rows.append(values)
    return rates, growth, rows


def latest(records):
    return max(records, key=lambda record: record["period_end"], default={})


def latest_ratios(analysis):
    snapshot = {}
    for name in ("profitability", "liquidity", "solvency", "valuation"):
        history = analysis.get(name, {})
        period = "ttm" if history.get("ttm") else "annual"
        observation = latest(history.get(period, []))
        if observation:
            snapshot[name] = {
                "period_end": observation["period_end"], "period_type": period,
                "metrics": {
                    key: {
                        "value": str(record["value"]) if record.get("value") is not None else None,
                        "unit": record.get("unit"), "status": record.get("status"),
                    }
                    for key, record in observation["metrics"].items()
                },
            }
    return snapshot


def fundamentals(statements):
    income = latest(statements.get("ttm_income_statements", []))
    annual_income = latest(statements.get("annual_income_statements", [])) if not income else {}
    balance = latest(statements.get("balance_sheets", []))
    cash_flow = latest(statements.get("ttm_cash_flows", []))
    trailing_cash = cash_flow.get("metrics", {})
    annual_cash = (
        latest(statements.get("annual_cash_flows", []))
        if trailing_cash.get("operating_cash_flow", {}).get("status") != "available" else {}
    )
    result = {}
    for name, statement, keys in (
        ("ttm_income", income, ("revenue", "operating_income", "net_income", "diluted_eps")),
        ("annual_income", annual_income, ("revenue", "operating_income", "net_income", "diluted_eps")),
        ("balance_sheet", balance, ("total_assets", "total_liabilities", "shareholders_equity",
                                   "cash_and_equivalents", "common_shares_outstanding")),
        ("ttm_cash_flow", cash_flow, ("operating_cash_flow", "capital_expenditure")),
        ("annual_cash_flow", annual_cash, ("operating_cash_flow", "capital_expenditure")),
    ):
        if not statement:
            continue
        metrics = {}
        provenance = {}
        for key in keys:
            record = statement["metrics"].get(key, {})
            value = finite_decimal(
                record.get("ttm") if name == "ttm_cash_flow" and record.get("status") == "available"
                else record.get("value") if name != "ttm_cash_flow" else None
            )
            if value is not None:
                metrics[key] = str(value)
                provenance[key] = {
                    field: record[field]
                    for field in ("source_accession", "source_accessions", "source_filed", "quarters_used")
                    if field in record
                }
        result[name] = {
            "period_end": statement["period_end"], "metrics": metrics, "provenance": provenance,
        }
    return result


def valuation_drivers(macro, competitors):
    pressures = []
    macro_levers = {
        "fiscal_policy": "After-tax cash flows and reinvestment",
        "monetary_policy": "Cost of capital and rate-sensitive demand",
        "sovereign_risk": "Country risk premium and cash conversion",
        "political_news": "Operating costs and investment timing",
    }
    competitor_levers = {
        "pricing_pressure": "Selling prices and margins",
        "product_substitution": "Volumes and growth",
        "distribution_expansion": "Acquisition costs and growth",
        "customer_switching": "Retention and revenue",
        "market_share_lead": "Growth and competitive scale",
    }
    for section, content in macro.get("sections", {}).items():
        for impact in content.get("potential_impacts", []):
            pressures.append({
                "source": "macro", "topic": section, "impact": impact["hypothesis"],
                "model_lever": macro_levers.get(section, "Cash flows and cost of capital"),
                "evidence_ids": impact["evidence_ids"],
            })
    for competitor in competitors.get("competitors", []):
        for threat in competitor.get("threats", []):
            pressures.append({
                "source": "competitor", "topic": competitor["company"],
                "impact": threat["potential_impact"], "evidence_ids": threat["evidence_ids"],
                "model_lever": competitor_levers.get(threat.get("type"), "Operating cash flows"),
            })
    return pressures


def build_report(context, outputs):
    market = outputs["market_data"]
    financial = outputs["financial_research"]
    macro = outputs["macro_environment"].get("macro_briefing", {})
    competitors = outputs["market_competitor"].get("competitor_briefing", {})
    analysis = financial.get("analysis", {})
    statements = financial.get("statements", {})
    coverage = {key: value["_status"] for key, value in outputs.items()}
    ratios = latest_ratios(analysis)
    missing = [DCF_GAP]
    if context.get("market_scope") == "us_listing_default":
        missing.append("The macro and industry scan uses U.S. listing context. Operating geographies were not supplied.")
    if context.get("issuer", {}).get("status") == "unavailable":
        missing.append(f"SEC ticker lookup unavailable ({context['issuer']['error_kind']}).")
    if (issuer := context.get("issuer", {})).get("profile_status") == "unavailable":
        missing.append(f"SEC issuer profile unavailable ({issuer.get('profile_error', 'unknown')}).")
    for issue in statements.get("statement_issues", []):
        missing.append(f"Financial statement stage failed: {issue['stage']} ({issue['error_kind']}).")
    if financial.get("analysis_error"):
        missing.append(f"Financial ratio analysis failed ({financial['analysis_error']}).")
    if statements.get("statement_coverage", {}).get("status") == "unsupported":
        missing.append("SEC facts were collected. The statement model requires U.S. GAAP facts.")
    prices = ratios.get("valuation", {}).get("metrics", {})
    if not any(item["status"] == "available" for item in prices.values()):
        missing.append("Valuation multiples require comparable fiscal-period closing prices and statement inputs.")
    for source, status in coverage.items():
        if status["status"] != "available":
            missing.append(f"{source.replace('_', ' ').capitalize()} coverage is {status['status']}.")
    if statements.get("validation", {}).get("status") not in (None, "validated"):
        missing.append(f"Statement validation reported {statements['validation']['status']}.")

    return {
        "schema_version": 1, "company": context, "coverage": coverage,
        "market": {
            "first_date": market.get("first_date"), "latest_date": market.get("latest_date"),
            "statistics": market.get("statistics", {}), "charts": market.get("charts", {}),
            "market_quote": market.get("market_quote", {}),
        },
        "fundamentals": fundamentals(statements),
        "financial_tables": build_financial_tables(statements, analysis),
        "financial_ratios": ratios,
        "financial_validation": {
            "statements": statements.get("validation", {}).get("status"),
            "statement_coverage": statements.get("statement_coverage"),
            "statement_issues": statements.get("statement_issues", []),
            **{name: analysis.get(key, {}).get("status") for name, key in (
                ("profitability", "validation"), ("liquidity", "liquidity_validation"),
                ("solvency", "solvency_validation"), ("valuation", "valuation_validation"),
            )},
        },
        "macro_briefing": macro,
        "competitor_briefing": competitors,
        "valuation_drivers": valuation_drivers(macro, competitors),
        "dcf": {"status": "awaiting_review", "scenarios": []},
        "limitations": missing,
    }
