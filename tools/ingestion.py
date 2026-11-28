"""Shared provider error handling and optional on-disk response cache."""

import hashlib
import json
import os
import tempfile
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

from curl_cffi.requests import exceptions as curl_errors
from requests import exceptions as request_errors


class IngestionError(ValueError):
    """An external provider configuration, transport, or response failure."""

    def __init__(self, provider, kind, detail, *, retryable=False, retry_after=None):
        super().__init__(f"{provider} [{kind}]: {detail}")
        self.kind = kind
        self.retryable = retryable
        self.retry_after = retry_after


TRANSPORT_ERRORS = (request_errors.RequestException, curl_errors.RequestException)


def http_error(provider, status, headers) -> IngestionError:
    if status == 429:
        kind = "rate_limited"
    elif status in (401, 403):
        kind = "access_denied"
    else:
        kind = "http_error"
    return IngestionError(
        provider, kind, f"HTTP {status}",
        retryable=status in (408, 429, 500, 502, 503, 504),
        retry_after=headers.get("Retry-After"),
    )


def transport_error(provider, error) -> IngestionError:
    message = str(error).lower()
    proxy_failure = "connect tunnel failed" in message or (
        "tunnel" in message and "proxy" in message
    )
    if proxy_failure or isinstance(error, (request_errors.ProxyError, curl_errors.ProxyError)):
        return IngestionError(provider, "proxy_error", "Check outbound HTTPS access and proxy settings.")
    if error.response is not None:
        return http_error(provider, error.response.status_code, error.response.headers)
    if isinstance(error, (request_errors.Timeout, curl_errors.Timeout)):
        return IngestionError(provider, "timeout", "The request timed out.", retryable=True)
    if isinstance(error, (request_errors.SSLError, curl_errors.SSLError)):
        return IngestionError(provider, "tls_error", "Check the provider certificate and configured CA trust.")
    return IngestionError(provider, "connection_error", "The request failed.", retryable=True)


def fetch_with_retry(fetch):
    """Make up to three attempts, with a 30-second maximum wait per retry."""
    for attempt in range(3):
        try:
            return fetch()
        except IngestionError as error:
            if not error.retryable or attempt == 2:
                raise
            delay = 2 ** attempt
            if error.retry_after is not None:
                try:
                    delay = max(delay, int(error.retry_after))
                except ValueError:
                    try:
                        retry_at = parsedate_to_datetime(error.retry_after)
                        if retry_at.tzinfo is None:
                            retry_at = retry_at.replace(tzinfo=UTC)
                        delay = max(delay, (retry_at - datetime.now(UTC)).total_seconds())
                    except (TypeError, ValueError, OverflowError):
                        pass
            if delay > 30:
                raise
            time.sleep(delay)


def read_cache(provider, key, max_age):
    path = _cache_path(provider, key)
    if path is None:
        return None
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        age = time.time() - record["retrieved_at"]
        if 0 <= age < max_age:
            return record["payload"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def write_cache(provider, key, payload):
    path = _cache_path(provider, key)
    if path is None:
        return
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False,
        ) as output:
            temporary = Path(output.name)
            json.dump({"retrieved_at": time.time(), "payload": payload}, output)
        temporary.replace(path)
    except (OSError, ValueError, TypeError):
        # A cache failure must not discard a successful provider response.
        pass
    finally:
        if temporary is not None and temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass


def _cache_path(provider, key):
    directory = os.getenv("INGESTION_CACHE_DIR")
    if directory:
        digest = hashlib.sha256(key.encode()).hexdigest()
        return Path(directory).expanduser() / provider / f"{digest}.json"
    return None
