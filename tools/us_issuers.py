"""Resolve U.S. listing symbols and issuer profiles using the SEC directories."""

import re

import requests

from tools.financial_statements.sec_edgar import sec_user_agent
from tools.ingestion import IngestionError, fetch_with_retry, read_cache, transport_error, write_cache


LISTINGS = "https://www.sec.gov/files/company_tickers_exchange.json"
SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"


def listing_symbol(ticker):
    if not isinstance(ticker, str):
        raise ValueError("Enter a U.S. ticker.")
    symbol = ticker.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,14}", symbol):
        raise ValueError("Enter a U.S. ticker using letters, digits, dots or hyphens.")
    return symbol.replace(".", "-")


def sec_directory(url, key, validator):
    cached = read_cache("sec-directory", key, max_age=24 * 60 * 60)
    if validator(cached):
        return cached

    user_agent = sec_user_agent()

    def fetch():
        try:
            response = requests.get(
                url, headers={"User-Agent": user_agent, "Accept": "application/json"}, timeout=15,
            )
            response.raise_for_status()
            data = response.json()
        except requests.exceptions.JSONDecodeError as error:
            raise IngestionError("SEC directory", "invalid_response", "Expected JSON.") from error
        except requests.RequestException as error:
            raise transport_error("SEC directory", error) from error
        if not validator(data):
            raise IngestionError("SEC directory", "invalid_response", "The issuer directory response was incomplete.")
        return data

    data = fetch_with_retry(fetch)
    write_cache("sec-directory", key, data)
    return data


def resolve_us_issuer(ticker):
    symbol = listing_symbol(ticker)
    required = {"cik", "name", "ticker", "exchange"}
    directory = sec_directory(
        LISTINGS, "exchange-listings",
        lambda data: isinstance(data, dict) and isinstance(data.get("fields"), list)
        and required.issubset(data["fields"]) and isinstance(data.get("data"), list),
    )
    matches = {}
    for row in directory["data"]:
        if not isinstance(row, list) or len(row) != len(directory["fields"]):
            continue
        item = dict(zip(directory["fields"], row))
        if isinstance(item["ticker"], str) and item["ticker"].upper().replace(".", "-") == symbol:
            if type(item["cik"]) is int and item["cik"] > 0:
                matches[item["cik"]] = item

    if len(matches) != 1:
        kind = "ambiguous_listing" if matches else "unmapped_listing"
        raise IngestionError("SEC directory", kind, f"Could not identify a unique SEC issuer for {symbol}.")

    cik, entry = next(iter(matches.items()))
    profile_url = SUBMISSIONS.format(cik=cik)
    cik_column = directory["fields"].index("cik")
    ticker_column = directory["fields"].index("ticker")
    result = {
        "status": "resolved", "cik": cik, "name": entry["name"], "exchange": entry["exchange"],
        "listing_source": LISTINGS, "industry": None,
        "listing_symbols": sorted({
            row[ticker_column].upper().replace(".", "-")
            for row in directory["data"]
            if isinstance(row, list) and len(row) == len(directory["fields"])
            and row[cik_column] == cik and isinstance(row[ticker_column], str)
        }),
    }
    try:
        profile = sec_directory(
            profile_url, f"submissions-{cik}",
            lambda data: isinstance(data, dict) and str(data.get("cik")) == str(cik),
        )
    except IngestionError as error:
        result.update(profile_status="unavailable", profile_error=error.kind)
    else:
        forms = profile.get("filings", {}).get("recent", {}).get("form", [])
        result.update(
            profile_status="available", profile_source=profile_url,
            industry=profile.get("sicDescription") or None,
            sic=profile.get("sic"), latest_reporting_forms=sorted(
                set(forms) & {"10-K", "10-Q", "20-F", "40-F", "6-K", "N-CSR", "N-PORT", "N-PORT-P"},
            ),
        )
    return result
