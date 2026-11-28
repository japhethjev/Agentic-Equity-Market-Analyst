"""Render a themed, paginated valuation PDF with vector charts."""

from datetime import date
from pathlib import Path as FilePath
from xml.sax.saxutils import escape, quoteattr

import reportlab
from reportlab.graphics.shapes import Circle, Drawing, Line, Path, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    KeepTogether, LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

from tools.company_valuation import dcf_sensitivity
from tools.financial_analysis.statement_ratios import finite_decimal
from tools.financial_report_tables import forecast_tables
from tools.investment_narratives import investment_narratives
from tools.macro_sources import is_https_url
from tools.relative_valuation import GAP_LABELS, MULTIPLE_LABELS


THEMES = {
    "ocean": ("#101F3D", "#007E91", "#6553D6", "#EDB84B"),
    "orchid": ("#251842", "#8439A8", "#405EB8", "#F08B70"),
    "emerald": ("#102E2A", "#087F64", "#2D51AD", "#EEB756"),
}
FONT = "ValuationSans"
BOLD = "ValuationSansBold"
font_directory = FilePath(reportlab.__file__).resolve().parent / "fonts"
pdfmetrics.registerFont(TTFont(FONT, str(font_directory / "Vera.ttf")))
pdfmetrics.registerFont(TTFont(BOLD, str(font_directory / "VeraBd.ttf")))

MUTED = colors.HexColor("#445475")
PALE = colors.HexColor("#EEF3F8")
GRID = colors.HexColor("#D6DFEA")


def label(key):
    return str(key).replace("_", " ").capitalize()


def number(value, suffix="", prefix=""):
    value = finite_decimal(value)
    return "—" if value is None else f"{prefix}{value:,.2f}{suffix}"


def plot_price(series, width, accent, scenarios=()):
    """Plot observed trading dates and an undated extension for scenario values."""
    height = 188
    chart = Drawing(width, height)
    left, right = 52, width - (96 if scenarios else 13)
    last_x = left + (right - left) * .72 if scenarios else right
    bottom, top = 29, height - 16
    values = [price for _, price in series] + [price for _, price, _ in scenarios]
    low, high = min(values), max(values)
    padding = (high - low) * .1 or max(abs(high) * .05, .01)
    low, high = max(0, low - padding), high + padding

    def ordinate(price):
        return bottom + (top - bottom) * (price - low) / (high - low)

    if scenarios:
        chart.add(Rect(last_x, bottom, right - last_x, top - bottom, fillColor=PALE, strokeColor=None))
    for tick in range(5):
        y = bottom + (top - bottom) * tick / 4
        level = low + (high - low) * tick / 4
        chart.add(Line(left, y, right, y, strokeColor=GRID, strokeWidth=.5))
        chart.add(String(left - 7, y - 3, f"{level:,.2f}", textAnchor="end", fontName=FONT, fontSize=8, fillColor=MUTED))

    first = date.fromisoformat(series[0][0])
    duration = (date.fromisoformat(series[-1][0]) - first).days
    points = [
        (left + (last_x - left) * (date.fromisoformat(day) - first).days / duration, ordinate(price))
        for day, price in series
    ]
    area = Path(strokeColor=None, fillColor=colors.linearlyInterpolatedColor(colors.white, accent, 0, 1, .1))
    area.moveTo(left, bottom)
    curve = Path(strokeColor=accent, strokeWidth=2, fillColor=None)
    curve.moveTo(*points[0])
    for point in points:
        area.lineTo(*point)
        curve.lineTo(*point)
    area.lineTo(last_x, bottom)
    area.closePath()
    chart.add(area)
    chart.add(curve)

    if scenarios:
        chart.add(Line(last_x, bottom, last_x, top, strokeColor=MUTED, strokeWidth=.5))
        ordered = sorted(scenarios, key=lambda item: item[1])
        label_positions = []
        for _, value, _ in ordered:
            previous = label_positions[-1] if label_positions else bottom - 14
            label_positions.append(max(ordinate(value), previous + 14))
        shift = max(0, label_positions[-1] - top)
        for (name, value, color), label_y in zip(ordered, label_positions):
            y = ordinate(value)
            label_y -= shift
            chart.add(Line(last_x, points[-1][1], right, y, strokeColor=color,
                           strokeWidth=1.9, strokeDashArray=[1.4, 3]))
            chart.add(Circle(right, y, 2.3, fillColor=color, strokeColor=None))
            if abs(label_y - y) > 3:
                chart.add(Line(right + 2, y, right + 6, label_y, strokeColor=color, strokeWidth=.6))
            chart.add(String(right + 8, label_y - 3, f"{name}  ${value:,.2f}",
                             fontName=BOLD, fontSize=8, fillColor=MUTED))
        chart.add(String((last_x + right) / 2, 11, "Scenario targets", textAnchor="middle",
                         fontName=BOLD, fontSize=8, fillColor=MUTED))
    chart.add(Circle(*points[-1], 3, fillColor=accent, strokeColor=None))
    for index, align in ((0, "start"), (len(series) - 1, "end")):
        chart.add(String(points[index][0], 11, series[index][0], textAnchor=align,
                         fontName=FONT, fontSize=8, fillColor=MUTED))
    return chart


def chart_scenarios(report, palette):
    """Select named DCF scenarios when the quote and modeled values share a currency."""
    if "upside" in report.get("evidence_check", {}).get("blocked_methods", []):
        return []
    if (report["market"].get("market_quote") or {}).get("currency") != "USD":
        return []
    if report["dcf"].get("status") not in {"available", "provisional"}:
        return []
    values = {str(item["name"]).casefold(): finite_decimal(item.get("value_per_share_usd"))
              for item in report["dcf"].get("scenarios", [])}
    return [
        (name.capitalize(), float(values[name]), color)
        for name, color in zip(("bear", "base", "bull"), (palette[2], palette[0], palette[1]))
        if values.get(name) is not None and 0 <= values[name] <= 1e12
    ]


def plot_bars(rows, width, palette, prefix="", suffix="", reference=None):
    """Draw labelled horizontal bars for non-negative values."""
    chart = Drawing(width, (30 if reference is not None else 20) + 22 * len(rows))
    start = width * .30
    span = width - start - 80
    maximum = max([reference or 0, *(value for _, value in rows)]) or 1
    for index, (name, value) in enumerate(rows):
        y = chart.height - 24 - index * 22
        chart.add(String(start - 8, y + 4, name[:22], textAnchor="end", fontName=FONT, fontSize=8.5, fillColor=MUTED))
        chart.add(Rect(start, y, span, 12, fillColor=PALE, strokeColor=None, rx=3, ry=3))
        if value > 0:
            chart.add(Rect(start, y, span * value / maximum, 12, fillColor=palette[index % len(palette)],
                           strokeColor=None, rx=3, ry=3))
        chart.add(String(start + span + 7, y + 3, f"{prefix}{value:,.2f}{suffix}",
                         fontName=FONT, fontSize=8.5, fillColor=MUTED))
    if reference is not None:
        x = start + span * reference / maximum
        chart.add(Line(x, 8, x, chart.height - 5, strokeColor=MUTED, strokeDashArray=[3, 2]))
    return chart


def render_pdf(draft, destination):
    cover, report = draft["cover"], draft["valuation_report"]
    dark, accent, secondary, highlight = map(colors.HexColor, THEMES[cover["theme"]])
    palette = (accent, secondary, highlight)
    company = report["company"]
    narratives = investment_narratives(report)
    document = SimpleDocTemplate(
        str(destination), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
        topMargin=24 * mm, bottomMargin=20 * mm, title=cover["title"], author=cover["author"],
        subject="Company valuation and equity research",
    )
    width = document.width - 12
    styles = {
        "body": ParagraphStyle("body", fontName=FONT, fontSize=9.5, leading=14, textColor=dark,
                               spaceAfter=7, splitLongWords=True),
        "small": ParagraphStyle("small", fontName=FONT, fontSize=8, leading=11, textColor=MUTED,
                                spaceAfter=7, splitLongWords=True),
        "heading": ParagraphStyle("heading", fontName=BOLD, fontSize=18, leading=22,
                                  textColor=dark, spaceBefore=15, spaceAfter=8, keepWithNext=True),
        "subheading": ParagraphStyle("subheading", fontName=BOLD, fontSize=10.5, leading=14,
                                     textColor=accent, spaceBefore=7, spaceAfter=5, keepWithNext=True),
        "cell": ParagraphStyle("cell", fontName=FONT, fontSize=8, leading=11, textColor=dark,
                               splitLongWords=True),
        "header": ParagraphStyle("header", fontName=BOLD, fontSize=8, leading=11,
                                 textColor=colors.white, splitLongWords=True),
        "numeric": ParagraphStyle("numeric", fontName=FONT, fontSize=8, leading=11,
                                  textColor=dark, alignment=TA_RIGHT),
    }
    story = [Spacer(1, 1), PageBreak()]

    def paragraph(text, style="body"):
        story.append(Paragraph(escape(str(text)), styles[style]))

    def commentary(section):
        for text in narratives.get(section, []):
            paragraph(text)

    def heading(text):
        paragraph(text, "heading")

    def table(headers, rows, weights, numeric=(), heatmap=False):
        if not rows:
            return
        data = [[Paragraph(escape(str(value)).replace("\n", "<br/>"), styles["header"]) for value in headers]]
        for row in rows:
            data.append([
                Paragraph(escape(str(value)), styles["numeric" if index in numeric else "cell"])
                for index, value in enumerate(row)
            ])
        grid = LongTable(
            data, colWidths=[width * weight / sum(weights) for weight in weights],
            repeatRows=1, splitInRow=1, hAlign="LEFT",
        )
        grid.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), dark),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, PALE]),
            ("LINEBELOW", (0, 0), (-1, 0), 1.3, accent),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        if heatmap:
            observations = [[finite_decimal(value) for value in row] for row in heatmap]
            numeric_values = [value for row in observations for value in row if value is not None]
            if numeric_values:
                low, high = min(numeric_values), max(numeric_values)
                warm, cool = colors.HexColor("#FCE7E1"), colors.HexColor("#CBECE2")
                grid.setStyle(TableStyle([
                    ("BACKGROUND", (column, row), (column, row), colors.linearlyInterpolatedColor(
                        warm, cool, 0, 1, float((value - low) / (high - low)) if high > low else .5,
                    ))
                    for row, entries in enumerate(observations, 1)
                    for column, value in enumerate(entries, 1)
                    if value is not None
                ]))
        story.extend((grid, Spacer(1, 9)))

    def valuation_cards(target):
        estimates = (
            ("PROVISIONAL TARGET" if target.get("status") == "provisional" else "IMPLIED TARGET",
             number(target.get("target_usd"), prefix="$")),
            ("REFERENCE PRICE", number(target.get("reference_price_usd"), prefix="$")),
            ("IMPLIED UPSIDE / DOWNSIDE", number(target.get("upside_downside_pct"), "%")),
        )
        small = ParagraphStyle("card_label", parent=styles["small"], fontName=BOLD, fontSize=7,
                               textColor=accent, spaceAfter=0)
        large = ParagraphStyle("card_value", parent=styles["body"], fontName=BOLD, fontSize=21,
                               leading=26, spaceAfter=0)
        cells = [[Paragraph(escape(title), small), Paragraph(escape(value), large)]
                 for title, value in estimates]
        cards = Table([cells], colWidths=[width / 3] * 3, hAlign="LEFT")
        cards.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), PALE),
            ("LINEABOVE", (0, 0), (-1, 0), 2, accent),
            ("LINEAFTER", (0, 0), (1, 0), 3, colors.white),
            ("LEFTPADDING", (0, 0), (-1, 0), 11),
            ("TOPPADDING", (0, 0), (-1, 0), 9),
            ("BOTTOMPADDING", (0, 0), (-1, 0), 9),
        ]))
        story.extend((cards, Spacer(1, 10)))

    dcf = report["dcf"]
    review = report.get("dcf_review", {})
    heading("Valuation overview")
    paragraph(f"{company['ticker']}  |  {company['industry']}  |  {', '.join(company['markets'])}", "small")
    target = report.get("price_target", {})
    valuation_cards(target)
    commentary("overview")
    if target.get("target_usd") is not None:
        methods = target["methods"]
        breakdown = " · ".join(
            f"{'DCF' if name == 'dcf' else 'Relative valuation'} {number(value, prefix='$')}"
            for name, value in methods.items()
        )
        paragraph(breakdown + (" · Equal method weights" if len(methods) > 1 else ""), "small")
    elif target:
        paragraph("A price target requires valid DCF assumptions or usable peer comparables.")
    if target.get("reference_price_usd") is not None:
        date_text = f" · {target['reference_date']}" if target.get("reference_date") else ""
        move = target.get("upside_downside_pct")
        impact = f" · {number(move, '%')} implied upside / downside" if move is not None else ""
        paragraph(
            f"Reference price {number(target['reference_price_usd'], prefix='$')} · "
            f"{target['reference_source']}{date_text}{impact}"
        )
    elif target:
        paragraph("A USD comparison price is needed to calculate upside or downside.", "small")

    benchmarks = report["market"].get("industry_benchmarks", {})
    if benchmarks:
        paragraph("Industry peer benchmarks", "subheading")
        if benchmarks.get("statistics"):
            commentary("peers")
            paragraph(
                f"{benchmarks['industry']} · {benchmarks['source']} · observed {benchmarks['as_of']}. "
                f"Up to {benchmarks['sample_limit']} of the largest U.S. peers. "
                "The table uses the positive multiples available for each ratio.", "small",
            )
            table(("Market multiple", "Median", "Average", "Peers"), [
                ("PEG" if metric == "price_earnings_to_growth" else label(metric), number(item["median"], "x"), number(item["mean"], "x"), item["peer_count"])
                for metric, item in benchmarks["statistics"].items()
            ], (2, 1, 1, .6), numeric=(1, 2, 3))
        else:
            paragraph(
                f"Yahoo industry sample unavailable: {label(benchmarks.get('error_kind') or benchmarks['status'])}.",
                "small",
            )

    relative = report.get("relative_valuation", {})
    if relative.get("methods"):
        paragraph("Relative valuation · comparable companies", "subheading")
        if not benchmarks.get("statistics"):
            commentary("peers")
        if relative.get("peer_source"):
            paragraph(relative["peer_source"] + ". The valuation uses peer medians.", "small")
        table(("Multiple", "Peer median", "Target metric", "USD per share", "Peers"), [
            (MULTIPLE_LABELS[item["multiple"]], number(item["peer_median"], "x"),
             f"{number(item['target_metric'], prefix='$')} · {item['target_metric_label']}",
             number(item["target_value_usd"], prefix="$"), len(item["peers"]))
            for item in relative["methods"]
        ], (1.2, .85, 1.65, 1, .55), numeric=(1, 3, 4))
        for item in relative["methods"]:
            target_source = item.get("target_source", {})
            target_url = target_source.get("url")
            if is_https_url(target_url):
                target_label = escape(f"{MULTIPLE_LABELS[item['multiple']]} target metric · {target_source['source']} · observed {target_source['as_of']}")
                story.append(Paragraph(
                    f'<link href={quoteattr(target_url)} color="{accent.hexval()}">{target_label}</link>',
                    styles["small"],
                ))
            elif target_source.get("period_end"):
                paragraph(
                    f"{MULTIPLE_LABELS[item['multiple']]} target metric · SEC financial statements · {target_source['period_end']}",
                    "small",
                )
            links = []
            for peer in item["peers"]:
                if is_https_url(peer["url"]):
                    links.append(
                        f'<link href={quoteattr(peer["url"])} color="{accent.hexval()}">'
                        f'{escape(peer["company"])} · {escape(peer["as_of"])}</link>'
                    )
            if links:
                story.append(Paragraph("  |  ".join(links), styles["small"]))
    if relative.get("gaps"):
        paragraph("Relative valuation gaps", "subheading")
        table(("Method", "Eligible peers", "Reason"), [
            (MULTIPLE_LABELS[gap["multiple"]], gap["peer_count"] if gap["peer_count"] is not None else "—",
             GAP_LABELS[gap["reason"]]) for gap in relative["gaps"]
        ], (.65, .9, 3), numeric=(1,))

    paragraph("Discounted cash flow", "subheading")
    commentary("dcf")
    if dcf.get("status") == "provisional":
        paragraph("Provisional DCF estimates use assumptions pending review.", "small")
    if dcf.get("status") in {"available", "provisional"} and dcf.get("value_range_usd"):
        bounds = dcf["value_range_usd"]
        paragraph(f"Modeled value per share  {number(bounds[0], prefix='$')} – {number(bounds[1], prefix='$')}", "subheading")
        paragraph(dcf["method"])
        scenarios = dcf["scenarios"]
        table(
            ("Scenario", "FCFF growth", "WACC", "USD per share", "Terminal value / EV", "Upside / downside"),
            [(
                item["name"], number(finite_decimal(item["fcff_growth"]) * 100, "%"),
                number(finite_decimal(item["wacc"]) * 100, "%"), number(item["value_per_share_usd"], prefix="$"),
                number(finite_decimal(item["terminal_share_of_ev"]) * 100, "%"),
                number(item.get("upside_vs_reference_pct"), "%"),
            ) for item in scenarios], (1.2, 1, .8, 1, 1.1, 1.2), numeric=(1, 2, 3, 4, 5),
        )
        values = [(str(item["name"]), float(item["value_per_share_usd"])) for item in scenarios[:8]]
        if values and all(0 <= value <= 1e15 for _, value in values):
            reference = finite_decimal(target.get("reference_price_usd"))
            reference = float(reference) if reference is not None and 0 < reference <= 1e15 else None
            chart_items = [
                Paragraph("Modeled value by scenario · USD per share", styles["subheading"]),
                plot_bars(values, width, palette, prefix="$", reference=reference),
            ]
            if reference is not None:
                chart_items.append(Paragraph(f"Dashed line indicates the reference price of ${reference:,.2f}.", styles["small"]))
            story.append(KeepTogether(chart_items))
        inputs = dcf["inputs"]
        paragraph(
            f"{dcf['forecast_years']}-year forecast. Starting FCFF {number(inputs['base_fcff'], prefix='$')}, "
            f"net debt {number(inputs['net_debt'], prefix='$')}, "
            f"shares outstanding {number(inputs['shares_outstanding'])}, "
            f"terminal growth {number(finite_decimal(inputs['terminal_growth']) * 100, '%')}.",
            "small",
        )
    else:
        paragraph(dcf.get("reason") or "DCF estimates require complete, valid assumptions.")
        if review.get("validation_error"):
            paragraph(review["validation_error"], "small")

    heading("Market performance")
    commentary("market")
    market = report["market"]
    stats = market.get("statistics", {})
    if market.get("first_date") and market.get("latest_date"):
        paragraph(f"Trading window  {market['first_date']} to {market['latest_date']}", "small")
    market_rows = []
    for key, name in (("cumulative_return", "Cumulative return"), ("annualised_volatility", "Annualized volatility")):
        if (value := finite_decimal(stats.get(key))) is not None:
            market_rows.append((name, number(value * 100, "%")))
    table(("Indicator", "Value"), market_rows, (3, 1), numeric=(1,))
    if len(draft["price_series"]) >= 2:
        series = draft["price_series"]
        paths = chart_scenarios(report, palette)
        conclusion = (
            "Dotted paths connect the last observed price to the DCF targets. "
            "Horizontal spacing is illustrative and has no forecast date."
        )
        if paths and dcf.get("status") == "provisional":
            conclusion += " DCF assumptions are pending review."
        chart = [
            Paragraph("Six-month price history" + (" and DCF scenarios" if paths else ""), styles["subheading"]),
            plot_price(series, width, accent, paths),
        ]
        if paths:
            chart.append(Paragraph("Historical prices are adjusted closes in USD. " + conclusion, styles["small"]))
        else:
            chart.append(Paragraph("Adjusted closes in listing currency. Chart shows available observations.", styles["small"]))
        story.append(KeepTogether(chart))
    elif not market_rows:
        paragraph("Market performance data was unavailable.")
    else:
        paragraph("The supplied snapshot contains summary statistics.", "small")

    heading("Financial fundamentals and ratios")
    commentary("financials")
    historical_tables = report.get("financial_tables")
    if historical_tables:
        for item in historical_tables:
            paragraph(item["title"], "subheading")
            headers = [
                header.replace(" ", "\n", 1) if header.startswith(("TTM ", "Latest ")) else header
                for header in item["headers"]
            ]
            table(headers, item["rows"], (2.2, *(1.15 for _ in headers[1:])),
                  numeric=tuple(range(1, len(headers))))
        paragraph("FY columns use the year in which the fiscal period ended. TTM denotes the trailing 12 months.", "small")
    else:
        fundamental_rows = [
            (label(group), entry["period_end"], label(metric), number(value))
            for group, entry in report["fundamentals"].items() for metric, value in entry["metrics"].items()
        ]
        table(("Statement", "Period end", "Metric · USD unless per share or shares", "Value"),
              fundamental_rows, (1.15, .85, 2.4, 1.25), numeric=(3,))
        ratios = [
            (label(group), entry["period_end"], label(metric),
             number(record["value"], "%" if record["unit"] == "percent" else "x" if record["unit"] == "times" else ""),
             label(record.get("status") or "unavailable"))
            for group, entry in report["financial_ratios"].items()
            for metric, record in entry["metrics"].items()
        ]
        table(("Analysis", "Period end", "Ratio", "Value", "Status"), ratios, (1.1, .95, 1.9, .75, 1.15), numeric=(3,))
        if not fundamental_rows and not ratios:
            paragraph("Financial fundamentals and ratios were unavailable.")

    references = {}
    evidence = {}
    for name, key in (("macro", "macro_briefing"), ("competitor", "competitor_briefing")):
        for item in report[key].get("evidence", []):
            evidence[(name, item["id"])] = item
    def reference_numbers(source, identifiers):
        return [
            str(references.setdefault((source, identifier), len(references) + 1))
            for identifier in identifiers if (source, identifier) in evidence
        ]

    def impact_rows(source):
        return [
            (label(driver["topic"]), driver["model_lever"],
             ", ".join(reference_numbers(source, driver["evidence_ids"])) or "—")
            for driver in report["valuation_drivers"] if driver["source"] == source
        ]

    heading("Macro environment catalysts")
    commentary("macro")
    macro = report["macro_briefing"]
    if macro.get("summary"):
        paragraph(macro["summary"], "small")
    developments = []
    for section, detail in macro.get("sections", {}).items():
        for item in detail.get("key_developments", []):
            citations = reference_numbers("macro", [item["evidence_id"]])
            source = evidence.get(("macro", item["evidence_id"]), {})
            headline = item["headline"] + (f" [{citations[0]}]" if citations else "")
            excerpt = source.get("summary") or ""
            if excerpt and excerpt.casefold() != item["headline"].casefold():
                headline += " — " + (excerpt[:300].rsplit(" ", 1)[0] + "…" if len(excerpt) > 300 else excerpt)
            developments.append((label(section), source.get("published_on", "—"), headline))
    table(("Policy area", "Published", "Key development"), developments, (1.1, .8, 3.1))
    if not developments and not any(item["source"] == "macro" for item in report["valuation_drivers"]):
        paragraph("No relevant macro catalysts were verified.")
    table(("Macro driver", "Valuation sensitivity", "Sources"), impact_rows("macro"), (1.2, 2.2, 1))

    heading("Competition and industry positioning")
    commentary("competition")
    competitor = report["competitor_briefing"]
    table(("Competitor", "Competing products"), [
        (item["company"], ", ".join(product["competitor_product"] for product in item.get("competing_products", [])) or "—")
        for item in competitor.get("competitors", [])
    ], (1, 2))
    comparisons = [item for item in competitor.get("market_share_comparisons", []) if item["status"] == "comparable"]
    for index, comparison in enumerate(comparisons):
        name = f"{comparison['market']} · {comparison['geography']} · {comparison['period_end']} · {comparison['basis']}"
        paragraph(name, "subheading")
        table(("Company", "Market share", "Gap vs. company (pp)"), [
            (row["company"], number(row["share_pct"], "%"), number(row["gap_vs_company_pp"]))
            for row in comparison["rows"]
        ], (2, 1, 1.3), numeric=(1, 2))
        if index == 0:
            rows = [(row["company"], row["share_pct"]) for row in comparison["rows"]
                    if row["share_pct"] is not None and not row.get("is_aggregate")]
            if rows:
                story.append(plot_bars(rows[:8], width, palette, suffix="%"))
    if not comparisons:
        paragraph("No comparable market-share figures were available.", "small")

    table(("Competitor", "Valuation sensitivity", "Sources"), impact_rows("competitor"), (1.2, 2.2, 1))

    if dcf.get("scenarios") and dcf.get("inputs"):
        for index, item in enumerate(forecast_tables(dcf)):
            heading(item["title"])
            if index == 0:
                commentary("forecast")
            headers = item["headers"]
            table(headers, item["rows"], (2.2, *(1.15 for _ in headers[1:])),
                  numeric=tuple(range(1, len(headers))))
        heading("DCF calculation audit")
        commentary("audit")
        scenario = next(
            (item for item in dcf["scenarios"] if str(item["name"]).casefold() == "base"),
            dcf["scenarios"][0],
        )
        paragraph(f"{scenario['name']} scenario. Cash flow is discounted at each year end.")
        if scenario.get("forecast"):
            paragraph("Enterprise to equity bridge", "subheading")
            table(("Component", "Value"), [
                ("Present value of forecast FCFF", number(scenario["explicit_pv_usd"], prefix="$")),
                ("Present value of terminal cash flow", number(scenario["terminal_pv_usd"], prefix="$")),
                ("Enterprise value", number(scenario["enterprise_value_usd"], prefix="$")),
                ("Less net debt (net cash if negative)", number(dcf["inputs"]["net_debt"], prefix="$")),
                ("Equity value before zero floor", number(scenario["unfloored_equity_value_usd"], prefix="$")),
                ("Modeled equity value", number(scenario["equity_value_usd"], prefix="$")),
                ("Shares outstanding", number(dcf["inputs"]["shares_outstanding"])),
                ("Value per share", number(scenario["value_per_share_usd"], prefix="$")),
            ], (2.2, 1.3), numeric=(1,))
        paragraph("Valuation sensitivity · USD per share", "subheading")
        paragraph(
            "WACC varies by one percentage point and terminal growth by half a point. "
            "Other inputs stay fixed. Dashes mark invalid combinations.", "small",
        )
        rates, growth_rates, values = dcf_sensitivity(dcf, scenario)
        table(("WACC / terminal growth", *(f"{value:.1%}" for value in growth_rates)), [
            (f"{rate:.1%}", *(number(value, prefix="$") for value in row))
            for rate, row in zip(rates, values)
        ], (1.8, 1, 1, 1), numeric=(1, 2, 3), heatmap=values)

    if review.get("provenance"):
        heading("DCF assumption sources")
        commentary("assumptions")
        rows = []
        for name, note in review["provenance"].items():
            if name not in {"base_fcff", "net_debt", "shares_outstanding", "scenarios", "terminal_growth"}:
                continue
            identifiers = ", ".join(note.get("accessions", []))
            detail = note["explanation"] + (f" SEC accessions {identifiers}." if identifiers else "")
            rows.append((label(name), note.get("period_end") or "—", detail))
        table(("Assumption", "Period end", "Basis and filing sources"), rows, (1.1, .8, 3.7))

    heading("Coverage and sources")
    commentary("coverage")
    table(("Research branch", "Status", "Mode"), [
        (label(name), label(entry["status"]) + (f" · {label(entry['error_kind'])}" if entry.get("error_kind") else ""),
         label(entry["mode"])) for name, entry in report["coverage"].items()
    ], (1.5, 1.5, 1))
    if reconciliation := report.get("evidence_check"):
        paragraph("Evidence reconciliation", "subheading")
        if not reconciliation["issues"]:
            paragraph("The available evidence passed reconciliation.", "small")
        for issue in reconciliation["issues"]:
            blocked = ", ".join(issue["applies_to"])
            paragraph(issue["detail"] + (f" Blocked: {blocked}." if blocked else ""), "small")
    for limitation in report["limitations"]:
        paragraph(f"• {limitation}", "small")
    provenance = []
    for section, snapshot in report["fundamentals"].items():
        for metric, source in snapshot.get("provenance", {}).items():
            identifiers = source.get("source_accessions") or (
                [source["source_accession"]] if source.get("source_accession") else []
            )
            quarters = source.get("quarters_used", [])
            if identifiers or quarters:
                provenance.append((
                    label(section), label(metric), snapshot["period_end"],
                    ", ".join(identifiers) if identifiers else "Quarters: " + ", ".join(quarters),
                ))
    if prices := report["market"].get("fiscal_prices"):
        paragraph("Fiscal-period market prices", "subheading")
        table(("Period end", "Trading close date", "USD per share", "Price source"), [
            (period, item["date"], number(item["price"], prefix="$"), item["source"])
            for period, item in sorted(prices.items(), reverse=True)
        ], (1, 1.2, 1, 1.35), numeric=(2,))
    if provenance:
        paragraph("Financial source trace", "subheading")
        table(("Financial period", "Metric", "Period end", "SEC accessions or TTM dates"),
              provenance, (1.2, 1.2, .9, 2.3))
    if evidence:
        paragraph("Research references", "subheading")
    for key, item in evidence.items():
        index = references.setdefault(key, len(references) + 1)
        text = escape(f"[{index}] {item.get('title') or item.get('source', 'Source')} · {item.get('published_on', '')}")
        url = item.get("url")
        if is_https_url(url):
            text = f'<link href={quoteattr(url)} color="{accent.hexval()}">{text}</link>'
        story.append(Paragraph(text, styles["small"]))

    def cover_page(canvas, doc):
        page_width, page_height = A4
        canvas.setFillColor(dark)
        canvas.rect(0, 0, page_width, page_height, stroke=0, fill=1)
        canvas.setFillColor(accent)
        canvas.circle(page_width - 26, page_height - 67, 122, stroke=0, fill=1)
        canvas.setFillColor(secondary)
        canvas.circle(page_width - 14, page_height - 54, 57, stroke=0, fill=1)
        canvas.setFillColor(highlight)
        canvas.roundRect(doc.leftMargin, page_height - 232, 45, 5, 2, stroke=0, fill=1)
        canvas.setFillColor(colors.HexColor("#DCE9F7"))
        canvas.setFont(BOLD, 9)
        status = {"provisional": "PROVISIONAL VALUATION", "available": "EQUITY VALUATION"}.get(
            target.get("status"), "RESEARCH UPDATE"
        )
        canvas.drawString(doc.leftMargin, page_height - 198, f"{company['ticker'][:24]}   /   {status}")
        y = page_height - 253
        for key, size, leading, font, color in (
            ("title", 37, 43, BOLD, colors.white),
            ("subtitle", 15, 22, FONT, colors.HexColor("#E0E8F5")),
        ):
            item = Paragraph(escape(cover[key]), ParagraphStyle(
                key, fontName=font, fontSize=size, leading=leading, textColor=color, splitLongWords=True,
            ))
            _, height = item.wrap(width * .94, 300)
            item.drawOn(canvas, doc.leftMargin, y - height)
            y -= height + 18
        canvas.setStrokeColor(colors.HexColor("#8293AE"))
        canvas.line(doc.leftMargin, 126, page_width - doc.rightMargin, 126)
        metadata_style = ParagraphStyle(
            "cover_meta", fontName=BOLD, fontSize=13, leading=18,
            textColor=colors.white, splitLongWords=True,
        )
        canvas.setFont(BOLD, 8)
        canvas.setFillColor(colors.HexColor("#DCE9F7"))
        for key, caption, x, column_width in (
            ("author", "AUTHOR", doc.leftMargin, width * .61),
            ("date", "REPORT DATE", doc.leftMargin + width * .68, width * .32),
        ):
            canvas.drawString(x, 106, caption)
            metadata = Paragraph(escape(cover[key]), metadata_style)
            _, height = metadata.wrap(column_width, 90)
            metadata.drawOn(canvas, x, 94 - height)


    def report_page(canvas, doc):
        page_width, page_height = A4
        canvas.setFillColor(accent)
        canvas.rect(0, page_height - 6, page_width, 6, stroke=0, fill=1)
        canvas.setFillColor(MUTED)
        canvas.setFont(FONT, 8)
        canvas.drawString(doc.leftMargin, page_height - 36, f"{company['ticker'][:24]}   /   EQUITY RESEARCH")
        canvas.setStrokeColor(GRID)
        canvas.line(doc.leftMargin, 39, page_width - doc.rightMargin, 39)
        canvas.drawString(doc.leftMargin, 26, cover["date"])
        canvas.drawRightString(page_width - doc.rightMargin, 26, str(doc.page))

    document.build(story, onFirstPage=cover_page, onLaterPages=report_page)
