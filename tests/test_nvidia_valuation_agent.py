"""Regression checks for live valuation inputs and publication."""

from datetime import date
from pathlib import Path

from lxml import html
import pytest

from agents import nvidia_valuation_agent as module
from tools.valuation.nvidia_data import parse_commentary


def test_commentary_distinguishes_current_commitment_from_total():
    document = html.fromstring("""
        <div>
          <table>
            <tr><td>(In billions)</td></tr>
            <tr><td>Supply and capacity</td><td>69</td><td>203</td><td>92</td><td>10</td>
                <td>8</td><td>8</td><td>390</td></tr>
            <tr><td>Capital expenditures</td><td>6</td><td>—</td><td>—</td><td>—</td>
                <td>—</td><td>—</td><td>6</td></tr>
            <tr><td>Total</td><td>82</td><td>222</td><td>103</td><td>22</td>
                <td>16</td><td>73</td><td>518</td></tr>
          </table>
          <table>
            <tr><td>(In billions)</td></tr>
            <tr><td>SB Energy Corp. credit support guarantees</td><td>105.0</td></tr>
            <tr><td>Total</td><td>118.0</td></tr>
          </table>
        </div>
    """)
    assert parse_commentary(document) == {"q4_capex": 6, "commitments": 518, "guarantees": 118}


def test_failed_workbook_never_publishes_partial_report(monkeypatch, tmp_path):
    def fail(*_):
        raise ValueError("workbook export failed")

    monkeypatch.setattr(module, "write_report", lambda path, *_: Path(path).write_text("report"))
    monkeypatch.setattr(module, "write_workbook", fail)
    state = {
        "ticker": "NVDA", "market": {"close_date": date(2026, 11, 25)},
        "fundamentals": {}, "valuation": {}, "output_dir": tmp_path,
    }
    with pytest.raises(ValueError, match="workbook export failed"):
        module.publish_report(state)

    assert list(tmp_path.iterdir()) == []


def test_report_audit_reconciles_scenarios_and_quantifies_operating_stress(tmp_path, monkeypatch):
    from tools.valuation.dcf import value_company
    from tools.valuation.report import plot_price, reconcile_scenario, write_report
    from tools.valuation.workbook import write_workbook

    close = date(2026, 11, 25)
    flows = {key: (100, 75, 280, 210) for key in (
        "revenue", "gross_profit", "ebit", "net_income", "cfo", "capex", "sbc",
    )}
    history = {key: 250 for key in flows}
    company = {
        "fiscal_year": 2027, "year_end": date(2027, 1, 31), "period_end": date(2026, 10, 25),
        "q4_revenue": 105, "q4_gross_margin": .72, "q4_opex": 10, "q4_capex": 7,
        "tax": .2, "cash": 32, "securities": 12, "equity": 15, "debt": 10, "shares": 24,
        "flows": flows, "history": {date(2026, 1, 25): history}, "ltm": history,
        "data_center": 80, "commitments": 45, "guarantees": 12,
        "sources": {"Annual 10-K": "https://www.sec.gov/"},
        "filing_metadata": [{"role": "Annual baseline", "form": "10-K", "filed": "2026-02-24",
                             "period": "2026-01-25", "accession": "0000000000-26-000001"}],
    }
    market = {
        "price": 150, "close_date": close, "treasury": .04, "treasury_date": "2026-11-24",
        "beta": 1.6, "beta_observations": 104, "sources": {},
        "price_history": [("2026-05-26", 132), ("2026-11-24", 149), ("2026-11-25", 150)],
    }
    model = value_company(company, market)
    base = model["results"]["Base"]
    _, enterprise, equity = reconcile_scenario(base, company["shares"])
    assert enterprise == pytest.approx(base["ev"])
    assert equity / company["shares"] == pytest.approx(base["per_share"])
    with pytest.raises(ValueError, match="do not reconcile"):
        reconcile_scenario({**base, "per_share": base["per_share"] + 1}, company["shares"])
    stresses = model["operating_sensitivity"]
    assert all(row["delta_per_share"] < 0 for row in stresses)
    assert stresses[-1]["delta_per_share"] == pytest.approx(-10 / company["shares"])
    pdf = tmp_path / "report.pdf"
    workbook = tmp_path / "model.xlsx"
    chart_calls = []

    def track_price_chart(series, width, accent, scenarios):
        chart = plot_price(series, width, accent, scenarios)
        chart_calls.append((series, scenarios, chart))
        return chart

    monkeypatch.setattr("tools.valuation.report.plot_price", track_price_chart)
    write_report(pdf, company, market, model)
    history_points, chart_targets, chart = chart_calls[0]
    assert history_points[-1] == ("2026-11-25", 150)
    assert [name for name, _, _ in chart_targets] == ["Bear", "Base", "Bull"]
    assert len([item for item in chart.contents if getattr(item, "strokeDashArray", None)]) == 3
    write_workbook(workbook, company, market, model)
    assert pdf.read_bytes().startswith(b"%PDF")
    assert workbook.read_bytes().startswith(b"PK")
