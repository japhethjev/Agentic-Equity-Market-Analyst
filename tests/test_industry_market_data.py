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


def test_sector_sample_reports_yahoo_peg_without_mixing_it_with_pe():
    peers = {"AA": 1.2, "BB": 2.4, "TARGET": 2.8}
    with (
        patch("tools.industry_market_data.yf.Ticker", side_effect=lambda ticker: Mock(
            get_info=Mock(return_value={"currency": "USD", "trailingPegRatio": peers[ticker]})
        )),
        patch("tools.industry_market_data.yf.screen", return_value={"quotes": [
            {"symbol": "AA", "longName": "First"}, {"symbol": "BB", "longName": "Second"},
        ]}) as screen,
    ):
        sample = collect_industry_benchmarks("TARGET", "Technology", "Target Systems")

    assert "['sector', 'Technology']" in str(screen.call_args.args[0])
    assert sample["classification_kind"] == "sector"
    assert sample["statistics"]["price_earnings_to_growth"] == {"median": "1.8", "mean": "1.8", "peer_count": 2}
    assert sample["target_peg"] == "2.8"
    assert all(item["basis"] == "provider_trailing_peg" for item in sample["observations"])


def test_target_metrics_available_from_yahoo_even_if_peer_screen_fails():
    with (
        patch("tools.industry_market_data.yf.Ticker", return_value=Mock(get_info=Mock(return_value={
            "symbol": "MSFT", "currency": "USD", "financialCurrency": "USD",
            "trailingEps": 12, "revenuePerShare": 36, "bookValue": 24,
        }))),
        patch("tools.industry_market_data.yf.screen", side_effect=ValueError),
    ):
        result = collect_industry_benchmarks("MSFT", "Software—Infrastructure", "Microsoft")
    assert result["status"] == "unavailable"
    assert {key: item["value"] for key, item in result["target_metrics"].items()} == {
        "price_to_earnings": "12", "price_to_sales": "36", "price_to_book": "24",
    }
