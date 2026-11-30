from __future__ import annotations

import hashlib
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from flightcostapp import tariff_sources as sources


URL = "https://tariffs.example/document"
HOSTS = {"tariffs.example", "documents.example"}
PDF = b"%PDF-1.7 document contents"


def addresses(*ips):
    return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, 443)) for ip in ips]


class UrlTests(unittest.TestCase):
    def test_canonical_url_removes_fragment_and_normalizes_hostname(self):
        self.assertEqual(sources.canonical_url("https://WWW.TARIFFS.example:443/тариф?q=1#page=4"),
                         "https://www.tariffs.example/%D1%82%D0%B0%D1%80%D0%B8%D1%84?q=1")
        self.assertEqual(sources.official_host("https://WWW.TARIFFS.example./document"), "tariffs.example")

    def test_invalid_urls_are_rejected(self):
        for url in ("http://tariffs.example/document", "https://tariffs.example:444/document",
                    "https://user:password@tariffs.example/document", "file:///tmp/document.pdf",
                    "https://localhost/document", "https://192.168.1.1/document",
                    "https://tariffs.example/leading\tspace", "https://tariffs.example\\document"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                sources.canonical_url(url)


class TransportTests(unittest.TestCase):
    def test_each_redirect_is_checked_before_opening_connection(self):
        for location in ("https://somewhere.example/document", "http://tariffs.example/document"):
            response = Mock(status=302)
            response.getheader.return_value = location
            connection = Mock()
            connection.getresponse.return_value = response
            with self.subTest(location=location), \
                    patch.object(sources, "_public_https", return_value=connection) as open_https:
                with self.assertRaises(ValueError):
                    sources._fetch(URL, HOSTS)
                open_https.assert_called_once()
                response.read.assert_not_called()

    def test_allowed_redirects_return_final_absolute_url(self):
        redirect = Mock(status=301)
        redirect.getheader.return_value = "https://documents.example/tariff.pdf#page=4"
        ok = Mock(status=200, length=len(PDF))
        ok.read.return_value = PDF
        first, second = Mock(), Mock()
        first.getresponse.return_value = redirect
        second.getresponse.return_value = ok
        with patch.object(sources, "_public_https", side_effect=[first, second]) as open_https:
            self.assertEqual(sources._fetch(URL, HOSTS), ("https://documents.example/tariff.pdf", PDF))
        self.assertEqual([call.args[0] for call in open_https.call_args_list],
                         ["tariffs.example", "documents.example"])
        ok.read.assert_called_once_with(sources.MAX_BYTES + 1)

    def test_https_checks_dns_before_creating_socket(self):
        with patch.object(sources.socket, "getaddrinfo", return_value=addresses("8.8.8.8", "10.0.0.1")), \
                patch.object(sources.socket, "socket") as create_socket:
            with self.assertRaises(ValueError):
                sources._public_https("tariffs.example", Mock())
        create_socket.assert_not_called()

    def test_https_pins_public_ip_and_verifies_publisher_hostname(self):
        context = Mock()
        with patch.object(sources.socket, "getaddrinfo", return_value=addresses("8.8.8.8")) as resolve, \
                patch.object(sources.socket, "socket") as create_socket:
            connection = sources._public_https("tariffs.example", context)
        resolve.assert_called_once()
        sock = create_socket.return_value
        sock.connect.assert_called_once_with(("8.8.8.8", 443))
        context.wrap_socket.assert_called_once_with(sock, server_hostname="tariffs.example")
        self.assertIs(connection.sock, context.wrap_socket.return_value)
        connection.close()


class CacheTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name) / "sources"
        self.now = Mock(return_value=100.0)
        self.fetch = Mock(return_value=(URL, PDF))
        self.extract = Mock(return_value="Effective from 1 January 2026")

    def cache(self):
        return sources.SourceCache(self.directory, fetch=self.fetch, extract=self.extract, now=self.now)

    def test_two_airports_share_download_and_extraction_across_cache_instances(self):
        airports = {"TEST": URL + "#page=2", "NEXT": URL + "#page=5"}
        first = self.cache().get(airports["TEST"], HOSTS)
        second = self.cache().get(airports["NEXT"], HOSTS)
        self.assertEqual(first, second)
        self.assertEqual(second.path.read_bytes(), PDF)
        self.assertEqual(second.sha256, hashlib.sha256(PDF).hexdigest())
        self.assertEqual(second.path.suffix, ".pdf")
        self.fetch.assert_called_once_with(URL, HOSTS)
        self.extract.assert_called_once()

    def test_refresh_only_after_a_day_and_reuses_unchanged_extraction(self):
        start = self.now.return_value
        first = self.cache().get(URL, HOSTS)
        self.now.return_value = start + sources.MAX_AGE - 1
        self.assertEqual(self.cache().get(URL, HOSTS), first)
        self.fetch.assert_called_once()
        self.now.return_value += 1
        self.assertEqual(self.cache().get(URL, HOSTS), first)
        self.assertEqual(self.fetch.call_count, 2)
        self.extract.assert_called_once()
        self.now.return_value += sources.MAX_AGE
        new_body = b"%PDF-1.7 updated document"
        self.fetch.return_value = (URL, new_body)
        self.extract.return_value = "Effective from 1 February 2026"
        latest = self.cache().get(URL, HOSTS)
        self.assertNotEqual(latest.sha256, first.sha256)
        self.assertEqual(latest.sha256, hashlib.sha256(new_body).hexdigest())
        self.assertEqual(latest.text, self.extract.return_value)
        self.assertEqual(first.path.read_bytes(), PDF)
        self.assertEqual(latest.path.read_bytes(), new_body)
        self.assertEqual(self.extract.call_count, 2)

    def test_failed_refresh_does_not_return_the_old_document(self):
        self.cache().get(URL, HOSTS)
        self.now.return_value += sources.MAX_AGE
        self.fetch.side_effect = OSError("Unavailable")
        with self.assertRaisesRegex(OSError, "Unavailable"):
            self.cache().get(URL, HOSTS)
        self.extract.assert_called_once()

    def test_redirect_from_injected_fetch_and_narrowed_allowlist(self):
        self.fetch.return_value = ("https://documents.example/document#page=3", PDF)
        document = self.cache().get(URL, HOSTS)
        self.assertEqual(document.url, "https://documents.example/document")
        with self.assertRaises(ValueError):
            self.cache().get(URL, {"tariffs.example"})
        self.assertEqual(self.fetch.call_count, 2)
        self.extract.assert_called_once()

    def test_oversized_document_is_never_extracted(self):
        with patch.object(sources, "MAX_BYTES", 3), self.assertRaises(ValueError):
            self.cache().get(URL, HOSTS)
        self.extract.assert_not_called()
        self.assertEqual(list((self.directory / "urls").iterdir()), [])

    def test_extraction_failure_leaves_no_partial_document_or_index(self):
        self.extract.side_effect = ValueError("Unreadable")
        with self.assertRaisesRegex(ValueError, "Unreadable"):
            self.cache().get(URL, HOSTS)
        self.assertEqual(list((self.directory / "urls").iterdir()), [])
        self.assertEqual(list((self.directory / "documents").iterdir()), [])
        self.extract.side_effect = None
        self.assertEqual(self.cache().get(URL, HOSTS).path.read_bytes(), PDF)

    def test_quotes_are_checked_against_decoded_html_text(self):
        self.fetch.return_value = (
            URL, b"<article><p>Tariff &nbsp; e&#64256;ective from <b>1 January 2026</b>.</p>"
            b"<script>Effective from 31 December 2025.</script></article>",
        )
        cache = sources.SourceCache(self.directory, fetch=self.fetch, now=self.now)
        doc = cache.get(URL, HOSTS)
        self.assertEqual(doc.path.suffix, ".html")
        self.assertTrue(sources.quote_matches(doc.text, "Tariff effective\nfrom 1 January 2026"))
        self.assertFalse(sources.quote_matches(doc.text, "Effective from 31 December 2025."))
        self.assertFalse(sources.quote_matches(doc.text, "  "))
