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


def issuer_name_key(name):
    words = re.findall(r"[a-z0-9]+", name.casefold()) if isinstance(name, str) else []
    if words and words[-1] in {"inc", "incorporated", "corp", "corporation", "plc", "ltd", "limited"}:
        words.pop()
    return " ".join(words)


def resolve_us_issuer(query):
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Enter a U.S. ticker or company name.")
    try:
        symbol = listing_symbol(query)
    except ValueError:
        symbol = None
    required = {"cik", "name", "ticker", "exchange"}
    directory = sec_directory(
        LISTINGS, "exchange-listings",
        lambda data: isinstance(data, dict) and isinstance(data.get("fields"), list)
        and required.issubset(data["fields"]) and isinstance(data.get("data"), list),
    )
    ticker_matches = {}
    name_matches = {}
    name_key = issuer_name_key(query)
    for row in directory["data"]:
        if not isinstance(row, list) or len(row) != len(directory["fields"]):
            continue
        item = dict(zip(directory["fields"], row))
        if type(item["cik"]) is not int or item["cik"] <= 0:
            continue
        try:
            ticker = listing_symbol(item["ticker"])
        except ValueError:
            continue
        key = (item["cik"], ticker)
        if ticker == symbol:
            ticker_matches[key] = item
        if name_key and issuer_name_key(item["name"]) == name_key:
            name_matches[key] = item

    matches = ticker_matches or name_matches
    if len(matches) != 1:
        if matches:
            tickers = ", ".join(sorted({ticker for _, ticker in matches}))
            raise IngestionError(
                "SEC directory", "ambiguous_listing",
                f"More than one listing matches {query.strip()}. Enter a specific ticker: {tickers}.",
            )
        raise IngestionError(
            "SEC directory", "unmapped_listing",
            f"No U.S. listing matched {query.strip()}. Check the company name or enter its ticker.",
        )

    (cik, ticker), entry = next(iter(matches.items()))
    profile_url = SUBMISSIONS.format(cik=cik)
    cik_column = directory["fields"].index("cik")
    ticker_column = directory["fields"].index("ticker")
    result = {
        "status": "resolved", "cik": cik, "ticker": ticker, "name": entry["name"], "exchange": entry["exchange"],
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
