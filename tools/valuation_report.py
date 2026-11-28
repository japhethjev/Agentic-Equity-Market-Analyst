"""Render a human-readable version of the structured company valuation."""

import re
from decimal import Decimal

from tools.financial_report_tables import forecast_tables
from tools.investment_narratives import investment_narratives
from tools.macro_sources import is_https_url
from tools.relative_valuation import GAP_LABELS, MULTIPLE_LABELS


def safe_text(value):
    text = " ".join(str(value).split())
    return re.sub(r"([\\`*_{}\[\]()<>#!|])", r"\\\1", text)


def render_report(report):
    company = report["company"]
    lines = [f"# {safe_text(company['company_name'])} ({safe_text(company['ticker'])}) valuation"]
    dcf = report["dcf"]
    lines += ["", "## Valuation conclusion", ""]
    narratives = investment_narratives(report)

    def commentary(section):
        for text in narratives.get(section, []):
            lines.extend((safe_text(text), ""))

    commentary("overview")
    target = report.get("price_target", {})
    if (value := target.get("target_usd")) is not None:
        status = "Provisional price target" if target["status"] == "provisional" else "Implied price target"
        lines.append(f"**{status} · ${Decimal(value):,.2f} per share**")
        methods = target["methods"]
        lines.append("Equal weight across DCF and relative valuation." if len(methods) > 1 else
                     f"Based on {'DCF' if 'dcf' in methods else 'relative valuation'}.")
    else:
        lines.append("A price target requires valid DCF assumptions or usable peer comparables.")
    if (reference := target.get("reference_price_usd")) is not None:
        source = safe_text(target.get("reference_source"))
        dated = f" on {safe_text(target['reference_date'])}" if target.get("reference_date") else ""
        change = target.get("upside_downside_pct")
        delta = f" · {Decimal(change):+.1f}% implied upside/downside" if change is not None else ""
        lines.append(f"Reference price ${Decimal(reference):,.2f}{dated} ({source}){delta}.")
    elif target:
        lines.append("A USD comparison price is needed to calculate upside or downside.")

    benchmarks = report["market"].get("industry_benchmarks", {})
    if benchmarks:
        lines += ["", "### Industry peer benchmarks", ""]
        if benchmarks.get("statistics"):
            commentary("peers")
            lines.append(f"{safe_text(benchmarks['industry'])} · Yahoo Finance sample observed {safe_text(benchmarks['as_of'])}.")
            lines += ["", "| Multiple | Median | Average | Peers |", "|---|---:|---:|---:|"]
            for metric, stats in benchmarks["statistics"].items():
                name = "PEG" if metric == "price_earnings_to_growth" else metric.replace("_", " ")
                lines.append(
                    f"| {safe_text(name)} | {Decimal(stats['median']):.2f}x | "
                    f"{Decimal(stats['mean']):.2f}x | {stats['peer_count']} |"
                )
        else:
            reason = benchmarks.get("error_kind") or benchmarks["status"]
            lines.append(f"Yahoo industry sample unavailable ({safe_text(reason)}).")
    relative = report.get("relative_valuation", {})
    if relative.get("methods"):
        lines += ["", "### Relative valuation", "",
                  "| Multiple | Peer median | Target metric | Target source | Value per share | Peers |",
                  "|---|---:|---|---|---:|---:|"]
        for item in relative["methods"]:
            source = item.get("target_source", {})
            source_text = safe_text(source.get("source") or "—")
            source_date = source.get("as_of") or source.get("period_end")
            if source_date:
                source_text += f" · {safe_text(source_date)}"
            if is_https_url(source.get("url")):
                source_text = f"[{source_text}](<{source['url']}>)"
            lines.append(
                f"| {MULTIPLE_LABELS[item['multiple']]} | {Decimal(item['peer_median']):.2f}x | "
                f"${Decimal(item['target_metric']):,.2f} {safe_text(item['target_metric_label'])} | "
                f"{source_text} | ${Decimal(item['target_value_usd']):,.2f} | {len(item['peers'])} |"
            )
    if relative.get("gaps"):
        lines += ["", "### Relative valuation gaps", "",
                  "| Method | Eligible peers | Reason |", "|---|---:|---|"]
        for gap in relative["gaps"]:
            count = gap["peer_count"] if gap["peer_count"] is not None else "—"
            lines.append(f"| {MULTIPLE_LABELS[gap['multiple']]} | {count} | {GAP_LABELS[gap['reason']]} |")
    lines += ["", "### Discounted cash flow", ""]
    commentary("dcf")
    if dcf["status"] == "provisional":
        lines.append("These DCF estimates use assumptions pending review.")
    if dcf.get("value_range_usd"):
        low, high = map(Decimal, dcf["value_range_usd"])
        lines.append(f"The modeled equity value is **${low:,.2f}–${high:,.2f} per share** across supplied scenarios.")
        lines.append("")
        lines.append(dcf["method"])
        lines += ["", "| Scenario | FCFF growth | WACC | Value per share | Terminal share of EV | Upside / downside |",
                  "|---|---:|---:|---:|---:|---:|"]
        for scenario in dcf["scenarios"]:
            upside = scenario["upside_vs_reference_pct"]
            comparison = f"{Decimal(upside):+.1f}%" if upside is not None else "—"
            lines.append(
                f"| {safe_text(scenario['name'])} | {Decimal(scenario['fcff_growth']):.1%} | "
                f"{Decimal(scenario['wacc']):.1%} | ${Decimal(scenario['value_per_share_usd']):,.2f} | "
                f"{Decimal(scenario['terminal_share_of_ev']):.1%} | {comparison} |"
            )
        lines += ["", f"Forecast period is {dcf['forecast_years']} years. "
                  f"Terminal growth is {Decimal(dcf['inputs']['terminal_growth']):.1%}."]
        lines.append(
            f"Starting annual FCFF is ${Decimal(dcf['inputs']['base_fcff']):,.0f}, net debt is "
            f"${Decimal(dcf['inputs']['net_debt']):,.0f}, and shares outstanding are "
            f"{Decimal(dcf['inputs']['shares_outstanding']):,.0f}."
        )
        if dcf["rejected_scenarios"]:
            rejected = ", ".join(safe_text(name) for name in dcf["rejected_scenarios"])
            lines.append(f"Rejected scenarios due to invalid assumptions: {rejected}.")
        for scenario in dcf["scenarios"]:
            if scenario["rationale"]:
                lines.append(f"- **{safe_text(scenario['name'])}** {safe_text(scenario['rationale'])}")
    else:
        review = report.get("dcf_review")
        if review:
            lines.append(safe_text(dcf.get("reason") or "DCF estimates require complete, valid assumptions."))
            assumptions = review["assumptions"]
            if review.get("validation_error"):
                lines.append(safe_text(review["validation_error"]))
            if review.get("rejected_scenarios"):
                lines.append("Review these scenarios: " + ", ".join(
                    safe_text(name) for name in review["rejected_scenarios"]
                ) + ".")
            for name, note in review["provenance"].items():
                if name != "scenarios":
                    value = assumptions.get(name)
                    display = safe_text(value) if value is not None else "Required"
                    period = note.get("period_end")
                    dated = f" (period ended {safe_text(period)})" if period else ""
                    lines.append(
                        f"- **{safe_text(name.replace('_', ' '))}** {display}{dated}. "
                        f"{safe_text(note['explanation'])}"
                    )
            scenario_note = review["provenance"]["scenarios"]["explanation"]
            lines += ["", safe_text(scenario_note), ""]
            scenarios = assumptions.get("scenarios")
            for name, scenario in (scenarios.items() if isinstance(scenarios, dict) else ()):
                if isinstance(scenario, dict):
                    lines.append(
                        f"- **{safe_text(name)}** FCFF growth {safe_text(scenario.get('fcff_growth'))}, "
                        f"WACC {safe_text(scenario.get('wacc'))} (decimal rates)."
                    )
        else:
            lines.append("No DCF price target is available. Supply normalized FCFF and scenario assumptions to calculate one.")

    lines += ["", "## Market performance", ""]
    commentary("market")
    market = report["market"]
    stats = market["statistics"]
    if stats.get("cumulative_return") is not None and stats.get("annualised_volatility") is not None:
        lines.append(
            f"From {safe_text(market['first_date'])} to {safe_text(market['latest_date'])}, cumulative return "
            f"was {stats['cumulative_return']:.1%} and annualized volatility was {stats['annualised_volatility']:.1%}."
        )
    else:
        lines.append("Market performance data is unavailable.")

    lines += ["", "## Financial position and valuation multiples", ""]
    commentary("financials")
    def append_table(item):
        headers = item["headers"]
        lines.extend((
            "", f"### {safe_text(item['title'])}", "",
            "| " + " | ".join(map(safe_text, headers)) + " |",
            "| --- " + " | ---: " * (len(headers) - 1) + "|",
        ))
        lines.extend("| " + " | ".join(map(safe_text, row)) + " |" for row in item["rows"])

    if historical_tables := report.get("financial_tables"):
        for item in historical_tables:
            append_table(item)
        lines.extend(["", "FY columns use the fiscal period-end year. TTM means trailing 12 months."])
    else:
        for name, snapshot in report["fundamentals"].items():
            values = ", ".join(
                f"{safe_text(metric.replace('_', ' '))} {Decimal(value):,.2f}"
                for metric, value in snapshot["metrics"].items()
            )
            if values:
                lines.append(f"- **{safe_text(name.replace('_', ' ').upper())}**, {safe_text(snapshot['period_end'])}. {values}.")
        for name, snapshot in report["financial_ratios"].items():
            metrics = [
                f"{safe_text(metric.replace('_', ' '))} {Decimal(record['value']):,.2f}"
                f"{'%' if record['unit'] == 'percent' else 'x' if record['unit'] == 'times' else ''}"
                for metric, record in snapshot["metrics"].items()
                if record["status"] == "available" and record["value"] is not None
            ]
            if metrics:
                lines.append(f"- **{name.capitalize()}**, {safe_text(snapshot['period_end'])}. {', '.join(metrics)}.")

    if projections := forecast_tables(dcf):
        lines.extend(["", "## Cash-flow projections", ""])
        commentary("forecast")
        for item in projections:
            append_table(item)

    lines += ["", "## Macro environment catalysts", ""]
    commentary("macro")
    sources = {}
    for source, briefing_key in (("macro", "macro_briefing"), ("competitor", "competitor_briefing")):
        for item in report[briefing_key].get("evidence", []):
            sources[(source, item["id"])] = item
    def append_impacts(source):
        drivers = [driver for driver in report["valuation_drivers"] if driver["source"] == source]
        if not drivers:
            lines.append("No impacts were verified for this section.")
        for driver in drivers:
            references = []
            for identifier in driver["evidence_ids"][:3]:
                item = sources.get((driver["source"], identifier), {})
                url = item.get("url")
                if is_https_url(url) and not any(char in url for char in "<>\r\n "):
                    references.append(f"[{safe_text(item['source'])} · {safe_text(item['published_on'])}](<{url}>)")
            lines.append(
                f"- **{safe_text(driver['topic'].replace('_', ' '))}** {safe_text(driver['impact'])}"
                + f" **Model sensitivity** {safe_text(driver['model_lever'])}."
                + (f" {' · '.join(references)}" if references else "")
            )
    for section, detail in report["macro_briefing"].get("sections", {}).items():
        for development in detail.get("key_developments", []):
            lines.append(f"- **{safe_text(section.replace('_', ' '))}** {safe_text(development['headline'])}")
    append_impacts("macro")
    lines += ["", "## Competition and industry positioning", ""]
    commentary("competition")
    append_impacts("competitor")
    for rival in report["competitor_briefing"].get("competitors", []):
        products = ", ".join(safe_text(item["competitor_product"]) for item in rival.get("competing_products", []))
        lines.append(f"- **Rival** {safe_text(rival['company'])}" + (f" · {products}" if products else ""))
    for comparison in report["competitor_briefing"].get("market_share_comparisons", []):
        if comparison["status"] == "comparable":
            rows = ", ".join(f"{safe_text(row['company'])} {row['share_pct']:.1f}%" for row in comparison["rows"])
            lines.append(
                f"- **{safe_text(comparison['market'])} share** · {safe_text(comparison['geography'])}, "
                f"{safe_text(comparison['period_end'])}, by {safe_text(comparison['basis'])}. {rows}."
            )

    lines += ["", "## Evidence coverage", ""]
    commentary("coverage")
    for name, coverage in report["coverage"].items():
        lines.append(
            f"- **{name.replace('_', ' ').capitalize()}** · {coverage['status']} ({coverage['mode']})"
            + (f" · {safe_text(coverage['error_kind'])}" if coverage.get("error_kind") else "")
        )
    lines.extend(f"- {safe_text(gap)}" for gap in report["limitations"])
    if evidence := report.get("evidence_check"):
        lines += ["", "### Evidence reconciliation", ""]
        if not evidence["issues"]:
            lines.append("The available evidence passed reconciliation.")
        for issue in evidence["issues"]:
            detail = safe_text(issue["detail"])
            blocked = ", ".join(issue["applies_to"])
            lines.append(f"- {detail}" + (f" Blocked: {blocked}." if blocked else ""))
    return "\n".join(lines) + "\n"
