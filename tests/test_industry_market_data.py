from unittest.mock import Mock, patch

from tools.industry_market_data import collect_industry_benchmarks


def test_market_agent_samples_us_peers_and_reports_mean_and_median():
    companies = {
        "TARGET": {"industry": "Software - Infrastructure", "longName": "Target Systems Inc."},
        "AA": {"currency": "USD", "trailingPE": 10},
        "BB": {"currency": "USD", "trailingPE": 15},
        "CC": {"currency": "USD", "trailingPE": 35, "priceToBook": -1},
        "NONUSD": {"currency": "EUR", "trailingPE": 5},
    }
    quotes = [
        {"symbol": symbol, "longName": name}
        for symbol, name in (
            ("TARGET", "Target Systems"), ("AA", "First"), ("AA", "First"),
            ("BB", "Second"), ("CC", "Third"), ("NONUSD", "Foreign"),
        )
    ]
    with (
        patch("tools.industry_market_data.yf.Ticker",
              side_effect=lambda ticker: Mock(get_info=Mock(return_value=companies[ticker]))),
        patch("tools.industry_market_data.yf.screen", return_value={"quotes": quotes}) as screen,
    ):
        results = collect_industry_benchmarks("TARGET")

    assert "Software—Infrastructure" in str(screen.call_args.args[0])
    assert "region" in str(screen.call_args.args[0])
    assert results["statistics"]["price_to_earnings"] == {
        "median": "15", "mean": "20", "peer_count": 3,
    }
    assert {item["ticker"] for item in results["observations"]} == {"AA", "BB", "CC"}


def test_unrecognized_industry_skips_screener():
    with patch("tools.industry_market_data.yf.screen") as screen:
        results = collect_industry_benchmarks("TARGET", "Unknown label", "Target Systems")
    assert results["error_kind"] == "industry_unmapped"
    screen.assert_not_called()
