"""Historical equity market-data retrieval and validation."""

from collections.abc import Mapping
from io import StringIO
from threading import Lock

import pandas as pd
import yfinance as yf
from yfinance.exceptions import YFDataException, YFRateLimitError, YFTickerMissingError

from tools.ingestion import (
    IngestionError,
    TRANSPORT_ERRORS,
    fetch_with_retry,
    read_cache,
    transport_error,
    write_cache,
)


YAHOO = "Yahoo Finance"
_yahoo_config_lock = Lock()


def get_stock_prices(
    ticker: str,
    start: str | None = None,
    end: str | None = None,
    *,
    auto_adjust: bool = True,
) -> pd.DataFrame:
    """
    Retrieve daily historical stock prices.

    Parameters
    ----------
    ticker : str
        Stock ticker, e.g. AAPL, MSFT, DANGCEM.LG.
    start : str
        Start date, YYYY-MM-DD (inclusive).
    end : str
        End date, YYYY-MM-DD (exclusive).

    Returns
    -------
    pd.DataFrame
        Validated daily OHLCV prices with a Date index.
    """
    ticker = ticker.strip().upper()

    if not ticker:
        raise ValueError("Ticker cannot be empty.")

    # Rolling 12-month window, including the current month.
    today = pd.Timestamp.now(tz="UTC").date()

    if start is None:
        start = (
            pd.Timestamp(today) - pd.DateOffset(months=12)
        ).date().isoformat()

    if end is None:
        # Yahoo Finance treats the end date as exclusive.
        end = (
            pd.Timestamp(today) + pd.Timedelta(days=1)
        ).date().isoformat()

    start_date = pd.Timestamp(start)
    end_date = pd.Timestamp(end)

    if start_date >= end_date:
        raise ValueError("Start date must be before end date.")

    key = f"daily-quote-v4:{ticker}:{start}:{end}:{auto_adjust}"
    cached = read_cache("yahoo", key, max_age=15 * 60)
    if isinstance(cached, dict) and isinstance(cached.get("prices"), str):
        try:
            prices = _validate_prices(pd.read_json(StringIO(cached["prices"]), orient="table"), ticker)
            if isinstance(cached.get("quote"), dict):
                prices.attrs["market_quote"] = cached["quote"]
            prices.attrs["closing_prices"] = cached.get("closing_prices", {})
            prices.attrs["last_split_date"] = cached.get("last_split_date")
            return prices
        except ValueError:
            pass

    data = fetch_with_retry(lambda: _fetch_prices(ticker, start, end, auto_adjust))
    write_cache("yahoo", key, {
        "prices": data.to_json(orient="table", double_precision=15),
        "quote": data.attrs.get("market_quote"),
        "closing_prices": data.attrs.get("closing_prices", {}),
        "last_split_date": data.attrs.get("last_split_date"),
    })
    return data


def _fetch_prices(ticker, start, end, auto_adjust):
    try:
        with _yahoo_config_lock:
            # yfinance does its own timezone lookup before fetching price history.
            # Expose exceptions from both operations without changing its defaults.
            previous = yf.config.debug.hide_exceptions
            yf.config.debug.hide_exceptions = False
            try:
                instrument = yf.Ticker(ticker)
                data = instrument.history(
                    start=start, end=end, interval="1d",
                    auto_adjust=False, actions=True, timeout=15,
                )
                metadata = instrument.get_history_metadata() if not data.empty else {}
            finally:
                yf.config.debug.hide_exceptions = previous
    except YFRateLimitError as error:
        raise IngestionError(
            YAHOO, "rate_limited", "The provider limited requests.", retryable=True,
        ) from error
    except YFTickerMissingError as error:
        raise IngestionError(YAHOO, "empty_response", f"No price history for {ticker}.") from error
    except TRANSPORT_ERRORS as error:
        raise transport_error(YAHOO, error) from error
    except YFDataException as error:
        raise IngestionError(
            YAHOO, "provider_unavailable", "Yahoo Finance reported downtime.", retryable=True,
        ) from error
    except (ValueError, KeyError) as error:
        raise IngestionError(YAHOO, "invalid_response", f"Could not parse price history for {ticker}.") from error
    raw = _validate_prices(data, ticker)
    if auto_adjust and "Adj Close" in data.columns:
        adjusted = yf.utils.auto_adjust(data)
        prices = _validate_prices(adjusted, ticker)
    else:
        prices = raw.copy()
    prices.attrs["closing_prices"] = {
        day.date().isoformat(): float(value) for day, value in raw["Close"].items()
    }
    if "Stock Splits" in data.columns:
        split_days = data.index[data["Stock Splits"].fillna(0).ne(0)]
        if len(split_days):
            prices.attrs["last_split_date"] = split_days.max().date().isoformat()
    # yfinance can return a lazy Mapping. Access only the currency key so
    # we do not fetch its optional intraday metadata.
    raw_currency = metadata.get("currency") if isinstance(metadata, Mapping) else None
    currency = raw_currency.strip() if isinstance(raw_currency, str) else ""
    if currency:
        prices.attrs["market_quote"] = {
            "price": float(raw["Close"].iloc[-1]),
            "date": raw.index[-1].date().isoformat(),
            "currency": currency,
            "source": YAHOO,
        }
    return prices


def _validate_prices(data, ticker):
    if data.empty:
        raise IngestionError(YAHOO, "empty_response", f"No market data returned for {ticker}.")

    # yfinance may return MultiIndex columns.
    if isinstance(data.columns, pd.MultiIndex):
        data.columns = data.columns.get_level_values(0)

    required_columns = [
        "Open", "High", "Low", "Close", "Volume"
    ]

    missing_columns = [
        col for col in required_columns
        if col not in data.columns
    ]

    if missing_columns:
        raise IngestionError(YAHOO, "invalid_response", f"Missing price columns: {missing_columns}")

    data = data[required_columns].copy()
    data = data.sort_index()
    data = data[~data.index.duplicated(keep="last")]

    data = data.dropna(subset=["Close"])

    if data.empty:
        raise IngestionError(YAHOO, "invalid_response", f"No valid closing prices for {ticker}.")

    if not pd.api.types.is_numeric_dtype(data["Close"]) or (
        (data["Close"] <= 0) | (data["Close"] == float("inf"))
    ).any():
        raise IngestionError(YAHOO, "invalid_response", f"Invalid closing price for {ticker}.")

    if not isinstance(data.index, pd.DatetimeIndex):
        raise IngestionError(YAHOO, "invalid_response", "Expected a trading-date index.")
    data.index = data.index.tz_localize(None).as_unit("ns").rename("Date")

    return data
