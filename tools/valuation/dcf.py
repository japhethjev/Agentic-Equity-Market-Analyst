"""Deterministic NVIDIA forecast policy and enterprise DCF."""

from dataclasses import dataclass, replace
from math import isfinite


@dataclass(frozen=True)
class Scenario:
    growth: tuple[float, ...]
    margins: tuple[float, ...]
    working_capital: float
    depreciation: float
    capex: float
    wacc: float
    terminal_growth: float
    terminal_roic: float
    credit_loss: float
    equity_recognition: float


EQUITY_RISK_PREMIUM = 0.045
NORMALIZED_BETA = 1.6
Q4_DEPRECIATION = 1.4  # USD billion
Q4_WORKING_CAPITAL = 0.24


def valuation_inputs(fundamentals, market):
    remaining = (fundamentals["year_end"] - market["close_date"]).days
    quarter_days = (fundamentals["year_end"] - fundamentals["period_end"]).days
    if not 0 < remaining <= quarter_days:
        raise ValueError("Reference close does not fall within the modeled fiscal quarter.")
    c = fundamentals
    return {
        "revenue": c["flows"]["revenue"][2] + c["q4_revenue"],
        "q4_ebit": c["q4_revenue"] * c["q4_gross_margin"] - c["q4_opex"],
        "q4_working_capital": (c["q4_revenue"] - c["flows"]["revenue"][0]) * Q4_WORKING_CAPITAL,
        "remaining": remaining,
        "quarter_days": quarter_days,
        "stub_years": remaining / 365,
    }


def default_scenarios(treasury):
    # Equity dominates NVIDIA's capitalization. Round the normalized CAPM
    # estimate to the nearest half point and stress it in both directions.
    base_wacc = round((treasury + NORMALIZED_BETA * EQUITY_RISK_PREMIUM) * 200) / 200
    return {
        "Bear": Scenario((.16, .12, .09, .07, .05, .04), (.58, .55, .52, .49, .46, .44),
                         .32, .015, .045, base_wacc + .02, .025, .22, 40, .25),
        "Base": Scenario((.32, .25, .19, .14, .10, .07), (.64, .62, .60, .58, .56, .54),
                         .24, .013, .035, base_wacc, .035, .30, 10, .50),
        "Bull": Scenario((.42, .34, .26, .19, .14, .09), (.67, .67, .65, .63, .61, .59),
                         .18, .013, .035, base_wacc - .015, .04, .36, 0, .75),
    }


def discount(fundamentals, inputs, scenario):
    s = scenario
    tax = fundamentals["tax"]
    if not (s.wacc > s.terminal_growth >= 0 and s.terminal_roic > s.terminal_growth
            and len(s.growth) == len(s.margins) == 6 and fundamentals["shares"] > 0):
        raise ValueError("Invalid DCF assumptions or share count.")
    stub_fcff = (inputs["q4_ebit"] * (1 - tax) + Q4_DEPRECIATION
                 - fundamentals["q4_capex"] - inputs["q4_working_capital"])
    stub_pv = (stub_fcff * inputs["remaining"] / inputs["quarter_days"]
               / (1 + s.wacc) ** inputs["stub_years"])
    forecast = []
    revenue = inputs["revenue"]
    for year, (growth, margin) in enumerate(zip(s.growth, s.margins), 1):
        previous = revenue
        revenue *= 1 + growth
        ebit = revenue * margin
        nopat = ebit * (1 - tax)
        depreciation = revenue * s.depreciation
        capex = revenue * s.capex
        working_capital = (revenue - previous) * s.working_capital
        fcff = nopat + depreciation - capex - working_capital
        time = inputs["stub_years"] + year
        forecast.append(dict(revenue=revenue, ebit=ebit, nopat=nopat, da=depreciation,
                             capex=capex, wc=working_capital, fcff=fcff, time=time,
                             pv=fcff / (1 + s.wacc) ** time))
    closing = forecast[-1]
    terminal_fcff = closing["nopat"] * (1 + s.terminal_growth) * (1 - s.terminal_growth / s.terminal_roic)
    terminal_pv = terminal_fcff / (s.wacc - s.terminal_growth) / (1 + s.wacc) ** closing["time"]
    ev = stub_pv + sum(row["pv"] for row in forecast) + terminal_pv
    bridge = (fundamentals["cash"] + fundamentals["securities"]
              + fundamentals["equity"] * s.equity_recognition - fundamentals["debt"] - s.credit_loss)
    per_share = (ev + bridge) / fundamentals["shares"]
    if not all(map(isfinite, (stub_pv, terminal_pv, ev, per_share))):
        raise ValueError("DCF produced a non-finite result.")
    return dict(forecast=forecast, wacc=s.wacc, stub_fcff=stub_fcff, stub_pv=stub_pv,
                terminal_fcff=terminal_fcff, terminal_pv=terminal_pv, ev=ev,
                bridge=bridge, per_share=per_share)


def reverse_dcf(fundamentals, inputs, scenario, price):
    def trial(growth):
        return discount(fundamentals, inputs, replace(scenario, growth=(growth,) * 5 + scenario.growth[5:]))

    low, high = -.90, 2.0
    if not trial(low)["per_share"] <= price <= trial(high)["per_share"]:
        raise ValueError("Reference price falls outside the modeled reverse-DCF growth interval.")
    for _ in range(60):
        mid = (low + high) / 2
        if trial(mid)["per_share"] < price:
            low = mid
        else:
            high = mid
    growth = (low + high) / 2
    return growth, trial(growth)["forecast"][4]["revenue"]


def value_company(fundamentals, market):
    inputs = valuation_inputs(fundamentals, market)
    scenarios = default_scenarios(market["treasury"])
    results = {name: discount(fundamentals, inputs, s) for name, s in scenarios.items()}
    base = scenarios["Base"]
    rates = [base.wacc + x / 100 for x in (-2, -1, 0, 1, 2)]
    growth_rates = [.025, .030, .035, .040, .045]
    sensitivity = [
        [discount(fundamentals, inputs, replace(base, wacc=wacc, terminal_growth=g))["per_share"]
         for g in growth_rates]
        for wacc in rates
    ]
    reverse_growth, reverse_revenue = reverse_dcf(fundamentals, inputs, base, market["price"])
    dcf = results["Base"]
    closing = dcf["forecast"][-1]
    exits = {
        m: (dcf["ev"] - dcf["terminal_pv"] + dcf["bridge"]
            + m * closing["ebit"] / (1 + base.wacc) ** closing["time"]) / fundamentals["shares"]
        for m in (8, 9, 10, 11)
    }
    operating_sensitivity = []
    for label, changed in (
        ("Revenue growth −3 pp each year", replace(base, growth=tuple(g - .03 for g in base.growth))),
        ("EBIT margin −3 pp each year", replace(base, margins=tuple(m - .03 for m in base.margins))),
        ("Cash capex +2 pp of sales", replace(base, capex=base.capex + .02)),
        ("Working capital +5 pp of incremental sales", replace(base, working_capital=base.working_capital + .05)),
        ("Credit loss +USD 10 billion", replace(base, credit_loss=base.credit_loss + 10)),
    ):
        value = discount(fundamentals, inputs, changed)["per_share"]
        operating_sensitivity.append({
            "change": label, "per_share": value, "delta_per_share": value - dcf["per_share"],
        })
    return dict(inputs=inputs, scenarios=scenarios, results=results, sensitivity=sensitivity,
                rates=rates, growth_rates=growth_rates, exits=exits, reverse_growth=reverse_growth,
                operating_sensitivity=operating_sensitivity,
                reverse_revenue=reverse_revenue)
