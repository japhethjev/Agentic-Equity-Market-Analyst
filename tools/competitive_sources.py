"""Fetch published market-share data exposed as a CSV by trusted providers."""

from csv import DictReader, Error
from dataclasses import dataclass
from io import StringIO

from tools.ingestion import IngestionError
from tools.macro_sources import fetch_public_document, is_https_url


@dataclass(frozen=True)
class MarketShareSource:
    name: str
    url: str

    def __post_init__(self):
        if not self.name.strip() or not is_https_url(self.url):
            raise ValueError("A market-share source needs a name and an HTTPS URL.")


def fetch_market_share_report(source: MarketShareSource) -> list[dict]:
    payload = fetch_public_document(source.name, source.url, "text/csv")
    required = {
        "company", "share_pct", "market", "geography", "period_end", "basis", "published_on",
    }
    try:
        reader = DictReader(StringIO(payload.decode("utf-8-sig")), strict=True)
        if not required.issubset(reader.fieldnames or []):
            raise ValueError("Missing report columns.")
        return [
            {**row, "source": source.name, "title": row.get("title") or source.name,
             "url": source.url, "type": "market_share"}
            for row in reader
        ]
    except (UnicodeError, ValueError, Error) as error:
        raise IngestionError(
            source.name, "invalid_response", "Expected a UTF-8 report with market-share columns."
        ) from error


@dataclass(frozen=True)
class CompetitorFeed:
    """A trusted company newsroom feed with segment keywords for relevance."""
    company: str
    url: str
    topics: tuple[str, ...]

    def __post_init__(self):
        if not self.company.strip() or not is_https_url(self.url) or not self.topics:
            raise ValueError("A competitor newsroom needs a company, HTTPS feed URL and segment keywords.")
