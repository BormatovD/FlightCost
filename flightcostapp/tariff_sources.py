"""Read official tariff documents and cache their bytes and extracted text."""

from __future__ import annotations

import fcntl
import hashlib
import http.client
import ipaddress
import json
import re
import socket
import ssl
import time
import unicodedata
from contextlib import closing
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

MIB = 1024 * 1024
MAX_BYTES = 30 * MIB
MAX_PDF_BYTES = 160 * MIB
CHUNK_SIZE = MIB
MAX_AGE = 24 * 60 * 60
NETWORK_TIMEOUT = 25
DOWNLOAD_TIMEOUT = 180
PDF_DOWNLOAD_TIMEOUT = 480
PDF_MAGIC = b"%PDF-"
REDIRECTS = frozenset({301, 302, 303, 307, 308})
HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _hostname(host: str) -> str:
    host = host.encode("idna").decode("ascii").lower().removesuffix(".")
    labels = host.split(".")
    if (len(host) > 253 or len(labels) < 2 or not labels[-1][:1].isalpha()
            or not all(HOST_LABEL.fullmatch(label) for label in labels)):
        raise ValueError("Ожидается имя официального домена")
    return host


def canonical_url(url: str) -> str:
    if (not isinstance(url, str) or not url or "\\" in url
            or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in url)):
        raise ValueError("Некорректный адрес документа")
    parts = urlsplit(url)
    if (parts.scheme != "https" or not parts.hostname or "@" in parts.netloc
            or (":" in parts.netloc and parts.port != 443)):
        raise ValueError("Документ должен иметь адрес HTTPS без учётных данных")
    host = _hostname(parts.hostname)
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
    query = quote(parts.query, safe="/%?:@!$&'()*+,;=-._~")
    return urlunsplit(("https", host, path, query, ""))


def official_host(url: str) -> str:
    return urlsplit(canonical_url(url)).hostname.removeprefix("www.")


def _allowed_url(url: str, allowed_hosts: set[str]) -> str:
    url = canonical_url(url)
    if urlsplit(url).hostname.removeprefix("www.") not in allowed_hosts:
        raise ValueError("Адрес документа ведёт за пределы доменов первоисточника")
    return url


def _public_ip(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.is_site_local or ip.sixtofour is not None or ip.teredo is not None:
            return False
        ip = ip.ipv4_mapped or ip
    return ip.is_global and not (ip.is_multicast or ip.is_reserved)


def _public_https(host: str, context: ssl.SSLContext) -> http.client.HTTPSConnection:
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    if not addresses or not all(_public_ip(address[0]) for _, _, _, _, address in addresses):
        raise ValueError("Официальный домен должен разрешаться только в публичные адреса")
    last_error = None
    for family, kind, proto, _, address in addresses:
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(NETWORK_TIMEOUT)
            # Connect to the address already checked above. TLS still verifies
            # the publisher's hostname and sends it as SNI.
            sock.connect(address)
            conn = http.client.HTTPSConnection(host, timeout=NETWORK_TIMEOUT, context=context)
            conn.sock = context.wrap_socket(sock, server_hostname=host)
            return conn
        except OSError as exc:
            sock.close()
            last_error = exc
    raise OSError("Не удалось подключиться к первоисточнику") from last_error


def _check_size(size: int, limit: int) -> None:
    if size > limit:
        raise ValueError(f"Документ превышает предел {limit // MIB} МиБ")


def _save_response(response: http.client.HTTPResponse, destination: Path) -> None:
    declared = response.length
    if declared is not None:
        _check_size(declared, MAX_PDF_BYTES)
    started = time.monotonic()
    header = response.read(len(PDF_MAGIC))
    is_pdf = header == PDF_MAGIC
    limit = MAX_PDF_BYTES if is_pdf else MAX_BYTES
    deadline = started + (PDF_DOWNLOAD_TIMEOUT if is_pdf else DOWNLOAD_TIMEOUT)
    if declared is not None:
        _check_size(declared, limit)
    received = len(header)
    _check_size(received, limit)
    with destination.open("wb") as stream:
        stream.write(header)
        while time.monotonic() < deadline:
            block = response.read1(min(CHUNK_SIZE, limit - received + 1))
            if not block:
                if declared is not None and received != declared:
                    raise OSError("Первоисточник передал документ не полностью")
                return
            received += len(block)
            _check_size(received, limit)
            stream.write(block)
    raise TimeoutError("Загрузка документа превысила допустимое время")


def _fetch(url: str, allowed_hosts: set[str], destination: Path | None = None) -> str | tuple[str, bytes]:
    context = ssl.create_default_context()
    for _ in range(6):
        url = _allowed_url(url, allowed_hosts)
        parts = urlsplit(url)
        target = urlunsplit(("", "", parts.path, parts.query, ""))
        with closing(_public_https(parts.hostname, context)) as conn:
            conn.request("GET", target, headers={"User-Agent": "FlightCostApp/1.0 (+https://flightcost.app)"})
            with closing(conn.getresponse()) as response:
                if response.status in REDIRECTS:
                    location = response.getheader("Location")
                    if not location:
                        raise ValueError("У перенаправления нет адреса")
                    url = urljoin(url, location)
                    continue
                if response.status != 200:
                    raise OSError(f"Первоисточник вернул HTTP {response.status}")
                if destination is None:
                    if response.length is not None:
                        _check_size(response.length, MAX_BYTES)
                    return url, response.read(MAX_BYTES + 1)
                _save_response(response, destination)
                return url
    raise ValueError("Слишком много перенаправлений первоисточника")


class _ArticleText(HTMLParser):
    _SKIP = {"script", "style", "template", "noscript"}
    _BREAK = {"address", "article", "br", "dd", "div", "dt", "h1", "h2", "h3", "h4", "h5", "h6",
              "header", "footer", "li", "p", "section", "td", "th", "tr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text: list[str] = []
        self.ignored: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self.ignored.append(tag)
        elif tag in self._BREAK and not self.ignored:
            self.text.append("\n")

    def handle_endtag(self, tag):
        if self.ignored and tag == self.ignored[-1]:
            self.ignored.pop()
        elif tag in self._BREAK and not self.ignored:
            self.text.append("\n")

    def handle_data(self, data):
        if not self.ignored:
            self.text.append(data)


def _extract(path: Path) -> str:
    if path.suffix == ".pdf":
        from .agent_run import extract_text_safe

        text = extract_text_safe(path) or ""
        if text.startswith("(текст не извлечён:"):
            raise ValueError(text)
        return text
    raw = path.read_bytes()
    try:
        html = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        html = raw.decode("windows-1252", errors="replace")
    parser = _ArticleText()
    parser.feed(html)
    parser.close()
    return "".join(parser.text)


def quote_matches(text: str, quote: str) -> bool:
    """Verify the quoted substring after Unicode and whitespace normalization."""
    if not isinstance(text, str) or not isinstance(quote, str):
        return False
    normal_quote = " ".join(unicodedata.normalize("NFKC", quote).split())
    return bool(normal_quote) and normal_quote in " ".join(unicodedata.normalize("NFKC", text).split())


@dataclass(frozen=True)
class SourceDocument:
    url: str
    sha256: str
    path: Path
    text: str


class SourceCache:
    def __init__(self, directory: Path, *, fetch=None, extract=None, now=None):
        self.directory = Path(directory)
        self.fetch = _fetch if fetch is None else fetch
        self.extract = _extract if extract is None else extract
        self.now = time.time if now is None else now

    def get(self, url: str, allowed_hosts: set[str]) -> SourceDocument:
        hosts = {_hostname(host).removeprefix("www.") for host in allowed_hosts}
        url = _allowed_url(url, hosts)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        records = self.directory / "urls"
        documents = self.directory / "documents"
        for path in (records, documents):
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        key = hashlib.sha256(url.encode("ascii")).hexdigest()
        record = records / f"{key}.json"

        # One writer covers both the URL index and blobs shared across URLs.
        with (self.directory / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            cached = self._cached(record, documents, hosts)
            if cached is not None:
                return cached
            with TemporaryDirectory(dir=documents) as temp:
                staging = Path(temp)
                incoming = staging / "download"
                final_url = _allowed_url(self.fetch(url, hosts.copy(), incoming), hosts)
                with incoming.open("rb") as stream:
                    header = stream.read(len(PDF_MAGIC))
                    if not header:
                        raise ValueError("Первоисточник вернул пустой документ")
                    is_pdf = header == PDF_MAGIC
                    _check_size(incoming.stat().st_size, MAX_PDF_BYTES if is_pdf else MAX_BYTES)
                    stream.seek(0)
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                name = "source.pdf" if is_pdf else "source.html"
                artifact = documents / digest
                if not artifact.exists():
                    incoming.rename(staging / name)
                    (staging / "text.txt").write_text(self.extract(staging / name) or "", "utf-8")
                    staging.rename(artifact)
            metadata = {"url": final_url, "sha256": digest, "name": name, "checked_at": self.now()}
            document = self._document(artifact, metadata)
            with TemporaryDirectory(dir=records) as temp:
                staging = Path(temp) / "source.json"
                staging.write_text(json.dumps(metadata), "utf-8")
                staging.replace(record)
            return document

    def _cached(self, record: Path, documents: Path, hosts: set[str]) -> SourceDocument | None:
        try:
            metadata = json.loads(record.read_text("utf-8"))
            if not 0 <= self.now() - metadata["checked_at"] < MAX_AGE:
                return None
            if (metadata["name"] not in {"source.pdf", "source.html"}
                    or not re.fullmatch(r"[a-f0-9]{64}", metadata["sha256"])):
                return None
            _allowed_url(metadata["url"], hosts)
            return self._document(documents / metadata["sha256"], metadata)
        except (OSError, KeyError, TypeError, ValueError):
            return None

    @staticmethod
    def _document(artifact: Path, metadata: dict) -> SourceDocument:
        path = artifact / metadata["name"]
        if not path.is_file():
            raise FileNotFoundError(path)
        return SourceDocument(metadata["url"], metadata["sha256"], path,
                              (artifact / "text.txt").read_text("utf-8"))
