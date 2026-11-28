"""Render a sourced equity valuation report as a self-contained PDF."""

from math import isclose
from xml.sax.saxutils import escape, quoteattr

from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from tools.valuation.dcf import EQUITY_RISK_PREMIUM, NORMALIZED_BETA
from tools.valuation_pdf import BOLD, plot_price


AUTHOR = "Agentic Equity Market Analyst"
TITLE = "NVIDIA Equity Valuation"
NAVY = colors.HexColor("#102940")
TEAL = colors.HexColor("#007F70")
BLUE = colors.HexColor("#285CAF")
AMBER = colors.HexColor("#A76017")
MUTED = colors.HexColor("#526779")
GRID = colors.HexColor("#DCE5ED")
SCENARIO_COLORS = {"Bear": AMBER, "Base": TEAL, "Bull": BLUE}


def scenario_chart(width, results, price):
    """Compare scenario values with the completed market close."""
    chart = Drawing(width, 117)
    left, right = 56, width - 64
    values = [result["per_share"] for result in results.values()]
    low, high = min(0, *values), max(price, *values)

    def position(value):
        return left + (value - low) / (high - low) * (right - left)

    chart.add(String(0, 106, "Scenario values", fontName="Helvetica-Bold", fontSize=10, fillColor=NAVY))
    chart.add(String(width, 106, f"Reference close: ${price:,.2f}", textAnchor="end",
                     fontSize=9, fillColor=MUTED))
    for index, (name, result) in enumerate(results.items()):
        y = 78 - 24 * index
        value = result["per_share"]
        start, end = sorted((position(0), position(value)))
        chart.add(String(0, y + 3, name, fontSize=9, fillColor=NAVY))
        chart.add(Rect(start, y, end - start, 13, fillColor=SCENARIO_COLORS[name], strokeColor=None))
        chart.add(String(end + 6, y + 3, f"${value:,.2f}", fontSize=9, fillColor=NAVY))
    chart.add(Line(position(price), 22, position(price), 97, strokeColor=NAVY,
                   strokeWidth=1.1, strokeDashArray=[3, 3]))
    return chart


def forecast_chart(width, years, forecast):
    """Plot revenue and unlevered cash flow on a shared USD-billion axis."""
    chart = Drawing(width, 154)
    left, right, bottom, top = 38, width - 4, 25, 117
    series = (("Revenue", "revenue", BLUE), ("Unlevered free cash flow", "fcff", TEAL))
    values = [row[key] for _, key, _ in series for row in forecast]
    floor = min(0, *values)
    ceiling = max(1, *values)
    scale = (top - bottom) / (ceiling - floor)

    chart.add(String(0, 143, "Base-case forecast (USD billions)", fontName="Helvetica-Bold",
                     fontSize=10, fillColor=NAVY))
    for step in range(5):
        value = floor + (ceiling - floor) * step / 4
        y = bottom + (value - floor) * scale
        chart.add(Line(left, y, right, y, strokeColor=GRID))
        chart.add(String(left - 5, y - 3, f"{value:,.0f}", textAnchor="end", fontSize=8, fillColor=MUTED))
    band = (right - left) / len(years)
    bar_width = min(20, band / 4)
    zero = bottom - floor * scale
    for index, (year, row) in enumerate(zip(years, forecast)):
        center = left + band * (index + .5)
        chart.add(String(center, 11, year, textAnchor="middle", fontSize=8, fillColor=MUTED))
        for j, (_, key, color) in enumerate(series):
            height = row[key] * scale
            chart.add(Rect(center + (j - 1) * (bar_width + 2) + 1, min(zero, zero + height),
                           bar_width, abs(height), fillColor=color, strokeColor=None))
    for x, (label, _, color) in zip((left, left + 76), series):
        chart.add(Rect(x, 126, 8, 8, fillColor=color, strokeColor=None))
        chart.add(String(x + 12, 126, label, fontSize=8, fillColor=NAVY))
    return chart


def draw_cover(canvas, doc, market, base):
    width, height = doc.pagesize
    canvas.setFillColor(NAVY)
    canvas.rect(0, 0, width, height, fill=1, stroke=0)
    canvas.setFillColor(colors.HexColor("#133752"))
    canvas.circle(width + 60, height - 85, 245, fill=1, stroke=0)
    canvas.setFillColor(colors.HexColor("#5DE0BF"))
    canvas.rect(54, height - 209, 48, 4, fill=1, stroke=0)
    canvas.setFont("Helvetica-Bold", 12)
    canvas.drawString(54, height - 91, "NASDAQ  /  NVDA")
    canvas.setFillColor(colors.white)
    canvas.setFont(BOLD, 47)
    canvas.drawString(54, height - 267, "NVIDIA")
    canvas.setFont(BOLD, 38)
    canvas.drawString(54, height - 315, "Equity Valuation")
    canvas.setFont("Helvetica", 14)
    canvas.setFillColor(colors.HexColor("#C0D8E8"))
    canvas.drawString(56, height - 354, f"Market reference: {market['close_date']:%d %B %Y}")
    card_width = (width - 120) / 2
    for index, (label, value) in enumerate((
        ("REFERENCE CLOSE", market["price"]),
        ("BASE-CASE VALUE / SHARE", base["per_share"]),
    )):
        x = 54 + index * (card_width + 12)
        canvas.setFillColor(colors.HexColor("#1B405A"))
        canvas.roundRect(x, 204, card_width, 95, 10, fill=1, stroke=0)
        canvas.setFillColor(colors.HexColor("#C0D8E8"))
        canvas.setFont("Helvetica-Bold", 10)
        canvas.drawString(x + 16, 268, label)
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 28)
        canvas.drawString(x + 16, 229, f"${value:,.2f}")
    canvas.setFillColor(colors.HexColor("#5DE0BF"))
    canvas.setFont("Helvetica", 11)
    canvas.drawString(56, 127, "Prepared by")
    canvas.setFillColor(colors.white)
    canvas.setFont(BOLD, 16)
    canvas.drawString(56, 101, AUTHOR)
    canvas.drawRightString(width - 54, 101, f"{market['close_date']:%d %B %Y}")



def reconcile_scenario(result, shares):
    """Check the forecast-to-enterprise and enterprise-to-per-share bridge."""
    explicit_pv = sum(row["pv"] for row in result["forecast"])
    ev = result["stub_pv"] + explicit_pv + result["terminal_pv"]
    equity = ev + result["bridge"]
    if not (
        isclose(ev, result["ev"], rel_tol=1e-10, abs_tol=1e-9)
        and isclose(equity / shares, result["per_share"], rel_tol=1e-10, abs_tol=1e-9)
    ):
        raise ValueError("DCF audit failed: the cash-flow and equity bridges do not reconcile.")
    return explicit_pv, ev, equity



def write_report(path, company, market, model):
    styles = getSampleStyleSheet()
    styles["Title"].textColor = NAVY
    styles["Heading1"].textColor = NAVY
    styles["Heading2"].textColor = TEAL
    styles["BodyText"].leading = 15
    document = SimpleDocTemplate(str(path), title=TITLE, author=AUTHOR,
                                 leftMargin=52, rightMargin=52, topMargin=52, bottomMargin=54)
    story = [Spacer(1, 1), PageBreak()]

    def paragraph(text, style="BodyText"):
        story.append(Paragraph(text, styles[style]))

    def table(headers, rows, first=170, *, highlights=(), heatmap=None):
        data = [list(headers), *[list(row) for row in rows]]
        width = (document.width - first) / (len(headers) - 1)
        layout = Table(data, colWidths=[first] + [width] * (len(headers) - 1), repeatRows=1)
        commands = [
            ("BACKGROUND", (0, 0), (-1, 0), NAVY),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#EDF5F3")]),
            ("LINEBELOW", (0, -1), (-1, -1), .6, GRID),
            ("LEFTPADDING", (0, 0), (-1, -1), 9),
            ("RIGHTPADDING", (0, 0), (-1, -1), 9),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
        ]
        for column, label in enumerate(headers):
            if label in SCENARIO_COLORS:
                commands.append(("BACKGROUND", (column, 0), (column, 0), SCENARIO_COLORS[label]))
        for row in highlights:
            commands.extend([
                ("BACKGROUND", (0, row), (-1, row), colors.HexColor("#CFEAE4")),
                ("FONTNAME", (0, row), (-1, row), "Helvetica-Bold"),
            ])
        if heatmap:
            minimum = min(map(min, heatmap))
            maximum = max(map(max, heatmap))
            for row, values in enumerate(heatmap, 1):
                for column, value in enumerate(values, 1):
                    fraction = (value - minimum) / (maximum - minimum or 1)
                    color = colors.linearlyInterpolatedColor(
                        colors.HexColor("#FAE4CA"), colors.HexColor("#A8DECF"), 0, 1, fraction
                    )
                    commands.append(("BACKGROUND", (column, row), (column, row), color))
        layout.setStyle(TableStyle(commands))
        story.extend((Spacer(1, 7), layout, Spacer(1, 8)))

    def fy(year):
        return f"FY{year % 100:02}"

    price = market["price"]
    base = model["results"]["Base"]
    scenario = model["scenarios"]["Base"]
    scenarios = model["scenarios"]
    results = model["results"]
    reconciled = {name: reconcile_scenario(result, company["shares"]) for name, result in results.items()}
    current_fy = company["fiscal_year"]
    years = [fy(year) for year in range(current_fy + 1, current_fy + 7)]
    ltm = company["ltm"]
    flows = company["flows"]
    paragraph("Valuation summary", "Heading1")
    fair_value = base["per_share"]
    paragraph(
        f"<b>Base-case intrinsic value is ${fair_value:,.2f} per share</b>, "
        f"{abs(fair_value / price - 1):.1%} {'above' if fair_value >= price else 'below'} "
        f"the ${price:,.2f} reference close. The scenario range reflects different operating "
        "and risk assumptions. No probability weights are assigned."
    )
    if len(market.get("price_history", [])) >= 2:
        paths = [(name, result["per_share"], SCENARIO_COLORS[name]) for name, result in results.items()]
        story.append(KeepTogether([
            Paragraph("Six-month price history and DCF scenarios", styles["Heading2"]),
            plot_price(market["price_history"], document.width - 12, TEAL, paths),
            Paragraph(
                "Historical prices are adjusted closes in USD. Dotted paths connect the last observed "
                "price to the scenario values without assigning a forecast date.", styles["BodyText"],
            ),
        ]))
    else:
        story.append(scenario_chart(document.width, results, price))
    table(
        ("Per diluted share", *results),
        [
            ("DCF fair value", *[f"${r['per_share']:,.2f}" for r in results.values()]),
            ("Change from reference close", *[f"{r['per_share'] / price - 1:+.1%}" for r in results.values()]),
            ("Terminal PV / operating EV", *[f"{r['terminal_pv'] / r['ev']:.1%}" for r in results.values()]),
        ],
        highlights=(1,),
    )
    paragraph(
        f"The market close implies {model['reverse_growth']:.1%} annual revenue growth in the first "
        f"five forecast years under the base-case economics. The base case starts at "
        f"{scenario.growth[0]:.1%} and declines to {scenario.growth[4]:.1%} in year five. "
        "This comparison isolates the growth needed to match the market under the stated assumptions."
    )
    paragraph("Reported performance", "Heading1")
    paragraph(f"USD billions. Financial period ended {company['period_end']}. The LTM combines the previous "
              "annual filing with the current nine months and subtracts the prior-year nine months.")
    history = company["history"]
    table(
        ("Reported", *[fy(end.year) for end in history], "LTM"),
        [
            (label, *[f"{row[key]:,.1f}" for row in [*history.values(), ltm]])
            for label, key in [
                ("Revenue", "revenue"), ("Gross profit", "gross_profit"), ("Operating income", "ebit"),
                ("Net income", "net_income"), ("Operating cash flow", "cfo"),
                ("Cash capital purchases", "capex"), ("Stock-based compensation", "sbc"),
            ]
        ],
    )
    q3_revenue, comparative = flows["revenue"][:2]
    paragraph(
        f"Q3 revenue rose {q3_revenue / comparative - 1:.1%} year over year to ${q3_revenue:,.1f} billion. "
        f"Data Center contributed ${company['data_center']:,.1f} billion "
        f"({company['data_center'] / q3_revenue:.1%} of total). "
        f"GAAP gross margin was {flows['gross_profit'][0] / q3_revenue:.1%}."
    )
    paragraph(
        f"Management's Q4 guidance uses a revenue midpoint of ${company['q4_revenue']:,.1f} billion, "
        f"gross margin midpoint of {company['q4_gross_margin']:.1%} and operating expenses of approximately "
        f"${company['q4_opex']:,.1f} billion. The model uses the midpoint of the announced tax range."
    )
    paragraph("Market expectations", "Heading2")
    paragraph(
        f"At the reference close, the reverse DCF requires {model['reverse_growth']:.1%} annual revenue growth "
        f"in each of the first five years, reaching ${model['reverse_revenue']:,.1f} billion in {years[4]}. "
        "This holds the base EBIT margin path, year-six growth, discount rate and other assumptions fixed."
    )

    story.append(PageBreak())
    paragraph("Discounted cash flow", "Heading1")
    paragraph(
        f"The {fy(current_fy)} revenue anchor is ${model['inputs']['revenue']:,.1f} billion, "
        "combining nine months of reported results and the Q4 guidance midpoint. Growth and margin "
        "assumptions reflect continued demand for accelerated computing followed by slower growth and "
        "greater competition from custom silicon and rival accelerators."
    )
    story.append(forecast_chart(document.width, years, base["forecast"]))
    table(
        ("USD billions except ratios", *years),
        [
            ("Revenue growth", *[f"{g:.0%}" for g in scenario.growth]),
            ("EBIT margin", *[f"{margin:.0%}" for margin in scenario.margins]),
            *[
                (label, *[f"{row[key]:,.1f}" for row in base["forecast"]])
                for label, key in [
                    ("Revenue", "revenue"), ("EBIT", "ebit"), ("After-tax EBIT", "nopat"),
                    ("D&A", "da"), ("Cash capex", "capex"), ("Increase in working capital", "wc"),
                    ("Unlevered free cash flow", "fcff"),
                ]
            ],
        ],
        first=150,
        highlights=(3, 9),
    )
    paragraph(
        f"<b>Cash conversion.</b> FCFF deducts cash capex ({scenario.capex:.1%} of sales) and incremental working "
        f"capital ({scenario.working_capital:.0%} of incremental sales) from after-tax EBIT plus D&amp;A "
        f"({scenario.depreciation:.1%} of sales). EBIT includes stock-based compensation. Cash flows are "
        f"discounted at period end. The model prorates Q4 cash flow over the {model['inputs']['remaining']} "
        "days remaining after the reference close and uses the reported quarter-end balance sheet."
    )
    paragraph(
        f"<b>Discount rate.</b> The base WACC of {scenario.wacc:.1%} rounds the equity-dominated CAPM "
        f"estimate using the {market['treasury']:.2%} 10-year Treasury yield ({market['treasury_date']}), "
        f"an assumed {EQUITY_RISK_PREMIUM:.1%} equity risk premium and a normalized {NORMALIZED_BETA:.1f} beta. "
        f"Observed weekly beta versus SPY was {market['beta']:.2f} ({market['beta_observations']} observations)."
    )
    paragraph(
        f"<b>Terminal value.</b> A {scenario.terminal_growth:.1%} perpetual growth rate and "
        f"{scenario.terminal_roic:.0%} terminal return on incremental capital imply "
        f"${base['terminal_fcff']:,.1f} billion of first-year terminal FCFF. "
        "The implied reinvestment rate is terminal growth divided by terminal ROIC."
    )
    paragraph(
        f"<b>Q4 stub.</b> Full-quarter FCFF is estimated at ${base['stub_fcff']:,.1f} billion. "
        f"The model uses the CFO commentary's ${company['q4_capex']:,.1f} billion remaining-year capital commitment "
        "as a Q4 cash capex proxy. The quarter-end balance sheet is carried forward without a cash roll-forward."
    )

    story.append(PageBreak())
    paragraph("Equity bridge and sensitivity", "Heading1")
    table(
        ("Base case", "USD billions"),
        [
            ("PV of explicit cash flows", f"{base['ev'] - base['terminal_pv']:,.1f}"),
            ("PV of terminal operations", f"{base['terminal_pv']:,.1f}"),
            ("Operating enterprise value", f"{base['ev']:,.1f}"),
            ("Cash and marketable debt securities", f"+{company['cash'] + company['securities']:,.1f}"),
            ("Recognized marketable equity", f"+{company['equity'] * scenario.equity_recognition:,.1f}"),
            ("Financial debt", f"-{company['debt']:,.1f}"),
            ("Credit-support deduction (assumed)", f"-{scenario.credit_loss:,.1f}"),
            ("Equity value", f"{base['ev'] + base['bridge']:,.1f}"),
        ],
        first=280,
        highlights=(3, 8),
    )

    paragraph(
        f"The model divides the equity value by {company['shares']:,.3f} billion weighted-average diluted "
        "shares as a proxy for current diluted shares. Non-marketable investments receive zero incremental "
        "value. Ordinary operating commitments are assumed to flow through operating costs and reinvestment. "
        "The credit deduction is a judgmental present-value loss assumption."
    )
    table(
        ("WACC / terminal growth", *[f"{g:.1%}" for g in model["growth_rates"]]),
        [(f"{w:.1%}", *[f"${v:,.0f}" for v in row]) for w, row in zip(model["rates"], model["sensitivity"])],
        heatmap=model["sensitivity"],
    )
    market_ev = price * company["shares"] - base["bridge"]
    exits = model["exits"]
    paragraph(
        f"<b>Cross-checks.</b> The market-implied operating EV of ${market_ev:,.1f} billion equals "
        f"{market_ev / ltm['ebit']:.1f}x LTM EBIT and {market_ev / base['forecast'][0]['ebit']:.1f}x "
        f"{years[0]} EBIT. An assumed 8-11x terminal EBIT multiple gives "
        f"${exits[8]:,.2f} to ${exits[11]:,.2f} on the same base forecast."
    )
    story.append(PageBreak())
    paragraph("Scenarios and risks", "Heading1")
    table(
        ("Scenario assumptions", *scenarios),
        [
            (label, *[formatter(s) for s in scenarios.values()])
            for label, formatter in [
                ("First / final year revenue growth", lambda s: f"{s.growth[0]:.0%} / {s.growth[-1]:.0%}"),
                ("First / final year EBIT margin", lambda s: f"{s.margins[0]:.0%} / {s.margins[-1]:.0%}"),
                ("WACC / terminal growth", lambda s: f"{s.wacc:.1%} / {s.terminal_growth:.1%}"),
                ("Terminal ROIC", lambda s: f"{s.terminal_roic:.0%}"),
                ("Credit deduction (USD bn)", lambda s: f"{s.credit_loss:.0f}"),
            ]
        ],
    )
    paragraph(
        "<b>What moves the valuation.</b> Data Center concentration amplifies changes in hyperscaler and "
        "AI-cloud spending. Custom accelerators, export controls and supply or power constraints can lower growth "
        "or margins. Slower collections and partner financing losses reduce cash conversion. The bear scenario "
        "stresses those effects. The bull scenario assumes sustained demand and a smaller margin decline."
    )
    paragraph(
        f"<b>Partner commitments.</b> The CFO commentary disclosed ${company['commitments']:,.1f} billion "
        f"in future commitments and ${company['guarantees']:,.1f} billion in maximum gross guarantees at "
        "quarter-end. The contractual amounts are conditional or payable over time. Each additional "
        f"$10 billion of present-value loss would reduce estimated fair value by ${10 / company['shares']:.2f} per share."
    )
    paragraph("Source register", "Heading2")
    links = [
        f'<link href={quoteattr(url)} color="#126955">{escape(label)}</link>'
        for label, url in {**company["sources"], **market["sources"]}.items()
    ]
    paragraph(" | ".join(links))
    paragraph(
        "The companion workbook contains the reported history, editable forecasts, model formulas, "
        "and the reverse DCF result at the report-time inputs."
    )

    story.append(PageBreak())
    paragraph("Calculation and assumption audit", "Heading1")
    paragraph(
        "All scenario values reconcile from discounted cash flow to enterprise value, then to equity "
        "value per diluted share. Dollar totals are in USD billions unless specified."
    )
    table(
        ("DCF bridge", *results),
        [
            ("PV of Q4 stub cash flow", *[f"{r['stub_pv']:,.2f}" for r in results.values()]),
            ("PV of six forecast years", *[f"{item[0]:,.2f}" for item in reconciled.values()]),
            ("PV of terminal operations", *[f"{r['terminal_pv']:,.2f}" for r in results.values()]),
            ("Operating enterprise value", *[f"{item[1]:,.2f}" for item in reconciled.values()]),
            ("Net equity bridge", *[f"{r['bridge']:+,.2f}" for r in results.values()]),
            ("Equity value", *[f"{item[2]:,.2f}" for item in reconciled.values()]),
            ("Diluted share proxy (billions)", *[f"{company['shares']:,.3f}" for _ in results]),
            ("Implied share price", *[f"${r['per_share']:,.2f}" for r in results.values()]),
        ],
        highlights=(4, 6, 8),
    )
    paragraph("Operating sensitivity", "Heading2")
    paragraph(
        "Each row changes one input from the base case while holding the others fixed. Changes apply "
        "to the explicit forecast and flow through terminal cash flow where the model uses final-year assumptions."
    )
    table(
        ("Single-input stress", "Value / share", "Change / share"),
        [(row["change"], f"${row['per_share']:,.2f}", f"{row['delta_per_share']:+,.2f}")
         for row in model["operating_sensitivity"]],
        first=260,
    )
    paragraph("What the estimates depend on", "Heading2")
    paragraph(
        f"The 10-year Treasury yield and observed weekly beta are sourced inputs. The "
        f"{NORMALIZED_BETA:.1f} normalized beta and {EQUITY_RISK_PREMIUM:.1%} risk premium are model "
        "assumptions. The discount rate uses an equity-dominated CAPM proxy. The terminal EBIT "
        "multiple range is an assumed exit cross-check. The report has no independent peer valuation."
    )
    paragraph(
        "Revisit the thesis when reported accelerator demand, gross margin, capital spending or cash "
        "conversion diverge from the forecasts. Review the earnings exhibits for management guidance "
        "and the filing for reported results before relying on the scenario range."
    )

    paragraph("Filing traceability", "Heading2")
    if filings := company.get("filing_metadata"):
        table(
            ("Source role", "Form", "Filed", "Report date", "Accession"),
            [(item["role"], item["form"], item["filed"], item["period"], item["accession"]) for item in filings],
            first=108,
        )
    else:
        paragraph("The supplied input snapshot contains no filing accession metadata.")
    paragraph(
        "Filing availability is selected by filing date. Intraday release timing is not verified. "
        f"The Treasury observation is dated {market['treasury_date']} and the market comparison "
        f"uses the {market['close_date']} completed close."
    )

    def footer(canvas, doc):
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(NAVY)
        canvas.drawString(doc.leftMargin, 40, "Agentic Equity Market Analyst | NVIDIA")
        canvas.drawRightString(doc.pagesize[0] - doc.rightMargin, 40, str(doc.page - 1))

    document.build(story, onFirstPage=lambda canvas, doc: draw_cover(canvas, doc, market, base),
                   onLaterPages=footer)
