from unittest.mock import Mock, patch

import pandas as pd
import pytest
import requests

from tools.financial_statements.sec_edgar import get_company_facts
from tools.ingestion import IngestionError, read_cache, write_cache
from tools.market_data import get_stock_prices


def test_sec_retries_rate_limit_and_caches_success(monkeypatch, tmp_path):
    monkeypatch.setenv("SEC_USER_AGENT", "Tests test@example.com")
    monkeypatch.setenv("INGESTION_CACHE_DIR", str(tmp_path))
    limited = requests.Response()
    limited.status_code = 429
    limited.headers["Retry-After"] = "8"
    response = Mock()
    response.json.return_value = {"cik": 320193, "facts": {"us-gaap": {}}}

    with (
        patch("tools.financial_statements.sec_edgar.requests.get", side_effect=[limited, response]) as get,
        patch("tools.ingestion.time.sleep") as sleep,
    ):
        assert get_company_facts(320193) == response.json.return_value
        assert get_company_facts(320193) == response.json.return_value

    assert get.call_count == 2
    sleep.assert_called_once_with(8)


def test_long_retry_after_is_returned_without_retrying(monkeypatch):
    monkeypatch.delenv("INGESTION_CACHE_DIR", raising=False)
    monkeypatch.setenv("SEC_USER_AGENT", "Tests test@example.com")
    unavailable = requests.Response()
    unavailable.status_code = 503
    unavailable.headers["Retry-After"] = "300"
    with patch("tools.financial_statements.sec_edgar.requests.get", return_value=unavailable) as get:
        with pytest.raises(IngestionError) as error:
            get_company_facts(320193)
    assert error.value.retry_after == "300"
    get.assert_called_once()


def test_market_prices_retry_timeout_and_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("INGESTION_CACHE_DIR", str(tmp_path))
    prices = pd.DataFrame(
        {"Open": [100], "High": [105], "Low": [99], "Close": [103], "Volume": [1000]},
        index=pd.date_range("2026-01-05", periods=1, tz="America/New_York"),
    )
    ticker = Mock()
    ticker.history.side_effect = [requests.exceptions.Timeout("test"), prices]
    with (
        patch("tools.market_data.yf.Ticker", return_value=ticker),
        patch("tools.ingestion.time.sleep") as sleep,
    ):
        received = get_stock_prices("AAPL", "2026-01-05", "2026-01-06")
        cached = get_stock_prices("aapl", "2026-01-05", "2026-01-06")
    assert received.index.tz is None
    pd.testing.assert_frame_equal(received, cached, check_freq=False)
    assert ticker.history.call_count == 2
    sleep.assert_called_once_with(1)


def test_market_proxy_denial_surfaces_without_retry(monkeypatch):
    monkeypatch.delenv("INGESTION_CACHE_DIR", raising=False)
    ticker = Mock()
    ticker.history.side_effect = requests.exceptions.ProxyError("403 Forbidden")
    with patch("tools.market_data.yf.Ticker", return_value=ticker):
        with pytest.raises(IngestionError, match="Yahoo Finance.*proxy_error"):
            get_stock_prices("AAPL", "2026-01-05", "2026-01-06")
    ticker.history.assert_called_once()


def test_cache_expires_and_ignores_corruption(monkeypatch, tmp_path):
    monkeypatch.setenv("INGESTION_CACHE_DIR", str(tmp_path))
    with patch("tools.ingestion.time.time", return_value=1000):
        write_cache("sec", "1234", {"facts": {}})
        assert read_cache("sec", "1234", max_age=60) == {"facts": {}}
    with patch("tools.ingestion.time.time", return_value=1060):
        assert read_cache("sec", "1234", max_age=60) is None
    next(tmp_path.rglob("*.json")).write_text("{", encoding="utf-8")
    assert read_cache("sec", "1234", max_age=60) is None


def test_market_keeps_unadjusted_quote_and_adjusted_prices_on_cache_hit(monkeypatch, tmp_path):
    from types import MappingProxyType

    monkeypatch.setenv("INGESTION_CACHE_DIR", str(tmp_path))
    prices = pd.DataFrame(
        {"Open": [100.0], "High": [105.0], "Low": [99.0], "Close": [103.0],
         "Adj Close": [100.0], "Volume": [1000]},
        index=pd.date_range("2026-01-05", periods=1),
    )
    ticker = Mock()
    ticker.history.return_value = prices
    ticker.get_history_metadata.return_value = MappingProxyType({"currency": "USD"})
    with patch("tools.market_data.yf.Ticker", return_value=ticker):
        for _ in range(2):
            result = get_stock_prices("AAPL", "2026-01-05", "2026-01-06")
            assert result["Close"].iloc[-1] == 100
            assert result.attrs["market_quote"] == {
                "price": 103, "date": "2026-01-05", "currency": "USD", "source": "Yahoo Finance",
            }
    ticker.history.assert_called_once()


def test_fiscal_price_matching_does_not_use_forward_or_pre_split_closes():
    from tools.fiscal_market_prices import match_fiscal_closes

    market = {
        "market_quote": {"currency": "USD", "source": "Fixture provider"},
        "closing_prices": {"2026-05-29": 50, "2026-06-29": 80, "2026-07-01": 90},
        "last_split_date": "2026-06-03",
    }
    statements = {"ttm_income_statements": [
        {"period_end": "2026-05-31"}, {"period_end": "2026-06-30"}, {"period_end": "2026-07-09"},
    ]}
    assert match_fiscal_closes(market, statements) == {
        "2026-06-30": {"price": "80", "date": "2026-06-29", "source": "Fixture provider", "currency": "USD"},
    }
