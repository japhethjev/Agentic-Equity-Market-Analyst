"""Bounded RSS and Atom ingestion for operator-configured macro sources."""

from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

import requests

from tools.ingestion import IngestionError, fetch_with_retry, transport_error


CATEGORIES = ("fiscal_policy", "monetary_policy", "sovereign_risk", "political_news")
MAX_DOCUMENT_BYTES = 2_000_000
ATOM = "{http://www.w3.org/2005/Atom}"


def is_https_url(value):
    try:
        url = urlsplit(value)
        return url.scheme == "https" and bool(url.hostname) and url.username is None
    except (TypeError, ValueError):
        return False


@dataclass(frozen=True)
class MacroFeed:
    name: str
    url: str
    category: str
    markets: tuple[str, ...]
    article_hosts: tuple[str, ...] = ()

    def __post_init__(self):
        if not self.name.strip() or not is_https_url(self.url) or self.category not in (*CATEGORIES, "business_news"):
            raise ValueError("A macro feed needs a name, an HTTPS URL and a supported category.")
        if not self.markets or any(not market.strip() for market in self.markets):
            raise ValueError("A macro feed needs market tags. Use GLOBAL for a global source.")


class _SummaryText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def plain_text(value):
    parser = _SummaryText()
    parser.feed(value or "")
    parser.close()
    return " ".join(" ".join(parser.parts).split())


def publication_date(value):
    if not value:
        return None
    try:
        published = datetime.fromisoformat(value)
    except ValueError:
        try:
            published = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
    if published.tzinfo is not None:
        published = published.astimezone(UTC)
    return published.date().isoformat()


def parse_macro_feed(feed, payload):
    # Require UTF-8 and reject DTDs before parsing external XML.
    try:
        xml = payload.decode("utf-8-sig")
        if "<!DOCTYPE" in xml.upper():
            raise ValueError("DTDs are unsupported.")
        root = ElementTree.fromstring(xml)
    except (UnicodeError, ElementTree.ParseError, ValueError) as error:
        raise IngestionError(feed.name, "invalid_response", "Expected a safe UTF-8 RSS or Atom feed.") from error

    if root.tag == "rss" and root.find("channel") is not None:
        fields = ("title", "description", "pubDate")
        entries = root.findall("channel/item")
    elif root.tag == f"{ATOM}feed":
        fields = (f"{ATOM}title", f"{ATOM}summary", f"{ATOM}published")
        entries = root.findall(f"{ATOM}entry")
    else:
        raise IngestionError(feed.name, "invalid_response", "Expected an RSS or Atom feed.")

    records = []
    for entry in entries:
        title, summary, published = (entry.findtext(field) for field in fields)
        if root.tag == f"{ATOM}feed":
            link = next(
                (node.get("href") for node in entry.findall(f"{ATOM}link")
                 if node.get("rel", "alternate") == "alternate"),
                None,
            )
            summary = summary or entry.findtext(f"{ATOM}content")
            published = published or entry.findtext(f"{ATOM}updated")
        else:
            link = entry.findtext("link")
        records.append({
            "title": plain_text(title),
            "summary": plain_text(summary),
            "published_on": publication_date(published),
            "url": urljoin(feed.url, link.strip()) if link else None,
            "source": feed.name,
            "category": feed.category,
            "markets": list(feed.markets),
        })
    return records


def fetch_public_document(source, url, accept):
    def fetch():
        current_url = url
        for _ in range(3):
            try:
                with requests.get(
                    current_url, timeout=(5, 10), stream=True, allow_redirects=False,
                    headers={"Accept": accept},
                ) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("Location")
                        target = urljoin(current_url, location) if location else ""
                        if not is_https_url(target) or urlsplit(target).netloc != urlsplit(url).netloc:
                            raise IngestionError(source, "redirect_blocked", "Redirect leaves the configured source host.")
                        current_url = target
                        continue
                    response.raise_for_status()
                    if response.status_code != 200:
                        raise IngestionError(source, "unexpected_status", f"HTTP {response.status_code}")
                    payload = bytearray()
                    for chunk in response.iter_content(chunk_size=8192):
                        payload.extend(chunk)
                        if len(payload) > MAX_DOCUMENT_BYTES:
                            raise IngestionError(source, "invalid_response", "Document exceeds the size limit.")
                    return payload
            except requests.RequestException as error:
                raise transport_error(source, error) from error
        raise IngestionError(source, "redirect_limit", "Too many feed redirects.")

    return fetch_with_retry(fetch)


def fetch_macro_feed(feed):
    payload = fetch_public_document(
        feed.name, feed.url, "application/rss+xml, application/atom+xml, application/xml"
    )
    return parse_macro_feed(feed, payload)
