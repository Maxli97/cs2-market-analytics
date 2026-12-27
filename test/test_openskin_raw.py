import gzip
import unittest
from unittest.mock import MagicMock, patch

from src.openskin_raw import HTTPError, decode_json, fetch_json


class RawTests(unittest.TestCase):
    def test_json_and_gzip(self):
        for wire in (b'{"x":null}', gzip.compress(b'{"x":null}')):
            self.assertEqual(decode_json(wire), {"x": None})

    def test_duplicate_nested_key(self):
        with self.assertRaises(ValueError):
            decode_json(b'{"data":{"a":1,"a":2}}')

    def test_nonfinite_constants(self):
        for value in (b'NaN', b'Infinity', b'-Infinity', b'1e999'):
            with self.assertRaises(ValueError):
                decode_json(value)

    def test_truncated_gzip(self):
        with self.assertRaises((EOFError, OSError)):
            decode_json(gzip.compress(b'{}')[:-3])

    def test_encoding_validation(self):
        for encoding in ("br", "gzip"):
            with self.assertRaises(ValueError):
                decode_json(b'{}', encoding)

    def test_decompression_bound(self):
        with patch('src.openskin_raw.MAX_JSON_BYTES', 10):
            with self.assertRaises(ValueError):
                decode_json(gzip.compress(b' ' * 11))

    def response(self, status=200, wire=b'{}', headers=None):
        connection = MagicMock()
        response = connection.getresponse.return_value
        response.status = status
        response.read.return_value = wire
        response.getheader.side_effect = (headers or {}).get
        return connection

    def test_http_success_and_close(self):
        wire = gzip.compress(b'{"ok":true}')
        connection = self.response(wire=wire, headers={"Content-Encoding": "gzip", "Content-Length": str(len(wire))})
        with patch('src.openskin_raw.http.client.HTTPSConnection', return_value=connection):
            payload, meta, body = fetch_json('https://example.test/a?q=1')
        self.assertTrue(payload['ok'])
        self.assertEqual(body, wire)
        self.assertEqual(meta['wire_bytes'], len(wire))
        connection.close.assert_called_once()

    def test_rate_limit_no_retry(self):
        connection = self.response(status=429, headers={"Retry-After": "60"})
        with patch('src.openskin_raw.http.client.HTTPSConnection', return_value=connection):
            with self.assertRaises(HTTPError) as result:
                fetch_json('https://example.test')
        self.assertEqual(result.exception.retry_after, '60')
        connection.request.assert_called_once()
        connection.close.assert_called_once()

    def test_short_body_rejected(self):
        connection = self.response(headers={"Content-Length": "3"})
        with patch('src.openskin_raw.http.client.HTTPSConnection', return_value=connection):
            with self.assertRaises(ValueError):
                fetch_json('https://example.test')

    def test_redirect_rejected(self):
        connection = self.response(status=302)
        with patch('src.openskin_raw.http.client.HTTPSConnection', return_value=connection):
            with self.assertRaises(HTTPError):
                fetch_json('https://example.test')

    def test_tls_url_required(self):
        for url in ('http://example.test', 'https://u:p@example.test', 'https://example.test/#x'):
            with self.assertRaises(ValueError):
                fetch_json(url)
