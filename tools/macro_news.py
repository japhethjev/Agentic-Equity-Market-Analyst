"""Discover publisher news through public feeds and read public article metadata."""

import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from tools.macro_sources import MacroFeed, fetch_public_document, is_https_url, plain_text


NEWS_FEEDS = (
    MacroFeed("Bloomberg", "https://feeds.bloomberg.com/markets/news.rss",
              "business_news", ("GLOBAL",), ("www.bloomberg.com", "bloomberg.com")),
    MacroFeed("CNN Business", "https://rss.cnn.com/rss/money_latest.rss",
              "business_news", ("GLOBAL",), ("www.cnn.com", "cnn.com", "edition.cnn.com")),
    MacroFeed("The Wall Street Journal", "https://feeds.a.dj.com/rss/WSJcomUSBusiness.xml",
              "business_news", ("GLOBAL",), ("www.wsj.com", "wsj.com")),
    MacroFeed("The New York Times", "https://rss.nytimes.com/services/xml/rss/nyt/Business.xml",
              "business_news", ("GLOBAL",), ("www.nytimes.com",)),
    MacroFeed("Sky News", "https://feeds.skynews.com/feeds/rss/business.xml",
              "business_news", ("GLOBAL",), ("news.sky.com",)),
)


NEWS_TOPICS = {
    "fiscal_policy": r"tax(?:es|ation| credits?)?|tariffs?|government spending|fiscal policy|subsid(?:y|ies)|budget",
    "monetary_policy": r"monetary policy|interest rates?|policy rates?|rate (?:cut|hike)s?|inflation|central bank",
    "sovereign_risk": r"sovereign (?:debt|risk|default|rating|bonds?)|debt restructuring|capital controls|credit downgrade",
    "political_news": r"elections?|sanctions?|legislation|trade restrictions?|regulation|regulatory|antitrust|export controls?|embargo|geopolitical",
}


def classify_news(title, summary):
    """Keep macro items from general business feeds, preferring headline signals."""
    for text in (title, summary):
        for category, pattern in NEWS_TOPICS.items():
            if re.search(rf"\b(?:{pattern})\b", text, flags=re.IGNORECASE):
                return category
    return None


class _PublicMetadata(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.metadata = {}

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            attributes = dict(attrs)
            key = (attributes.get("property") or attributes.get("name") or "").casefold()
            value = attributes.get("content")
            if key and value:
                self.metadata.setdefault(key, value)


def article_host_allowed(url, feed):
    if not is_https_url(url):
        return False
    parsed = urlsplit(url)
    try:
        return parsed.hostname in feed.article_hosts and parsed.port in (None, 443)
    except ValueError:
        return False


def fetch_article_description(feed, url):
    """Read a public meta description. The article body remains with the publisher."""
    payload = fetch_public_document(feed.name, url, "text/html")
    parser = _PublicMetadata()
    parser.feed(payload.decode("utf-8", errors="replace"))
    parser.close()
    for key in ("og:description", "description", "twitter:description"):
        if description := plain_text(parser.metadata.get(key)):
            return description[:1200]
    return ""
