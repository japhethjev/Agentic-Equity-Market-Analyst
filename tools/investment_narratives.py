"""Generate short, traceable investment commentary from a valuation snapshot."""

from tools.financial_analysis.statement_ratios import finite_decimal


def quote_money(value):
    return f"${value:,.2f}"


def investment_narratives(report):
    """Return at most two plain-text paragraphs per analytical section."""
    result = {}
    target = report.get("price_target", {})
    price = finite_decimal(target.get("target_usd"))
    movement = finite_decimal(target.get("upside_downside_pct"))
    methods = target.get("methods", {})
    if price is None:
        result["overview"] = [
            "The available evidence does not support a price target. The report shows the affected "
            "inputs below so the valuation can be revisited when coverage improves."
        ]
    elif movement is None:
        result["overview"] = [
            f"The model indicates {quote_money(price)} per share. A compatible market reference "
            "price is needed to quantify the difference from the traded price."
        ]
    else:
        direction = "upside" if movement > 0 else "downside" if movement < 0 else "difference"
        result["overview"] = [
            f"The models imply {abs(movement):.1f}% {direction} versus the dated reference close. "
            "This is a valuation gap. Whether it closes depends on realized cash flows and the multiple investors pay."
        ]
    if len(methods) == 2:
        dcf_value = finite_decimal(methods.get("dcf"))
        relative = finite_decimal(methods.get("relative"))
        if dcf_value is not None and relative is not None:
            gap = abs(dcf_value - relative)
            result["overview"].append(
                f"The DCF and peer estimates differ by {quote_money(gap)} per share. "
                "The equal-weight target brings together a cash-flow view and the market’s pricing of peers."
            )

    market = report.get("market", {})
    stats = market.get("statistics", {})
    change = finite_decimal(stats.get("cumulative_return"))
    vol = finite_decimal(stats.get("annualised_volatility"))
    if change is not None and vol is not None:
        trend = "gained" if change >= 0 else "lost"
        result["market"] = [
            f"The stock {trend} {abs(change):.1%} over the market-data window, with "
            f"{vol:.1%} annualized volatility. The plotted adjusted closes show the recent path; "
            "use the dated unadjusted close to compare with the valuation."
        ]
    else:
        result["market"] = ["The price or return series is incomplete. Market performance should be read against the available trading dates."]

    fundamentals = report.get("fundamentals", {})
    income = fundamentals.get("ttm_income") or fundamentals.get("annual_income") or {}
    metrics = income.get("metrics", {})
    revenue = finite_decimal(metrics.get("revenue"))
    earnings = finite_decimal(metrics.get("operating_income"))
    if revenue is not None and revenue > 0 and earnings is not None:
        result["financials"] = [
            f"Operating income was {earnings / revenue:.1%} of revenue for the period ending "
            f"{income['period_end']}. Compare margins and cash conversion across the reported years "
            "to assess whether the starting cash flow can support the forecast."
        ]
    else:
        result["financials"] = [
            "Read the financial trends across like-for-like periods. Annual and trailing periods "
            "are labeled separately, and missing filings or metrics limit the comparisons."
        ]

    benchmark = market.get("industry_benchmarks", {})
    peg = benchmark.get("statistics", {}).get("price_earnings_to_growth", {})
    peg_median = finite_decimal(peg.get("median"))
    target_peg = finite_decimal(benchmark.get("target_peg"))
    relative_text = [
        "The peer median reduces the influence of unusually high or low multiples. Compare it "
        "with the average and sample count to judge how representative each benchmark is."
    ]
    if peg_median is not None and target_peg is not None:
        comparison = "above" if target_peg > peg_median else "below" if target_peg < peg_median else "equal to"
        relative_text.append(
            f"The stock's Yahoo Finance PEG of {target_peg:.2f}x is {comparison} the sample median "
            f"of {peg_median:.2f}x. Use that comparison to challenge the earnings multiple against "
            "embedded growth expectations. PEG is a cross-check in the relative model."
        )
    elif peg_median is not None:
        relative_text.append("Peer PEG gives context for growth-adjusted pricing. A comparable target PEG was unavailable.")
    result["peers"] = relative_text

    for source, section, empty in (
        ("macro", "macro", "No evidenced macro catalyst was identified for the current scan."),
        ("competitor", "competition", "No evidenced competitor threat was identified in the available sources."),
    ):
        drivers = [driver for driver in report.get("valuation_drivers", []) if driver["source"] == source]
        result[section] = [
            f"{driver['topic'].replace('_', ' ').capitalize()}. {driver['impact']} "
            f"The main valuation sensitivity is {driver['model_lever'].lower()}."
            for driver in drivers[:2]
        ] or [empty]

    dcf = report.get("dcf", {})
    scenarios = dcf.get("scenarios", [])
    if scenarios:
        base = next((item for item in scenarios if item["name"].casefold() == "base"), scenarios[0])
        growth = finite_decimal(base.get("fcff_growth"))
        terminal = finite_decimal(base.get("terminal_share_of_ev"))
        if growth is not None and terminal is not None:
            result["dcf"] = [
                f"The {base['name']} scenario projects {growth:.1%} annual cash-flow growth. "
                f"Terminal value contributes {terminal:.1%} of modeled enterprise value, "
                "so the discount rate and perpetual growth assumptions can materially shift the target."
            ]
        result["forecast"] = [
            "The forecast turns the starting cash flow and each scenario’s growth assumption into annual "
            "cash flows. The discount factors and present values show how those flows feed the valuation."
        ]
        result["audit"] = [
            "The equity bridge subtracts net debt from enterprise value before dividing by shares. "
            "The sensitivity table isolates how much the value moves when WACC or terminal growth changes."
        ]
    result["assumptions"] = [
        "Reported figures and review assumptions are identified below. The result depends on the treatment "
        "of financing costs, the share count basis, and how representative historical cash flow is."
    ]

    affected = [key.replace("_", " ") for key, item in report.get("coverage", {}).items()
                if item["status"] != "available"]
    result["coverage"] = [
        "Coverage gaps affect " + ", ".join(affected) + ". Use the source and reconciliation details to identify what can be verified."
        if affected else "The coverage table identifies the research branches used in the valuation and the sources behind the evidence."
    ]
    return result
