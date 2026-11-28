from tools.investment_narratives import investment_narratives


def test_narratives_use_report_evidence_and_cap_each_section():
    report = {
        "price_target": {"target_usd": "90", "upside_downside_pct": "-10",
                         "methods": {"relative": "100", "dcf": "80"}},
        "market": {"industry_benchmarks": {
            "target_peg": "2.8", "statistics": {"price_earnings_to_growth": {"median": "1.8"}},
        }},
        "fundamentals": {"ttm_income": {
            "period_end": "2026-09-30", "metrics": {"revenue": "100", "operating_income": "30"},
        }},
        "valuation_drivers": [
            {"source": "macro", "topic": topic, "impact": "Documented risk.", "model_lever": "Input costs"}
            for topic in ("First", "Second", "Third")
        ],
    }
    narratives = investment_narratives(report)
    assert all(1 <= len(paragraphs) <= 2 for paragraphs in narratives.values())
    assert "10.0% downside" in narratives["overview"][0]
    assert "$20.00" in narratives["overview"][1]
    assert "30.0%" in narratives["financials"][0]
    assert "2.80x is above" in narratives["peers"][1]
    assert "Third" not in " ".join(narratives["macro"])
