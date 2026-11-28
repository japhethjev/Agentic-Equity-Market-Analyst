"""Retrieve reported financial facts from SEC EDGAR."""

import os
from pathlib import Path

import requests
from dotenv import load_dotenv

from tools.ingestion import (
    IngestionError,
    fetch_with_retry,
    read_cache,
    transport_error,
    write_cache,
)


SEC_COMPANY_FACTS_URL = (
    "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
)


def sec_user_agent():
    load_dotenv(
        dotenv_path=Path(__file__).resolve().parents[2] / ".env"
    )

    user_agent = os.getenv("SEC_USER_AGENT", "").strip()

    if not user_agent:
        raise IngestionError(
            "SEC EDGAR", "configuration",
            "SEC_USER_AGENT is not configured. Use an application name and contact email.",
        )
    return user_agent


def get_company_facts(cik: int) -> dict:
    """Retrieve SEC Company Facts for a company CIK."""

    if isinstance(cik, bool) or not isinstance(cik, int) or cik <= 0:
        raise ValueError("CIK must be a positive integer.")

    user_agent = sec_user_agent()

    url = SEC_COMPANY_FACTS_URL.format(cik=f"{cik:010d}")

    cache_key = str(cik)
    cached = read_cache("sec", cache_key, max_age=24 * 60 * 60)
    if isinstance(cached, dict) and cached.get("cik") == cik and isinstance(cached.get("facts"), dict):
        return cached

    def fetch():
        try:
            response = requests.get(
                url,
                headers={
                    "User-Agent": user_agent,
                    "Accept": "application/json",
                    "Accept-Encoding": "gzip, deflate",
                },
                timeout=30,
            )
            response.raise_for_status()
        except requests.exceptions.RequestException as error:
            raise transport_error("SEC EDGAR", error) from error

        try:
            data = response.json()
        except ValueError as error:
            raise IngestionError("SEC EDGAR", "invalid_response", "Expected JSON.") from error
        if not isinstance(data, dict) or data.get("cik") != cik:
            raise IngestionError("SEC EDGAR", "invalid_response", "SEC response CIK does not match request.")
        if not isinstance(data.get("facts"), dict):
            raise IngestionError("SEC EDGAR", "invalid_response", "SEC response contains no financial facts.")
        return data

    data = fetch_with_retry(fetch)
    write_cache("sec", cache_key, data)
    return data


def get_financial_concept(
    company_facts: dict,
    concept: str,
    unit: str = "USD",
) -> list[dict]:
    """Return observations for a specified US-GAAP concept."""

    facts = company_facts.get("facts", {}).get("us-gaap", {})

    concept_data = facts.get(concept)

    if concept_data is None:
        raise ValueError(f"Financial concept unavailable: {concept}")

    observations = concept_data.get("units", {}).get(unit)

    if observations is None:
        raise ValueError(
            f"Unit {unit} unavailable for concept {concept}"
        )

    return observations
