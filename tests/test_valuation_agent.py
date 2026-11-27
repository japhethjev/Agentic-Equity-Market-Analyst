"""Regression checks for live valuation inputs and publication."""

from datetime import date
from pathlib import Path

from lxml import html
import pytest

from agents import valuation_agent as module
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
