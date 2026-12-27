"""Bounded standard-library HTTPS transport and strict raw JSON decoding."""

from datetime import datetime, timezone
import gzip
import hashlib
import http.client
import io
import json
import math
from urllib.parse import urlsplit


MAX_WIRE_BYTES = 150 * 1024 * 1024
MAX_JSON_BYTES = 250 * 1024 * 1024


class HTTPError(RuntimeError):
    def __init__(self, status, url, retry_after=None):
        self.status = status
        self.url = url
        self.retry_after = retry_after
        super().__init__(f"HTTP {status}: {url}; Retry-After={retry_after!r}; stopped without retry")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError(f"Non-finite JSON number: {value}")


def _finite_float(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"Non-finite JSON number: {value}")
    return result


def decode_json(wire, encoding=None):
    """Recognize stored gzip by magic; validate an explicit HTTP encoding too."""
    if len(wire) > MAX_WIRE_BYTES:
        raise ValueError("Wire response exceeds size limit")
    encoding = (encoding or "").strip().lower()
    if encoding not in ("", "identity", "gzip"):
        raise ValueError(f"Unsupported Content-Encoding: {encoding}")
    compressed = wire.startswith(b"\x1f\x8b")
    if encoding == "gzip" and not compressed:
        raise ValueError("Content-Encoding gzip without gzip body")
    if compressed:
        with gzip.GzipFile(fileobj=io.BytesIO(wire)) as stream:
            decoded = stream.read(MAX_JSON_BYTES + 1)
    else:
        decoded = wire
    if len(decoded) > MAX_JSON_BYTES:
        raise ValueError("Decoded response exceeds size limit")
    return json.loads(decoded.decode("utf-8"), object_pairs_hook=_unique_object,
                      parse_constant=_invalid_constant, parse_float=_finite_float)


def fetch_json(url, timeout=90):
    """One GET, verified TLS, no redirect or automatic rate-limit retry."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.fragment:
        raise ValueError("Expected HTTPS URL without credentials or fragment")
    connection = http.client.HTTPSConnection(parts.hostname, parts.port, timeout=timeout)
    started = datetime.now(timezone.utc).isoformat()
    try:
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        connection.request("GET", path, headers={"User-Agent": "Mozilla/5.0",
                           "Accept": "application/json", "Accept-Encoding": "gzip"})
        response = connection.getresponse()
        if response.status != 200:
            raise HTTPError(response.status, url, response.getheader("Retry-After"))
        length = response.getheader("Content-Length")
        if length is not None and (not length.isdecimal() or int(length) > MAX_WIRE_BYTES):
            raise ValueError("Invalid or excessive Content-Length")
        wire = response.read(MAX_WIRE_BYTES + 1)
        if len(wire) > MAX_WIRE_BYTES:
            raise ValueError("Wire response exceeds size limit")
        if length is not None and len(wire) != int(length):
            raise ValueError("Content-Length does not match received body")
        encoding = response.getheader("Content-Encoding")
        payload = decode_json(wire, encoding)
        allowed = ("Content-Type", "Content-Encoding", "Content-Length", "Date", "ETag", "Last-Modified")
        metadata = {"url": url, "http_status": response.status,
                    "requested_at_utc": started,
                    "observed_at_utc": datetime.now(timezone.utc).isoformat(),
                    "wire_bytes": len(wire), "wire_sha256": hashlib.sha256(wire).hexdigest(),
                    "headers": {key.lower(): response.getheader(key) for key in allowed
                                if response.getheader(key) is not None}}
        return payload, metadata, wire
    finally:
        connection.close()
