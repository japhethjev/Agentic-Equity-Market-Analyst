"""Write an editable Excel DCF with cached results for each formula."""

from xlsxwriter import Workbook
from xlsxwriter.utility import xl_col_to_name

from tools.valuation.dcf import Q4_DEPRECIATION, Q4_WORKING_CAPITAL


def write_workbook(path, company, market, model):
    with Workbook(path) as book:
        num = book.add_format({"num_format": "#,##0.00"})
        percent = book.add_format({"num_format": "0.0%"})
        editable = book.add_format({"num_format": "#,##0.00", "bg_color": "#E5F3EF"})
        rate = book.add_format({"num_format": "0.0%", "bg_color": "#E5F3EF"})
        header = book.add_format({"bold": True, "bg_color": "#16324F", "font_color": "#FFFFFF"})
        money = book.add_format({"num_format": "$#,##0.00", "bold": True})
        reported = book.add_worksheet("Inputs")
        reported.set_column("A:A", 40)
        reported.set_column("B:G", 17)
        reported.write_row("A1", ["Source inputs (USD bn unless noted)", "Value"], header)
        inputs = model["inputs"]
        values = [
            ("Reference close", market["price"], editable),
            ("Diluted shares (billions)", company["shares"], editable),
            ("Cash", company["cash"], editable),
            ("Marketable debt securities", company["securities"], editable),
            ("Marketable equity securities", company["equity"], editable),
            ("Debt", company["debt"], editable),
            ("Q4 revenue guidance midpoint", company["q4_revenue"], editable),
            ("Q4 gross margin midpoint", company["q4_gross_margin"], rate),
            ("Q4 operating expenses guidance", company["q4_opex"], editable),
            ("Tax rate", company["tax"], rate),
            ("Q4 D&A assumption", Q4_DEPRECIATION, editable),
            ("Q4 capex commitment proxy", company["q4_capex"], editable),
            ("Q4 incremental working capital", Q4_WORKING_CAPITAL, rate),
            ("Current Q3 revenue", company["flows"]["revenue"][0], editable),
            ("Current nine-month revenue", company["flows"]["revenue"][2], editable),
            ("Remaining Q4 days", inputs["remaining"], editable),
            ("Total Q4 days", inputs["quarter_days"], editable),
        ]
        for row, (label, value, fmt) in enumerate(values, 1):
            reported.write(row, 0, label)
            reported.write(row, 1, value, fmt)
        for row, label, formula, value in [
            (19, "Fiscal-year revenue estimate", "=B8+B16", inputs["revenue"]),
            (20, "Remaining Q4 FCFF", "=((B8*B9-B10)*(1-B11)+B12-B13-(B8-B15)*B14)*B17/B18",
             model["results"]["Base"]["stub_fcff"] * inputs["remaining"] / inputs["quarter_days"]),
            (21, "Q4 stub discount years", "=B17/365", inputs["stub_years"]),
        ]:
            reported.write(f"A{row}", label)
            reported.write_formula(f"B{row}", formula, num, value)
        reported.write_row("A23", ["Reference close date", market["close_date"].isoformat()])
        reported.write_row("A24", ["Latest financial period", company["period_end"].isoformat()])
        reported.write_row("A25", ["10-year Treasury yield"], header)
        reported.write("B25", market["treasury"], percent)
        reported.write("C25", market["treasury_date"])
        reported.write("A26", "Observed NVDA–SPY beta")
        reported.write("B26", market["beta"], num)

        history = book.add_worksheet("History")
        history.set_column("A:A", 25)
        history.set_column("B:H", 19)
        history.write_row("A1", ["USD bn", "Revenue", "Gross profit", "EBIT", "Net income", "Operating CF",
                                 "Cash capex", "SBC"], header)
        data = {**{k.isoformat(): v for k, v in company["history"].items()}, "LTM": company["ltm"]}
        for index, (label, row) in enumerate(data.items(), 1):
            history.write(index, 0, label)
            history.write_row(index, 1, [row[k] for k in ("revenue", "gross_profit", "ebit", "net_income",
                                                          "cfo", "capex", "sbc")], num)
        history.write("A8", "Source register", header)
        for index, (label, url) in enumerate({**company["sources"], **market["sources"]}.items(), 8):
            history.write_url(index, 0, url, string=label)

        years = [f"FY{year % 100:02}E" for year in range(company["fiscal_year"] + 1, company["fiscal_year"] + 7)]
        for name, scenario in model["scenarios"].items():
            sheet = book.add_worksheet(name)
            result = model["results"][name]
            sheet.set_column("A:A", 36)
            sheet.set_column("B:G", 17)
            sheet.write_row("A1", [f"{name} DCF (USD bn)", *years], header)
            sheet.write("A2", "Revenue growth")
            sheet.write_row("B2", scenario.growth, rate)
            sheet.write("A3", "EBIT margin")
            sheet.write_row("B3", scenario.margins, rate)
            for row, label, val, fmt in [
                (16, "Working capital / incremental sales", scenario.working_capital, rate),
                (17, "D&A / sales", scenario.depreciation, rate),
                (18, "Capex / sales", scenario.capex, rate),
                (19, "WACC", scenario.wacc, rate),
                (20, "Terminal growth", scenario.terminal_growth, rate),
                (21, "Terminal ROIC", scenario.terminal_roic, rate),
                (22, "Credit-support deduction", scenario.credit_loss, editable),
                (23, "Marketable equity recognition", scenario.equity_recognition, rate),
            ]:
                sheet.write(f"A{row}", label)
                sheet.write(f"B{row}", val, fmt)
            for j, values in enumerate(result["forecast"], 1):
                col = xl_col_to_name(j)
                previous = "Inputs!$B$19" if j == 1 else f"{xl_col_to_name(j - 1)}4"
                for row, label, formula, key in [
                    (4, "Revenue", f"{previous}*(1+{col}2)", "revenue"),
                    (5, "EBIT", f"{col}4*{col}3", "ebit"),
                    (6, "NOPAT", f"{col}5*(1-Inputs!$B$11)", "nopat"),
                    (7, "D&A", f"{col}4*$B$17", "da"),
                    (8, "Capex", f"{col}4*$B$18", "capex"),
                    (9, "Increase in working capital", f"({col}4-{previous})*$B$16", "wc"),
                    (10, "FCFF", f"{col}6+{col}7-{col}8-{col}9", "fcff"),
                    (11, "Discount years", f"Inputs!$B$21+{j}", "time"),
                    (12, "Present value of FCFF", f"{col}10/(1+$B$19)^{col}11", "pv"),
                ]:
                    sheet.write(f"A{row}", label)
                    sheet.write_formula(f"{col}{row}", "=" + formula, num, values[key])
            for row, label, formula, val, fmt in [
                (25, "Terminal FCFF", "=G6*(1+B20)*(1-B20/B21)", result["terminal_fcff"], num),
                (26, "PV of terminal value", "=B25/(B19-B20)/(1+B19)^G11", result["terminal_pv"], num),
                (27, "PV of Q4 stub", "=Inputs!B20/(1+B19)^Inputs!B21", result["stub_pv"], num),
                (28, "Operating enterprise value", "=SUM(B12:G12)+B26+B27", result["ev"], num),
                (29, "Net equity bridge", "=Inputs!B4+Inputs!B5+Inputs!B6*B23-Inputs!B7-B22", result["bridge"], num),
                (30, "Equity value", "=B28+B29", result["ev"] + result["bridge"], num),
                (31, "Intrinsic value per diluted share", "=B30/Inputs!B3", result["per_share"], money),
                (32, "Change from reference price", "=B31/Inputs!B2-1", result["per_share"] / market["price"] - 1, percent),
            ]:
                sheet.write(f"A{row}", label)
                sheet.write_formula(f"B{row}", formula, fmt, val)
            sheet.freeze_panes(3, 1)

        summary = book.add_worksheet("Sensitivity")
        summary.activate()
        summary.set_column("A:A", 40)
        summary.set_column("B:F", 16)
        summary.write_row("A1", ["DCF fair value vs terminal growth", *model["growth_rates"]], header)
        summary.write_row("B1", model["growth_rates"], rate)
        for i, (wacc, values) in enumerate(zip(model["rates"], model["sensitivity"]), 2):
            summary.write(f"A{i}", wacc, rate)
            for j, val in enumerate(values, 1):
                g = f"{xl_col_to_name(j)}$1"
                discount = f"(1+$A{i})"
                cash = "+".join(f"Base!{col}10/{discount}^Base!{col}11" for col in "BCDEFG")
                terminal = f"Base!G6*(1+{g})*(1-{g}/Base!B21)/($A{i}-{g})/{discount}^Base!G11"
                formula = f"=({cash}+Inputs!B20/{discount}^Inputs!B21+{terminal}+Base!B29)/Inputs!B3"
                summary.write_formula(i - 1, j, formula, money, val)
        summary.write("A8", "Reverse DCF at report-time inputs", header)
        summary.write("A9", "Implied growth in first five years")
        summary.write("B9", model["reverse_growth"], percent)
        summary.write("A10", "Implied year-five revenue (USD bn)")
        summary.write("B10", model["reverse_revenue"], num)
        summary.write("A12", "Terminal EV / EBIT check", header)
        for i, (multiple, val) in enumerate(model["exits"].items(), 13):
            summary.write(f"A{i}", multiple, editable)
            formula = f"=(Base!B28-Base!B26+A{i}*Base!G5/(1+Base!B19)^Base!G11+Base!B29)/Inputs!B3"
            summary.write_formula(f"B{i}", formula, money, val)
        summary.write_row("A19", ["Operating stress at report-time inputs", "Value / share", "Change / share"], header)
        for index, row in enumerate(model["operating_sensitivity"], 19):
            summary.write(index, 0, row["change"])
            summary.write_number(index, 1, row["per_share"], money)
            summary.write_number(index, 2, row["delta_per_share"], money)
